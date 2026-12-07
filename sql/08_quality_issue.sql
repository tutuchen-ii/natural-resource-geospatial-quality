-- =====================================================================
-- 08_quality_issue.sql  ·  第二阶段第 5 步（第四阶段起编号由 07 改为 08）：规则表、质量问题表、质量汇总、99 组合统计
-- 运行：python src/run_sql.py sql/08_quality_issue.sql
-- 前置：01–06
--
-- 前面每类检查各自产出一张结果表，格式不一。这一步把它们"收口"：
--   quality_rule          规则表：每条规则的编号、类别、严重程度、阈值、说明
--   fact_quality_issue    质量问题表：一条记录触发一条规则 = 一个问题（项目经理按它安排复核）
--   fact_quality_summary  片区 × 批次的质量指标（给评分和看板用）
--   stat_area_landtype    99 个片区 × 类别组合的统计
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 规则表 quality_rule
--   规则不是写死在代码里的几个 if，而是一张可以管理的表：
--   改阈值、停用某条规则、调整严重程度，都只需要改这里。
--   第三、四阶段的空间与版本规则先登记进来（is_active = false），实现后再启用。
--
--   severity_score（1–5）给第四阶段的优先级模型用：
--     5 = 直接导致地块无法使用（几何无效、越界）
--     4 = 影响地块识别或统计（关键标识缺失、重复、非法编码）
--     3 = 影响面积/属性的准确性
--     2 = 影响时效性或次要属性
--   issue_class：DETERMINISTIC 确定性错误；SUSPECT 疑似异常，需人工核查后才能定性。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE quality_rule AS
SELECT * FROM (VALUES
  ('M01','关键标识缺失',         'COMPLETENESS','MISSING_FIELD',   'DETERMINISTIC','High',  4, NULL, 'parcel_id / area_id / batch_id 任一为空，记录无法定位或追踪',            TRUE, 'SQL'),
  ('M02','业务属性缺失',         'COMPLETENESS','MISSING_FIELD',   'DETERMINISTIC','Medium',3, NULL, 'land_type_code / reported_area / survey_date 任一为空',                    TRUE, 'SQL'),
  ('M03','几何缺失',             'COMPLETENESS','MISSING_FIELD',   'DETERMINISTIC','High',  4, NULL, '地块没有空间图形，无法做任何空间检查',                                     TRUE, 'SQL'),
  ('U01','同批次地块重复上报',   'UNIQUENESS',  'DUPLICATE_ID',    'DETERMINISTIC','High',  4, NULL, '同一批次中 parcel_id 出现多次；原记录与副本均需复核',                       TRUE, 'SQL'),
  ('V01','非法类别编码',         'VALIDITY',    'INVALID_CODE',    'DETERMINISTIC','High',  4, NULL, '类别编码经映射后仍无法对应 L01–L09',                                       TRUE, 'SQL'),
  ('V02','非法面积',             'VALIDITY',    'INVALID_AREA',    'DETERMINISTIC','Medium',3, 0,    '上报面积 ≤ 0（本项目将 0 面积定义为需复核）',                               TRUE, 'SQL'),
  ('V03','调查日期不合理',       'VALIDITY',    'INVALID_DATE',    'DETERMINISTIC','Medium',2, 180,  '调查日期晚于入库日期，或早于批次开始前 180 天',                             TRUE, 'SQL'),
  ('V04','批次编号不存在',       'VALIDITY',    'INVALID_REF',     'DETERMINISTIC','Medium',3, NULL, 'batch_id 不在批次表中',                                                    TRUE, 'SQL'),
  ('V05','片区编号不存在',       'VALIDITY',    'INVALID_REF',     'DETERMINISTIC','Medium',3, NULL, 'area_id 不在片区表中',                                                     TRUE, 'SQL'),
  ('V06','记录状态非法',         'VALIDITY',    'INVALID_ENUM',    'DETERMINISTIC','Low',   2, NULL, 'record_status 不属于 SUBMITTED / VERIFIED / REVISED',                       TRUE, 'SQL'),
  ('V07','面积单位非法',         'VALIDITY',    'INVALID_ENUM',    'DETERMINISTIC','Medium',3, NULL, 'area_unit 不属于 ha / mu',                                                 TRUE, 'SQL'),
  ('C01','上报面积与图形面积不一致','CONSISTENCY','AREA_MISMATCH',  'SUSPECT',      'Medium',3, 0.10, '|上报面积 − 图形面积| / 图形面积 > 10%',                                   TRUE, 'SQL'),
  ('S01','几何无效',             'SPATIAL',     'GEOMETRY_INVALID','DETERMINISTIC','High',  5, NULL, '多边形自相交等，几何不合法',                                               TRUE, 'Python'),
  ('S02','地块越出所属片区',     'SPATIAL',     'OUTSIDE_BOUNDARY','DETERMINISTIC','High',  5, NULL, '地块落在所属片区内的面积占比 < 99%（含部分越界、整块位于其他片区、位于全部片区之外）', TRUE, 'Python'),
  ('S03','地块重叠',             'SPATIAL',     'OVERLAP',         'DETERMINISTIC','High',  4, NULL, '同批次不同地块交叠面积 > 1 m²（共享边界不算；同一 parcel_id 的重复记录由 U01 处理）', TRUE, 'Python'),
  ('S04','地块空间偏移',         'SPATIAL',     'SPATIAL_SHIFT',   'SUSPECT',      'Medium',3, 20,   '同一地块两批次质心距离 > 20 m（任一版本已有 S01–S03 空间问题的不参与比较）', TRUE, 'Python'),
  ('T01','面积异常变化',         'TEMPORAL',    'VERSION_AREA_JUMP','SUSPECT',     'Medium',3, 0.20, '图形未变而上报面积大幅变化：不可解释的面积变化率 > 20%（B001 已有问题的不参与）', TRUE, 'SQL')
) AS t(rule_id, rule_name, rule_category, issue_type, issue_class, severity, severity_score,
       threshold, description, is_active, implemented_in);

