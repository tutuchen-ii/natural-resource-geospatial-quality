-- =====================================================================
-- 02_data_standardization.sql  ·  第二阶段第 2 步：标准化层（Clean Layer）
-- 运行：python src/run_sql.py sql/02_data_standardization.sql
-- 前置：先运行 01_create_tables.sql
--
-- 目标：把"各小组各写各的"变成"全项目统一口径"：
--   1. 类别编码：42 种写法 -> L01–L09（翻译不了的保留原值并标记，不删除）
--   2. 面积单位：亩 -> 公顷，得到统一的 reported_area_ha
--   3. 数据类型：文本 -> 日期 / 数字 / 布尔（转换失败的同样保留并标记）
--
-- 原则：标准化只"翻译"，不"判错"、不删数据。
--   像 L99 这种非法编码、负数面积，在这一层原样保留，交给第 3、4 步的质检规则去发现。
--   如果在清洗时就把它们悄悄删掉，质检报告里就看不到这些问题了。
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 类别编码映射表（ref_land_type_alias）
--   这是"翻译词典"：左边是原始写法，右边是标准编码。
--   为什么做成一张表，而不是在 SQL 里写一长串 CASE WHEN？
--     - 以后出现新写法，只需要往表里加一行，不用改清洗逻辑；
--     - 这张表本身就是一份可审阅的文档，内业人员可以直接核对。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE ref_land_type_alias AS
WITH manual(alias, land_type_code, alias_source) AS (
    VALUES
    -- 英文写法（B002 · T03）
    ('Cultivated Land', 'L01', 'EN'), ('Farmland', 'L01', 'EN'),
    ('Orchard', 'L02', 'EN'), ('Forest', 'L03', 'EN'), ('Grassland', 'L04', 'EN'),
    ('Wetland', 'L05', 'EN'), ('Water', 'L06', 'EN'), ('Residential', 'L07', 'EN'),
    ('Industrial', 'L08', 'EN'), ('Transport & Other Construction', 'L09', 'EN')
)
-- 标准编码本身：L01 -> L01
SELECT land_type_code AS alias, land_type_code, 'STANDARD' AS alias_source FROM raw_dim_land_type
UNION ALL
-- 去掉 L 的数字写法（B001 · T06）："01" -> L01
SELECT SUBSTR(land_type_code, 2), land_type_code, 'NUMERIC' FROM raw_dim_land_type
UNION ALL
-- 中文名称（B001 · T05）：直接取维度表里的中文名
SELECT land_type_name, land_type_code, 'CN_NAME' FROM raw_dim_land_type
UNION ALL
-- 维度表里的完整英文名
SELECT land_type_name_en, land_type_code, 'EN' FROM raw_dim_land_type
UNION ALL
SELECT * FROM manual
WHERE alias NOT IN (SELECT land_type_name_en FROM raw_dim_land_type);   -- 避免和上一段重复

-- 映射表自检：同一个写法不能对应两个编码（否则翻译结果有歧义）。期望：0 行
SELECT alias, COUNT(DISTINCT land_type_code) AS n_targets
FROM ref_land_type_alias
GROUP BY alias
HAVING COUNT(DISTINCT land_type_code) > 1;


-- ---------------------------------------------------------------------
-- 2. 标准化后的维度表（类型转换）
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE dim_land_type AS
SELECT land_type_code, land_type_name, land_type_name_en, parent_type, unit,
       CAST(is_active AS BOOLEAN) AS is_active
FROM raw_dim_land_type;

CREATE OR REPLACE TABLE dim_area AS
SELECT area_id, area_name, area_code, area_level, area_profile, boundary_id,
       CAST(total_area_ha AS DOUBLE) AS total_area_ha
FROM raw_dim_area;

CREATE OR REPLACE TABLE dim_survey_batch AS
SELECT batch_id, batch_name,
       CAST(survey_start_date AS DATE) AS survey_start_date,
       CAST(survey_end_date   AS DATE) AS survey_end_date,
       CAST(import_date       AS DATE) AS import_date,
       source_type, version_no
FROM raw_dim_survey_batch;

CREATE OR REPLACE TABLE dim_source_team AS SELECT * FROM raw_dim_source_team;

CREATE OR REPLACE TABLE dim_area_boundary AS SELECT * FROM raw_area_boundary;


