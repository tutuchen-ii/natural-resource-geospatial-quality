-- =====================================================================
-- 06_consistency_check.sql  ·  第二阶段第 4 步（下）：一致性检查 Consistency
-- 运行：python src/run_sql.py sql/06_consistency_check.sql
-- 前置：01、02、src/spatial_validation.py
--
-- 业务问题：不同字段、不同口径之间是否互相矛盾？
--
-- | 规则 | 内容 | 判定 |
-- |------|------|------|
-- | C01 | 上报面积 vs 图形计算面积，差异率 > 10% 需复核 | 疑似异常 |
-- | C02 | 片区内地块面积合计不应超过片区总面积 | 汇总口径检查 |
--
-- C01 的思路：同一块地有两个"面积"——外业上报的数字，和按边界图形算出来的面积。
--   两者应该基本一致（存在正常测量误差）。差太多，要么数字填错，要么图形画错。
--   差异率 = |上报面积 - 图形面积| / 图形面积。10% 是项目自定义阈值，后面会比较 5% / 10% / 15%。
--
-- 图形面积怎么在 SQL 里算？
--   第三阶段会用 Shapely 计算。这里先用纯 SQL 实现"鞋带公式"（Shoelace formula）：
--     面积 = 1/2 × |Σ (x_i × y_(i+1) − x_(i+1) × y_i)|
--   把 WKT 文本拆成坐标列表，再用 DuckDB 的列表函数逐点计算。
--   这样不用安装额外插件，也能和第三阶段 Shapely 的结果互相印证。
--   局限：自相交（"蝴蝶结"形）的多边形，鞋带公式算出的面积没有意义。
--   所以先运行 src/spatial_validation.py 做几何有效性检查（S01），这里只比较几何有效的记录。
--   （第二阶段初版没有这一步，这类记录曾被 C01 误报，详见 README。）
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 从 WKT 计算图形面积和周长
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE calc_parcel_geometry AS
WITH pts AS (
    SELECT record_id,
           -- 'POLYGON ((x1 y1, x2 y2, ...))'  ->  [[x1, y1], [x2, y2], ...]
           list_transform(
               string_split(replace(replace(geom_wkt, 'POLYGON ((', ''), '))', ''), ', '),
               lambda p: [CAST(split_part(p, ' ', 1) AS DOUBLE), CAST(split_part(p, ' ', 2) AS DOUBLE)]
           ) AS pts
    FROM fact_survey_parcel
    WHERE geom_wkt IS NOT NULL
)
SELECT record_id,
       len(pts) - 1 AS n_vertices,     -- WKT 首尾点重复，所以减 1
       -- 鞋带公式（单位 m²），再 / 10000 换算成公顷
       0.5 * abs(list_sum(list_transform(range(1, len(pts)),
             lambda i: pts[i][1] * pts[i + 1][2] - pts[i + 1][1] * pts[i][2]))) / 10000 AS geom_area_ha,
       -- 周长：相邻两点距离之和
       list_sum(list_transform(range(1, len(pts)),
             lambda i: sqrt(pow(pts[i + 1][1] - pts[i][1], 2) + pow(pts[i + 1][2] - pts[i][2], 2)))) AS geom_perimeter_m
FROM pts;


-- ---------------------------------------------------------------------
-- 2. C01：面积一致性（记录级）
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW qc_area_consistency AS
SELECT f.record_id, f.batch_id, f.area_id, f.source_team,
       f.reported_area_ha,
       ROUND(g.geom_area_ha, 4) AS geom_area_ha,
       abs(f.reported_area_ha - g.geom_area_ha) / g.geom_area_ha AS area_diff_rate
FROM fact_survey_parcel f
JOIN calc_parcel_geometry g USING (record_id)
JOIN qc_geometry_validity v USING (record_id)   -- 由 src/spatial_validation.py 生成
WHERE f.reported_area_ha > 0          -- 零/负面积已由 V02 报告，这里不重复
  AND g.geom_area_ha > 0
  AND v.is_valid;                     -- 几何无效（S01）的面积没有意义，不参与比较

CREATE OR REPLACE TABLE qc_consistency_hit AS
SELECT record_id, batch_id, area_id, source_team, 'C01' AS rule_id,
       '上报面积 ' || reported_area_ha || ' ha，图形面积 ' || geom_area_ha
       || ' ha，差异 ' || ROUND(100 * area_diff_rate, 1) || '%' AS issue_description,
       area_diff_rate
FROM qc_area_consistency
WHERE area_diff_rate > 0.10;

SELECT batch_id, COUNT(*) AS n_hits,
       ROUND(100 * MIN(area_diff_rate), 1) AS min_diff_pct,
       ROUND(100 * MEDIAN(area_diff_rate), 1) AS median_diff_pct
FROM qc_consistency_hit
GROUP BY batch_id
ORDER BY batch_id;