SELECT rule_id, rule_name, rule_category, issue_class, severity, threshold, is_active, implemented_in
FROM quality_rule ORDER BY rule_id;


-- ---------------------------------------------------------------------
-- 2. 质量问题表 fact_quality_issue
--   把各检查的命中结果整理成统一格式后 UNION ALL，
--   再关联规则表补上类别、严重程度，最后统一编号。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_quality_issue AS
WITH hits AS (
    -- 完整性：一条记录缺多个字段时，每个"规则"各报一次
    SELECT record_id, 'M01' AS rule_id,
           '缺失：' || CONCAT_WS('、',
                CASE WHEN miss_parcel_id = 1 THEN 'parcel_id' END,
                CASE WHEN miss_area_id   = 1 THEN 'area_id'   END,
                CASE WHEN miss_batch_id  = 1 THEN 'batch_id'  END) AS issue_description
    FROM qc_completeness_record WHERE miss_parcel_id + miss_area_id + miss_batch_id > 0
    UNION ALL
    SELECT record_id, 'M02',
           '缺失：' || CONCAT_WS('、',
                CASE WHEN miss_land_type_code = 1 THEN 'land_type_code' END,
                CASE WHEN miss_reported_area  = 1 THEN 'reported_area'  END,
                CASE WHEN miss_survey_date    = 1 THEN 'survey_date'    END)
    FROM qc_completeness_record WHERE miss_land_type_code + miss_reported_area + miss_survey_date > 0
    UNION ALL
    SELECT record_id, 'M03', '缺失：geom' FROM qc_completeness_record WHERE miss_geom = 1
    UNION ALL
    -- 唯一性
    SELECT record_id, 'U01',
           '地块 ' || parcel_id || ' 在 ' || batch_id || ' 中出现 ' || n_records || ' 次（' || duplicate_type
           || '，本条为组内第 ' || dup_seq || ' 条）'
    FROM qc_duplicate_record
    UNION ALL
    -- 有效性、一致性
    SELECT record_id, rule_id, issue_description FROM qc_validity_hit
    UNION ALL
    SELECT record_id, rule_id, issue_description FROM qc_consistency_hit
    UNION ALL
    -- 空间规则（由 src/spatial_validation.py 写入）
    SELECT record_id, rule_id, issue_description FROM qc_spatial_hit
    UNION ALL
    -- 版本规则（07_version_compare.sql）
    SELECT record_id, rule_id, issue_description FROM qc_version_hit
)
SELECT
    'I' || LPAD(CAST(ROW_NUMBER() OVER (ORDER BY f.batch_id, h.rule_id, h.record_id) AS VARCHAR), 6, '0') AS issue_id,
    h.record_id,
    f.parcel_id,
    -- 没填 area_id 的记录，用空间位置推断的片区（S02 步骤产出）；仍无法推断的归为"(未知片区)"
    COALESCE(f.area_id, aa.located_area_id, '(未知片区)') AS area_id,
    (f.area_id IS NULL AND aa.located_area_id IS NOT NULL) AS area_id_inferred,
    f.batch_id,
    f.source_team,
    h.rule_id,
    r.rule_category,
    r.issue_type,
    r.issue_class,
    r.severity,
    r.severity_score,
    h.issue_description,
    CURRENT_DATE  AS detected_date,
    'PENDING'     AS review_status        -- 复核状态：PENDING / CONFIRMED / FALSE_ALARM / FIXED
