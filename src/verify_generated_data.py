#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第一阶段核对脚本：独立地重新读取 CSV，检查生成的数据是否"符合设计"。

注意它和后面的"质量检测"不是一回事：
  - 这里会读取 ground_truth，目的是确认"我们植入的东西确实长成了设计的样子"；
  - 第二、三阶段的检测规则**不允许**读取 ground_truth，只能看原始数据。

只依赖 numpy / pandas，几何计算用手写的小函数（第三阶段再换成 Shapely）。
运行：python src/verify_generated_data.py
"""
from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
RAW, GT = ROOT / "data" / "raw", ROOT / "data" / "ground_truth"
REPORT = ROOT / "reports" / "phase1_data_check.md"

# 临时的编码映射，仅用于核对（第二阶段会把它正式做成映射表 + SQL）
LT = pd.read_csv(RAW / "dim_land_type.csv", dtype=str)
ALIAS = {c: c for c in LT.land_type_code}
ALIAS.update({c[1:]: c for c in LT.land_type_code})                       # "01" -> L01
ALIAS.update(dict(zip(LT.land_type_name, LT.land_type_code)))             # 中文名
ALIAS.update({"Cultivated Land": "L01", "Farmland": "L01", "Orchard": "L02", "Forest": "L03", "Grassland": "L04",
              "Wetland": "L05", "Water": "L06", "Residential": "L07", "Industrial": "L08",
              "Transport & Other Construction": "L09"})


# ---------------- 几何小工具 ----------------
def parse_wkt(s):
    if not isinstance(s, str):
        return None
    body = s[s.index("((") + 2: s.rindex("))")]
    pts = np.array([[float(v) for v in p.split()] for p in body.split(",")])
    return pts[:-1]  # 去掉闭合点


def signed_area(c):
    x, y = c[:, 0], c[:, 1]
    return 0.5 * (np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def centroid(c):
    x, y = c[:, 0], c[:, 1]
    xs, ys = np.roll(x, -1), np.roll(y, -1)
    cr = x * ys - xs * y
    a = cr.sum() / 2
    return np.array([((x + xs) * cr).sum() / (6 * a), ((y + ys) * cr).sum() / (6 * a)])


def _seg_cross(p1, p2, p3, p4):
    d = lambda a, b, c: (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    return d(p1, p2, p3) * d(p1, p2, p4) < 0 and d(p3, p4, p1) * d(p3, p4, p2) < 0


def self_intersects(c):
    n = len(c)
    for i in range(n):
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue
            if _seg_cross(c[i], c[(i + 1) % n], c[j], c[(j + 1) % n]):
                return True
    return False


def ccw(c):
    return c if signed_area(c) > 0 else c[::-1]


def convex_intersection_area(a, b):
    """Sutherland–Hodgman：两个凸多边形的交集面积。"""
    out = list(ccw(a))
    clip = ccw(b)
    for i in range(len(clip)):
        e0, e1 = clip[i], clip[(i + 1) % len(clip)]
        inside = lambda p: (e1[0] - e0[0]) * (p[1] - e0[1]) - (e1[1] - e0[1]) * (p[0] - e0[0]) >= 0
        inp, out = out, []
        if not inp:
            break
        for k in range(len(inp)):
            cur, prev = inp[k], inp[k - 1]
            if inside(cur):
                if not inside(prev):
                    out.append(_line_x(prev, cur, e0, e1))
                out.append(cur)
            elif inside(prev):
                out.append(_line_x(prev, cur, e0, e1))
    return abs(signed_area(np.array(out))) if len(out) >= 3 else 0.0


def _line_x(p, q, a, b):
    d1, d2 = q - p, b - a
    t = ((a[0] - p[0]) * d2[1] - (a[1] - p[1]) * d2[0]) / (d1[0] * d2[1] - d1[1] * d2[0])
    return p + t * d1


def within_box(c, box):
    return c[:, 0].min() >= box[0] and c[:, 1].min() >= box[1] and c[:, 0].max() <= box[2] and c[:, 1].max() <= box[3]


def find_overlaps(df):
    """同批次内，按 250 m 网格分桶后两两计算交集面积（不同 parcel_id 之间）。"""
    buckets = defaultdict(list)
    for i, c in df["g"].items():
        if c is None or self_intersects(c):
            continue
        x0, y0, x1, y1 = c[:, 0].min(), c[:, 1].min(), c[:, 0].max(), c[:, 1].max()
        for bx in range(int(x0 // 250), int(x1 // 250) + 1):
            for by in range(int(y0 // 250), int(y1 // 250) + 1):
                buckets[(bx, by)].append(i)
    pairs = {}
    for ids in buckets.values():
        for m in range(len(ids)):
            for n in range(m + 1, len(ids)):
                i, j = sorted((ids[m], ids[n]))
                if (i, j) in pairs or df.at[i, "parcel_id"] == df.at[j, "parcel_id"]:
                    continue
                pairs[(i, j)] = convex_intersection_area(df.at[i, "g"], df.at[j, "g"])
    return {k: v for k, v in pairs.items() if v > 0.01}


def md(df):
    """DataFrame -> Markdown 表格（避免额外依赖 tabulate）。"""
    df = df.reset_index()
    out = ["| " + " | ".join(map(str, df.columns)) + " |", "|" + "---|" * len(df.columns)]
    out += ["| " + " | ".join(map(str, r)) + " |" for r in df.itertuples(index=False)]
    return "\n".join(out)


# ---------------- 主流程 ----------------
def main():
    lines, ok_all = [], True

    def check(name, ok, info=""):
        nonlocal ok_all
        ok_all &= bool(ok)
        lines.append(f"| {'✅' if ok else '❌'} | {name} | {info} |")

    labels = pd.read_csv(GT / "record_labels.csv", dtype=str)
    changes = pd.read_csv(GT / "true_changes.csv", dtype=str)
    areas = pd.read_csv(RAW / "area_boundary.csv", dtype=str)
    batches = pd.read_csv(RAW / "dim_survey_batch.csv", dtype=str).set_index("batch_id")
    abox = {r.area_id: tuple(np.r_[parse_wkt(r.geom_wkt).min(0), parse_wkt(r.geom_wkt).max(0)]) for r in areas.itertuples()}

    data = {}
    for b in ("B001", "B002"):
        df = pd.read_csv(RAW / f"survey_parcel_{b}.csv", dtype=str, keep_default_na=False, na_values=[""])
        df = df.merge(labels[["record_id", "true_area_id", "planted_issue", "detail"]], on="record_id", how="left")
        df["g"] = df["geom_wkt"].map(parse_wkt)
        df["code_std"] = df["land_type_code"].map(ALIAS)
        area = pd.to_numeric(df["reported_area"])
        df["area_ha"] = np.where(df["area_unit"] == "mu", area / 15, area)
        df["geom_ha"] = df["g"].map(lambda c: abs(signed_area(c)) / 1e4 if c is not None else np.nan)
        df["diff_rate"] = (df["area_ha"] - df["geom_ha"]).abs() / df["geom_ha"]
        data[b] = df

    lines += ["# 第一阶段数据核对报告（模拟数据）", "",
              "> 由 `src/verify_generated_data.py` 自动生成。核对脚本可以读取 ground_truth，"
              "目的是确认植入的异常和真实变化符合设计；后续检测规则不得读取 ground_truth。", "",
              "## 1. 规模与结构", ""]
    for b, df in data.items():
        lines.append(f"- **{b}**：{len(df)} 条记录，{df.parcel_id.nunique()} 个不同 parcel_id，"
                     f"植入异常记录 {(df.planted_issue != 'NONE').sum()} 条"
                     f"（{(df.planted_issue != 'NONE').mean():.1%}）")
    lines += ["", "| 结果 | 检查项 | 说明 |", "|---|---|---|"]

    b1, b2 = data["B001"], data["B002"]
    for b, df in data.items():
        check(f"{b} 记录数在 3,000–5,000 之间", 3000 <= len(df) <= 5000, f"{len(df)} 条")
        combo = df.groupby(["true_area_id", "code_std"]).size()
        check(f"{b} 覆盖全部 99 个区域-类别组合", len(combo) == 99 and combo.min() >= 3,
              f"{len(combo)} 个组合，最少 {combo.min()} 个地块")
        check(f"{b} 所有原始编码都能映射（INVALID_CODE 除外）",
              df.loc[df.code_std.isna() & df.land_type_code.notna(), "planted_issue"].eq("INVALID_CODE").all(),
              "写法包括 L01 / 01 / 中文名 / 英文名")

    # ---------- 2. 正常记录必须"干净" ----------
    for b, df in data.items():
        clean = df[df.planted_issue == "NONE"]
        geo_ok = clean.g.map(lambda c: c is not None and not self_intersects(c)).all()
        check(f"{b} 正常记录几何全部有效", geo_ok)
        inside = clean.apply(lambda r: within_box(r.g, abox[r.true_area_id]), axis=1).all()
        check(f"{b} 正常记录全部位于所属片区内", inside)
        check(f"{b} 正常记录面积差异率 < 10%", clean.diff_rate.max() < 0.10, f"最大 {clean.diff_rate.max():.2%}")
        check(f"{b} 正常记录无缺失字段",
              clean[["parcel_id", "area_id", "land_type_code", "survey_date", "reported_area", "geom_wkt"]].notna().all().all())
        check(f"{b} 正常记录同批次 parcel_id 唯一", not clean.parcel_id.duplicated().any())

    # ---------- 3. 重叠：只能出现在植入的 OVERLAP 对之间 ----------
    for b, df in data.items():
        ov = find_overlaps(df)
        involved = {i for pair in ov for i in pair}
        issues_in = df.loc[sorted(involved), "planted_issue"].value_counts().to_dict()
        planted = df.index[df.planted_issue == "OVERLAP"]
        check(f"{b} 所有发生重叠的地块都是植入的 OVERLAP", set(issues_in) <= {"OVERLAP"}, f"涉及记录：{issues_in}")
        check(f"{b} 植入的 OVERLAP 全部真的重叠", set(planted) <= involved,
              f"{len(ov)} 对，交叠面积 {min(ov.values()):.0f}–{max(ov.values()):.0f} m²" if ov else "")

    # ---------- 4. 逐类核对植入异常 ----------
    imp = {b: pd.Timestamp(batches.at[b, "import_date"]) for b in data}
    for b, df in data.items():
        g = lambda t: df[df.planted_issue == t]
        check(f"{b} GEOMETRY_INVALID 全部自相交", g("GEOMETRY_INVALID").g.map(self_intersects).all(),
              f"{len(g('GEOMETRY_INVALID'))} 条")
        ob = g("OUTSIDE_BOUNDARY")
        check(f"{b} OUTSIDE_BOUNDARY 全部不完全位于所属片区内",
              (~ob.apply(lambda r: within_box(r.g, abox[r.true_area_id]), axis=1)).all(), f"{len(ob)} 条")
        am = g("AREA_MISMATCH")
        check(f"{b} AREA_MISMATCH 差异率全部 > 10%", (am.diff_rate > 0.10).all(),
              f"{am.diff_rate.min():.0%} – {am.diff_rate.max():.0%}")
        ia = g("INVALID_AREA")
        check(f"{b} INVALID_AREA 全部 ≤ 0", (pd.to_numeric(ia.reported_area) <= 0).all(), f"{len(ia)} 条")
        ic = g("INVALID_CODE")
        check(f"{b} INVALID_CODE 全部无法映射", ic.code_std.isna().all(), ", ".join(sorted(ic.land_type_code.unique())))
        idt = pd.to_datetime(g("INVALID_DATE").survey_date)
        check(f"{b} INVALID_DATE 全部晚于导入日期或为 1900 年", ((idt > imp[b]) | (idt.dt.year == 1900)).all())
        mf = g("MISSING_FIELD")
        cols = ["parcel_id", "area_id", "land_type_code", "survey_date", "reported_area", "geom_wkt"]
        check(f"{b} MISSING_FIELD 每条都恰好缺 1 个必填字段", (mf[cols].isna().sum(axis=1) == 1).all(),
              str(mf[cols].isna().sum()[lambda s: s > 0].to_dict()))
        dup = g("DUPLICATE_ID")
        check(f"{b} DUPLICATE_ID 都成组出现", (dup.groupby("parcel_id").size() >= 2).all(),
              f"{dup.parcel_id.nunique()} 组 / {len(dup)} 条")

    # ---------- 5. 跨批次：真实变化 vs 植入的版本异常 ----------
    key = lambda df: df[df.parcel_id.notna() & (df.planted_issue == "NONE") | df.planted_issue.isin(
        ["SPATIAL_SHIFT", "VERSION_AREA_JUMP"])].drop_duplicates("parcel_id").set_index("parcel_id")
    k1, k2 = key(b1), key(b2)
    common = k1.index.intersection(k2.index)
    shift = pd.Series({p: float(np.linalg.norm(centroid(k2.at[p, "g"]) - centroid(k1.at[p, "g"]))) for p in common})
    ch = changes.set_index("parcel_id").change_type
    status = k2.loc[common, "planted_issue"].where(k2.loc[common, "planted_issue"] != "NONE",
                                                   ch.reindex(common).fillna("UNCHANGED"))
    ss = shift[status == "SPATIAL_SHIFT"]
    normal = shift[status.isin(["UNCHANGED", "LAND_TYPE_CHANGE", "BOUNDARY_REMEASURE"])]
    check("SPATIAL_SHIFT 质心偏移全部 ≥ 25 m", (ss >= 25).all(), f"{ss.min():.1f} – {ss.max():.1f} m")
    check("非偏移地块质心偏移全部 < 2 m", (normal < 2).all(), f"最大 {normal.max():.2f} m")
    rate = (k2.loc[common, "area_ha"] - k1.loc[common, "area_ha"]) / k1.loc[common, "area_ha"]
    vj = rate[status == "VERSION_AREA_JUMP"].abs()
    check("VERSION_AREA_JUMP 面积变化率全部 ≥ 40%", (vj >= 0.4).all(), f"{vj.min():.0%} – {vj.max():.0%}")
    rm = rate[status == "BOUNDARY_REMEASURE"].abs()
    un = rate[status == "UNCHANGED"].abs()

    lines += ["", "## 2. 植入异常分布", "",
              labels[labels.planted_issue != "NONE"].groupby(["planted_issue", "batch_id"]).size()
              .unstack(fill_value=0).pipe(md), "",
              "按外业小组的植入异常比例（小组质量差异是生成参数，分析阶段要靠数据去发现）：", "",
              (labels.assign(bad=labels.planted_issue != "NONE").groupby(["source_team", "batch_id"]).bad.mean()
               .unstack().map(lambda v: f"{v:.1%}")).pipe(md), "",
              "## 3. 两批次之间的真实变化（不是错误）", "",
              changes.change_type.value_counts().rename("地块数").to_frame().pipe(md), "",
              "## 4. 提醒后续阶段注意的几个“陷阱”（这是故意设计的）", "",
              f"- 正常未变化地块的面积变化率最大 {un.max():.1%}；而**真实的边界重测**变化率在 "
              f"{rm.min():.0%}–{rm.max():.0%}。如果版本规则阈值设为 5%，这些真实变化都会被当成疑似异常——"
              "这正是“变化大 ≠ 错误”。",
              f"- B002 中小组 T04 用“亩”上报面积（{(b2.area_unit == 'mu').sum()} 条）。"
              "不先统一单位就做面积一致性检查，会产生大量误报。",
              "- B001 中 T05 写中文类别名、T06 写成 `01`；B002 中 T03 写英文名（耕地还有 Cultivated Land / "
              "Farmland 两种写法）。读 CSV 时如果不指定字符串类型，`01` 会被读成整数 1。",
              "- 重复记录的几何完全相同，空间重叠检查要排除同一 parcel_id 的记录对，否则会和唯一性检查重复计数。",
              "- 自相交多边形的面积没有意义，面积一致性检查应先排除几何无效的记录。", ""]

    head = lines[:lines.index("| 结果 | 检查项 | 说明 |")]
    table = lines[len(head):]
    summary = f"**总体结论：{'全部检查通过 ✅' if ok_all else '存在未通过的检查 ❌'}**"
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text("\n".join(head + [summary, ""] + table), encoding="utf-8")
    print("\n".join(head + [summary, ""] + table))
    sys.exit(0 if ok_all else 1)


if __name__ == "__main__":
    main()
