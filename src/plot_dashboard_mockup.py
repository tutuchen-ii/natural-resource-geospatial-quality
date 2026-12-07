#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
看板第 1 页"质量总览"的设计预览图（用 matplotlib 画，不是 Power BI 截图）。
用途：在 Power BI 搭建之前，先确认版面和要讲的结论。
运行：python src/plot_dashboard_mockup.py  ->  dashboard/mockups/page1_overview_mockup.png
"""
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, Patch

from spatial_common import ROOT, connect

sys.stdout.reconfigure(encoding="utf-8")
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False
OUT = ROOT / "dashboard" / "mockups" / "page1_overview_mockup.png"
GRADE_COLOR = {"A": "#2E7D32", "B": "#6BA4D9", "C": "#E8A33D", "D": "#C62828"}
BATCH_COLOR = {"B001": "#9FB7D6", "B002": "#2B5C99"}
INK, MUTED = "#1F2933", "#616E7C"


def main():
    con = connect()
    kpi = con.sql("""
        SELECT f.batch_id, COUNT(*) AS n, AVG((i.record_id IS NOT NULL)::INT) AS issue_rate
        FROM fact_survey_parcel f
        LEFT JOIN (SELECT DISTINCT record_id FROM fact_issue_priority) i USING (record_id)
        GROUP BY 1 ORDER BY 1""").df().set_index("batch_id")
    score = con.sql("""SELECT batch_id, SUM(quality_score * n_records) / SUM(n_records) AS q
                       FROM fact_quality_score GROUP BY 1""").df().set_index("batch_id").q
    high = con.sql("""SELECT COUNT(*) FROM fact_issue_priority
                      WHERE batch_id = 'B002' AND priority_level = 'High'""").fetchall()[0][0]
    areas = con.sql("""SELECT area_id, quality_score, grade FROM fact_area_grade
                       WHERE batch_id = 'B002' ORDER BY quality_score""").df()
    dims = con.sql("""
        SELECT batch_id,
               CASE rule_category WHEN 'COMPLETENESS' THEN '完整性' WHEN 'UNIQUENESS' THEN '唯一性'
                    WHEN 'SPATIAL' THEN '空间' WHEN 'TEMPORAL' THEN '时序' ELSE '有效性' END AS dim,
               COUNT(*) AS n
        FROM fact_quality_issue GROUP BY ALL""").df()
    con.close()

    fig = plt.figure(figsize=(16, 9), facecolor="#F5F7FA")
    fig.text(0.03, 0.95, "自然资源调查数据质量监控  ·  质量总览", fontsize=20, color=INK, fontweight="bold")
    fig.text(0.03, 0.915, "批次：B002 更新调查    片区：全部    小组：全部", fontsize=11, color=MUTED)
    fig.text(0.97, 0.95, "设计预览（非 Power BI 截图）", fontsize=10, color=MUTED, ha="right")

    # KPI 卡片
    cards = [("调查记录数", f"{kpi.n['B002']:,}", f"B001：{kpi.n['B001']:,}"),
             ("综合质量得分", f"{score['B002']:.1f}", f"较 B001 {score['B002'] - score['B001']:+.1f}"),
             ("问题记录率", f"{100 * kpi.issue_rate['B002']:.1f}%", f"B001：{100 * kpi.issue_rate['B001']:.1f}%"),
             ("High 优先级问题", f"{high}", "需优先复核")]
    for k, (title, value, sub) in enumerate(cards):
        x = 0.03 + k * 0.2375
        ax = fig.add_axes([x, 0.74, 0.22, 0.15])
        ax.set_axis_off()
        ax.add_patch(FancyBboxPatch((0, 0), 1, 1, boxstyle="round,pad=0,rounding_size=0.06",
                                    fc="white", ec="#E4E7EB", transform=ax.transAxes))
        ax.text(0.07, 0.75, title, fontsize=12, color=MUTED, transform=ax.transAxes)
        ax.text(0.07, 0.30, value, fontsize=30, color=INK, fontweight="bold", transform=ax.transAxes)
        ax.text(0.93, 0.12, sub, fontsize=10, color=MUTED, ha="right", transform=ax.transAxes)

    # 片区得分条形图（按等级着色）
    ax = fig.add_axes([0.07, 0.12, 0.40, 0.55], facecolor="white")
    ax.barh(areas.area_id, areas.quality_score, color=[GRADE_COLOR[g] for g in areas.grade], height=0.7)
    for y, (v, g) in enumerate(zip(areas.quality_score, areas.grade)):
        ax.text(v + 0.8, y, f"{v:.1f}  {g}", va="center", fontsize=9, color=INK)
    for t in (70, 80, 90):
        ax.axvline(t, color="#CBD2D9", linewidth=0.8, linestyle="--")
    ax.set_xlim(0, 100)
    ax.set_title("各片区综合得分与等级（B002）", fontsize=13, color=INK, loc="left")
    ax.legend(handles=[Patch(fc=c, label=f"{g} 级") for g, c in GRADE_COLOR.items()],
              loc="lower right", bbox_to_anchor=(1.0, 1.0), frameon=False, ncol=4, fontsize=9)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)

    # 各维度问题数：两批对比
    ax = fig.add_axes([0.55, 0.12, 0.42, 0.55], facecolor="white")
    order = ["完整性", "唯一性", "有效性", "空间", "时序"]
    piv = dims.pivot(index="dim", columns="batch_id", values="n").reindex(order).fillna(0)
    w = 0.38
    for i, b in enumerate(["B001", "B002"]):
        xs = [j + (i - 0.5) * w for j in range(len(order))]
        ax.bar(xs, piv[b], width=w - 0.03, color=BATCH_COLOR[b], label=b)
        for xx, v, d in zip(xs, piv[b], order):
            label = "不适用" if (b == "B001" and d == "时序") else f"{v:.0f}"  # B001 是第一批，没有可比较的上一版
            ax.text(xx, v + 2, label, ha="center", fontsize=9, color=MUTED if label == "不适用" else INK)
    ax.set_xticks(range(len(order)), order)
    ax.set_title("各质量维度问题数：两批次对比", fontsize=13, color=INK, loc="left")
    ax.legend(frameon=False)
    ax.grid(axis="y", color="#E4E7EB")
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)

    fig.text(0.03, 0.035,
             f"结论：B002 问题记录率 {100 * kpi.issue_rate['B002']:.1f}%，高于 B001 的 {100 * kpi.issue_rate['B001']:.1f}%；"
             "新增的空间偏移和面积突变两类问题只能通过两批比较发现。A007、A009、A010 为 D 级，需重点整改。",
             fontsize=11, color=INK)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT, dpi=130)
    print(f"已保存 {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