FROM hits h
JOIN fact_survey_parcel f USING (record_id)
LEFT JOIN qc_area_assignment aa USING (record_id)
JOIN quality_rule r USING (rule_id)
WHERE r.is_active;


-- 2.1 问题总览：按规则
SELECT batch_id, rule_id, rule_category, severity, issue_class, COUNT(*) AS n_issues
FROM fact_quality_issue
GROUP BY ALL
ORDER BY batch_id, rule_id;

-- 2.2 "问题数" ≠ "问题记录数"
SELECT batch_id,
       COUNT(*)                  AS n_issues,
       COUNT(DISTINCT record_id) AS n_records_with_issue,
       ROUND(100.0 * COUNT(DISTINCT record_id) / MAX(t.total), 2) AS pct_records_with_issue
FROM fact_quality_issue
JOIN (SELECT batch_id, COUNT(*) AS total FROM fact_survey_parcel GROUP BY batch_id) t USING (batch_id)
GROUP BY batch_id
ORDER BY batch_id;

-- 2.3 问题清单长什么样
SELECT issue_id, record_id, area_id, batch_id, rule_id, severity, issue_description, review_status
FROM fact_quality_issue
QUALIFY ROW_NUMBER() OVER (PARTITION BY rule_id ORDER BY issue_id) = 1
ORDER BY rule_id;


-- ---------------------------------------------------------------------
-- 3. 质量汇总 fact_quality_summary：片区 × 批次 的四项属性质量指标
--   空间质量（S）与版本一致性（T）在第三、四阶段补上，届时再计算综合得分。
--   分母口径：
--     完整性、有效性、一致性：该片区该批次的全部记录
--     唯一性：parcel_id 非空的记录（空 parcel_id 无法判断是否重复）
--     一致性：能计算面积差异的记录（有几何、面积 > 0）
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_quality_summary AS
WITH rec AS (
    SELECT f.record_id, f.batch_id, COALESCE(f.area_id, aa.located_area_id, '(未知片区)') AS area_id,
           f.parcel_id IS NOT NULL AS uniq_checkable,
           c.record_id IS NOT NULL AS cons_checkable,
           MAX(CASE WHEN i.rule_category = 'COMPLETENESS' THEN 1 ELSE 0 END) AS fail_c,
           MAX(CASE WHEN i.rule_category = 'UNIQUENESS'   THEN 1 ELSE 0 END) AS fail_u,
           MAX(CASE WHEN i.rule_category = 'VALIDITY'     THEN 1 ELSE 0 END) AS fail_v,
           MAX(CASE WHEN i.rule_category = 'CONSISTENCY'  THEN 1 ELSE 0 END) AS fail_k,
           MAX(CASE WHEN i.severity = 'High'              THEN 1 ELSE 0 END) AS has_high
    FROM fact_survey_parcel f
    LEFT JOIN qc_area_assignment aa USING (record_id)
    LEFT JOIN fact_quality_issue i USING (record_id)
    LEFT JOIN qc_area_consistency c USING (record_id)
    GROUP BY ALL
)
SELECT batch_id, area_id,
       COUNT(*)                                                         AS total_records,
       SUM(GREATEST(fail_c, fail_u, fail_v, fail_k))                    AS records_with_issue,
       SUM(has_high)                                                    AS records_with_high_issue,
       ROUND(100.0 * (1 - AVG(fail_c)), 2)                              AS completeness_pct,
       ROUND(100.0 * (1 - SUM(fail_u) / NULLIF(SUM(uniq_checkable::INT), 0)), 2) AS uniqueness_pct,
       ROUND(100.0 * (1 - AVG(fail_v)), 2)                              AS validity_pct,
       ROUND(100.0 * (1 - SUM(CASE WHEN cons_checkable THEN fail_k END)
                          / NULLIF(SUM(cons_checkable::INT), 0)), 2)    AS consistency_pct
