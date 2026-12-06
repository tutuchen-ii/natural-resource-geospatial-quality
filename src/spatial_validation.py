#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第三阶段：空间有效性检查（GeoPandas / Shapely）

运行：python src/spatial_validation.py
前置：sql/01、02 已运行（需要标准化层 fact_survey_parcel）

本脚本按步骤逐步扩充：
  第 1 步  建立空间图层（GeoPackage） + S01 几何有效性
  第 2 步  S02 区域归属（越界），并为缺失 area_id 的记录推断片区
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


# ---------------------------------------------------------------------------
# 第 2 步：S02 区域归属检查
# ---------------------------------------------------------------------------
BOUNDARY_TOLERANCE = 0.01   # 越出所属片区的面积 ≤ 1% 视为矢量化误差，不报（项目自定义容差）


def check_area_assignment(parcels, areas, validity):
    """
    问题：地块"填写的片区"和它"实际所在的片区"是否一致？

    为什么不直接用 sjoin(predicate="within")？
      within 只能回答"是否完全在某个片区内"。压在边界上的地块不属于任何片区，
      结果是"没匹配上"，分不清它是稍微压线、大半在外，还是整块落在别的片区。
    所以这里用 predicate="intersects" 找出地块碰到的所有片区，
    再计算"地块落在每个片区里的面积占比"，用占比来判断：
      - 在填写片区内的占比 ≥ 99%          -> 正常（允许 1% 的边界容差）
      - 0 < 占比 < 99%                    -> 部分越界
      - 占比 = 0，但落在另一个片区里      -> 整块位于其他片区（片区填错或图形放错）
      - 占比 = 0，且不在任何片区内        -> 位于全部调查片区之外
    另外：没填 area_id 的记录，可以用"面积占比最大的片区"反推它属于哪个片区。
    """
    ok = validity.set_index("record_id").is_valid
    g = parcels[parcels.record_id.map(ok).fillna(False)].copy()
    g["parcel_area"] = g.geometry.area

    # 1) 空间连接：每个地块 × 它碰到的每个片区（一对多）
    j = g[["record_id", "area_id", "parcel_area", "geometry"]].sjoin(
        areas[["area_id", "geometry"]].rename(columns={"area_id": "hit_area_id"}),
        how="left", predicate="intersects")
    # 2) 计算地块落在该片区内的面积占比
    area_geom = areas.set_index("area_id").geometry
    has_hit = j.hit_area_id.notna()
    j["share"] = 0.0
    inter = shapely.intersection(j.geometry.values[has_hit.to_numpy()],
                                 area_geom.loc[j.loc[has_hit, "hit_area_id"]].values)
    j.loc[has_hit, "share"] = shapely.area(inter) / j.loc[has_hit, "parcel_area"].to_numpy()

    # 3) 每个地块：占比最大的片区 = 实际所在片区；以及在"填写片区"内的占比
    located = (j.sort_values("share", ascending=False).drop_duplicates("record_id")
                .set_index("record_id"))
    declared_share = (j[j.hit_area_id == j.area_id].groupby("record_id").share.sum())
    res = pd.DataFrame({
        "record_id": g.record_id.values,
        "declared_area_id": g.area_id.values,
    }).set_index("record_id")
    res["located_area_id"] = located.hit_area_id.where(located.share > 0)
    res["located_share"] = located.share
    res["share_in_declared"] = declared_share.reindex(res.index).fillna(0.0)

    def classify(r):
        if pd.isna(r.declared_area_id):
            return "AREA_ID_MISSING"
        if r.share_in_declared >= 1 - BOUNDARY_TOLERANCE:
            return "OK"
        if r.share_in_declared > 0:
            return "PARTIAL_OUTSIDE"
        return "IN_OTHER_AREA" if pd.notna(r.located_area_id) else "OUTSIDE_ALL_AREAS"

    res["status"] = res.apply(classify, axis=1)
    res = res.reset_index()

    def describe(r):
        if r.status == "PARTIAL_OUTSIDE":
            where = (f"越出部分落在 {r.located_area_id}" if r.located_area_id != r.declared_area_id
                     and pd.notna(r.located_area_id) else "越出部分不属于任何片区")
            return f"部分越界：仅 {r.share_in_declared:.0%} 位于所属片区 {r.declared_area_id}，{where}"
        if r.status == "IN_OTHER_AREA":
            return f"整块位于片区 {r.located_area_id}，与填写的 {r.declared_area_id} 不符"
        return f"整块位于全部调查片区之外（填写片区 {r.declared_area_id}）"

    bad = res[res.status.isin(["PARTIAL_OUTSIDE", "IN_OTHER_AREA", "OUTSIDE_ALL_AREAS"])]
    hits = pd.DataFrame({"record_id": bad.record_id, "rule_id": "S02",
                         "issue_description": bad.apply(describe, axis=1)})
    counts = res.status.value_counts().to_dict()
    print(f"[S02] 检查 {len(res)} 条几何有效记录：{counts}")
    return hits, res


def main():
    con = connect()
    parcels = read_parcels(con)
    areas = read_areas(con)
    print(f"读取地块 {len(parcels)} 条，片区 {len(areas)} 个")

    build_spatial_layer(parcels, areas)

    hits_s01, validity = check_geometry_validity(parcels)
    write_hits(con, "qc_geometry_validity", validity)

    hits_s02, assignment = check_area_assignment(parcels, areas, validity)
    write_hits(con, "qc_area_assignment", assignment)

    all_hits = pd.concat([hits_s01, hits_s02], ignore_index=True)
    write_hits(con, "qc_spatial_hit", all_hits)
    print(f"空间规则命中合计 {len(all_hits)} 条，已写入 DuckDB 表 qc_spatial_hit")
    con.close()


if __name__ == "__main__":
    main()
