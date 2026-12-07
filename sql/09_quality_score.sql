-- =====================================================================
-- 09_quality_score.sql  ·  第四阶段第 2 步：五维质量评分 + 权重敏感性
-- 运行：python src/run_sql.py sql/09_quality_score.sql
-- 前置：01–08
--
-- 业务问题：11 个片区，哪个数据质量最好、哪个最差？差在哪一维？
--
-- 五个维度（每个维度 = 该维度"问题记录"占比，分母各不相同）：
--   C 完整性  M01–M03         分母：全部记录
--   U 唯一性  U01             分母：parcel_id 非空的记录（空编号无法判断重复）
--   V 有效性  V01–V07 + C01   分母：全部记录（属性取值是否合法、前后是否自洽）
--   S 空间    S01–S04         分母：有几何图形的记录
--   T 时序    T01             分母：两批都有且可比较的地块（只有 B002 有这一维）
--
-- 维度得分：问题率直接换成 0–100 分会全部挤在 95–100 之间，拉不开差距。
--   本项目采用扣分制：得分 = max(0, 100 − 10 × 问题率%)
--   即问题率每 1% 扣 10 分，问题率达到 10% 得 0 分。
--   （"10" 是项目自定义的扣分系数，下面会检查换成 5 或 20 时排名是否变化。）
--
-- 综合得分 Q = 0.20 C + 0.15 U + 0.20 V + 0.30 S + 0.15 T
--   空间权重最高：空间错误会直接导致地块无法上图、无法统计。
--   B001 没有 T 维度，其余四维按比例放大（权重除以 0.85），保证满分仍是 100。
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 记录级：每条记录在每个维度是否有问题
-- ---------------------------------------------------------------------
CREATE OR REPLACE TEMP TABLE rec_dim AS
SELECT f.record_id, f.batch_id,
       COALESCE(f.area_id, aa.located_area_id, '(未知片区)')      AS area_id,
       f.parcel_id IS NOT NULL                                   AS u_checkable,
       f.geom_wkt IS NOT NULL                                    AS s_checkable,
       COALESCE(MAX((i.rule_category = 'COMPLETENESS')::INT), 0) AS fail_c,
       COALESCE(MAX((i.rule_category = 'UNIQUENESS')::INT), 0)   AS fail_u,
       COALESCE(MAX((i.rule_category IN ('VALIDITY', 'CONSISTENCY'))::INT), 0) AS fail_v,
       COALESCE(MAX((i.rule_category = 'SPATIAL')::INT), 0)      AS fail_s,
       COALESCE(MAX((i.rule_category = 'SPATIAL' AND i.rule_id <> 'S04')::INT), 0) AS fail_s_excl_s04
FROM fact_survey_parcel f
LEFT JOIN qc_area_assignment aa USING (record_id)
LEFT JOIN fact_quality_issue i USING (record_id)
GROUP BY ALL;

-- T 维度按地块算（版本比较本来就是地块级）
CREATE OR REPLACE TEMP TABLE area_t AS
SELECT 'B002' AS batch_id, area_id,
       COUNT(*)                                              AS t_checkable,
       COUNT(*) FILTER (WHERE compare_status = 'SUSPECT_ERROR') AS t_fail
FROM qc_version_compare
WHERE compare_status IN ('STABLE', 'REAL_CHANGE', 'SUSPECT_ERROR')
GROUP BY ALL;


-- ---------------------------------------------------------------------
-- 2. 片区 × 批次 的问题率（%）
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_quality_dimension AS
SELECT r.batch_id, r.area_id,
       COUNT(*)                                                               AS n_records,
       ROUND(100.0 * AVG(fail_c), 3)                                          AS c_issue_pct,
       ROUND(100.0 * SUM(fail_u) / SUM(u_checkable::INT), 3)                  AS u_issue_pct,
       ROUND(100.0 * AVG(fail_v), 3)                                          AS v_issue_pct,
       ROUND(100.0 * SUM(CASE WHEN s_checkable THEN fail_s END) / SUM(s_checkable::INT), 3) AS s_issue_pct,
       ROUND(100.0 * ANY_VALUE(t.t_fail) / ANY_VALUE(t.t_checkable), 3)       AS t_issue_pct,
       -- 与 B001 同口径（B001 没有 S04、T01 这两条跨批次规则）时的空间问题率
       ROUND(100.0 * SUM(CASE WHEN s_checkable THEN fail_s_excl_s04 END) / SUM(s_checkable::INT), 3) AS s_issue_pct_same_basis
FROM rec_dim r
LEFT JOIN area_t t USING (batch_id, area_id)
WHERE r.area_id <> '(未知片区)'
GROUP BY ALL;


-- ---------------------------------------------------------------------
-- 3. 评分函数（扣分系数 k、五个权重都是参数，方便做敏感性分析）
-- ---------------------------------------------------------------------
-- 注意：DuckDB 的 GREATEST 会忽略 NULL（GREATEST(0, NULL) = 0），
--   所以"没有这一维"必须显式保留为 NULL，否则 B001 的 T 维会被当成 0 分。
CREATE OR REPLACE MACRO dim_score(issue_pct, k) AS
    CASE WHEN issue_pct IS NULL THEN NULL ELSE GREATEST(0, 100 - k * issue_pct) END;

