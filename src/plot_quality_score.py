#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第四阶段第 2 步配图：B002 各片区五维得分热力图 + 权重敏感性排名图。
前置：sql/09_quality_score.sql
运行：python src/plot_quality_score.py
"""
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from spatial_common import FIG_DIR, connect

sys.stdout.reconfigure(encoding="utf-8")
plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

DIMS = [("score_c", "完整性 C\n(0.20)"), ("score_u", "唯一性 U\n(0.15)"), ("score_v", "有效性 V\n(0.20)"),
        ("score_s", "空间 S\n(0.30)"), ("score_t", "时序 T\n(0.15)"), ("quality_score", "综合得分 Q")]


def heatmap(df):
    df = df.sort_values("quality_rank")
    vals = df[[c for c, _ in DIMS]].to_numpy(float)
    fig, ax = plt.subplots(figsize=(9, 6.5))
    im = ax.imshow(vals, cmap="Blues", vmin=30, vmax=100, aspect="auto")
    for i in range(vals.shape[0]):
        for j in range(vals.shape[1]):
            v = vals[i, j]
            ax.text(j, i, f"{v:.0f}", ha="center", va="center", fontsize=10,
                    color="white" if v >= 75 else "#1A1A1A", fontweight="bold" if j == len(DIMS) - 1 else None)
    ax.axvline(len(DIMS) - 1.5, color="white", linewidth=4)  # 把综合得分和五个维度分开
    ax.set_xticks(range(len(DIMS)), [n for _, n in DIMS])
    ax.set_yticks(range(len(df)), [f"第{r}名  {a}" for r, a in zip(df.quality_rank, df.area_id)])
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title("B002 各片区数据质量得分（扣分制：问题率每 1% 扣 10 分）", fontsize=13)
    fig.colorbar(im, ax=ax, shrink=0.7, label="得分")
    fig.savefig(FIG_DIR / "phase4_quality_score_heatmap.png", dpi=150, bbox_inches="tight")
    plt.close(fig)


def sensitivity(sens, base_order):
    schemes = ["基准权重", "等权重", "去掉完整性", "去掉唯一性", "去掉有效性", "去掉空间", "去掉时序",
               "扣分系数 5", "扣分系数 20"]
    piv = sens.pivot(index="area_id", columns="scheme", values="rank").loc[base_order, schemes]
    fig, ax = plt.subplots(figsize=(10, 6))
    vals = piv.to_numpy(float)
    ax.imshow(np.abs(vals - vals[:, [0]]), cmap="Oranges", vmin=0, vmax=4, aspect="auto")
    for i in range(vals.shape[0]):
        for j in range(vals.shape[1]):
            ax.text(j, i, f"{vals[i, j]:.0f}", ha="center", va="center", fontsize=10, color="#1A1A1A")
    ax.set_xticks(range(len(schemes)), schemes, rotation=30, ha="right")
    ax.set_yticks(range(len(piv)), piv.index)
    ax.tick_params(length=0)
    for s in ax.spines.values():
        s.set_visible(False)
    ax.set_title("换一套权重后各片区的排名（颜色越深 = 与基准排名相差越多）", fontsize=12)
    fig.savefig(FIG_DIR / "phase4_weight_sensitivity.png", dpi=150, bbox_inches="tight")
    plt.close(fig)


def main():
    con = connect()
    score = con.sql("SELECT * FROM fact_quality_score WHERE batch_id = 'B002'").df()
    sens = con.sql("SELECT * FROM qc_score_sensitivity").df()
    con.close()
    FIG_DIR.mkdir(parents=True, exist_ok=True)
    heatmap(score)
    sensitivity(sens, score.sort_values("quality_rank").area_id.tolist())
    print("图已保存到 reports/figures/phase4_*.png")


if __name__ == "__main__":
    main()
