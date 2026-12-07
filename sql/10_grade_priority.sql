-- =====================================================================
-- 10_grade_priority.sql  ·  第四阶段第 3 步：片区分级 + 问题复核优先级
-- 运行：python src/run_sql.py sql/10_grade_priority.sql
-- 前置：01–09
--
-- 业务问题：
--   1. 片区层面：哪些片区可以直接用，哪些要整改？（A–D 分级）
--   2. 问题层面：几百条问题，复核人员先看哪条？（优先级清单）
--
-- 以下等级阈值和优先级权重都是本项目自定义的规则，不是行业统一标准。
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 片区分级
--   A ≥ 90 质量良好 / B 80–89.9 基本合格 / C 70–79.9 需要复核 / D < 70 重点整改
--   另加一个"一票提醒"：综合分只适合片区之间比较，不能替代具体规则。
--   即使综合分很高，只要有严重空间错误（S01 几何无效、S02 越界），也要单独标出来。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_area_grade AS
WITH severe AS (
    SELECT batch_id, area_id, COUNT(*) AS n_severe_spatial
    FROM fact_quality_issue
    WHERE rule_id IN ('S01', 'S02')
    GROUP BY ALL
)
SELECT q.batch_id, q.area_id, a.area_name, a.area_profile,
       q.quality_score, q.quality_rank,
       CASE WHEN q.quality_score >= 90 THEN 'A'
            WHEN q.quality_score >= 80 THEN 'B'
            WHEN q.quality_score >= 70 THEN 'C'
            ELSE 'D' END                                           AS grade,
       CASE WHEN q.quality_score >= 90 THEN '质量良好'
            WHEN q.quality_score >= 80 THEN '基本合格'
            WHEN q.quality_score >= 70 THEN '需要复核'
            ELSE '重点整改' END                                     AS grade_label,
       COALESCE(s.n_severe_spatial, 0)                             AS n_severe_spatial,
       -- 找出最弱的维度，告诉整改方向
       CASE LEAST(q.score_c, q.score_u, q.score_v, q.score_s, COALESCE(q.score_t, 101))
            WHEN q.score_c THEN '完整性' WHEN q.score_u THEN '唯一性' WHEN q.score_v THEN '有效性'
            WHEN q.score_s THEN '空间'   ELSE '时序' END              AS weakest_dimension,
       ROUND(LEAST(q.score_c, q.score_u, q.score_v, q.score_s, COALESCE(q.score_t, 101)), 1) AS weakest_score
FROM fact_quality_score q
JOIN dim_area a USING (area_id)
LEFT JOIN severe s USING (batch_id, area_id);

SELECT batch_id, area_id, area_profile, quality_score, grade, grade_label,
       n_severe_spatial, weakest_dimension, weakest_score
FROM fact_area_grade
ORDER BY batch_id, quality_rank;

SELECT batch_id, grade, COUNT(*) AS n_areas, STRING_AGG(area_id, ',' ORDER BY area_id) AS areas
FROM fact_area_grade GROUP BY ALL ORDER BY batch_id, grade;


