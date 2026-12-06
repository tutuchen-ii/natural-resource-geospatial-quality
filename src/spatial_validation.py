#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第三阶段：空间有效性检查（GeoPandas / Shapely）

运行：python src/spatial_validation.py
前置：sql/01、02 已运行（需要标准化层 fact_survey_parcel）

本脚本按步骤逐步扩充：
  第 1 步  建立空间图层（GeoPackage） + S01 几何有效性
  第 2 步  S02 区域归属（越界）            —— 待完成
  第 3 步  S03 地块重叠                     —— 待完成
  第 4 步  S04 跨批次空间偏移               —— 待完成

所有命中结果写入 DuckDB 表 qc_spatial_hit（record_id, rule_id, issue_description），
由 sql/07_quality_issue.sql 汇总进质量问题表。
"""
import re
import sys

import pandas as pd
import shapely

from spatial_common import GPKG, connect, read_areas, read_parcels, write_hits

sys.stdout.reconfigure(encoding="utf-8")


# ---------------------------------------------------------------------------
# 第 1 步-A：建立空间图层
# ---------------------------------------------------------------------------
def build_spatial_layer(parcels, areas):
    """
    把 WKT 文本变成真正的空间对象，存成 GeoPackage。
    GeoPackage（.gpkg）是 OGC 标准的空间数据格式，本质是一个 SQLite 文件：
    QGIS、ArcGIS 可以直接打开，比 Shapefile 更现代（没有字段名 10 字符限制、单文件）。
    """
    GPKG.parent.mkdir(parents=True, exist_ok=True)
    if GPKG.exists():
        GPKG.unlink()
    areas.to_file(GPKG, layer="area_boundary", driver="GPKG")
    for b, g in parcels.groupby("batch_id"):
        g.to_file(GPKG, layer=f"parcel_{b}", driver="GPKG")
    print(f"[图层] 已写入 {GPKG.name}：area_boundary + "
          + " + ".join(f"parcel_{b}" for b in sorted(parcels.batch_id.unique())))


# ---------------------------------------------------------------------------
# 第 1 步-B：S01 几何有效性
# ---------------------------------------------------------------------------
def describe_invalid(reason: str) -> str:
    """把 Shapely 的英文原因翻译成中文，并把坐标保留 1 位小数，例如 'Self-intersection[13118.97 18911.32]'。"""
    m = re.match(r"([^\[]+)\[([-\d.]+) ([-\d.]+)\]", reason or "")
    if not m:
        return f"几何无效：{reason}"
    kind = {"Self-intersection": "边界自相交", "Ring Self-intersection": "环自相交",
            "Too few points": "顶点过少"}.get(m.group(1), m.group(1))
    return f"几何无效：{kind}，位置约 ({float(m.group(2)):.1f}, {float(m.group(3)):.1f})"


def check_geometry_validity(parcels):
    """
    OGC 简单要素规范对"合法多边形"有严格定义：边界不能自相交、环要闭合、不能是空的……
    Shapely 的 is_valid 按这个规范判断；is_valid_reason 会说明不合法的原因和位置。
    几何无效的地块，面积、相交、包含等空间计算结果都不可信，
    所以几何有效性是所有空间检查的"第一道关"。
    """
    has_geom = parcels.geometry.notna()
    g = parcels[has_geom]
    valid = g.geometry.is_valid
    empty = g.geometry.is_empty
    bad = g[~valid | empty].copy()
    bad["reason"] = shapely.is_valid_reason(bad.geometry.values)

    hits = pd.DataFrame({
        "record_id": bad.record_id,
        "rule_id": "S01",
        "issue_description": bad["reason"].map(describe_invalid),
    })

    # 记录级的几何检查结果，供一致性检查（C01）排除几何无效的记录
    validity = pd.DataFrame({
        "record_id": parcels.record_id,
        "has_geom": has_geom,
        "is_valid": has_geom & parcels.geometry.is_valid.fillna(False),
        "shapely_area_ha": parcels.geometry.area / 1e4,
    })
    validity.loc[~validity.is_valid, "shapely_area_ha"] = None
    print(f"[S01] 有几何的记录 {has_geom.sum()} 条，几何无效 {len(bad)} 条 "
          f"（B001 {sum(bad.batch_id == 'B001')}，B002 {sum(bad.batch_id == 'B002')}）")
    return hits, validity


def main():
    con = connect()
    parcels = read_parcels(con)
    areas = read_areas(con)
    print(f"读取地块 {len(parcels)} 条，片区 {len(areas)} 个")

    build_spatial_layer(parcels, areas)

    hits_s01, validity = check_geometry_validity(parcels)
    write_hits(con, "qc_geometry_validity", validity)

    all_hits = pd.concat([hits_s01], ignore_index=True)
    write_hits(con, "qc_spatial_hit", all_hits)
    print(f"空间规则命中合计 {len(all_hits)} 条，已写入 DuckDB 表 qc_spatial_hit")
    con.close()


if __name__ == "__main__":
    main()
