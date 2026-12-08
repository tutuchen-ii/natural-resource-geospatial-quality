#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第五阶段第 1 步：导出 Power BI 用的星型模型（star schema）。
前置：src/run_pipeline.py 已运行。
运行：python src/export_powerbi.py   ->  dashboard/data/*.csv

星型模型 = 中间几张"事实表"（记录发生了什么，行数多），
          周围一圈"维度表"（描述是谁、在哪、什么类别，行数少）。
事实表只存维度的编号（外键），名称、属性都放在维度表里。
这样 Power BI 里任意切片器（片区、批次、小组、规则……）都能同时筛选所有事实表。

CSV 用 UTF-8 带 BOM 编码，Excel 和 Power BI 打开中文都不会乱码。
"""
import sys

import geopandas as gpd
import pandas as pd
import shapely

from spatial_common import ANALYSIS_CRS, GEOGRAPHIC_CRS, ROOT, connect

sys.stdout.reconfigure(encoding="utf-8")
OUT = ROOT / "dashboard" / "data"

TABLES = {
    # ---------------- 维度表 ----------------
    "dim_area": """
        SELECT area_id, area_name, area_code, area_profile, total_area_ha FROM dim_area ORDER BY area_id""",
    "dim_land_type": """
        SELECT land_type_code, land_type_name, land_type_name_en, parent_type FROM dim_land_type ORDER BY 1""",
    "dim_batch": """
        SELECT batch_id, batch_name, version_no, survey_start_date, survey_end_date, import_date, source_type
        FROM dim_survey_batch ORDER BY 1""",
    "dim_team": "SELECT team_id, team_name FROM dim_source_team ORDER BY 1",
    "dim_rule": """
        SELECT rule_id, rule_name, rule_category,
               CASE rule_category WHEN 'COMPLETENESS' THEN '完整性' WHEN 'UNIQUENESS' THEN '唯一性'
                    WHEN 'VALIDITY' THEN '有效性' WHEN 'CONSISTENCY' THEN '有效性'
                    WHEN 'SPATIAL' THEN '空间' WHEN 'TEMPORAL' THEN '时序' END AS quality_dimension,
               issue_type, issue_class,
               CASE issue_class WHEN 'DETERMINISTIC' THEN '确定性错误' ELSE '疑似异常' END AS issue_class_cn,
               severity, severity_score, threshold, description, implemented_in
        FROM quality_rule WHERE is_active ORDER BY rule_id""",
    # 日期维度：只覆盖两个批次的合理调查期；不合理日期（V03）在事实表里置空
    "dim_date": """
        SELECT CAST(d AS DATE) AS date, year(d) AS year, month(d) AS month,
               strftime(d, '%Y-%m') AS year_month, quarter(d) AS quarter
        FROM range(DATE '2023-09-01', DATE '2025-04-01', INTERVAL 1 DAY) t(d)""",

    # ---------------- 事实表 ----------------
    # 1. 地块记录（一行 = 一个地块在一个批次的一次上报）
    "fact_parcel_record": """
        WITH iss AS (
            SELECT record_id, COUNT(*) AS n_issues,
                   MAX(CASE priority_level WHEN 'High' THEN 3 WHEN 'Medium' THEN 2 ELSE 1 END) AS max_lvl
            FROM fact_issue_priority GROUP BY 1)
        SELECT f.record_id, f.parcel_id, f.batch_id,
               COALESCE(f.area_id, aa.located_area_id) AS area_id,
               f.area_id IS NULL AND aa.located_area_id IS NOT NULL AS area_id_inferred,
               f.land_type_code, f.source_team AS team_id,
               CASE WHEN f.record_id IN (SELECT record_id FROM qc_validity_hit WHERE rule_id = 'V03')
                    THEN NULL ELSE f.survey_date END AS survey_date,
               f.reported_area_ha,
               CASE WHEN v.is_valid THEN ROUND(g.geom_area_ha, 4) END AS geom_area_ha,
               v.has_geom, v.is_valid AS geom_is_valid,
               COALESCE(i.n_issues, 0) AS n_issues,
               COALESCE(i.n_issues, 0) > 0 AS has_issue,
               CASE i.max_lvl WHEN 3 THEN 'High' WHEN 2 THEN 'Medium' WHEN 1 THEN 'Low' ELSE '无问题' END AS max_priority_level,
               f.geom_wkt
        FROM fact_survey_parcel f
        LEFT JOIN qc_area_assignment aa USING (record_id)
        LEFT JOIN qc_geometry_validity v USING (record_id)
        LEFT JOIN calc_parcel_geometry g USING (record_id)
        LEFT JOIN iss i USING (record_id)
        ORDER BY f.record_id""",
    # 2. 质量问题（一行 = 一条记录触发一条规则）
    "fact_issue": """
        SELECT p.issue_id, p.record_id, p.parcel_id, p.batch_id, p.area_id, p.source_team AS team_id,
               p.rule_id, i.detected_date, i.review_status, i.area_id_inferred,
               p.issue_description, p.parcel_area_ha,
               p.s_severity, p.i_impact, p.r_recurrence, p.priority_score, p.priority_level,
               CASE p.priority_level WHEN 'High' THEN 1 WHEN 'Medium' THEN 2 ELSE 3 END AS priority_sort
        FROM fact_issue_priority p JOIN fact_quality_issue i USING (issue_id)
        ORDER BY p.issue_id""",
    # 3. 片区质量（一行 = 一个片区在一个批次）
    "fact_area_quality": """
        SELECT q.batch_id, q.area_id, q.n_records,
               q.c_issue_pct, q.u_issue_pct, q.v_issue_pct, q.s_issue_pct, q.t_issue_pct,
               ROUND(q.score_c, 1) AS score_c, ROUND(q.score_u, 1) AS score_u, ROUND(q.score_v, 1) AS score_v,
               ROUND(q.score_s, 1) AS score_s, ROUND(q.score_t, 1) AS score_t,
               q.quality_score, q.quality_rank, g.grade, g.grade_label,
               g.n_severe_spatial, g.weakest_dimension, g.weakest_score,
               s.spatial_issue_rate_pct, s.s01_invalid, s.s02_area_assign, s.s03_overlap, s.s04_shift
        FROM fact_quality_score q
        JOIN fact_area_grade g USING (batch_id, area_id)
        LEFT JOIN stat_area_spatial_quality s USING (batch_id, area_id)
        ORDER BY q.batch_id, q.area_id""",
    # 4. 版本变化（一行 = 一个地块的 B001 → B002 比较）
    "fact_version_change": """
        SELECT parcel_id, area_id, record_b001, record_b002, presence, compare_status,
               CASE compare_status WHEN 'STABLE' THEN '稳定' WHEN 'REAL_CHANGE' THEN '真实变化'
                    WHEN 'SUSPECT_ERROR' THEN '疑似错误' WHEN 'NOT_COMPARABLE' THEN '无法比较'
                    WHEN 'NEW' THEN '新增' WHEN 'REMOVED' THEN '消失' END AS compare_status_cn,
               not_comparable_reason,
               land_type_b001, land_type_b002, land_type_changed,
               reported_b001, reported_b002, ROUND(geom_b001, 4) AS geom_b001, ROUND(geom_b002, 4) AS geom_b002,
               ROUND(100 * geom_change_rate, 2)        AS geom_change_pct,
               ROUND(100 * reported_change_rate, 2)    AS reported_change_pct,
               ROUND(100 * unexplained_change_rate, 2) AS unexplained_change_pct
        FROM qc_version_compare ORDER BY parcel_id""",
    # 5. 片区 × 类别统计（99 个组合 × 2 批次）
    "fact_area_landtype": """
        SELECT batch_id, area_id, land_type_code, n_parcels, total_area_ha, avg_area_ha,
               n_records_with_issue, issue_rate_pct
        FROM stat_area_landtype ORDER BY 1, 2, 3""",
}


def add_xy(df):
    """给每个地块加一个代表点，两套坐标：
    - easting_m / northing_m：EPSG:4547 投影坐标（米），在 Power BI 里用散点图画地块分布；
    - longitude / latitude：转换到 EPSG:4490 的 CGCS2000 经纬度（度），用于地理位置交换。
    投影坐标不是经纬度，不能直接放进 Power BI 的地图控件。
    代表点用外包框中心：几何无效（自相交）的图形质心会算偏。"""
    geom = shapely.from_wkt(df["geom_wkt"].astype(object).where(df["geom_wkt"].notna(), None))
    pts = gpd.GeoSeries(shapely.centroid(shapely.envelope(geom)), crs=ANALYSIS_CRS)
    df["easting_m"] = pts.x.round(2)
    df["northing_m"] = pts.y.round(2)
    geo = pts.to_crs(GEOGRAPHIC_CRS)   # 统一用 GeoPandas / pyproj 转换，不手算
    df["longitude"] = geo.x.round(7)   # 1e-7 度约 1 cm
    df["latitude"] = geo.y.round(7)
    return df.drop(columns="geom_wkt")


def build_geo_feature(con, parcels):
    """给 Power BI 的 Python 视觉对象准备的图形表（一行一个图形，坐标 EPSG:4547，WKT 保留 2 位小数 = 1 cm）。

    feature_type 取值：
      parcel                地块多边形（按优先级着色的底图）
      area                  片区边界；按 批次 × 小组 复制，切片时边界不会被一起筛掉（画图时按 feature_id 去重）
      s01_self_intersection S01 自相交地块的原始轮廓
      s01_point             S01 自相交的交叉点（取自 Shapely is_valid_reason 报告的位置）
      s02_outside           S02 越界部分 = 地块 − 所填片区边界
      s03_overlap           S03 两块地的重叠区域 = 交集；每对重叠各写给两条记录，筛选任一小组都能看到
      s04_previous          S04 偏移地块在 B001 的旧位置（只挂在 B002 上）
    异常图层只取 fact_issue 中真实命中的记录，不另作判断，因此与规则结果一一对应。"""
    p = parcels[parcels["geom_wkt"].notna()].copy()
    p["geom"] = shapely.from_wkt(p["geom_wkt"].astype(object))
    by_rec = p.set_index("record_id")

    def wkt(g):
        return shapely.to_wkt(g, rounding_precision=2, trim=True)

    def row(ftype, fid, rec, g, level=None):
        r = by_rec.loc[rec]
        return {"feature_type": ftype, "feature_id": fid, "batch_id": r["batch_id"], "area_id": r["area_id"],
                "team_id": r["team_id"], "priority_level": level if level is not None else r["max_priority_level"],
                "wkt": g if isinstance(g, str) else wkt(g)}

    par = pd.DataFrame({
        "feature_type": "parcel", "feature_id": p["record_id"].values, "batch_id": p["batch_id"].values,
        "area_id": p["area_id"].values, "team_id": p["team_id"].values,
        "priority_level": p["max_priority_level"].values, "wkt": wkt(p["geom"].values)})

    areas = con.sql("SELECT area_id, geom_wkt FROM dim_area_boundary ORDER BY area_id").df()
    area_geom = dict(zip(areas["area_id"], shapely.from_wkt(areas["geom_wkt"].astype(object))))
    hits = con.sql("SELECT DISTINCT rule_id, record_id FROM fact_quality_issue "
                   "WHERE rule_id IN ('S01','S02','S03','S04')").df()
    hit = {r: set(hits.loc[hits.rule_id == r, "record_id"]) & set(by_rec.index) for r in ("S01", "S02", "S03", "S04")}

    rows = []
    # S01 自相交：原轮廓 + 交叉点
    for rec in sorted(hit["S01"]):
        g = by_rec.at[rec, "geom"]
        rows.append(row("s01_self_intersection", rec, rec, g))
        reason = shapely.is_valid_reason(g)  # 例："Self-intersection[415612.8 2551813.8]"
        if "[" in reason:
            x, y = map(float, reason[reason.index("[") + 1:reason.index("]")].split()[:2])
            rows.append(row("s01_point", rec, rec, shapely.Point(x, y)))
    # S02 越界：地块减去所填片区边界
    for rec in sorted(hit["S02"]):
        g, aid = shapely.make_valid(by_rec.at[rec, "geom"]), by_rec.at[rec, "area_id"]
        out = g.difference(area_geom[aid]) if aid in area_geom else g
        if not out.is_empty:
            rows.append(row("s02_outside", rec, rec, out))
    # S03 重叠：交集区域
    pairs = con.sql("SELECT record_a, record_b FROM qc_overlap_pair").df()
    for a, b in zip(pairs.record_a, pairs.record_b):
        if a not in by_rec.index or b not in by_rec.index:
            continue
        inter = shapely.make_valid(by_rec.at[a, "geom"]).intersection(shapely.make_valid(by_rec.at[b, "geom"]))
        inter = shapely.get_parts(inter)
        inter = shapely.multipolygons([g for g in inter if g.geom_type == "Polygon"])
        if not inter.is_empty:
            for rec in (a, b):
                rows.append(row("s03_overlap", f"{a}|{b}", rec, inter))
    # S04 偏移：B001 的旧位置
    b001 = p[p.batch_id == "B001"].drop_duplicates("parcel_id").set_index("parcel_id")["geom"]
    for rec in sorted(hit["S04"]):
        pid = by_rec.at[rec, "parcel_id"]
        if pid in b001.index:
            rows.append(row("s04_previous", rec, rec, b001[pid]))

    batches = [r[0] for r in con.execute("SELECT DISTINCT batch_id FROM fact_survey_parcel ORDER BY 1").fetchall()]
    teams = sorted(parcels["team_id"].dropna().unique())
    rows += [{"feature_type": "area", "feature_id": a, "batch_id": b, "area_id": a, "team_id": t,
              "priority_level": None, "wkt": wkt(g)}
             for a, g in area_geom.items() for b in batches for t in teams]
    out = pd.concat([par, pd.DataFrame(rows)], ignore_index=True)
    print("geo_feature 图层：", out.feature_type.value_counts().to_dict())
    return out


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    con = connect()
    for name, sql in TABLES.items():
        df = con.sql(sql).df()
        if name == "fact_parcel_record":
            geo_feature = build_geo_feature(con, df)
            geo_feature.to_csv(OUT / "geo_feature.csv", index=False, encoding="utf-8-sig")
            print(f"{'geo_feature':22s} {len(geo_feature):6d} 行  {geo_feature.shape[1]:2d} 列")
            df = add_xy(df)
        df.to_csv(OUT / f"{name}.csv", index=False, encoding="utf-8-sig")
        print(f"{name:22s} {len(df):6d} 行  {df.shape[1]:2d} 列")

    # 模型自检：事实表的外键都能在维度表里找到
    checks = [("fact_parcel_record", "area_id", "dim_area"), ("fact_parcel_record", "land_type_code", "dim_land_type"),
              ("fact_parcel_record", "team_id", "dim_team"), ("fact_parcel_record", "batch_id", "dim_batch"),
              ("fact_issue", "rule_id", "dim_rule"), ("fact_issue", "area_id", "dim_area"),
              ("fact_issue", "record_id", "fact_parcel_record"), ("fact_area_quality", "area_id", "dim_area"),
              ("fact_version_change", "area_id", "dim_area"), ("geo_feature", "area_id", "dim_area"),
              ("geo_feature", "batch_id", "dim_batch"), ("geo_feature", "team_id", "dim_team")]
    print("\n外键检查（事实表中找不到对应维度的值的个数，空值除外）：")
    for fact, col, dim in checks:
        key = {"dim_land_type": "land_type_code", "dim_team": "team_id", "dim_batch": "batch_id",
               "dim_rule": "rule_id", "fact_parcel_record": "record_id"}.get(dim, "area_id")
        n = con.execute(f"""SELECT COUNT(*) FROM read_csv('{(OUT / f'{fact}.csv').as_posix()}') f
                        WHERE f.{col} IS NOT NULL AND f.{col} NOT IN
                        (SELECT {key} FROM read_csv('{(OUT / f'{dim}.csv').as_posix()}'))""").fetchone()[0]
        print(f"  {fact}.{col} -> {dim}.{key}: {n}")
    con.close()


if __name__ == "__main__":
    main()