FROM rec
GROUP BY ALL;

SELECT * FROM fact_quality_summary
WHERE area_id <> '(未知片区)'
ORDER BY batch_id, records_with_issue DESC;


-- ---------------------------------------------------------------------
-- 4. 99 个片区 × 类别组合的统计 stat_area_landtype
--   只统计"可用于统计"的记录：类别可识别、面积 > 0、片区已知；
--   重复上报的地块每批次只算一次（取组内第 1 条），避免面积被重复累加。
--   同时附上该组合的问题记录数，看问题是否集中在某些类别。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE stat_area_landtype AS
WITH base AS (
    SELECT f.*
    FROM fact_survey_parcel f
    WHERE f.area_id IS NOT NULL AND f.land_type_code IS NOT NULL
    QUALIFY ROW_NUMBER() OVER (PARTITION BY f.batch_id, COALESCE(f.parcel_id, f.record_id)
                               ORDER BY f.survey_date, f.record_id) = 1
),
issue_rec AS (SELECT DISTINCT record_id FROM fact_quality_issue)
SELECT b.batch_id, b.area_id, b.land_type_code, lt.land_type_name,
       COUNT(*)                                                       AS n_parcels,
       ROUND(SUM(CASE WHEN b.reported_area_ha > 0 THEN b.reported_area_ha END), 2) AS total_area_ha,
       ROUND(AVG(CASE WHEN b.reported_area_ha > 0 THEN b.reported_area_ha END), 3) AS avg_area_ha,
       COUNT(ir.record_id)                                            AS n_records_with_issue,
       ROUND(100.0 * COUNT(ir.record_id) / COUNT(*), 2)               AS issue_rate_pct
FROM base b
JOIN dim_land_type lt USING (land_type_code)
LEFT JOIN issue_rec ir USING (record_id)
GROUP BY ALL;

-- 4.1 组合数量核对：每个批次应为 11 × 9 = 99
SELECT batch_id, COUNT(*) AS n_combinations,
       MIN(n_parcels) AS min_parcels, MAX(n_parcels) AS max_parcels
FROM stat_area_landtype
GROUP BY batch_id ORDER BY batch_id;

-- 4.2 B001 各片区的土地结构（面积占比 %），行 = 片区，列 = 类别
PIVOT (
    SELECT area_id, land_type_code,
           ROUND(100 * total_area_ha / SUM(total_area_ha) OVER (PARTITION BY area_id), 1) AS share_pct
    FROM stat_area_landtype WHERE batch_id = 'B001'
)
ON land_type_code USING FIRST(share_pct)
ORDER BY area_id;


-- ---------------------------------------------------------------------
-- 5. 导出中间结果（CSV），供后续 Python 分析和 Power BI 使用
--   输出到 data/processed/（由脚本重新生成，不入库）。
--   第五阶段会在补齐空间与版本规则后，统一导出看板数据。
-- ---------------------------------------------------------------------
COPY quality_rule         TO 'data/processed/quality_rule.csv'         (HEADER);
COPY fact_quality_issue   TO 'data/processed/fact_quality_issue.csv'   (HEADER);
COPY fact_quality_summary TO 'data/processed/fact_quality_summary.csv' (HEADER);
COPY stat_area_landtype   TO 'data/processed/stat_area_landtype.csv'   (HEADER);
COPY (SELECT * EXCLUDE (geom_wkt) FROM fact_survey_parcel)
     TO 'data/processed/fact_survey_parcel_attr.csv' (HEADER);