CREATE OR REPLACE MACRO total_score(c, u, v, s, t, wc, wu, wv, ws, wt) AS
    CASE WHEN t IS NULL   -- 没有 T 维度：其余权重按比例放大
         THEN (wc * c + wu * u + wv * v + ws * s) / (wc + wu + wv + ws)
         ELSE (wc * c + wu * u + wv * v + ws * s + wt * t) / (wc + wu + wv + ws + wt)
    END;

CREATE OR REPLACE TABLE fact_quality_score AS
WITH s AS (
    SELECT batch_id, area_id, n_records,
           c_issue_pct, u_issue_pct, v_issue_pct, s_issue_pct, t_issue_pct,
           dim_score(c_issue_pct, 10) AS score_c,
           dim_score(u_issue_pct, 10) AS score_u,
           dim_score(v_issue_pct, 10) AS score_v,
           dim_score(s_issue_pct, 10) AS score_s,
           dim_score(t_issue_pct, 10) AS score_t
    FROM fact_quality_dimension
)
SELECT *,
       ROUND(total_score(score_c, score_u, score_v, score_s, score_t, 0.20, 0.15, 0.20, 0.30, 0.15), 1) AS quality_score,
       RANK() OVER (PARTITION BY batch_id
                    ORDER BY total_score(score_c, score_u, score_v, score_s, score_t, 0.20, 0.15, 0.20, 0.30, 0.15) DESC) AS quality_rank
FROM s;

SELECT batch_id, area_id,
       ROUND(score_c, 1) AS C, ROUND(score_u, 1) AS U, ROUND(score_v, 1) AS V,
       ROUND(score_s, 1) AS S, ROUND(score_t, 1) AS T,
       quality_score, quality_rank
FROM fact_quality_score
ORDER BY batch_id, quality_rank;

-- 两批次对比：哪些片区变好了、哪些变差了
--   B002 多了两条只能跨批次做的规则（S04、T01），直接比总分对 B002 不公平。
--   所以再算一个"同口径"分数：B002 去掉 S04 和 T 维度，规则范围和 B001 完全一致。
SELECT a.area_id,
       a.quality_score AS score_b001,
       b.quality_score AS score_b002,
       ROUND(total_score(b.score_c, b.score_u, b.score_v, dim_score(d.s_issue_pct_same_basis, 10), NULL,
                         0.20, 0.15, 0.20, 0.30, 0.15), 1) AS score_b002_same_basis,
       ROUND(score_b002_same_basis - a.quality_score, 1)  AS change_same_basis
FROM fact_quality_score a
JOIN fact_quality_score b ON a.area_id = b.area_id AND a.batch_id = 'B001' AND b.batch_id = 'B002'
JOIN fact_quality_dimension d ON d.area_id = b.area_id AND d.batch_id = 'B002'
ORDER BY change_same_basis;


-- ---------------------------------------------------------------------
-- 4. 敏感性分析（B002）：换一套权重或扣分系数，排名会变吗？
--   如果换权重后排名大幅变动，说明结论依赖主观权重，不可靠；
--   如果排名基本不变，说明"谁好谁差"是数据本身决定的。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_score_sensitivity AS
WITH scheme AS (
    SELECT * FROM (VALUES
        ('基准权重',       10, 0.20, 0.15, 0.20, 0.30, 0.15),
        ('等权重',         10, 0.20, 0.20, 0.20, 0.20, 0.20),
        ('去掉完整性',     10, 0.00, 0.15, 0.20, 0.30, 0.15),
        ('去掉唯一性',     10, 0.20, 0.00, 0.20, 0.30, 0.15),
        ('去掉有效性',     10, 0.20, 0.15, 0.00, 0.30, 0.15),
        ('去掉空间',       10, 0.20, 0.15, 0.20, 0.00, 0.15),
        ('去掉时序',       10, 0.20, 0.15, 0.20, 0.30, 0.00),
        ('扣分系数 5',      5, 0.20, 0.15, 0.20, 0.30, 0.15),
        ('扣分系数 20',    20, 0.20, 0.15, 0.20, 0.30, 0.15)
    ) AS t(scheme, k, wc, wu, wv, ws, wt)
),
scored AS (
    SELECT sc.scheme, d.area_id,
           total_score(dim_score(c_issue_pct, k), dim_score(u_issue_pct, k), dim_score(v_issue_pct, k),
                       dim_score(s_issue_pct, k), dim_score(t_issue_pct, k), wc, wu, wv, ws, wt) AS score
    FROM fact_quality_dimension d CROSS JOIN scheme sc
    WHERE d.batch_id = 'B002'
)
SELECT scheme, area_id, ROUND(score, 1) AS score,
       RANK() OVER (PARTITION BY scheme ORDER BY score DESC) AS rank
FROM scored;

SELECT s.scheme,
       ROUND(CORR(s.rank, b.rank), 3)                       AS spearman_vs_base,   -- 排名的相关系数
       MAX(abs(s.rank - b.rank))                            AS max_rank_shift,
       STRING_AGG(CASE WHEN s.rank <= 3 THEN s.area_id END, ',' ORDER BY s.rank) AS top3,
       STRING_AGG(CASE WHEN s.rank >= 9 THEN s.area_id END, ',' ORDER BY s.rank) AS bottom3
FROM qc_score_sensitivity s
JOIN qc_score_sensitivity b ON b.scheme = '基准权重' AND b.area_id = s.area_id
GROUP BY s.scheme
ORDER BY spearman_vs_base DESC, s.scheme;

COPY fact_quality_score TO 'data/processed/fact_quality_score.csv' (HEADER);
