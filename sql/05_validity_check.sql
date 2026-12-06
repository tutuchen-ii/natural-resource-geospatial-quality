-- =====================================================================
-- 05_validity_check.sql  ·  第二阶段第 4 步（上）：有效性检查 Validity
-- 运行：python src/run_sql.py sql/05_validity_check.sql
-- 前置：01、02
--
-- 业务问题：填了的值，是否符合业务规则？
--
-- 口径：只检查"有值"的字段；空值已经在完整性检查里报告过，这里跳过，避免重复计数。
--
-- | 规则 | 内容 | 判定 |
-- |------|------|------|
-- | V01 | 类别编码必须能对应到维度表 L01–L09 | 确定性错误 |
-- | V02 | 上报面积必须 > 0（本项目把 0 也定义为需复核） | 确定性错误 |
-- | V03 | 调查日期不能晚于入库日期，也不能早于批次开始前 180 天 | 确定性错误 |
-- | V04 | 批次编号必须存在于批次表 | 确定性错误 |
-- | V05 | 片区编号必须存在于片区表 | 确定性错误 |
-- | V06 | 记录状态必须是 SUBMITTED / VERIFIED / REVISED 之一 | 确定性错误 |
-- | V07 | 面积单位必须是 ha 或 mu | 确定性错误 |
--
-- 为什么 V03 不直接用"必须落在调查期内"？
--   重复提交、补测常常比调查期晚几天，这是业务常态，不该算错；
--   但"调查日期晚于数据入库日期"在逻辑上不可能发生，是确定的错误。
--   180 天的下限用来捕捉 1900-01-01 这类占位/录入错误。阈值是项目自定义口径。
-- =====================================================================


-- ---------------------------------------------------------------------
-- 1. 记录级规则命中表：一条记录违反一条规则 = 一行
--   每条规则写成一段 SELECT，用 UNION ALL 拼起来。
--   好处：新增规则只需要再加一段；输出格式统一，第 5 步可以直接并入质量问题表。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_validity_hit AS
WITH f AS (
    SELECT f.*, b.survey_start_date, b.import_date
    FROM fact_survey_parcel f
    LEFT JOIN dim_survey_batch b USING (batch_id)
)
SELECT record_id, batch_id, area_id, source_team, 'V01' AS rule_id,
       '类别编码 ' || land_type_code_raw || ' 不在类别字典中' AS issue_description
FROM f WHERE code_map_status = 'UNMAPPED'

UNION ALL
SELECT record_id, batch_id, area_id, source_team, 'V02',
       '上报面积 ' || reported_area_ha || ' ha 不大于 0'
FROM f WHERE reported_area_ha <= 0

UNION ALL
SELECT record_id, batch_id, area_id, source_team, 'V03',
       CASE WHEN survey_date > import_date
            THEN '调查日期 ' || survey_date || ' 晚于入库日期 ' || import_date
            ELSE '调查日期 ' || survey_date || ' 早于批次开始前 180 天，疑似录入错误' END
FROM f
WHERE survey_date > import_date
   OR survey_date < survey_start_date - INTERVAL 180 DAY

UNION ALL
SELECT record_id, batch_id, area_id, source_team, 'V04', '批次编号 ' || batch_id || ' 不存在'
FROM f WHERE batch_id IS NOT NULL AND batch_id NOT IN (SELECT batch_id FROM dim_survey_batch)

UNION ALL
SELECT record_id, batch_id, area_id, source_team, 'V05', '片区编号 ' || area_id || ' 不存在'
FROM f WHERE area_id IS NOT NULL AND area_id NOT IN (SELECT area_id FROM dim_area)

UNION ALL
SELECT record_id, batch_id, area_id, source_team, 'V06', '记录状态 ' || record_status || ' 不在允许范围'
FROM f WHERE record_status IS NOT NULL
         AND record_status NOT IN ('SUBMITTED', 'VERIFIED', 'REVISED')

UNION ALL
SELECT record_id, batch_id, area_id, source_team, 'V07', '面积单位 ' || area_unit_raw || ' 无法识别'
FROM f WHERE area_unit_raw IS NOT NULL AND area_unit_raw NOT IN ('ha', 'mu');


-- ---------------------------------------------------------------------
-- 2. 每条规则命中多少条记录
-- ---------------------------------------------------------------------
SELECT rule_id, batch_id, COUNT(*) AS n_hits
FROM qc_validity_hit
GROUP BY ALL
ORDER BY rule_id, batch_id;

-- 每条规则各看一个例子（QUALIFY 是对窗口函数结果做过滤，相当于窗口函数版的 HAVING）
SELECT rule_id, record_id, source_team, issue_description
FROM qc_validity_hit
QUALIFY ROW_NUMBER() OVER (PARTITION BY rule_id ORDER BY record_id) = 1
ORDER BY rule_id;


-- ---------------------------------------------------------------------
-- 3. 有效率 Validity = 未违反任何有效性规则的记录数 / 总记录数
--   注意：一条记录可能同时违反多条规则，所以要按 record_id 去重后再算，
--   不能用"命中次数"直接当"问题记录数"。
-- ---------------------------------------------------------------------
CREATE OR REPLACE TABLE qc_validity_summary AS
SELECT f.batch_id,
       COUNT(*)                                     AS total_records,
       COUNT(DISTINCT h.record_id)                  AS invalid_records,
       ROUND(100.0 * (COUNT(*) - COUNT(DISTINCT h.record_id)) / COUNT(*), 2) AS validity_pct
FROM fact_survey_parcel f
LEFT JOIN qc_validity_hit h USING (record_id)
GROUP BY f.batch_id;

SELECT * FROM qc_validity_summary ORDER BY batch_id;


-- ---------------------------------------------------------------------
-- 4. 按小组：哪个小组的"填错"最多？（每千条记录的问题记录数，便于不同规模小组比较）
-- ---------------------------------------------------------------------
SELECT f.batch_id, f.source_team,
       COUNT(*)                     AS total_records,
       COUNT(DISTINCT h.record_id)  AS invalid_records,
       ROUND(1000.0 * COUNT(DISTINCT h.record_id) / COUNT(*), 1) AS invalid_per_1000
FROM fact_survey_parcel f
LEFT JOIN qc_validity_hit h USING (record_id)
GROUP BY ALL
ORDER BY f.batch_id, invalid_per_1000 DESC;
