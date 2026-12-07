-- =====================================================================
-- 90_evaluate_rules.sql  ·  评估：SQL 质检规则的 Precision / Recall
-- 运行：python src/run_sql.py sql/90_evaluate_rules.sql
-- 前置：01–08
--
-- !! 这是唯一允许读取 ground_truth 的 SQL 文件，而且只用于"事后打分"，
--    不参与任何检测。检测规则（01–07）从未读取过真值。
--
-- 口径（记录级）：
--   TP：规则命中，且该记录被植入的正是该规则对应的异常
--   FP：规则命中，但该记录的真值不是该异常
--   FN：植入了该异常，但规则没有命中
--   另给出"宽松精度"：命中的记录只要带有任意植入异常就算对——
--   用来区分"真的冤枉了好数据"和"抓到了别的问题"。
-- =====================================================================

CREATE OR REPLACE TEMP TABLE gt AS
SELECT * FROM read_csv('data/ground_truth/record_labels.csv', all_varchar = true);

CREATE OR REPLACE TEMP TABLE rule_target AS
SELECT * FROM (VALUES
    ('MISSING_FIELD', 'COMPLETENESS'),   -- M01–M03 合并评估
    ('DUPLICATE_ID',  'UNIQUENESS'),
    ('INVALID_CODE',  'V01'),
    ('INVALID_AREA',  'V02'),
    ('INVALID_DATE',  'V03'),
    ('AREA_MISMATCH', 'C01'),
    ('GEOMETRY_INVALID', 'S01'),
    ('OUTSIDE_BOUNDARY', 'S02'),
    ('OVERLAP', 'S03'),
    ('SPATIAL_SHIFT', 'S04'),
    ('VERSION_AREA_JUMP', 'T01')
) AS t(planted_issue, rule_key);

WITH hit AS (
    SELECT DISTINCT record_id,
           CASE WHEN rule_category IN ('COMPLETENESS', 'UNIQUENESS') THEN rule_category ELSE rule_id END AS rule_key
    FROM fact_quality_issue
),
scored AS (
    SELECT t.rule_key, t.planted_issue,
           COUNT(*) FILTER (WHERE h.record_id IS NOT NULL AND g.planted_issue = t.planted_issue) AS tp,
           COUNT(*) FILTER (WHERE h.record_id IS NOT NULL AND g.planted_issue <> t.planted_issue) AS fp,
           COUNT(*) FILTER (WHERE h.record_id IS NOT NULL AND g.planted_issue NOT IN ('NONE', t.planted_issue)) AS fp_other_issue,
           COUNT(*) FILTER (WHERE h.record_id IS NULL AND g.planted_issue = t.planted_issue) AS fn
    FROM rule_target t
    CROSS JOIN gt g
    LEFT JOIN hit h ON h.record_id = g.record_id AND h.rule_key = t.rule_key
    GROUP BY ALL
)
SELECT rule_key, planted_issue, tp, fp, fn,
       ROUND(tp / NULLIF(tp + fp, 0), 3)                         AS precision,
       ROUND(tp / NULLIF(tp + fn, 0), 3)                         AS recall,
       ROUND(2.0 * tp / NULLIF(2 * tp + fp + fn, 0), 3)          AS f1,
       ROUND((tp + fp_other_issue) / NULLIF(tp + fp, 0), 3)      AS precision_any_issue,
       fp_other_issue
FROM scored
ORDER BY rule_key;

-- C01 的"误报"具体是哪些？
SELECT g.planted_issue, COUNT(*) AS n
FROM fact_quality_issue i JOIN gt g USING (record_id)
WHERE i.rule_id = 'C01' AND g.planted_issue <> 'AREA_MISMATCH'
GROUP BY ALL ORDER BY n DESC;

-- 还没有被任何 SQL 规则发现的植入异常（留给第三、四阶段的空间与版本规则）
SELECT g.batch_id, g.planted_issue, COUNT(*) AS n_not_detected_yet
FROM gt g
WHERE g.planted_issue <> 'NONE'
  AND g.record_id NOT IN (SELECT record_id FROM fact_quality_issue)
GROUP BY ALL ORDER BY g.batch_id, n_not_detected_yet DESC;


-- ---------------------------------------------------------------------
-- 版本比较（07_version_compare.sql）的地块级评估：真实变化 vs 判定状态
--   理想情况：真实变化 -> REAL_CHANGE / NEW / REMOVED；未变化 -> STABLE；
--   T01 命中（SUSPECT_ERROR）应全部来自植入的面积类错误。
-- ---------------------------------------------------------------------
SELECT COALESCE(t.change_type, 'UNCHANGED') AS true_change, v.compare_status, COUNT(*) AS n_parcels
FROM qc_version_compare v
LEFT JOIN read_csv('data/ground_truth/true_changes.csv') t USING (parcel_id)
GROUP BY ALL ORDER BY true_change, n_parcels DESC;

-- T01 命中的记录在真值里是什么问题？
SELECT g.planted_issue, COUNT(*) AS n
FROM qc_version_hit h JOIN gt g USING (record_id)
GROUP BY ALL ORDER BY n DESC;
