#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第三阶段：空间有效性检查（GeoPandas / Shapely）

运行：python src/spatial_validation.py
前置：sql/01、02 已运行（需要标准化层 fact_survey_parcel）

本脚本按步骤逐步扩充：
  第 1 步  建立空间图层（GeoPackage） + S01 几何有效性
  第 2 步  S02 区域归属（越界），并为缺失 area_id 的记录推断片区
  第 3 步  S03 地块重叠（空间索引 + 交集面积）
  第 4 步  S04 跨批次空间偏移（质心距离 + IoU）

所有命中结果写入 DuckDB 表 qc_spatial_hit（record_id, rule_id, issue_description），
由 sql/08_quality_issue.sql 汇总进质量问题表。
"""
import re
import sys
import time

import pandas as pd
import shapely

from spatial_common import GPKG, assert_analysis_crs, connect, read_areas, read_parcels, write_hits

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
    """把 Shapely 的英文原因翻译成中文，并把坐标保留 1 位小数，例如 'Self-intersection[424118.97 2558911.32]'。
    坐标为 EPSG:4547 的东坐标、北坐标（米）。"""
    m = re.match(r"([^\[]+)\[([-\d.]+) ([-\d.]+)\]", reason or "")
    if not m:
        return f"几何无效：{reason}"
    kind = {"Self-intersection": "边界自相交", "Ring Self-intersection": "环自相交",
            "Too few points": "顶点过少"}.get(m.group(1), m.group(1))
    return f"几何无效：{kind}，位置约 E {float(m.group(2)):.1f}, N {float(m.group(3)):.1f}（EPSG:4547）"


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


# ---------------------------------------------------------------------------
# 第 3 步：S03 地块重叠
# ---------------------------------------------------------------------------
OVERLAP_MIN_M2 = 1.0   # 交叠面积 > 1 m² 才算重叠（项目自定义容差，过滤浮点误差和压线）


def check_overlap(parcels, validity):
    """
    问题：同一批次里，两块不同的地是否互相压盖？

    两个要点：
    1. "相交"≠"重叠"。两块地共用一条边界，intersects 也会返回 True，
       但这是正常相邻，不是问题。所以必须算交集的【面积】，面积 > 容差才算重叠。
    2. 两两比较太慢。3,400 个地块两两组合约 580 万对，绝大多数相隔很远。
       空间索引（STRtree，一种 R 树）先用外包矩形快速筛出"可能相交"的候选对，
       只对候选对做精确的几何计算。
    另外：同一 parcel_id 的两条记录（重复上报）几何本来就相同，已由 U01 报告，这里排除，避免重复计数。
    """
    ok = validity.set_index("record_id").is_valid
    pairs_all, stats = [], []
    for b, g in parcels[parcels.record_id.map(ok).fillna(False)].groupby("batch_id"):
        g = g.reset_index(drop=True)
        t0 = time.perf_counter()
        # 1) 空间索引批量查询：返回 (输入序号, 树中序号) 两行数组
        left, right = g.sindex.query(g.geometry, predicate="intersects")
        keep = left < right                                   # 去掉自己和自己、以及 (j, i) 重复对
        left, right = left[keep], right[keep]
        same_parcel = g.parcel_id.values[left] == g.parcel_id.values[right]
        n_dup_pairs = int(same_parcel.sum())
        left, right = left[~same_parcel], right[~same_parcel]
        # 2) 精确计算交集面积
        inter_area = shapely.area(shapely.intersection(g.geometry.values[left], g.geometry.values[right]))
        elapsed = time.perf_counter() - t0
        is_overlap = inter_area > OVERLAP_MIN_M2
        a_area = g.geometry.area.values
        pairs = pd.DataFrame({
            "batch_id": b,
            "record_a": g.record_id.values[left][is_overlap], "record_b": g.record_id.values[right][is_overlap],
            "parcel_a": g.parcel_id.values[left][is_overlap], "parcel_b": g.parcel_id.values[right][is_overlap],
            "overlap_m2": inter_area[is_overlap].round(1),
            "overlap_ratio": (inter_area / pd.Series(a_area[left]).combine(pd.Series(a_area[right]), min).values
                              )[is_overlap].round(4),
        })
        pairs_all.append(pairs)
        n = len(g)
        stats.append(f"{b}: {n} 个地块，两两组合 {n * (n - 1) // 2:,} 对 -> 索引候选 {int(keep.sum())} 对"
                     f"（其中重复上报 {n_dup_pairs} 对已排除）-> 仅接触 {int((~is_overlap).sum())} 对 -> "
                     f"重叠 {int(is_overlap.sum())} 对，用时 {elapsed:.2f}s")
    pairs = pd.concat(pairs_all, ignore_index=True)
    for line in stats:
        print("[S03] " + line)

    # 3) 转成记录级命中：一对重叠 -> 两条记录各报一次（一个地块可能与多个地块重叠，描述合并）
    long = pd.concat([
        pairs.rename(columns={"record_a": "record_id", "parcel_b": "other"})[["record_id", "other", "overlap_m2", "overlap_ratio"]],
        pairs.rename(columns={"record_b": "record_id", "parcel_a": "other"})[["record_id", "other", "overlap_m2", "overlap_ratio"]],
    ])
    long["txt"] = ("与地块 " + long.other.astype(str) + " 重叠 " + long.overlap_m2.round(0).astype(int).astype(str)
                   + " m²（占较小地块 " + (long.overlap_ratio * 100).round(0).astype(int).astype(str) + "%）")
    hits = (long.groupby("record_id").txt.agg("；".join).reset_index()
                .rename(columns={"txt": "issue_description"}).assign(rule_id="S03"))
    return hits[["record_id", "rule_id", "issue_description"]], pairs


# ---------------------------------------------------------------------------
# 第 4 步：S04 跨批次空间偏移
# ---------------------------------------------------------------------------
SHIFT_THRESHOLD_M = 20.0   # 质心移动超过 20 m 视为疑似偏移（项目自定义阈值，见下方阈值分析）


def check_spatial_shift(parcels, validity, earlier_hits):
    """
    问题：同一块地（同一 parcel_id）在 B001 和 B002 中的位置是否异常移动？

    指标：
      - 质心距离：两个版本中心点之间的距离（米）。整体平移会让它变大。
      - IoU（交并比）= 交集面积 / 并集面积，1 表示完全重合。
        边界重测（放大/缩小）时质心几乎不动，IoU 约等于面积比；
        整体平移时面积不变，但 IoU 明显下降。两个指标配合，能区分"挪了位置"和"改了形状"。

    哪些地块不参与判断（否则会把别的问题误报成偏移）：
      - 任一版本缺几何或几何无效；
      - 任一版本已经被 S01–S03 报告了空间问题。比如 B001 版本本身越界了，
        到 B002 被改正，质心当然会"移动"，但那是 B001 的错，不是 B002 的偏移。
    结果按 B002 记录报告（偏移发生在更新批次）。
    """
    ok = validity.set_index("record_id").is_valid
    flagged = set(earlier_hits.record_id)
    g = parcels[parcels.record_id.map(ok).fillna(False) & parcels.parcel_id.notna()]
    # 重复上报的地块每批次取一条（记录号最小的一条）
    g = g.sort_values("record_id").drop_duplicates(["batch_id", "parcel_id"])
    b1 = g[g.batch_id == "B001"].set_index("parcel_id")
    b2 = g[g.batch_id == "B002"].set_index("parcel_id")
    common = b1.index.intersection(b2.index)
    g1, g2 = b1.loc[common].geometry.values, b2.loc[common].geometry.values

    inter = shapely.area(shapely.intersection(g1, g2))
    union = shapely.area(shapely.union(g1, g2))
    comp = pd.DataFrame({
        "parcel_id": common,
        "record_b001": b1.loc[common, "record_id"].values,
        "record_b002": b2.loc[common, "record_id"].values,
        "centroid_shift_m": shapely.distance(shapely.centroid(g1), shapely.centroid(g2)).round(2),
        "iou": (inter / union).round(4),
        "geom_area_change_pct": ((shapely.area(g2) - shapely.area(g1)) / shapely.area(g1) * 100).round(2),
    })
    comp["comparable"] = ~(comp.record_b001.isin(flagged) | comp.record_b002.isin(flagged))

    c = comp[comp.comparable]
    q = c.centroid_shift_m.quantile([0.5, 0.99]).round(2).tolist()
    print(f"[S04] 两批次都有的地块 {len(comp)} 个，其中可比较 {len(c)} 个"
          f"（{(~comp.comparable).sum()} 个因任一版本已有空间问题而排除）")
    print(f"[S04] 质心距离：中位数 {q[0]} m，P99 {q[1]} m；阈值分析 "
          + "，".join(f">{t}m: {(c.centroid_shift_m > t).sum()} 个" for t in (2, 5, 10, 20, 30)))

    bad = c[c.centroid_shift_m > SHIFT_THRESHOLD_M]
    hits = pd.DataFrame({
        "record_id": bad.record_b002,
        "rule_id": "S04",
        "issue_description": ("相对 B001 质心偏移 " + bad.centroid_shift_m.round(1).astype(str) + " m，IoU "
                              + bad.iou.round(2).astype(str) + "，面积变化 "
                              + bad.geom_area_change_pct.round(1).astype(str) + "%"),
    })
    return hits, comp


def main():
    con = connect()
    parcels = read_parcels(con)
    areas = read_areas(con)
    # 后面所有面积（m²）、距离（m）、交集计算都假定是米制投影坐标
    assert_analysis_crs(parcels, "地块图层")
    assert_analysis_crs(areas, "片区图层")
    print(f"读取地块 {len(parcels)} 条，片区 {len(areas)} 个，坐标系 {parcels.crs.name}（EPSG:{parcels.crs.to_epsg()}）")

    build_spatial_layer(parcels, areas)

    hits_s01, validity = check_geometry_validity(parcels)
    write_hits(con, "qc_geometry_validity", validity)

    hits_s02, assignment = check_area_assignment(parcels, areas, validity)
    write_hits(con, "qc_area_assignment", assignment)

    hits_s03, overlap_pairs = check_overlap(parcels, validity)
    write_hits(con, "qc_overlap_pair", overlap_pairs)

    hits_s04, geom_change = check_spatial_shift(parcels, validity, pd.concat([hits_s01, hits_s02, hits_s03]))
    write_hits(con, "qc_parcel_geom_change", geom_change)

    all_hits = pd.concat([hits_s01, hits_s02, hits_s03, hits_s04], ignore_index=True)
    write_hits(con, "qc_spatial_hit", all_hits)
    print(f"空间规则命中合计 {len(all_hits)} 条，已写入 DuckDB 表 qc_spatial_hit")
    con.close()


if __name__ == "__main__":
    main()
