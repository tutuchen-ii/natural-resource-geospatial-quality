#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第三阶段第 5 步：片区空间质量分析 + 地图。
前置：src/run_pipeline.py 已运行（需要 fact_quality_issue、qc_area_assignment 等表）。
运行：python src/spatial_analysis.py

输出：
- DuckDB 表 stat_area_spatial_quality（批次 × 片区）及 data/processed/stat_area_spatial_quality.csv
- reports/figures/phase3_land_type_map.png      B002 地类分布图
- reports/figures/phase3_spatial_issue_map.png  两批次空间异常位置图
- reports/figures/phase3_area_spatial_rate.png  各片区空间问题率

口径说明（分母很重要）：
- 片区归属：优先用上报的 area_id；缺失时用 S02 按图形推断的片区（located_area_id）。
- 空间问题率 = 命中任一空间规则（S01–S04）的记录数 / 该片区有几何图形的记录数。
  一条记录命中多条规则只算一次，所以各规则命中数相加会大于"问题记录数"。
"""
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.patches import Patch

from spatial_common import FIG_DIR, ROOT, assert_analysis_crs, connect, read_areas, read_parcels

sys.stdout.reconfigure(encoding="utf-8")
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

LT_COLORS = {"L01": "#E8D36B", "L02": "#B5D96B", "L03": "#2E7D32", "L04": "#8BC34A", "L05": "#4DB6AC",
             "L06": "#42A5F5", "L07": "#E57373", "L08": "#8D6E63", "L09": "#9E9E9E"}
RULE_STYLE = {  # 规则 -> (颜色, 中文名)
    "S01": ("#F57C00", "S01 几何无效"),
    "S02": ("#D32F2F", "S02 区域归属异常"),
    "S03": ("#7B1FA2", "S03 地块重叠"),
    "S04": ("#1976D2", "S04 跨批次偏移"),
}


def build_stats(con):
    con.execute("""
    CREATE OR REPLACE TABLE stat_area_spatial_quality AS
    WITH rec AS (
        SELECT f.record_id, f.batch_id,
               COALESCE(f.area_id, aa.located_area_id, '(未知片区)') AS area_id,
               v.has_geom, v.is_valid
        FROM fact_survey_parcel f
        LEFT JOIN qc_area_assignment aa USING (record_id)
        LEFT JOIN qc_geometry_validity v USING (record_id)
    ),
    hit AS (
        SELECT record_id,
               MAX(rule_id = 'S01')::INT AS s01, MAX(rule_id = 'S02')::INT AS s02,
               MAX(rule_id = 'S03')::INT AS s03, MAX(rule_id = 'S04')::INT AS s04
        FROM fact_quality_issue WHERE rule_category = 'SPATIAL'  -- 只取空间规则
        GROUP BY record_id
    )
    SELECT r.batch_id, r.area_id, a.area_name, a.area_profile,
           COUNT(*)                                       AS n_records,
           SUM(r.has_geom::INT)::INT                      AS n_with_geom,
           SUM(COALESCE(h.s01, 0))::INT                      AS s01_invalid,
           SUM(COALESCE(h.s02, 0))::INT                      AS s02_area_assign,
           SUM(COALESCE(h.s03, 0))::INT                      AS s03_overlap,
           SUM(COALESCE(h.s04, 0))::INT                      AS s04_shift,
           COUNT(h.record_id)                             AS n_spatial_issue_records,
           ROUND(100 * COUNT(h.record_id) / SUM(r.has_geom::INT), 2) AS spatial_issue_rate_pct,
           ROUND(100 - 100 * COUNT(h.record_id) / SUM(r.has_geom::INT), 2) AS spatial_valid_rate_pct
    FROM rec r
    LEFT JOIN hit h USING (record_id)
    LEFT JOIN dim_area a USING (area_id)
    GROUP BY ALL
    ORDER BY r.batch_id, r.area_id
    """)
    out = ROOT / "data" / "processed" / "stat_area_spatial_quality.csv"
    con.execute(f"COPY stat_area_spatial_quality TO '{out.as_posix()}' (HEADER)")
    return con.sql("SELECT * FROM stat_area_spatial_quality").df()


def draw_areas(ax, areas, label=True):
    areas.boundary.plot(ax=ax, color="black", linewidth=1.0)
    if label:
        for r in areas.itertuples():
            p = r.geometry.representative_point()
            ax.text(p.x, p.y, r.area_id, ha="center", va="center", fontsize=8,
                    fontweight="bold", bbox=dict(fc="white", ec="none", alpha=0.75, pad=1))
    ax.set_aspect("equal")
    ax.set_axis_off()


def land_type_map(parcels, areas, names):
    b2 = parcels[(parcels.batch_id == "B002") & parcels.geometry.notna()]
    fig, ax = plt.subplots(figsize=(11, 9))
    for code, color in LT_COLORS.items():
        sub = b2[b2.land_type_code == code]
        if len(sub):
            sub.plot(ax=ax, color=color, edgecolor="white", linewidth=0.15)
    other = b2[~b2.land_type_code.isin(LT_COLORS.keys())]
    if len(other):
        other.plot(ax=ax, color="#FFFFFF", edgecolor="#555555", linewidth=0.3, hatch="///")
    draw_areas(ax, areas)
    handles = [Patch(fc=c, label=f"{k} {names[k]}") for k, c in LT_COLORS.items()]
    handles.append(Patch(fc="white", ec="#555555", hatch="///", label="地类编码缺失/无法映射"))
    ax.legend(handles=handles, loc="center left", bbox_to_anchor=(1.0, 0.5), frameon=False, title="土地类别")
    ax.set_title("B002 批次地块土地类别分布（黑框为片区边界）", fontsize=13)
    fig.savefig(FIG_DIR / "phase3_land_type_map.png", dpi=150, bbox_inches="tight")
    plt.close(fig)


def issue_map(parcels, areas, hits):
    fig, axes = plt.subplots(1, 2, figsize=(18, 8.5))
    # 两张图用同一显示范围：片区边界 + 所有异常地块（越界的地块可能离片区很远）
    hit_geom = parcels[parcels.record_id.isin(hits.record_id) & parcels.geometry.notna()]
    hb, ab = hit_geom.total_bounds, areas.total_bounds  # 用外包框，几何无效的图形也能算
    x0, y0 = min(hb[0], ab[0]), min(hb[1], ab[1])
    x1, y1 = max(hb[2], ab[2]), max(hb[3], ab[3])
    pad = 0.03 * max(x1 - x0, y1 - y0)
    for ax, batch in zip(axes, ["B001", "B002"]):
        p = parcels[(parcels.batch_id == batch) & parcels.geometry.notna()]
        p.plot(ax=ax, color="#E6E6E6", edgecolor="white", linewidth=0.1)
        draw_areas(ax, areas)
        bh = hits[hits.batch_id == batch]
        for rule, (color, _) in RULE_STYLE.items():
            ids = bh.loc[bh.rule_id == rule, "record_id"]
            sub = p[p.record_id.isin(ids)]
            if len(sub):
                sub.plot(ax=ax, color=color, edgecolor=color, linewidth=1.2, alpha=0.85)
                c = sub.geometry.envelope.centroid  # 用外包框中心标位置（几何无效的"蝴蝶结"质心会算偏）
                ax.scatter(c.x, c.y, s=90, facecolors="none", edgecolors=color, linewidths=1.5)
        ax.set_xlim(x0 - pad, x1 + pad)
        ax.set_ylim(y0 - pad, y1 + pad)
        counts = bh.groupby("rule_id").record_id.nunique()
        ax.set_title(f"{batch}：空间异常位置（" +
                     "，".join(f"{r} {counts.get(r, 0)}" for r in RULE_STYLE) + "）", fontsize=12)
    handles = [Line2D([], [], marker="o", ls="", mfc="none", mec=c, mew=1.5, ms=10, label=n)
               for c, n in RULE_STYLE.values()]
    fig.legend(handles=handles, loc="lower center", ncol=4, frameon=False, fontsize=11)
    fig.suptitle("空间质检结果：异常地块分布（S04 只在 B002 上标记）", fontsize=14)
    fig.savefig(FIG_DIR / "phase3_spatial_issue_map.png", dpi=150, bbox_inches="tight")
    plt.close(fig)


def rate_chart(stats):
    s = stats[stats.area_id != "(未知片区)"].copy()
    piv = s.pivot(index="area_id", columns="batch_id", values="spatial_issue_rate_pct")
    names = s.drop_duplicates("area_id").set_index("area_id").area_name
    piv = piv.sort_values("B002", ascending=True)
    fig, ax = plt.subplots(figsize=(10, 6.5))
    y = range(len(piv))
    h = 0.38
    colors = {"B001": "#9FB7D6", "B002": "#2B5C99"}
    for i, b in enumerate(["B001", "B002"]):
        vals = piv[b].values
        ax.barh([v + (i - 0.5) * h for v in y], vals, height=h - 0.04, color=colors[b], label=b)
        for yy, v in zip(y, vals):
            ax.text(v + 0.03, yy + (i - 0.5) * h, f"{v:.2f}%", va="center", fontsize=8, color="#333333")
    ax.set_yticks(list(y))
    ax.set_yticklabels([f"{a}  {names[a]}" for a in piv.index])
    ax.set_xlabel("空间问题率（%）= 命中任一空间规则的记录 / 有图形的记录")
    ax.set_title("各片区空间问题率（按 B002 由高到低排列）", fontsize=13)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    ax.grid(axis="x", color="#E5E5E5", linewidth=0.8)
    ax.set_axisbelow(True)
    ax.legend(frameon=False, loc="lower right")
    fig.savefig(FIG_DIR / "phase3_area_spatial_rate.png", dpi=150, bbox_inches="tight")
    plt.close(fig)


def main():
    con = connect()
    stats = build_stats(con)
    names = dict(con.sql("SELECT land_type_code, land_type_name FROM dim_land_type").fetchall())
    hits = con.sql("""SELECT record_id, batch_id, rule_id FROM fact_quality_issue
                      WHERE rule_category = 'SPATIAL'""").df()
    parcels = read_parcels(con)
    areas = read_areas(con)
    con.close()
    assert_analysis_crs(parcels, "地块图层")
    assert_analysis_crs(areas, "片区图层")

    FIG_DIR.mkdir(parents=True, exist_ok=True)
    land_type_map(parcels, areas, names)
    issue_map(parcels, areas, hits)
    rate_chart(stats)

    cols = ["batch_id", "area_id", "area_name", "n_with_geom", "s01_invalid", "s02_area_assign",
            "s03_overlap", "s04_shift", "n_spatial_issue_records", "spatial_issue_rate_pct"]
    print(stats[cols].to_string(index=False))
    tot = stats.groupby("batch_id")[["n_with_geom", "n_spatial_issue_records"]].sum()
    tot["rate_pct"] = (100 * tot.n_spatial_issue_records / tot.n_with_geom).round(2)
    print("\n批次合计：\n" + tot.to_string())
    print("\n图已保存到 reports/figures/phase3_*.png")


if __name__ == "__main__":
    main()
