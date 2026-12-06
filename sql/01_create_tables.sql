-- =====================================================================
-- 01_create_tables.sql  ·  第二阶段第 1 步：把原始 CSV 原样装进 DuckDB（原始层）
-- 运行：python src/run_sql.py sql/01_create_tables.sql
--
-- 目标：建立"原始层"表（raw_ 开头），原样保存各小组提交的数据，暂时不做任何修改。
-- 为什么先原样入库？
--   1. 原始数据是"证据"：清洗出错可以随时回到这里重来；
--   2. 质检报告要能追溯到"小组当初提交的是什么"；
--   3. 先摸清数据长什么样，才知道标准化要处理哪些问题。
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 维度表（全部模拟数据）
--   read_csv(...)       DuckDB 直接读 CSV 的函数
--   all_varchar = true  所有列先按文本读。原始数据里有 "01" 这样的编码，
--                       让 DuckDB 自动猜类型的话可能被读成整数 1，信息就丢了。
--                       类型转换留到标准化层再做，并且要显式地做。
--   CREATE OR REPLACE   表已存在就覆盖，脚本可以反复运行（幂等）
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE raw_dim_land_type    AS SELECT * FROM read_csv('data/sample/dim_land_type.csv',    all_varchar = true);
CREATE OR REPLACE TABLE raw_dim_area         AS SELECT * FROM read_csv('data/sample/dim_area.csv',         all_varchar = true);
CREATE OR REPLACE TABLE raw_area_boundary    AS SELECT * FROM read_csv('data/sample/area_boundary.csv',    all_varchar = true);
CREATE OR REPLACE TABLE raw_dim_survey_batch AS SELECT * FROM read_csv('data/sample/dim_survey_batch.csv', all_varchar = true);
CREATE OR REPLACE TABLE raw_dim_source_team  AS SELECT * FROM read_csv('data/sample/dim_source_team.csv',  all_varchar = true);


-- ---------------------------------------------------------------------
-- 2. 调查记录：两个批次装进同一张表
--   UNION ALL 把两个查询结果上下拼接（UNION 会去重，这里绝不能去重——
--   重复记录本身就是我们要检查的质量问题）。
--   source_file 记录每行来自哪个文件，方便追溯。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE raw_survey_parcel AS
SELECT *, 'survey_parcel_B001.csv' AS source_file
FROM read_csv('data/raw/survey_parcel_B001.csv', all_varchar = true)
UNION ALL
SELECT *, 'survey_parcel_B002.csv' AS source_file
FROM read_csv('data/raw/survey_parcel_B002.csv', all_varchar = true);


-- ---------------------------------------------------------------------
-- 3. 入库核对：每张表的行数
-- ---------------------------------------------------------------------
SELECT 'raw_dim_land_type' AS table_name, COUNT(*) AS n_rows FROM raw_dim_land_type
UNION ALL SELECT 'raw_dim_area',         COUNT(*) FROM raw_dim_area
UNION ALL SELECT 'raw_area_boundary',    COUNT(*) FROM raw_area_boundary
UNION ALL SELECT 'raw_dim_survey_batch', COUNT(*) FROM raw_dim_survey_batch
UNION ALL SELECT 'raw_dim_source_team',  COUNT(*) FROM raw_dim_source_team
UNION ALL SELECT 'raw_survey_parcel',    COUNT(*) FROM raw_survey_parcel;


-- ---------------------------------------------------------------------
-- 4. 初步探查（Profiling）：先看清数据，再决定怎么清洗
-- ---------------------------------------------------------------------

-- Q1. 每个批次多少条记录、多少个不同地块？
--     记录数 > 地块数，说明同一批次里有 parcel_id 重复出现
SELECT batch_id,
       COUNT(*)                  AS n_records,
       COUNT(DISTINCT parcel_id) AS n_parcels,
       COUNT(*) - COUNT(parcel_id) AS n_null_parcel_id
FROM raw_survey_parcel
GROUP BY batch_id
ORDER BY batch_id;

-- Q2. land_type_code 出现了哪些写法？
--     能在维度表里直接找到的是标准编码，其余都需要映射或判定为非法
SELECT p.land_type_code,
       COUNT(*) AS n_records,
       STRING_AGG(DISTINCT p.batch_id    ORDER BY p.batch_id)    AS batches,
       STRING_AGG(DISTINCT p.source_team ORDER BY p.source_team) AS teams,
       (d.land_type_code IS NOT NULL) AS is_standard_code
FROM raw_survey_parcel p
LEFT JOIN raw_dim_land_type d ON p.land_type_code = d.land_type_code
GROUP BY p.land_type_code, d.land_type_code
ORDER BY is_standard_code DESC, n_records DESC;

-- Q3. 面积单位有哪几种？分别是哪个批次、哪个小组？
SELECT area_unit, batch_id, source_team, COUNT(*) AS n_records
FROM raw_survey_parcel
GROUP BY ALL
HAVING area_unit <> 'ha'
    OR source_team IN (SELECT DISTINCT source_team FROM raw_survey_parcel WHERE area_unit <> 'ha')
ORDER BY area_unit, batch_id, source_team;

-- Q4. 各字段的空值数（先有个整体印象，正式的完整性检查在第 3 步）
SELECT batch_id,
       COUNT(*) - COUNT(parcel_id)      AS null_parcel_id,
       COUNT(*) - COUNT(area_id)        AS null_area_id,
       COUNT(*) - COUNT(land_type_code) AS null_land_type,
       COUNT(*) - COUNT(survey_date)    AS null_survey_date,
       COUNT(*) - COUNT(reported_area)  AS null_reported_area,
       COUNT(*) - COUNT(geom_wkt)       AS null_geom
FROM raw_survey_parcel
GROUP BY batch_id
ORDER BY batch_id;
