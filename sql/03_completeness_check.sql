-- =====================================================================
-- 03_completeness_check.sql  ·  第二阶段第 3 步（上）：完整性检查 Completeness
-- 运行：python src/run_sql.py sql/03_completeness_check.sql
-- 前置：01、02
--
-- 业务问题：调查数据是否存在缺失？缺在哪些字段、哪些片区、哪些小组？
--
-- 检查范围：7 个必填字段
--   parcel_id, area_id, land_type_code, batch_id, survey_date, reported_area, geom
-- 注意：这里检查的是"有没有填"，不是"填得对不对"。
--   - land_type_code 用原始列 land_type_code_raw 判断：填了 L99 算"填了"（错不错交给有效性检查）；
--   - reported_area 用原始列判断：填了 0 也算"填了"。
--   这样完整性和有效性两类问题不会互相重复计数。
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 记录级明细：每条记录缺了哪些字段（后面质量问题表直接引用这张视图）
--   技巧：先用 CASE 把每个字段变成 0/1 标记，再加总，就能得到"缺了几个字段"
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW qc_completeness_record AS
SELECT
    record_id, batch_id, area_id, source_team,
    CASE WHEN parcel_id          IS NULL THEN 1 ELSE 0 END AS miss_parcel_id,
    CASE WHEN area_id            IS NULL THEN 1 ELSE 0 END AS miss_area_id,
    CASE WHEN land_type_code_raw IS NULL THEN 1 ELSE 0 END AS miss_land_type_code,
    CASE WHEN batch_id           IS NULL THEN 1 ELSE 0 END AS miss_batch_id,
    CASE WHEN survey_date_raw    IS NULL THEN 1 ELSE 0 END AS miss_survey_date,
    CASE WHEN reported_area_raw  IS NULL THEN 1 ELSE 0 END AS miss_reported_area,
    CASE WHEN geom_wkt           IS NULL THEN 1 ELSE 0 END AS miss_geom
FROM fact_survey_parcel;

CREATE OR REPLACE VIEW qc_completeness_record_flag AS
SELECT *,
       miss_parcel_id + miss_area_id + miss_land_type_code + miss_batch_id
     + miss_survey_date + miss_reported_area + miss_geom AS n_missing_fields
FROM qc_completeness_record;


-- ---------------------------------------------------------------------
-- 2. 总览：整体完整率 = 完整记录数 / 总记录数
-- ---------------------------------------------------------------------
SELECT batch_id,
       COUNT(*)                                             AS total_records,
       SUM(CASE WHEN n_missing_fields = 0 THEN 1 ELSE 0 END) AS complete_records,
       SUM(CASE WHEN n_missing_fields > 0 THEN 1 ELSE 0 END) AS incomplete_records,
       ROUND(100.0 * SUM(CASE WHEN n_missing_fields = 0 THEN 1 ELSE 0 END) / COUNT(*), 2) AS completeness_pct
FROM qc_completeness_record_flag
GROUP BY batch_id
ORDER BY batch_id;


-- ---------------------------------------------------------------------
-- 3. 按字段：每个字段的缺失率
--   用 UNPIVOT 把"7 列"转成"7 行"，一条 GROUP BY 就能算完所有字段，
--   比写 7 段几乎一样的 SQL 更简洁，以后新增字段也只改一处。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_completeness_by_field AS
SELECT batch_id,
       REPLACE(field, 'miss_', '')                AS field_name,
       SUM(is_missing)                            AS n_missing,
       COUNT(*)                                   AS n_total,
       ROUND(100.0 * SUM(is_missing) / COUNT(*), 3) AS missing_pct
FROM (UNPIVOT qc_completeness_record
      ON COLUMNS('^miss_')
      INTO NAME field VALUE is_missing)
GROUP BY ALL;

SELECT * FROM qc_completeness_by_field
ORDER BY batch_id, missing_pct DESC;


-- ---------------------------------------------------------------------
-- 4. 按片区：哪个片区漏填最多？
--   注意 area_id 本身也可能缺失：这类记录先归到"(未知片区)"，
--   第三阶段可以用空间位置反推它属于哪个片区。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_completeness_by_area AS
SELECT batch_id,
       COALESCE(area_id, '(未知片区)')                        AS area_id,
       COUNT(*)                                              AS total_records,
       SUM(CASE WHEN n_missing_fields > 0 THEN 1 ELSE 0 END) AS incomplete_records,
       ROUND(100.0 * SUM(CASE WHEN n_missing_fields = 0 THEN 1 ELSE 0 END) / COUNT(*), 2) AS completeness_pct
FROM qc_completeness_record_flag
GROUP BY ALL;

-- 用 PIVOT 把两个批次并排显示，方便横向比较
PIVOT qc_completeness_by_area
ON batch_id
USING FIRST(completeness_pct)
GROUP BY area_id
ORDER BY area_id;


-- ---------------------------------------------------------------------
-- 5. 按小组：哪个外业小组漏填最多？
--   RANK() 窗口函数：在每个批次内部，按完整率从低到高排名
-- ---------------------------------------------------------------------
WITH team AS (
    SELECT batch_id, source_team,
           COUNT(*)                                              AS total_records,
           SUM(CASE WHEN n_missing_fields > 0 THEN 1 ELSE 0 END) AS incomplete_records
    FROM qc_completeness_record_flag
    GROUP BY ALL
)
SELECT *,
       ROUND(100.0 * (total_records - incomplete_records) / total_records, 2) AS completeness_pct,
       RANK() OVER (PARTITION BY batch_id
                    ORDER BY (total_records - incomplete_records) * 1.0 / total_records) AS worst_rank
FROM team
ORDER BY batch_id, worst_rank;
