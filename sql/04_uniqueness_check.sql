-- =====================================================================
-- 04_uniqueness_check.sql  ·  第二阶段第 3 步（下）：唯一性检查 Uniqueness
-- 运行：python src/run_sql.py sql/04_uniqueness_check.sql
-- 前置：01、02
--
-- 业务问题：同一批次里，是否有地块被重复上报？
--
-- 关键口径：
--   - 同一个 parcel_id 出现在 B001 和 B002 是【正常】的（跨批次追踪就靠它）；
--   - 同一个 parcel_id 在【同一批次】出现多次才是问题；
--   - parcel_id 为空的记录无法判断唯一性，已在完整性检查中报告，这里排除。
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 找出重复组：GROUP BY + HAVING
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_duplicate_group AS
SELECT batch_id, parcel_id,
       COUNT(*)                                  AS n_records,
       -- 组内各条记录的关键属性是否完全一致？
       COUNT(DISTINCT survey_date)               AS n_distinct_date,
       COUNT(DISTINCT reported_area_ha)          AS n_distinct_area,
       COUNT(DISTINCT geom_wkt)                  AS n_distinct_geom,
       CASE WHEN COUNT(DISTINCT survey_date) = 1
             AND COUNT(DISTINCT reported_area_ha) = 1
             AND COUNT(DISTINCT geom_wkt) = 1
            THEN '完全重复'        -- 多半是导入/拷贝时重复了，保留一条即可
            ELSE '重复提交且属性不一致'   -- 需要人工判断以哪条为准
       END                                       AS duplicate_type,
       STRING_AGG(record_id, ', ' ORDER BY record_id) AS record_ids
FROM fact_survey_parcel
WHERE parcel_id IS NOT NULL
GROUP BY batch_id, parcel_id
HAVING COUNT(*) > 1;

SELECT batch_id, duplicate_type,
       COUNT(*)       AS n_groups,
       SUM(n_records) AS n_records_involved
FROM qc_duplicate_group
GROUP BY ALL
ORDER BY batch_id, duplicate_type;


-- ---------------------------------------------------------------------
-- 2. 记录级明细：窗口函数标记组内第几条
--   ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...)：
--     在每个"批次 + 地块"分组内，按调查日期、记录号排序编号。
--     dup_seq = 1 是组内最早的一条，> 1 的是后来多出来的。
--   这里不自动删除任何一条：完全重复可以建议保留第 1 条，
--   属性不一致的必须人工确认，所以两类都进入问题清单。
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW qc_duplicate_record AS
SELECT f.record_id, f.batch_id, f.parcel_id, f.area_id, f.source_team,
       f.survey_date, f.reported_area_ha,
       g.n_records, g.duplicate_type,
       ROW_NUMBER() OVER (PARTITION BY f.batch_id, f.parcel_id
                          ORDER BY f.survey_date, f.record_id) AS dup_seq
FROM fact_survey_parcel f
JOIN qc_duplicate_group g USING (batch_id, parcel_id);

-- 看两个例子：一组完全重复、一组属性不一致
(SELECT * FROM qc_duplicate_record WHERE duplicate_type = '完全重复' ORDER BY parcel_id, dup_seq LIMIT 2)
UNION ALL
(SELECT * FROM qc_duplicate_record WHERE duplicate_type <> '完全重复' ORDER BY parcel_id, dup_seq LIMIT 2);


-- ---------------------------------------------------------------------
-- 3. 唯一性指标
--   两种常见口径，含义不同，都算出来：
--   (a) 去重率口径：多出来的"副本"有多少 = 记录数 - 不同 parcel_id 数
--   (b) 涉及口径：有多少条记录卷入了重复组（原记录和副本都要复核）
--   质量评分采用 (b)：Uniqueness = 不在任何重复组里的记录数 / 可检查记录数
--   因为业务上"原记录"也要被复核，不能只算副本。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_uniqueness_summary AS
SELECT f.batch_id,
       COUNT(*)                                       AS checkable_records,
       COUNT(DISTINCT f.parcel_id)                    AS distinct_parcels,
       COUNT(*) - COUNT(DISTINCT f.parcel_id)         AS extra_copies,
       COUNT(d.record_id)                             AS records_in_dup_groups,
       ROUND(100.0 * (COUNT(*) - COUNT(d.record_id)) / COUNT(*), 2) AS uniqueness_pct
FROM fact_survey_parcel f
LEFT JOIN qc_duplicate_record d USING (record_id)
WHERE f.parcel_id IS NOT NULL
GROUP BY f.batch_id;

SELECT * FROM qc_uniqueness_summary ORDER BY batch_id;


-- ---------------------------------------------------------------------
-- 4. 按小组：重复上报集中在哪些小组？
-- ---------------------------------------------------------------------
SELECT d.batch_id, d.source_team,
       COUNT(DISTINCT d.parcel_id) AS n_dup_groups,
       COUNT(*)                    AS n_records_involved
FROM qc_duplicate_record d
GROUP BY ALL
ORDER BY d.batch_id, n_dup_groups DESC;


-- ---------------------------------------------------------------------
-- 5. 跨批次核对（为第四阶段做准备）：哪些地块只在一个批次出现？
--   这不是错误，而是"新增 / 消失"，在版本比较时再详细分析。
-- ---------------------------------------------------------------------
WITH p AS (
    SELECT DISTINCT parcel_id, batch_id FROM fact_survey_parcel WHERE parcel_id IS NOT NULL
)
SELECT CASE WHEN b1.parcel_id IS NULL THEN '仅出现在 B002（疑似新增）'
            WHEN b2.parcel_id IS NULL THEN '仅出现在 B001（疑似消失）'
            ELSE '两批次都有' END AS presence,
       COUNT(*) AS n_parcels
FROM (SELECT parcel_id FROM p WHERE batch_id = 'B001') b1
FULL OUTER JOIN (SELECT parcel_id FROM p WHERE batch_id = 'B002') b2 USING (parcel_id)
GROUP BY ALL
ORDER BY presence;
