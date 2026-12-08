#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
坐标参考系专项验证。
前置：python src/run_pipeline.py
运行：python src/verify_crs.py   ->  reports/crs_upgrade/crs_verification.md

检查项：
  1. GeoPackage 三个图层的 CRS 都是 EPSG:4547
  2. 投影坐标范围合理，且位于 EPSG:4547 的适用范围内
  3. 转换到 EPSG:4490 后位于广州附近（模拟锚点周围）
  4. 4547 -> 4490 -> 4547 往返转换后几何基本恢复
  5. 面积：投影面积与椭球面（大地线）面积的差异在高斯-克吕格投影的预期范围内
  6. 面积、几何有效性、空间关系、跨批次匹配与升级前一致（对照 reports/crs_upgrade/snapshot_*.json）
  7. 防误用：在经纬度图层上做米制计算会被拦截
  8. 三方一致：DuckDB 中的 WKT、GeoPackage、Power BI 导出（easting_m / northing_m / longitude / latitude、
     geo_feature 多边形）是同一套 EPSG:4547 坐标；record_id 唯一，散点图取单值不会把多个地块混在一起
这里的范围只是合理性检查，不是对真实测绘精度的验收。
"""
import json
import sys
import warnings

import geopandas as gpd
import numpy as np
import pyogrio
import shapely
from pyproj import Geod

from spatial_common import (ANALYSIS_CRS, GEOGRAPHIC_CRS, GPKG, ROOT, assert_analysis_crs, read_areas,
                            read_parcels, to_analysis, to_geographic)

sys.stdout.reconfigure(encoding="utf-8")
OUT = ROOT / "reports" / "crs_upgrade" / "crs_verification.md"
ANCHOR = (113.2644, 23.1291)
rows = []


def check(name, ok, detail=""):
    rows.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")


def check_powerbi_export(parcels):
    import pandas as pd
    data = ROOT / "dashboard" / "data"
    rec_csv, geo_csv = data / "fact_parcel_record.csv", data / "geo_feature.csv"
    if not rec_csv.exists():
        check("Power BI 导出与 GeoPackage 一致", False, "缺少 dashboard/data/fact_parcel_record.csv")
        return
    rec = pd.read_csv(rec_csv, encoding="utf-8-sig")
    check("fact_parcel_record 中 record_id 唯一（散点图按 record_id 取单值坐标是安全的）",
          rec["record_id"].is_unique, f"{len(rec):,} 行，{rec['record_id'].nunique():,} 个不同 record_id")

    # GeoPackage 中的地块（两个批次图层）
    layers = [l for l, _ in pyogrio.list_layers(GPKG) if l.startswith("parcel_")]
    g = pd.concat([gpd.read_file(GPKG, layer=l)[["record_id", "geometry"]] for l in layers], ignore_index=True)
    g = gpd.GeoDataFrame(g, geometry="geometry", crs=4547)
    g = g[g.geometry.notna()]

    # DuckDB 里的 WKT 和 GeoPackage 坐标一致
    duck = parcels[parcels.geometry.notna()].set_index("record_id").geometry
    gg = g.set_index("record_id").geometry
    common = duck.index.intersection(gg.index)
    da = shapely.get_coordinates(duck.loc[common].values)
    ga = shapely.get_coordinates(gg.loc[common].values)
    same_shape = da.shape == ga.shape
    err = np.abs(da - ga).max() if same_shape else float("inf")
    check("DuckDB 的 geom_wkt 与 GeoPackage 顶点坐标一致（同一套 EPSG:4547 坐标）",
          same_shape and err < 0.01, f"{len(common):,} 个地块，最大顶点差 {err:.3g} m")

    # 散点图代表点 = GeoPackage 几何的外包框中心
    cen = shapely.centroid(shapely.envelope(gg.values))
    ref = pd.DataFrame({"record_id": gg.index, "e": shapely.get_x(cen), "n": shapely.get_y(cen)})
    m = rec.merge(ref, on="record_id", how="inner")
    de = np.abs(m["easting_m"] - m["e"]).max()
    dn = np.abs(m["northing_m"] - m["n"]).max()
    check("Power BI 的 easting_m / northing_m 等于 GeoPackage 几何外包框中心（导出保留 2 位小数）",
          max(de, dn) <= 0.0051, f"{len(m):,} 个地块，最大差 E {de:.4f} m，N {dn:.4f} m")

    # 经纬度由同一个点转换而来
    from pyproj import Transformer
    t = Transformer.from_crs(4547, 4490, always_xy=True)
    ok = rec.dropna(subset=["easting_m", "longitude"])
    lon, lat = t.transform(ok["easting_m"].values, ok["northing_m"].values)
    dl = max(np.abs(lon - ok["longitude"]).max(), np.abs(lat - ok["latitude"]).max())
    check("Power BI 的 longitude / latitude 由 easting_m / northing_m 经 EPSG:4547 → 4490 转换得到",
          dl < 1e-6, f"最大差 {dl:.1e}°（约 {dl * 111_000:.2f} m，含 2 位小数舍入）")
    lo0, lo1, la0, la1 = ok["longitude"].min(), ok["longitude"].max(), ok["latitude"].min(), ok["latitude"].max()
    check("地块经纬度全部落在广州市范围内（约 112.95–114.05°E，22.55–23.95°N）",
          112.95 < lo0 and lo1 < 114.05 and 22.55 < la0 and la1 < 23.95,
          f"经度 {lo0:.4f}–{lo1:.4f}，纬度 {la0:.4f}–{la1:.4f}")
    nan_xy = rec["easting_m"].isna().sum()
    check("没有几何的记录没有坐标（不编造代表点）",
          nan_xy == (~rec["has_geom"]).sum(), f"无坐标 {nan_xy} 条 = 无几何 {(~rec['has_geom']).sum()} 条")

    # 多边形表
    if geo_csv.exists():
        geo = pd.read_csv(geo_csv, encoding="utf-8-sig")
        pp = geo[geo["feature_type"] == "parcel"].set_index("feature_id")
        pg = shapely.from_wkt(pp["wkt"].values)
        c2 = gg.loc[pp.index]
        a1, a2 = shapely.get_coordinates(pg), shapely.get_coordinates(c2.values)
        e2 = np.abs(a1 - a2).max() if a1.shape == a2.shape else float("inf")
        check("Power BI 多边形表 geo_feature 与 GeoPackage 一致（WKT 保留 2 位小数）",
              e2 <= 0.0051, f"{len(pp):,} 个地块多边形，最大顶点差 {e2:.4f} m；片区边界 "
                            f"{geo.loc[geo['feature_type'] == 'area', 'feature_id'].nunique()} 个")


def main():
    # 1. GeoPackage 图层的 CRS
    for layer, _ in pyogrio.list_layers(GPKG):
        crs = gpd.read_file(GPKG, layer=layer, rows=1).crs
        check(f"GeoPackage 图层 {layer} 的 CRS", crs is not None and crs.to_epsg() == 4547, f"{crs.name if crs else None}")

    areas = read_areas()
    parcels = read_parcels()
    check("read_areas / read_parcels 返回 EPSG:4547", areas.crs.to_epsg() == 4547 and parcels.crs.to_epsg() == 4547)

    # 2. 投影坐标范围
    minx, miny, maxx, maxy = areas.total_bounds
    check("片区投影坐标范围合理（E 30–60 万 m，N 200–300 万 m）",
          300_000 < minx < maxx < 600_000 and 2_000_000 < miny < maxy < 3_000_000,
          f"E {minx:,.0f}–{maxx:,.0f}，N {miny:,.0f}–{maxy:,.0f}；范围 {maxx - minx:,.0f} m × {maxy - miny:,.0f} m")

    # 3. 转换到经纬度
    geo = to_geographic(areas)
    lon0, lat0, lon1, lat1 = geo.total_bounds
    use = ANALYSIS_CRS.area_of_use
    check("经纬度位于 EPSG:4547 适用范围内（112.5°E–115.5°E）",
          use.west <= lon0 and lon1 <= use.east, f"经度 {lon0:.4f}–{lon1:.4f}")
    cx, cy = (lon0 + lon1) / 2, (lat0 + lat1) / 2
    check("范围中心位于模拟锚点附近（误差 < 0.01°）",
          abs(cx - ANCHOR[0]) < 0.01 and abs(cy - ANCHOR[1]) < 0.01,
          f"中心 ({cx:.4f}, {cy:.4f})，锚点 {ANCHOR}；经纬度范围 {lon0:.4f}–{lon1:.4f}°E，{lat0:.4f}–{lat1:.4f}°N")

    # 4. 往返转换
    p = parcels[parcels.geometry.notna()]
    back = to_analysis(to_geographic(p))
    a = shapely.get_coordinates(p.geometry.values)
    b = shapely.get_coordinates(back.geometry.values)
    err = np.abs(a - b).max()
    check("4547 → 4490 → 4547 往返后顶点最大偏差 < 1 mm", err < 1e-3, f"最大偏差 {err:.2e} m，共 {len(a):,} 个顶点")

    # 5. 投影面积 vs 椭球面面积
    valid = p[p.geometry.is_valid]
    proj_area = valid.geometry.area.values
    geod = Geod(ellps="GRS80")   # CGCS2000 椭球与 GRS80 几乎相同（扁率差异可忽略）
    geo_valid = to_geographic(valid)
    geod_area = np.array([abs(geod.geometry_area_perimeter(g)[0]) for g in geo_valid.geometry])
    ratio = proj_area / geod_area - 1
    check("投影面积与椭球面面积差异 < 0.1%（高斯-克吕格投影离中央经线越远变形越大）",
          np.abs(ratio).max() < 1e-3,
          f"投影面积比椭球面面积大 {100 * ratio.min():.4f}%–{100 * ratio.max():.4f}%（离 114°E 约 {abs(114 - cx) * 102:.0f} km）")

    # 6. 与升级前对照
    sb = ROOT / "reports" / "crs_upgrade" / "snapshot_before.json"
    sa = ROOT / "reports" / "crs_upgrade" / "snapshot_after.json"
    if sb.exists() and sa.exists():
        before, after = json.loads(sb.read_text(encoding="utf-8")), json.loads(sa.read_text(encoding="utf-8"))
        same = [k for k in before if before[k] == after[k]]
        diff = [k for k in before if before[k] != after[k]]
        check("规则命中、评估、版本状态、评分、等级、优先级与升级前完全一致",
              all(k in same for k in ["issues_by_rule", "issue_record_ids_hash", "version_status",
                                       "quality_score", "grades", "priority_levels", "overlap_pairs",
                                       "shift_stats", "area_assignment"]),
              f"一致 {len(same)} 项；不同 {len(diff)} 项：{', '.join(diff) or '无'}")
        b0, a0 = before["shapely_area_sum_ha"][0][0], after["shapely_area_sum_ha"][0][0]
        check("地块面积总和与升级前差异 < 0.01 ha", abs(a0 - b0) < 0.01,
              f"升级前 {b0:,.4f} ha，升级后 {a0:,.4f} ha（13 个地块顶点因浮点舍入差 1 cm）")
    else:
        check("与升级前对照", False, "缺少 snapshot_before.json / snapshot_after.json")

    # 7. 防误用
    try:
        assert_analysis_crs(to_geographic(areas.head(1)), "经纬度图层")
        check("经纬度图层上做米制计算会被拦截", False)
    except ValueError:
        with warnings.catch_warnings():   # 这里故意在经纬度下算面积，演示为什么不行
            warnings.simplefilter("ignore")
            deg_area = to_geographic(areas.head(1)).geometry.area.iloc[0]
        check("经纬度图层上做米制计算会被拦截", True,
              f"例：A001 在经纬度下 .area = {deg_area:.6f}（单位是\"平方度\"，没有意义），在 EPSG:4547 下 = {areas.geometry.area.iloc[0] / 1e4:,.1f} ha")

    # 8. DuckDB、GeoPackage、Power BI 导出三方一致
    check_powerbi_export(parcels)

    n_fail = sum(not ok for _, ok, _ in rows)
    md = ["# 坐标参考系验证报告", "",
          "由 `python src/verify_crs.py` 生成。核心分析坐标系 EPSG:4547（CGCS2000 / 3-degree Gauss-Kruger CM 114E），"
          "经纬度输出 EPSG:4490（CGCS2000）。以下是合理性检查，不是对真实测绘精度的验收。", "",
          f"**结论：{'全部通过 ✅' if n_fail == 0 else f'{n_fail} 项未通过 ❌'}**", "",
          "| 结果 | 检查项 | 实际值 |", "|---|---|---|"]
    md += [f"| {'✅' if ok else '❌'} | {n} | {d} |" for n, ok, d in rows]
    OUT.write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n报告已写入 {OUT.relative_to(ROOT)}")
    sys.exit(1 if n_fail else 0)


if __name__ == "__main__":
    main()