-- 2.1 正常的差异有多大？看差异率的分布（分位数）
--     如果绝大多数记录的差异都在几个百分点以内，10% 的阈值就有清晰的"分界线"
SELECT batch_id,
       ROUND(100 * QUANTILE_CONT(area_diff_rate, 0.50), 2) AS p50_pct,
       ROUND(100 * QUANTILE_CONT(area_diff_rate, 0.90), 2) AS p90_pct,
       ROUND(100 * QUANTILE_CONT(area_diff_rate, 0.99), 2) AS p99_pct,
       ROUND(100 * MAX(area_diff_rate), 1)                 AS max_pct
FROM qc_area_consistency
GROUP BY batch_id
ORDER BY batch_id;


-- 2.2 阈值敏感性：5% / 10% / 15% 分别会触发多少条？
SELECT batch_id,
       SUM(CASE WHEN area_diff_rate > 0.05 THEN 1 ELSE 0 END) AS hits_at_5pct,
       SUM(CASE WHEN area_diff_rate > 0.10 THEN 1 ELSE 0 END) AS hits_at_10pct,
       SUM(CASE WHEN area_diff_rate > 0.15 THEN 1 ELSE 0 END) AS hits_at_15pct
FROM qc_area_consistency
GROUP BY batch_id
ORDER BY batch_id;


-- 2.3 反事实：如果第 2 步没有把"亩"换算成公顷，会怎样？
--     这就是"统计口径不统一"在质检中造成的大量误报
SELECT f.batch_id, f.area_unit_raw,
       COUNT(*) AS n_records,
       SUM(CASE WHEN abs(TRY_CAST(f.reported_area_raw AS DOUBLE) - g.geom_area_ha) / g.geom_area_ha > 0.10
                THEN 1 ELSE 0 END) AS hits_without_unit_conversion,
       SUM(CASE WHEN abs(f.reported_area_ha - g.geom_area_ha) / g.geom_area_ha > 0.10
                THEN 1 ELSE 0 END) AS hits_with_unit_conversion
FROM fact_survey_parcel f
JOIN calc_parcel_geometry g USING (record_id)
WHERE f.reported_area_ha > 0 AND f.area_unit_raw = 'mu'
GROUP BY ALL;


-- ---------------------------------------------------------------------
-- 3. C02：片区级汇总口径检查
--   片区内所有地块的面积合计，不能超过片区本身的面积（覆盖率 ≤ 100%）。
--   同时比较"上报口径合计"和"图形口径合计"，看两套口径差多少。
--   重复记录会让合计虚高，所以这里每个批次、每个地块只取一条（dup_seq = 1 的思路）。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_area_summary_consistency AS
WITH one_per_parcel AS (
    SELECT f.*, g.geom_area_ha
    FROM fact_survey_parcel f
    LEFT JOIN calc_parcel_geometry g USING (record_id)
    WHERE f.area_id IS NOT NULL
    QUALIFY ROW_NUMBER() OVER (PARTITION BY f.batch_id, COALESCE(f.parcel_id, f.record_id)
                               ORDER BY f.survey_date, f.record_id) = 1
)
SELECT p.batch_id, p.area_id, a.total_area_ha,
       COUNT(*)                                       AS n_parcels,
       ROUND(SUM(CASE WHEN p.reported_area_ha > 0 THEN p.reported_area_ha END), 1) AS sum_reported_ha,
       ROUND(SUM(p.geom_area_ha), 1)                  AS sum_geom_ha,
       ROUND(100 * SUM(p.geom_area_ha) / a.total_area_ha, 1) AS coverage_pct,
       ROUND(100 * (SUM(CASE WHEN p.reported_area_ha > 0 THEN p.reported_area_ha END) - SUM(p.geom_area_ha))
                 / SUM(p.geom_area_ha), 2)            AS reported_vs_geom_pct
FROM one_per_parcel p
JOIN dim_area a USING (area_id)
GROUP BY p.batch_id, p.area_id, a.total_area_ha;

SELECT *,
       CASE WHEN coverage_pct > 100 THEN '❌ 地块合计超过片区面积' ELSE 'OK' END AS c02_result
FROM qc_area_summary_consistency
ORDER BY batch_id, area_id;


-- ---------------------------------------------------------------------
-- 4. 一条记录可能同时触发多条规则：看看有效性和一致性的交叉
-- ---------------------------------------------------------------------
SELECT c.batch_id, COUNT(*) AS c01_hits,
       SUM(CASE WHEN v.record_id IS NOT NULL THEN 1 ELSE 0 END) AS also_hit_validity_rule
FROM qc_consistency_hit c
LEFT JOIN (SELECT DISTINCT record_id FROM qc_validity_hit) v USING (record_id)
GROUP BY c.batch_id
ORDER BY c.batch_id;