-- ---------------------------------------------------------------------
-- 2. 问题优先级：Priority = 0.5 × S + 0.3 × I + 0.2 × R（三项都是 1–5 分）
--   S 严重程度 Severity：规则表里的 severity_score（几何无效、越界 = 5 …… 日期不合理 = 2）
--   I 影响范围 Impact：地块面积越大，出错影响的统计面积越大。
--       按本批次全部地块面积的五等分位打分（最小的 20% 得 1 分，最大的 20% 得 5 分）；
--       面积未知的记录按中间值 3 分。
--   R 重复程度 Recurrence：同一片区、同一批次里，同一条规则出现了几次。
--       出现越多，越可能是系统性问题（比如某个小组的作业习惯），值得优先追查根因。
--       1 次 = 1 分，2 次 = 2 分，3–4 次 = 3 分，5–7 次 = 4 分，8 次及以上 = 5 分。
--   等级：≥ 4.0 High 优先处理 / 3.0–3.99 Medium 安排复核 / < 3.0 Low 常规监控
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_issue_priority AS
WITH area_est AS (
    -- 地块面积：优先用图形面积；几何无效（"蝴蝶结"面积没有意义）或缺失时用上报面积
    SELECT f.record_id, f.batch_id,
           COALESCE(CASE WHEN v.is_valid THEN g.geom_area_ha END,
                    CASE WHEN f.reported_area_ha > 0 THEN f.reported_area_ha END) AS parcel_area_ha
    FROM fact_survey_parcel f
    LEFT JOIN calc_parcel_geometry g USING (record_id)
    LEFT JOIN qc_geometry_validity v USING (record_id)
),
parcel_size AS (
    SELECT record_id, parcel_area_ha,
           NTILE(5) OVER (PARTITION BY batch_id ORDER BY parcel_area_ha) AS size_tile
    FROM area_est WHERE parcel_area_ha IS NOT NULL
),
recur AS (
    SELECT batch_id, area_id, rule_id, COUNT(*) AS n_same_rule_in_area
    FROM fact_quality_issue GROUP BY ALL
),
scored AS (
    SELECT i.issue_id, i.record_id, i.parcel_id, i.batch_id, i.area_id, i.source_team,
           i.rule_id, r.rule_name, i.issue_class, i.issue_description,
           ROUND(p.parcel_area_ha, 2)                         AS parcel_area_ha,
           rc.n_same_rule_in_area,
           i.severity_score                                   AS s_severity,
           COALESCE(p.size_tile, 3)                           AS i_impact,
           CASE WHEN rc.n_same_rule_in_area >= 8 THEN 5
                WHEN rc.n_same_rule_in_area >= 5 THEN 4
                WHEN rc.n_same_rule_in_area >= 3 THEN 3
                WHEN rc.n_same_rule_in_area =  2 THEN 2
                ELSE 1 END                                    AS r_recurrence
    FROM fact_quality_issue i
    JOIN quality_rule r USING (rule_id)
    LEFT JOIN parcel_size p USING (record_id)
    LEFT JOIN recur rc USING (batch_id, area_id, rule_id)
)
SELECT *,
       ROUND(0.5 * s_severity + 0.3 * i_impact + 0.2 * r_recurrence, 2) AS priority_score,
       CASE WHEN 0.5 * s_severity + 0.3 * i_impact + 0.2 * r_recurrence >= 4.0 THEN 'High'
            WHEN 0.5 * s_severity + 0.3 * i_impact + 0.2 * r_recurrence >= 3.0 THEN 'Medium'
            ELSE 'Low' END                                             AS priority_level
FROM scored;

-- 各等级数量
SELECT batch_id, priority_level, COUNT(*) AS n_issues,
       ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (PARTITION BY batch_id), 1) AS pct
FROM fact_issue_priority
GROUP BY batch_id, priority_level ORDER BY batch_id, priority_level;

-- 各规则落在哪个等级
SELECT rule_id, rule_name,
       COUNT(*) FILTER (WHERE priority_level = 'High')   AS high,
       COUNT(*) FILTER (WHERE priority_level = 'Medium') AS medium,
       COUNT(*) FILTER (WHERE priority_level = 'Low')    AS low
FROM fact_issue_priority WHERE batch_id = 'B002'
GROUP BY ALL ORDER BY rule_id;

-- High 问题集中在哪些片区、哪些小组？
SELECT area_id, source_team, COUNT(*) AS n_high
FROM fact_issue_priority
WHERE batch_id = 'B002' AND priority_level = 'High'
GROUP BY ALL ORDER BY n_high DESC LIMIT 8;


-- ---------------------------------------------------------------------
-- 3. 敏感性：如果三项等权重（各 1/3），High 清单会变多少？
-- ---------------------------------------------------------------------
WITH alt AS (
    SELECT issue_id, priority_level,
           CASE WHEN (s_severity + i_impact + r_recurrence) / 3.0 >= 4.0 THEN 'High'
                WHEN (s_severity + i_impact + r_recurrence) / 3.0 >= 3.0 THEN 'Medium'
                ELSE 'Low' END AS level_equal
    FROM fact_issue_priority WHERE batch_id = 'B002'
)
SELECT priority_level AS level_base, level_equal, COUNT(*) AS n_issues
FROM alt GROUP BY ALL ORDER BY level_base, level_equal;


-- ---------------------------------------------------------------------
-- 4. 导出 B002 优先复核清单（按优先级从高到低）
-- ---------------------------------------------------------------------
COPY (
    SELECT priority_level, priority_score, issue_id, record_id, parcel_id, area_id, source_team,
           rule_id, rule_name, issue_class, issue_description,
           s_severity, i_impact, r_recurrence, parcel_area_ha, n_same_rule_in_area
    FROM fact_issue_priority
    WHERE batch_id = 'B002'
    ORDER BY priority_score DESC, s_severity DESC, parcel_area_ha DESC NULLS LAST, issue_id
) TO 'reports/review_priority_list_B002.csv' (HEADER);

COPY fact_area_grade     TO 'data/processed/fact_area_grade.csv' (HEADER);
COPY fact_issue_priority TO 'data/processed/fact_issue_priority.csv' (HEADER);
