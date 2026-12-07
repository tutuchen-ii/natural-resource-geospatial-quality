#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
保存一份"关键结果快照"，用于大改动（如坐标系升级）前后逐项对比。
运行：python src/snapshot_results.py <输出 json 路径>
快照只含与坐标位置无关的结果：记录数、规则命中、评估、版本状态、评分、面积和距离统计。
"""
import json
import sys

from spatial_common import connect

sys.stdout.reconfigure(encoding="utf-8")


def q(con, sql):
    return [list(map(lambda v: round(v, 6) if isinstance(v, float) else (str(v) if v is not None and not isinstance(v, (int, str, bool)) else v), r))
            for r in con.execute(sql).fetchall()]


def main(out):
    con = connect()
    snap = {
        "records_by_batch": q(con, "SELECT batch_id, COUNT(*) FROM fact_survey_parcel GROUP BY 1 ORDER BY 1"),
        "issues_by_rule": q(con, "SELECT batch_id, rule_id, COUNT(*) FROM fact_quality_issue GROUP BY ALL ORDER BY 1, 2"),
        "issue_record_ids_hash": q(con, "SELECT rule_id, hash(STRING_AGG(record_id, ',' ORDER BY record_id)) FROM fact_quality_issue GROUP BY 1 ORDER BY 1"),
        "version_status": q(con, "SELECT compare_status, COUNT(*) FROM qc_version_compare GROUP BY 1 ORDER BY 1"),
        "quality_score": q(con, "SELECT batch_id, area_id, quality_score, quality_rank FROM fact_quality_score ORDER BY 1, 2"),
        "grades": q(con, "SELECT batch_id, area_id, grade FROM fact_area_grade ORDER BY 1, 2"),
        "priority_levels": q(con, "SELECT batch_id, priority_level, COUNT(*) FROM fact_issue_priority GROUP BY ALL ORDER BY 1, 2"),
        "geom_area_sum_ha": q(con, "SELECT ROUND(SUM(geom_area_ha), 4), ROUND(SUM(geom_perimeter_m), 2) FROM calc_parcel_geometry"),
        "shapely_area_sum_ha": q(con, "SELECT ROUND(SUM(shapely_area_ha), 4) FROM qc_geometry_validity"),
        "overlap_pairs": q(con, "SELECT batch_id, COUNT(*), ROUND(SUM(overlap_m2), 2) FROM qc_overlap_pair GROUP BY 1 ORDER BY 1"),
        "shift_stats": q(con, """SELECT COUNT(*) FILTER (WHERE comparable), ROUND(MEDIAN(centroid_shift_m), 3),
                                        ROUND(QUANTILE_CONT(centroid_shift_m, 0.99), 3), COUNT(*) FILTER (WHERE centroid_shift_m > 20 AND comparable)
                                 FROM qc_parcel_geom_change"""),
        "area_assignment": q(con, "SELECT status, COUNT(*) FROM qc_area_assignment GROUP BY 1 ORDER BY 1"),
    }
    con.close()
    with open(out, "w", encoding="utf-8") as f:
        json.dump(snap, f, ensure_ascii=False, indent=1)
    print(f"快照已保存：{out}")


if __name__ == "__main__":
    main(sys.argv[1])