-- ---------------------------------------------------------------------
-- 3. 核心事实表 fact_survey_parcel（标准化层）
--   - TRIM：去掉首尾空格（真实数据里很常见，防患于未然）
--   - TRY_CAST：转换失败返回 NULL 而不是报错。
--     为了区分"原本就是空"和"有值但转换失败"，额外保留 *_raw 原始列。
--   - land_type_code：先按原样查映射表；查不到则为 NULL，并在 code_map_status 里写明原因
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE fact_survey_parcel AS
SELECT
    p.record_id,
    NULLIF(TRIM(p.parcel_id), '')                    AS parcel_id,
    NULLIF(TRIM(p.area_id), '')                      AS area_id,

    -- 类别编码
    p.land_type_code                                 AS land_type_code_raw,
    a.land_type_code                                 AS land_type_code,
    CASE
        WHEN p.land_type_code IS NULL      THEN 'MISSING'     -- 没填
        WHEN a.alias_source = 'STANDARD'   THEN 'STANDARD'    -- 本来就是标准编码
        WHEN a.land_type_code IS NOT NULL  THEN 'MAPPED'      -- 通过映射表翻译成功
        ELSE 'UNMAPPED'                                       -- 词典里没有：疑似非法编码
    END                                              AS code_map_status,

    p.batch_id,

    -- 日期
    p.survey_date                                    AS survey_date_raw,
    TRY_CAST(p.survey_date AS DATE)                  AS survey_date,

    -- 面积：统一换算为公顷
    p.reported_area                                  AS reported_area_raw,
    p.area_unit                                      AS area_unit_raw,
    CASE p.area_unit
        WHEN 'ha' THEN TRY_CAST(p.reported_area AS DOUBLE)
        WHEN 'mu' THEN ROUND(TRY_CAST(p.reported_area AS DOUBLE) / 15.0, 4)   -- 1 公顷 = 15 亩
    END                                              AS reported_area_ha,

    TRY_CAST(p.perimeter_m AS DOUBLE)                AS perimeter_m,
    p.source_team,
    p.record_status,
    p.geom_wkt,
    p.source_file
FROM raw_survey_parcel p
LEFT JOIN ref_land_type_alias a
       ON TRIM(p.land_type_code) = a.alias;


-- ---------------------------------------------------------------------
-- 4. 标准化结果核对
-- ---------------------------------------------------------------------

-- 4.1 行数守恒：标准化不能多出或丢掉记录（LEFT JOIN 如果映射表有重复写法，会让行数变多）
SELECT (SELECT COUNT(*) FROM raw_survey_parcel)  AS raw_rows,
       (SELECT COUNT(*) FROM fact_survey_parcel) AS clean_rows;

-- 4.2 编码映射结果：每种状态各多少条
SELECT batch_id, code_map_status, COUNT(*) AS n_records
FROM fact_survey_parcel
GROUP BY ALL
ORDER BY batch_id, code_map_status;

-- 4.3 翻译不了的写法有哪些？（这些就是第 4 步"非法编码"规则要报告的对象）
SELECT land_type_code_raw, COUNT(*) AS n_records
FROM fact_survey_parcel
WHERE code_map_status = 'UNMAPPED'
GROUP BY ALL
ORDER BY n_records DESC;

-- 4.4 单位换算前后对比：T04 在两个批次的面积中位数应该接近
--     （如果没有换算，B002 的数值会是 B001 的 15 倍左右）
SELECT batch_id, area_unit_raw,
       COUNT(*)                                                    AS n_records,
       ROUND(MEDIAN(TRY_CAST(reported_area_raw AS DOUBLE)), 3)     AS median_raw_value,
       ROUND(MEDIAN(reported_area_ha), 3)                          AS median_area_ha
FROM fact_survey_parcel
WHERE source_team = 'T04'
GROUP BY ALL
ORDER BY batch_id;

-- 4.5 类型转换失败：有原始值，转换后却变成 NULL 的记录数（期望都是 0）
SELECT
    SUM(CASE WHEN survey_date_raw   IS NOT NULL AND survey_date      IS NULL THEN 1 ELSE 0 END) AS bad_date_format,
    SUM(CASE WHEN reported_area_raw IS NOT NULL AND reported_area_ha IS NULL THEN 1 ELSE 0 END) AS bad_area_format
FROM fact_survey_parcel;

-- 4.6 标准化后的样子：看几条原本写法不统一的记录
SELECT record_id, source_team, land_type_code_raw, land_type_code, code_map_status,
       reported_area_raw, area_unit_raw, reported_area_ha
FROM fact_survey_parcel
WHERE code_map_status = 'MAPPED' OR area_unit_raw = 'mu'
ORDER BY record_id
LIMIT 8;
