-- =====================================================================
-- 07_version_compare.sql  ·  第四阶段第 1 步：两个批次的版本比较
-- 运行：python src/run_sql.py sql/07_version_compare.sql
-- 前置：01–06、src/spatial_validation.py
--
-- 业务问题：B002 相对 B001，哪些地块"真的变了"（底图需要更新），
--           哪些"数字变了但说不通"（疑似填报错误，需要复核）？
--
-- 思路：按 parcel_id 把两个批次配对，同时比较三样东西——
--   1. 有没有：新增（只在 B002）/ 消失（只在 B001）/ 两批都有
--   2. 土地类别变没变
--   3. 面积：图形面积变化率 vs 上报面积变化率
--        - 图形变了、上报面积也跟着同比例变  -> 边界重测，真实变化
--        - 图形没变、上报面积却大幅变化      -> 说不通，疑似错误（T01）
--      关键指标"不可解释的面积变化" = (1 + 上报变化率) / (1 + 图形变化率) − 1
--      它衡量上报面积的变化中，有多少不能用图形变化来解释。
--
-- 两批都有的地块分成四种状态：
--   STABLE          稳定：类别不变，图形变化 ≤ 5%，上报面积变化可由图形解释
--   REAL_CHANGE     真实变化：类别变了，或图形变化 > 5% 且上报面积同步变化
--   SUSPECT_ERROR   疑似错误（T01）：不可解释的面积变化 > 20%
--   NOT_COMPARABLE  无法比较：任一版本面积/图形/类别不可用，或已有空间问题，
--                   或 B001 本身面积就不一致（此时"变化"可能只是修正了上一版的错误）
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 每个批次每个地块取一条（重复上报只取第一条，重复问题已由 U01 报告）
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_version_compare AS
WITH one AS (
    SELECT f.record_id, f.parcel_id, f.batch_id, f.area_id, f.land_type_code, f.reported_area_ha,
           CASE WHEN v.is_valid THEN g.geom_area_ha END AS geom_area_ha     -- 几何无效的面积不可信
    FROM fact_survey_parcel f
    LEFT JOIN calc_parcel_geometry g USING (record_id)
    LEFT JOIN qc_geometry_validity v USING (record_id)
    WHERE f.parcel_id IS NOT NULL
    QUALIFY ROW_NUMBER() OVER (PARTITION BY f.batch_id, f.parcel_id ORDER BY f.survey_date, f.record_id) = 1
),
-- 已有问题的记录：空间问题（S01–S03）、非法面积（V02）、面积不一致（C01）
spatial_bad AS (SELECT DISTINCT record_id FROM qc_spatial_hit WHERE rule_id IN ('S01', 'S02', 'S03')),
area_bad    AS (SELECT DISTINCT record_id FROM qc_validity_hit WHERE rule_id = 'V02'),
c01         AS (SELECT DISTINCT record_id FROM qc_consistency_hit),
pair AS (
    SELECT COALESCE(a.parcel_id, b.parcel_id)  AS parcel_id,
           COALESCE(b.area_id, a.area_id)      AS area_id,
           a.record_id AS record_b001, b.record_id AS record_b002,
           a.land_type_code AS land_type_b001, b.land_type_code AS land_type_b002,
           a.reported_area_ha AS reported_b001, b.reported_area_ha AS reported_b002,
           a.geom_area_ha AS geom_b001, b.geom_area_ha AS geom_b002
    FROM (SELECT * FROM one WHERE batch_id = 'B001') a
    FULL OUTER JOIN (SELECT * FROM one WHERE batch_id = 'B002') b USING (parcel_id)
)
SELECT p.*,
       CASE WHEN record_b001 IS NULL THEN 'NEW'
            WHEN record_b002 IS NULL THEN 'REMOVED'
            ELSE 'MATCHED' END                                    AS presence,
       land_type_b001 IS DISTINCT FROM land_type_b002            AS land_type_changed,
       geom_b002 / geom_b001 - 1                                  AS geom_change_rate,
       reported_b002 / reported_b001 - 1                          AS reported_change_rate,
       (reported_b002 / reported_b001) / (geom_b002 / geom_b001) - 1 AS unexplained_change_rate,
       -- 无法比较的原因（按优先级取第一个）
       CASE
           WHEN record_b001 IS NULL OR record_b002 IS NULL THEN NULL
           WHEN geom_b001 IS NULL OR geom_b002 IS NULL                           THEN '图形缺失或无效'
           WHEN NOT (reported_b001 > 0 AND reported_b002 > 0)                    THEN '上报面积缺失或非法'
           WHEN land_type_b001 IS NULL OR land_type_b002 IS NULL                 THEN '类别缺失或无法识别'
           WHEN record_b001 IN (SELECT * FROM spatial_bad)
             OR record_b002 IN (SELECT * FROM spatial_bad)                       THEN '已有空间问题（S01–S03）'
           WHEN record_b001 IN (SELECT * FROM c01)                               THEN 'B001 面积本身不一致（C01）'
       END                                                         AS not_comparable_reason
