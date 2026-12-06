#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第一阶段预览图：看一眼模拟数据"长什么样"。
左图：B001 地块按土地类别着色；右图：B002 中植入异常的位置（读取了 ground_truth，仅用于展示设计）。
运行：python src/plot_preview.py   ->  reports/figures/phase1_overview.png
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib.collections import PolyCollection
from matplotlib.patches import Patch

from verify_generated_data import ALIAS, GT, RAW, parse_wkt

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
OUT = Path(__file__).resolve().parents[1] / "reports" / "figures" / "phase1_overview.png"

LT_COLORS = {"L01": "#E8D36B", "L02": "#B5D96B", "L03": "#2E7D32", "L04": "#8BC34A", "L05": "#4DB6AC",
             "L06": "#42A5F5", "L07": "#E57373", "L08": "#8D6E63", "L09": "#9E9E9E"}
ISSUE_COLORS = {"OUTSIDE_BOUNDARY": "#D32F2F", "OVERLAP": "#7B1FA2", "GEOMETRY_INVALID": "#F57C00",
                "SPATIAL_SHIFT": "#1976D2", "VERSION_AREA_JUMP": "#00897B", "AREA_MISMATCH": "#C0CA33",
                "其他属性类异常": "#424242"}


def draw_areas(ax, bnd):
    for r in bnd.itertuples():
        g = parse_wkt(r.geom_wkt)
        ax.add_collection(PolyCollection([g], facecolors="none", edgecolors="black", linewidths=1.2))
        cx, cy = g.mean(0)
        ax.text(cx, cy, r.area_id, ha="center", va="center", fontsize=9, fontweight="bold",
                bbox=dict(fc="white", ec="none", alpha=0.7, pad=1))
    ax.set_aspect("equal")
    ax.autoscale_view()
    ax.set_xticks([])
    ax.set_yticks([])


def main():
    lt = pd.read_csv(RAW / "dim_land_type.csv", dtype=str).set_index("land_type_code").land_type_name
    bnd = pd.read_csv(RAW / "area_boundary.csv", dtype=str)
    labels = pd.read_csv(GT / "record_labels.csv", dtype=str)
    b1 = pd.read_csv(RAW / "survey_parcel_B001.csv", dtype=str, keep_default_na=False, na_values=[""])
    b2 = pd.read_csv(RAW / "survey_parcel_B002.csv", dtype=str, keep_default_na=False, na_values=[""])
    b2 = b2.merge(labels[["record_id", "planted_issue"]], on="record_id")

    fig, axes = plt.subplots(1, 2, figsize=(18, 8.5))
    ax = axes[0]
    d = b1[b1.geom_wkt.notna()].assign(code=lambda x: x.land_type_code.map(ALIAS))
    d = d[d.code.notna()]
    ax.add_collection(PolyCollection(d.geom_wkt.map(parse_wkt).tolist(),
                                     facecolors=d.code.map(LT_COLORS).tolist(), edgecolors="none"))
    draw_areas(ax, bnd)
    ax.legend(handles=[Patch(color=c, label=f"{k} {lt[k]}") for k, c in LT_COLORS.items()],
              loc="upper left", bbox_to_anchor=(1.0, 1.0), fontsize=9, frameon=False)
    ax.set_title("B001 基准批次：地块按土地类别着色（模拟数据）", fontsize=13)

    ax = axes[1]
    d = b2[b2.geom_wkt.notna()]
    ax.add_collection(PolyCollection(d[d.planted_issue == "NONE"].geom_wkt.map(parse_wkt).tolist(),
                                     facecolors="#E0E0E0", edgecolors="none"))
    bad = d[d.planted_issue != "NONE"].copy()
    bad["grp"] = bad.planted_issue.where(bad.planted_issue.isin(ISSUE_COLORS), "其他属性类异常")
    ax.add_collection(PolyCollection(bad.geom_wkt.map(parse_wkt).tolist(),
                                     facecolors=bad.grp.map(ISSUE_COLORS).tolist(), edgecolors="none"))
    draw_areas(ax, bnd)
    counts = bad.grp.value_counts()
    ax.legend(handles=[Patch(color=c, label=f"{k}（{counts.get(k, 0)}）") for k, c in ISSUE_COLORS.items()],
              loc="upper left", bbox_to_anchor=(1.0, 1.0), fontsize=9, frameon=False)
    ax.set_title("B002 更新批次：植入异常的位置（来自 ground_truth，仅用于展示设计）", fontsize=13)

    fig.suptitle("多区域自然资源调查模拟数据 · 第一阶段预览（全部为模拟数据，坐标为虚构局部平面坐标）", fontsize=14)
    fig.tight_layout()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, dpi=150)
    print(f"saved {OUT}")


if __name__ == "__main__":
    main()