FROM pair p;


-- ---------------------------------------------------------------------
-- 2. 四种状态
-- ---------------------------------------------------------------------
ALTER TABLE qc_version_compare ADD COLUMN compare_status VARCHAR;
UPDATE qc_version_compare SET compare_status =
    CASE
        WHEN presence <> 'MATCHED'                       THEN presence
        WHEN not_comparable_reason IS NOT NULL           THEN 'NOT_COMPARABLE'
        WHEN abs(unexplained_change_rate) > 0.20         THEN 'SUSPECT_ERROR'
        WHEN land_type_changed OR abs(geom_change_rate) > 0.05 THEN 'REAL_CHANGE'
        ELSE 'STABLE'
    END;

SELECT presence, compare_status, COUNT(*) AS n_parcels
FROM qc_version_compare
GROUP BY ALL ORDER BY presence, n_parcels DESC;

-- 无法比较的原因
SELECT not_comparable_reason, COUNT(*) AS n
FROM qc_version_compare WHERE compare_status = 'NOT_COMPARABLE'
GROUP BY ALL ORDER BY n DESC;

-- 真实变化的构成：类别变化 / 边界变化
SELECT SUM(land_type_changed::INT)                          AS land_type_changed,
       SUM((abs(geom_change_rate) > 0.05)::INT)             AS boundary_changed,
       COUNT(*)                                             AS real_change_total
FROM qc_version_compare WHERE compare_status = 'REAL_CHANGE';


-- ---------------------------------------------------------------------
-- 3. 阈值怎么定？先看"正常"地块的分布
-- ---------------------------------------------------------------------
-- 3.1 稳定或真实变化的地块，不可解释的变化有多大？图形变化有多大？
SELECT compare_status,
       COUNT(*) AS n,
       ROUND(100 * QUANTILE_CONT(abs(unexplained_change_rate), 0.50), 2) AS unexplained_p50_pct,
       ROUND(100 * QUANTILE_CONT(abs(unexplained_change_rate), 0.99), 2) AS unexplained_p99_pct,
       ROUND(100 * MAX(abs(unexplained_change_rate)), 2)                 AS unexplained_max_pct,
       ROUND(100 * QUANTILE_CONT(abs(geom_change_rate), 0.50), 2)        AS geom_change_p50_pct,
       ROUND(100 * MAX(abs(geom_change_rate)), 2)                        AS geom_change_max_pct
FROM qc_version_compare
WHERE compare_status IN ('STABLE', 'REAL_CHANGE', 'SUSPECT_ERROR')
GROUP BY ALL ORDER BY compare_status;

-- 3.2 两种做法的对比：
--   做法 A（朴素）：只看上报面积变化率 |上报变化率| > 阈值
--   做法 B（本项目）：看不可解释的变化 |不可解释变化率| > 阈值
--   朴素做法会把"边界重测"这种真实变化也当成异常。
SELECT thr AS threshold,
       COUNT(*) FILTER (WHERE abs(reported_change_rate)    > thr) AS naive_hits,
       COUNT(*) FILTER (WHERE abs(reported_change_rate)    > thr AND abs(geom_change_rate) > 0.05) AS naive_hits_on_boundary_change,
       COUNT(*) FILTER (WHERE abs(unexplained_change_rate) > thr) AS unexplained_hits
FROM qc_version_compare, (VALUES (0.10), (0.20), (0.30), (0.50)) t(thr)
WHERE presence = 'MATCHED' AND not_comparable_reason IS NULL
GROUP BY thr ORDER BY thr;


-- ---------------------------------------------------------------------
-- 4. T01 命中：挂在 B002 记录上（问题出在新版本）
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_version_hit AS
SELECT record_b002 AS record_id, 'T01' AS rule_id,
       '与 B001 相比：上报面积 ' || reported_b001 || ' → ' || reported_b002 || ' ha（'
       || CASE WHEN reported_change_rate > 0 THEN '+' ELSE '' END || ROUND(100 * reported_change_rate, 1)
       || '%），图形面积变化 ' || ROUND(100 * geom_change_rate, 1) || '%' AS issue_description
FROM qc_version_compare
WHERE compare_status = 'SUSPECT_ERROR';

SELECT COUNT(*) AS t01_hits FROM qc_version_hit;

COPY qc_version_compare TO 'data/processed/qc_version_compare.csv' (HEADER);
