#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
第一阶段：构造自然资源调查数据集
==================================

数据说明：出于保密要求，本项目不使用原公司任何数据。本脚本依据实习期间接触的业务场景
重新构造数据集（区域编码以 SIM 开头），详见 README。
坐标系：地块在 EPSG:4547（CGCS2000 / 3 度带高斯-克吕格，中央经线 114°E，单位米）上生成，
整体定位在广州附近的一个模拟锚点周围。锚点只用于空间定位，不对应任何真实地块或测绘成果。

整体思路（详见 docs/data_generation.md）：
  1. 生成 11 个矩形调查片区，按 250 m 网格划分单元格；
  2. 用"平滑随机场"给每个单元格分配土地类别，让同类地块成片出现；
  3. 每个有效单元格内生成一个地块多边形（面积分布随类别不同）；
  4. 由 B001 推演出 B002：少量地块真实变化（类别变化、边界重测、新增、消失）；
  5. 在两个批次中"有控制地"注入 11 类异常，并把注入位置写进 ground_truth；
  6. 最后还原"各小组提交格式不统一"：编码写法、面积单位不一致（这是标准化问题，不算异常）。

运行：
    python src/generate_data.py
"""
from __future__ import annotations

import json
import sys
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer

# ---------------------------------------------------------------------------
# 0. 全局配置（所有"魔法数字"集中放在这里，方便在 README 中解释和调整）
# ---------------------------------------------------------------------------
SEED = 20250113                      # 固定随机种子 -> 每次运行结果完全一致
ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
GT_DIR = ROOT / "data" / "ground_truth"
SAMPLE_DIR = ROOT / "data" / "sample"

CELL = 250.0          # 网格单元边长（米）；一个单元格最多容纳一个地块
MIN_MARGIN = 4.0      # 地块与单元格边缘的最小间距（米），保证正常地块之间互不重叠
OCCUPANCY = 0.90      # 内部单元格中有地块的比例；剩下的空格留给 B002 的新增地块
MIN_PER_COMBO = 8     # 每个"区域-类别"组合至少保证的地块数（B001）
# 坐标参考系（详见 README"坐标参考系统"一节）
#   生成与分析：EPSG:4547  CGCS2000 / 3-degree Gauss-Kruger CM 114E（投影坐标，单位米）
#   经纬度输出：EPSG:4490  CGCS2000 地理坐标（单位度）
ANALYSIS_EPSG = 4547
GEOGRAPHIC_EPSG = 4490
# 模拟锚点：广州中心附近的近似经纬度，只用于把整套数据放到合理的地理位置，
# 不是测绘控制点，也不代表任何实际地块。
ANCHOR_LON_LAT = (113.2644, 23.1291)
_to_proj = Transformer.from_crs(f"EPSG:{GEOGRAPHIC_EPSG}", f"EPSG:{ANALYSIS_EPSG}", always_xy=True)
ANCHOR_E, ANCHOR_N = _to_proj.transform(*ANCHOR_LON_LAT)   # always_xy：输入 (经度, 纬度)，输出 (东坐标, 北坐标)

rng = np.random.default_rng(SEED)

# 9 类简化土地类别（项目自定义口径，不是国家正式标准）
#   median_ha: 该类地块面积的中位数（公顷）；aspect: 长宽比范围
LAND_TYPES = [
    # code, 中文名,             英文名,                            上级分类,  median_ha, aspect
    ("L01", "耕地",             "Cultivated Land",                 "农用地",   2.4, (1.2, 2.5)),
    ("L02", "园地",             "Orchard Land",                    "农用地",   1.6, (1.0, 1.8)),
    ("L03", "林地",             "Forest Land",                     "农用地",   3.2, (1.0, 1.6)),
    ("L04", "草地",             "Grassland",                       "农用地",   1.8, (1.0, 2.0)),
    ("L05", "湿地",             "Wetland",                         "生态用地", 2.0, (1.2, 3.0)),
    ("L06", "水域",             "Water Area",                      "生态用地", 2.6, (1.5, 4.0)),
    ("L07", "居住用地",         "Residential Land",                "建设用地", 0.7, (1.0, 1.8)),
    ("L08", "工业用地",         "Industrial Land",                 "建设用地", 1.6, (1.0, 2.0)),
    ("L09", "交通及其他建设用地", "Transport & Other Construction", "建设用地", 0.6, (3.0, 6.0)),
]
LT_CODES = [t[0] for t in LAND_TYPES]

# 不同片区的"功能定位"决定土地类别比例（权重，L01..L09）
PROFILES = {
    "城市核心区": [1, 1, 2, 2, 1, 4, 45, 15, 29],
    "城市拓展区": [4, 3, 5, 3, 2, 5, 38, 18, 22],
    "城郊混合区": [20, 10, 12, 6, 4, 6, 20, 10, 12],
    "产业园区":   [10, 5, 8, 5, 3, 5, 12, 38, 14],
    "平原农业区": [48, 15, 10, 6, 5, 6, 5, 2, 3],
    "果园农业区": [40, 22, 14, 7, 4, 5, 4, 2, 2],
    "丘陵林区":   [8, 12, 55, 12, 3, 4, 3, 1, 2],
    "山地林区":   [6, 8, 60, 14, 4, 4, 2, 1, 1],
    "河口湿地区": [10, 4, 8, 8, 30, 30, 4, 2, 4],
    "乡村混合区": [30, 14, 20, 8, 6, 6, 8, 4, 4],
    "生态水源区": [6, 4, 18, 10, 24, 30, 3, 2, 3],
}

# 片区布局：3 行，每行总宽 76 个单元格（19 km）；行高不同
#   (area_id, 功能定位, 宽(格), 主采集小组, 次采集小组)
AREA_ROWS = [
    (20, [("A001", "城市核心区", 20, "T01", "T02"), ("A002", "城市拓展区", 18, "T02", "T01"),
          ("A003", "城郊混合区", 22, "T03", "T02"), ("A004", "产业园区", 16, "T04", "T03")]),
    (22, [("A005", "平原农业区", 22, "T05", "T04"), ("A006", "果园农业区", 18, "T05", "T06"),
          ("A007", "丘陵林区", 20, "T06", "T03"), ("A008", "山地林区", 16, "T04", "T06")]),
    (19, [("A009", "河口湿地区", 28, "T03", "T05"), ("A010", "乡村混合区", 24, "T06", "T05"),
          ("A011", "生态水源区", 24, "T02", "T04")]),
]

# 整个调查范围：宽 76 格 × 高 61 格（19,000 m × 15,250 m）。
# 让锚点落在范围中心：ORIGIN 是范围左下角的投影坐标。
# 取整到米：整体平移整数米，地块形状、面积、周长、相互距离与原先的局部坐标版本基本相同。
# （实测：B001 完全相同；B002 有 13 个地块在缩放、平移等运算后舍入到厘米时差 1 cm，
#   原因是坐标变成 6–7 位数后浮点运算的末位不同。所有质检结果不受影响。）
TOTAL_WIDTH_M = max(sum(a[2] for a in row) for _, row in AREA_ROWS) * CELL
TOTAL_HEIGHT_M = sum(h for h, _ in AREA_ROWS) * CELL
ORIGIN = (float(round(ANCHOR_E - TOTAL_WIDTH_M / 2)), float(round(ANCHOR_N - TOTAL_HEIGHT_M / 2)))

# 外业小组的"隐藏质量水平"：倍数越大，被注入异常的概率越高。
# 这是生成参数（属于真值），分析阶段不能直接使用，只能通过数据去"发现"它。
TEAM_ERROR_MULT = {"T01": 0.5, "T02": 0.7, "T03": 1.0, "T04": 1.0, "T05": 1.4, "T06": 2.0}

BATCHES = {
    "B001": dict(batch_name="基准调查（Baseline）", survey_start=date(2024, 3, 1), survey_end=date(2024, 6, 28),
                 import_date=date(2024, 7, 15), source_type="外业调查+内业矢量化", version_no="v1.0"),
    "B002": dict(batch_name="更新调查（Update）", survey_start=date(2024, 10, 8), survey_end=date(2024, 12, 20),
                 import_date=date(2025, 1, 13), source_type="外业补测+变化图斑更新", version_no="v2.0"),
}

# 两批次之间的"真实变化"比例（不是错误！）
P_REMOVED, P_TYPE_CHANGE, P_REMEASURE, P_NEW = 0.02, 0.04, 0.03, 0.03

# 每类异常注入的记录比例（相对于该批次的记录数）
ISSUE_RATES = {
    "OVERLAP": 0.004,            # 按"对"计算，每对 2 条记录
    "OUTSIDE_BOUNDARY": 0.006,
    "SPATIAL_SHIFT": 0.008,      # 仅 B002
    "VERSION_AREA_JUMP": 0.010,  # 仅 B002
    "GEOMETRY_INVALID": 0.006,
    "AREA_MISMATCH": 0.012,
    "INVALID_AREA": 0.005,
    "INVALID_CODE": 0.006,
    "INVALID_DATE": 0.004,
    "MISSING_FIELD": 0.015,
    "DUPLICATE_ID": 0.008,       # 按"复制出的记录数"计算，原记录也会被标注
}
# 确定性错误 vs 疑似异常（疑似异常需要人工核查，不能直接判错）
ISSUE_CLASS = {k: "DETERMINISTIC" for k in ISSUE_RATES}
ISSUE_CLASS.update({"AREA_MISMATCH": "SUSPECT", "VERSION_AREA_JUMP": "SUSPECT", "SPATIAL_SHIFT": "SUSPECT"})

# 真实的土地类别转换路径（例如耕地 -> 居住用地 属于常见的城镇化）
TRANSITIONS = {
    "L01": ["L07", "L08", "L09", "L02"], "L02": ["L01", "L03", "L07"], "L03": ["L04", "L09", "L02"],
    "L04": ["L03", "L01", "L07"], "L05": ["L06", "L04"], "L06": ["L05"],
    "L07": ["L09", "L08"], "L08": ["L07", "L09"], "L09": ["L07", "L08"],
}

# 各小组"提交格式"差异（标准化问题，第二阶段要做映射；不计入异常真值）
EN_ALIAS = {"L01": ["Cultivated Land", "Farmland"], "L02": ["Orchard"], "L03": ["Forest"], "L04": ["Grassland"],
            "L05": ["Wetland"], "L06": ["Water"], "L07": ["Residential"], "L08": ["Industrial"],
            "L09": ["Transport & Other Construction"]}
MU_PER_HA = 15.0   # 1 公顷 = 15 亩


# ---------------------------------------------------------------------------
# 1. 几何小工具（第一阶段只依赖 numpy；GeoPandas/Shapely 留到第三阶段）
# ---------------------------------------------------------------------------
def shoelace_area(c: np.ndarray) -> float:
    """鞋带公式求多边形面积（m²）。自相交多边形得到的是'净面积'，没有几何意义。"""
    x, y = c[:, 0], c[:, 1]
    return 0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def perimeter(c: np.ndarray) -> float:
    return float(np.sqrt(((c - np.roll(c, -1, axis=0)) ** 2).sum(axis=1)).sum())


def centroid(c: np.ndarray) -> np.ndarray:
    x, y = c[:, 0], c[:, 1]
    xs, ys = np.roll(x, -1), np.roll(y, -1)
    cross = x * ys - xs * y
    a = cross.sum() / 2
    return np.array([((x + xs) * cross).sum() / (6 * a), ((y + ys) * cross).sum() / (6 * a)])


def to_wkt(c: np.ndarray | None) -> str | None:
    if c is None:
        return None
    pts = list(c) + [c[0]]  # WKT 要求首尾闭合
    return "POLYGON ((" + ", ".join(f"{x:.2f} {y:.2f}" for x, y in pts) + "))"


def bbox(c: np.ndarray):
    return c[:, 0].min(), c[:, 1].min(), c[:, 0].max(), c[:, 1].max()


def inside(c: np.ndarray, box, margin: float = 0.0) -> bool:
    x0, y0, x1, y1 = bbox(c)
    return x0 >= box[0] + margin and y0 >= box[1] + margin and x1 <= box[2] - margin and y1 <= box[3] - margin


def box_blur(a: np.ndarray, k: int = 2) -> np.ndarray:
    """(2k+1)×(2k+1) 均值滤波，用积分图实现。"""
    n = 2 * k + 1
    p = np.pad(a, k, mode="edge")
    cs = np.pad(p.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    return (cs[n:, n:] - cs[:-n, n:] - cs[n:, :-n] + cs[:-n, :-n]) / n ** 2


def rand_date(start: date, end: date) -> date:
    return start + timedelta(days=int(rng.integers(0, (end - start).days + 1)))


# ---------------------------------------------------------------------------
# 2. 区域与网格
# ---------------------------------------------------------------------------
def build_areas():
    """生成 11 个矩形片区。行从上到下排列，片区在行内从左到右排列。"""
    areas = []
    total_h = sum(h for h, _ in AREA_ROWS)
    y_top = ORIGIN[1] + total_h * CELL
    for row_h, row in AREA_ROWS:
        y_top -= row_h * CELL
        x = ORIGIN[0]
        for i_area, (aid, prof, w, t1, t2) in enumerate(row):
            areas.append(dict(area_id=aid, profile=prof, w=w, h=row_h, teams=(t1, t2),
                              bounds=(x, y_top, x + w * CELL, y_top + row_h * CELL)))
            x += w * CELL
    return areas


def assign_land_types(h: int, w: int, profile: list[float]) -> np.ndarray:
    """平滑随机场：每类一张平滑噪声图，叠加片区比例后取最大值 -> 同类地块成片出现。"""
    p = np.asarray(profile, float)
    p /= p.sum()
    fields = np.stack([box_blur(box_blur(rng.normal(size=(h, w)))) for _ in range(9)])
    fields /= fields.std(axis=(1, 2), keepdims=True)
    return (np.log(p)[:, None, None] + 1.0 * fields).argmax(axis=0)


def make_parcel_geom(cell, lt_idx: int) -> np.ndarray:
    """在单元格内生成一个略微不规则的四边形（凸），面积/长宽比取决于土地类别。"""
    x0, y0, _, _ = cell
    _, _, _, _, median_ha, aspect = LAND_TYPES[lt_idx]
    max_side = CELL - 2 * MIN_MARGIN
    a_m2 = float(np.clip(rng.lognormal(math.log(median_ha), 0.45), 0.08, 5.6)) * 1e4
    asp = rng.uniform(*aspect)
    w = math.sqrt(a_m2 * asp)
    h = a_m2 / w
    if rng.random() < 0.5:
        w, h = h, w
    w, h = min(w, max_side), min(h, max_side)
    px = x0 + MIN_MARGIN + rng.uniform(0, max_side - w)
    py = y0 + MIN_MARGIN + rng.uniform(0, max_side - h)
    rect = np.array([[px, py], [px + w, py], [px + w, py + h], [px, py + h]])
    inward = np.array([[1, 1], [-1, 1], [-1, -1], [1, -1]])
    jitter = rng.uniform(0, 0.08, size=(4, 2)) * np.array([w, h])   # 顶点向内随机收缩 -> 仍为凸四边形
    return np.round(rect + inward * jitter, 2)


def cell_bounds(area, r, c):
    ax0, ay0, _, _ = area["bounds"]
    return (ax0 + c * CELL, ay0 + r * CELL, ax0 + (c + 1) * CELL, ay0 + (r + 1) * CELL)


# ---------------------------------------------------------------------------
# 3. 批次"真实状态"（master）：B001 基准 + 推演出 B002
# ---------------------------------------------------------------------------
def build_b001_master(areas):
    parcels, empty_cells, lt_grids = [], {}, {}
    pid = 0
    for a in areas:
        h, w = a["h"], a["w"]
        grid = assign_land_types(h, w, PROFILES[a["profile"]])
        # 最外一圈单元格不放地块：对应片区边界上的道路/河道等缓冲带，
        # 同时为"越界"异常留出不会与其他地块重叠的空间
        interior = [(r, c) for r in range(1, h - 1) for c in range(1, w - 1)]
        occ = rng.random(len(interior)) < OCCUPANCY
        occ_cells = [rc for rc, o in zip(interior, occ) if o]
        # 保证 99 个"区域-类别"组合都至少有 MIN_PER_COMBO 个地块：
        # 从该片区数量最多的类别里"借"几个单元格给稀少类别（尽量挨着放，保持成片）
        for t in range(9):
            have = [(r, c) for r, c in occ_cells if grid[r, c] == t]
            need = MIN_PER_COMBO - len(have)
            if need <= 0:
                continue
            counts = np.bincount([grid[r, c] for r, c in occ_cells], minlength=9)
            donors = [(r, c) for r, c in occ_cells if grid[r, c] == counts.argmax()]
            seed_rc = donors[int(rng.integers(len(donors)))]
            donors.sort(key=lambda rc: abs(rc[0] - seed_rc[0]) + abs(rc[1] - seed_rc[1]))
            for r, c in donors[:need]:
                grid[r, c] = t
        lt_grids[a["area_id"]] = grid
        empty_cells[a["area_id"]] = [rc for rc, o in zip(interior, occ) if not o]
        for r, c in occ_cells:
            pid += 1
            lt = int(grid[r, c])
            cell = cell_bounds(a, r, c)
            parcels.append(dict(
                parcel_id=f"P{pid:06d}", area_id=a["area_id"], r=r, c=c, cell=cell, area_bounds=a["bounds"],
                land_type=LT_CODES[lt], coords=make_parcel_geom(cell, lt),
                team=a["teams"][0] if c < w / 2 else a["teams"][1],
                edge=[d for d, cond in (("S", r == 1), ("N", r == h - 2), ("W", c == 1), ("E", c == w - 2)) if cond],
                is_new=False, change="UNCHANGED"))
    return parcels, empty_cells, lt_grids, pid


def build_b002_master(b001, areas, empty_cells, lt_grids, last_pid):
    """B002 = B001 + 真实变化。真实变化写入 true_changes，用来评估'疑似异常'规则的误报。"""
    area_by_id = {a["area_id"]: a for a in areas}
    n = len(b001)
    order = rng.permutation(n)
    k_rm, k_tc, k_rs = int(n * P_REMOVED), int(n * P_TYPE_CHANGE), int(n * P_REMEASURE)
    removed = set(order[:k_rm])
    type_change = set(order[k_rm:k_rm + k_tc])
    remeasure = set(order[k_rm + k_tc:k_rm + k_tc + k_rs])

    b002, changes = [], []
    for i, p in enumerate(b001):
        if i in removed:
            changes.append(dict(parcel_id=p["parcel_id"], area_id=p["area_id"], change_type="REMOVED",
                                b001_land_type=p["land_type"], b002_land_type=None,
                                b001_geom_area_ha=round(shoelace_area(p["coords"]) / 1e4, 4), b002_geom_area_ha=None,
                                detail="B002 中该地块已灭失/合并（真实变化）"))
            continue
        q = dict(p)
        q["coords"] = np.round(p["coords"] + rng.normal(0, 0.3, size=(4, 2)), 2)   # 重新测量带来的亚米级抖动
        detail = ""
        if i in type_change:
            q["land_type"] = str(rng.choice(TRANSITIONS[p["land_type"]]))
            q["change"] = "LAND_TYPE_CHANGE"
            detail = f"{p['land_type']} -> {q['land_type']}"
        elif i in remeasure:
            ctr = centroid(p["coords"])
            for _ in range(20):
                f = rng.uniform(1.07, 1.25) if rng.random() < 0.5 else rng.uniform(0.80, 0.93)
                cand = np.round(ctr + (p["coords"] - ctr) * math.sqrt(f), 2)   # 面积按 f 缩放，质心不动
                if inside(cand, p["cell"], 1.0):
                    break
            else:
                f = 0.85
                cand = np.round(ctr + (p["coords"] - ctr) * math.sqrt(f), 2)
            q["coords"] = cand
            q["change"] = "BOUNDARY_REMEASURE"
            detail = f"边界重测，面积约 ×{f:.2f}"
        if q["change"] != "UNCHANGED":
            changes.append(dict(parcel_id=p["parcel_id"], area_id=p["area_id"], change_type=q["change"],
                                b001_land_type=p["land_type"], b002_land_type=q["land_type"],
                                b001_geom_area_ha=round(shoelace_area(p["coords"]) / 1e4, 4),
                                b002_geom_area_ha=round(shoelace_area(q["coords"]) / 1e4, 4), detail=detail))
        b002.append(q)

    # 新增地块：放在 B001 中空着的单元格
    pool = [(aid, rc) for aid, cells in empty_cells.items() for rc in cells]
    pid = last_pid
    for k in rng.choice(len(pool), int(n * P_NEW), replace=False):
        aid, (r, c) = pool[k]
        a = area_by_id[aid]
        lt = int(lt_grids[aid][r, c])
        cell = cell_bounds(a, r, c)
        pid += 1
        q = dict(parcel_id=f"P{pid:06d}", area_id=aid, r=r, c=c, cell=cell, area_bounds=a["bounds"],
                 land_type=LT_CODES[lt], coords=make_parcel_geom(cell, lt),
                 team=a["teams"][0] if c < a["w"] / 2 else a["teams"][1],
                 edge=[d for d, cond in (("S", r == 1), ("N", r == a["h"] - 2), ("W", c == 1), ("E", c == a["w"] - 2)) if cond],
                 is_new=True, change="NEW")
        b002.append(q)
        changes.append(dict(parcel_id=q["parcel_id"], area_id=aid, change_type="NEW", b001_land_type=None,
                            b002_land_type=q["land_type"], b001_geom_area_ha=None,
                            b002_geom_area_ha=round(shoelace_area(q["coords"]) / 1e4, 4), detail="B002 新增地块（真实变化）"))
    return b002, changes


# ---------------------------------------------------------------------------
# 4. 由 master 构造"提交记录"，并注入异常
# ---------------------------------------------------------------------------
def build_batch_records(master, batch_id):
    cfg = BATCHES[batch_id]
    rows = []
    for p in master:
        g_area_ha = shoelace_area(p["coords"]) / 1e4
        if batch_id == "B001":
            status = "VERIFIED" if rng.random() < 0.7 else "SUBMITTED"
        else:
            status = "REVISED" if p["change"] in ("LAND_TYPE_CHANGE", "BOUNDARY_REMEASURE") else \
                     ("VERIFIED" if rng.random() < 0.35 else "SUBMITTED")
        rows.append(dict(
            parcel_id=p["parcel_id"], area_id=p["area_id"], land_type_code=p["land_type"], batch_id=batch_id,
            survey_date=rand_date(cfg["survey_start"], cfg["survey_end"]).isoformat(),
            reported_area=round(g_area_ha * rng.normal(1, 0.02), 4),            # 上报面积带 ~2% 的正常测量误差
            perimeter_m=round(perimeter(p["coords"]) * rng.normal(1, 0.005), 2),
            source_team=p["team"], record_status=status, coords=p["coords"].copy(),
            _true_area_id=p["area_id"], _cell=p["cell"], _area_bounds=p["area_bounds"], _edge=p["edge"],
            _r=p["r"], _c=p["c"], _change=p["change"], _mult=TEAM_ERROR_MULT[p["team"]],
            _issue="NONE", _detail=""))
    return pd.DataFrame(rows)


def weighted_order(df, mask):
    """按小组质量倍数加权的随机顺序（质量差的小组更容易被抽中）。"""
    idx = np.where(mask)[0]
    if len(idx) == 0:
        return idx
    w = df["_mult"].to_numpy()[idx]
    return rng.choice(idx, size=len(idx), replace=False, p=w / w.sum())


def set_issue(df, i, issue, detail):
    df.at[i, "_issue"] = issue
    df.at[i, "_detail"] = detail


def renoise_area(c):
    return round(shoelace_area(c) / 1e4 * rng.normal(1, 0.02), 4)


def inject_issues(df: pd.DataFrame, batch_id: str) -> pd.DataFrame:
    N = len(df)
    free = lambda: (df["_issue"] == "NONE").to_numpy()
    target = {k: int(round(v * N)) for k, v in ISSUE_RATES.items()}
    cfg = BATCHES[batch_id]

    # --- OVERLAP：把地块 A 的右边界推进到右侧相邻地块 B 内部 ---------------
    pos = {(a, r, c): i for i, (a, r, c) in enumerate(zip(df["_true_area_id"], df["_r"], df["_c"]))}
    n_pairs = 0
    for i in weighted_order(df, free()):
        if n_pairs >= target["OVERLAP"]:
            break
        j = pos.get((df.at[i, "_true_area_id"], df.at[i, "_r"], df.at[i, "_c"] + 1))
        if j is None or df.at[i, "_issue"] != "NONE" or df.at[j, "_issue"] != "NONE":
            continue
        A, B = df.at[i, "coords"], df.at[j, "coords"]
        ya, yb = bbox(A), bbox(B)
        y_overlap = min(ya[3], yb[3]) - max(ya[1], yb[1])
        if y_overlap < 0.4 * min(ya[3] - ya[1], yb[3] - yb[1]):
            continue
        frac = rng.uniform(0.25, 0.6)
        new_x = yb[0] + frac * (yb[2] - yb[0])
        A = A.copy()
        A[1, 0] = round(new_x + rng.normal(0, 1), 2)
        A[2, 0] = round(new_x + rng.normal(0, 1), 2)
        df.at[i, "coords"] = A
        df.at[i, "reported_area"] = renoise_area(A)   # 上报面积与新几何一致：问题只在"压盖"
        df.at[i, "perimeter_m"] = round(perimeter(A), 2)
        set_issue(df, i, "OVERLAP", f"向右侵入相邻地块 {df.at[j, 'parcel_id']} 约 {frac:.0%} 宽度")
        set_issue(df, j, "OVERLAP", f"被相邻地块 {df.at[i, 'parcel_id']} 压盖")
        n_pairs += 1

    # --- OUTSIDE_BOUNDARY：边缘地块向外平移，部分或全部越出所属片区 ---------
    edge_mask = free() & df["_edge"].map(len).gt(0).to_numpy()
    moved_boxes = []   # 已越界地块的外包框：避免两个越界地块恰好在缓冲带里相互压盖
    for i in weighted_order(df, edge_mask):
        if len(moved_boxes) >= target["OUTSIDE_BOUNDARY"]:
            break
        c = df.at[i, "coords"]
        ax0, ay0, ax1, ay1 = df.at[i, "_area_bounds"]
        x0, y0, x1, y1 = bbox(c)
        d = str(rng.choice(df.at[i, "_edge"]))
        size = (x1 - x0) if d in "WE" else (y1 - y0)
        mode = "全部越界" if (size < CELL - 20 and rng.random() < 0.4) else "部分越界"
        u = rng.uniform(0.3, 0.7)
        if mode == "部分越界":
            shift = {"W": (ax0 - u * size) - x0, "E": (ax1 + u * size) - x1,
                     "S": (ay0 - u * size) - y0, "N": (ay1 + u * size) - y1}[d]
        else:   # 整个地块落入片区外侧的缓冲带（若有相邻片区，则落入相邻片区的空白外圈）
            gap = rng.uniform(5, CELL - size - 5)
            shift = {"W": (ax0 - gap) - x1, "E": (ax1 + gap) - x0,
                     "S": (ay0 - gap) - y1, "N": (ay1 + gap) - y0}[d]
        vec = np.array([shift, 0.0]) if d in "WE" else np.array([0.0, shift])
        moved = np.round(c + vec, 2)
        mb = bbox(moved)
        if any(mb[0] < b[2] + 5 and b[0] < mb[2] + 5 and mb[1] < b[3] + 5 and b[1] < mb[3] + 5 for b in moved_boxes):
            continue
        moved_boxes.append(mb)
        df.at[i, "coords"] = moved
        set_issue(df, i, "OUTSIDE_BOUNDARY", f"{mode}，向 {d} 平移 {abs(shift):.1f} m")

    # --- SPATIAL_SHIFT（仅 B002）：未变化地块整体平移 25–90 m，仍在本单元格内 ----
    if batch_id == "B002":
        cand = free() & (df["_change"] == "UNCHANGED").to_numpy()
        done = 0
        for i in weighted_order(df, cand):
            if done >= target["SPATIAL_SHIFT"]:
                break
            c = df.at[i, "coords"]
            for _ in range(15):
                mag, ang = rng.uniform(25, 90), rng.uniform(0, 2 * math.pi)
                moved = np.round(c + mag * np.array([math.cos(ang), math.sin(ang)]), 2)
                if inside(moved, df.at[i, "_cell"], 1.0):
                    df.at[i, "coords"] = moved
                    set_issue(df, i, "SPATIAL_SHIFT", f"相对 B001 质心平移 {mag:.1f} m")
                    done += 1
                    break

        # --- VERSION_AREA_JUMP（仅 B002）：几何没变，上报面积突变 ----------
        cand = free() & (df["_change"] == "UNCHANGED").to_numpy()
        for i in weighted_order(df, cand)[:target["VERSION_AREA_JUMP"]]:
            f = rng.uniform(1.6, 3.0) if rng.random() < 0.5 else rng.uniform(0.3, 0.6)
            df.at[i, "reported_area"] = round(df.at[i, "reported_area"] * f, 4)
            set_issue(df, i, "VERSION_AREA_JUMP", f"上报面积 ×{f:.2f}，几何未变")

    # --- GEOMETRY_INVALID：交换两个顶点 -> "蝴蝶结"自相交多边形 -----------
    for i in weighted_order(df, free())[:target["GEOMETRY_INVALID"]]:
        df.at[i, "coords"] = df.at[i, "coords"][[0, 2, 1, 3]]
        set_issue(df, i, "GEOMETRY_INVALID", "顶点顺序错乱导致自相交（bow-tie）")

    # --- AREA_MISMATCH：上报面积与几何面积相差 15%–80% ---------------------
    for i in weighted_order(df, free())[:target["AREA_MISMATCH"]]:
        f = rng.uniform(1.15, 1.8) if rng.random() < 0.5 else rng.uniform(0.45, 0.85)
        df.at[i, "reported_area"] = round(shoelace_area(df.at[i, "coords"]) / 1e4 * f, 4)
        set_issue(df, i, "AREA_MISMATCH", f"上报面积 = 几何面积 ×{f:.2f}")

    # --- INVALID_AREA：零面积或负面积 -------------------------------------
    for i in weighted_order(df, free())[:target["INVALID_AREA"]]:
        v = 0.0 if rng.random() < 0.5 else -abs(df.at[i, "reported_area"])
        df.at[i, "reported_area"] = v
        set_issue(df, i, "INVALID_AREA", f"上报面积 = {v}")

    # --- INVALID_CODE：不存在的类别编码 ------------------------------------
    for i in weighted_order(df, free())[:target["INVALID_CODE"]]:
        bad = str(rng.choice(["L99", "L10", "L00", "X01"]))
        df.at[i, "land_type_code"] = bad
        set_issue(df, i, "INVALID_CODE", f"类别编码 {bad} 不在字典中")

    # --- INVALID_DATE：调查日期晚于导入日期，或明显录入错误 ----------------
    for i in weighted_order(df, free())[:target["INVALID_DATE"]]:
        if rng.random() < 0.7:
            bad = (cfg["import_date"] + timedelta(days=int(rng.integers(5, 150)))).isoformat()
            why = "调查日期晚于数据导入日期"
        else:
            bad, why = "1900-01-01", "占位日期/录入错误"
        df.at[i, "survey_date"] = bad
        set_issue(df, i, "INVALID_DATE", f"{bad}（{why}）")

    # --- MISSING_FIELD：必填字段置空 ---------------------------------------
    fields = ["parcel_id", "area_id", "land_type_code", "survey_date", "reported_area", "coords"]
    probs = np.array([0.10, 0.15, 0.20, 0.15, 0.20, 0.20])
    for i in weighted_order(df, free())[:target["MISSING_FIELD"]]:
        f = str(rng.choice(fields, p=probs))
        df.at[i, f] = None
        set_issue(df, i, "MISSING_FIELD", f"缺失字段：{'geom' if f == 'coords' else f}")

    # --- DUPLICATE_ID：同一批次重复上报同一 parcel_id ------------------------
    copies = []
    for i in weighted_order(df, free())[:target["DUPLICATE_ID"]]:
        row = df.loc[i].copy()
        if rng.random() < 0.4:   # 40% 是"重新提交"：日期、面积略有差别；60% 是完全重复
            d = date.fromisoformat(row["survey_date"]) + timedelta(days=int(rng.integers(1, 10)))
            row["survey_date"] = d.isoformat()
            row["reported_area"] = renoise_area(row["coords"])
            kind = "重复提交（属性略有差异）"
        else:
            kind = "完全重复"
        set_issue(df, i, "DUPLICATE_ID", f"原记录；同批次存在{kind}")
        row["_issue"], row["_detail"] = "DUPLICATE_ID", f"复制记录；{kind}"
        copies.append(row)
    df = pd.concat([df, pd.DataFrame(copies)], ignore_index=True)
    return df


def apply_submission_formats(df: pd.DataFrame, batch_id: str) -> pd.DataFrame:
    """还原不同小组提交格式不统一的情况。这些是"标准化"问题，第二阶段通过映射表解决，不算质量异常。"""
    df["area_unit"] = "ha"
    valid = df["land_type_code"].isin(LT_CODES)
    if batch_id == "B001":
        cn = dict(zip(LT_CODES, [t[1] for t in LAND_TYPES]))
        m = valid & (df["source_team"] == "T05")
        df.loc[m, "land_type_code"] = df.loc[m, "land_type_code"].map(cn)              # 写中文名
        m = valid & (df["source_team"] == "T06")
        df.loc[m, "land_type_code"] = df.loc[m, "land_type_code"].str[1:]              # 写成 "01"
    else:
        m = valid & (df["source_team"] == "T03")
        df.loc[m, "land_type_code"] = df.loc[m, "land_type_code"].map(lambda c: str(rng.choice(EN_ALIAS[c])))
        m = (df["source_team"] == "T04") & df["reported_area"].notna()
        df.loc[m, "reported_area"] = (df.loc[m, "reported_area"] * MU_PER_HA).round(4)  # 用"亩"上报
        df.loc[m, "area_unit"] = "mu"
    return df


def finalize(df: pd.DataFrame, batch_id: str):
    df = df.sample(frac=1, random_state=int(rng.integers(1_000_000_000))).reset_index(drop=True)   # 打乱顺序，避免 ID 泄露注入位置
    b = batch_id[-1]
    df.insert(0, "record_id", [f"R{b}{k:06d}" for k in range(1, len(df) + 1)])
    df["geom_wkt"] = df["coords"].map(to_wkt)
    raw_cols = ["record_id", "parcel_id", "area_id", "land_type_code", "batch_id", "survey_date",
                "reported_area", "area_unit", "perimeter_m", "source_team", "record_status", "geom_wkt"]
    labels = pd.DataFrame(dict(
        record_id=df["record_id"], batch_id=batch_id, parcel_id=df["parcel_id"], true_area_id=df["_true_area_id"],
        source_team=df["source_team"], planted_issue=df["_issue"],
        issue_class=df["_issue"].map(lambda x: ISSUE_CLASS.get(x, "")), detail=df["_detail"]))
    return df[raw_cols], labels


# ---------------------------------------------------------------------------
# 5. 维度表
# ---------------------------------------------------------------------------
def build_dims(areas):
    dim_area = pd.DataFrame([dict(
        area_id=a["area_id"], area_name=f"调查片区{a['area_id'][-2:]}",
        area_code=f"SIM9901{a['area_id'][-2:]}",       # SIM 前缀 + 99（不存在的省级码）= 不与真实行政区划代码冲突
        area_level="调查片区", area_profile=a["profile"], boundary_id=f"BND_{a['area_id']}",
        total_area_ha=round(a["w"] * a["h"] * CELL * CELL / 1e4, 2)) for a in areas])
    boundary = pd.DataFrame([dict(
        boundary_id=f"BND_{a['area_id']}", area_id=a["area_id"],
        geom_wkt=to_wkt(np.array([[a["bounds"][0], a["bounds"][1]], [a["bounds"][2], a["bounds"][1]],
                                  [a["bounds"][2], a["bounds"][3]], [a["bounds"][0], a["bounds"][3]]])))
        for a in areas])
    dim_lt = pd.DataFrame([dict(land_type_code=c, land_type_name=n, land_type_name_en=e, parent_type=p,
                                unit="ha", is_active=True) for c, n, e, p, _, _ in LAND_TYPES])
    dim_batch = pd.DataFrame([dict(batch_id=k, batch_name=v["batch_name"],
                                   survey_start_date=v["survey_start"].isoformat(),
                                   survey_end_date=v["survey_end"].isoformat(),
                                   import_date=v["import_date"].isoformat(),
                                   source_type=v["source_type"], version_no=v["version_no"])
                              for k, v in BATCHES.items()])
    dim_team = pd.DataFrame([dict(team_id=t, team_name=f"外业调查{int(t[1:])}组") for t in TEAM_ERROR_MULT])
    return dim_area, boundary, dim_lt, dim_batch, dim_team


# ---------------------------------------------------------------------------
# 6. 主流程
# ---------------------------------------------------------------------------
def main():
    sys.stdout.reconfigure(encoding="utf-8")
    for d in (RAW_DIR, GT_DIR, SAMPLE_DIR):
        d.mkdir(parents=True, exist_ok=True)

    areas = build_areas()
    b001_master, empty_cells, lt_grids, last_pid = build_b001_master(areas)
    b002_master, changes = build_b002_master(b001_master, areas, empty_cells, lt_grids, last_pid)

    all_labels = []
    for batch_id, master in (("B001", b001_master), ("B002", b002_master)):
        df = build_batch_records(master, batch_id)
        df = inject_issues(df, batch_id)
        df = apply_submission_formats(df, batch_id)
        raw, labels = finalize(df, batch_id)
        raw.to_csv(RAW_DIR / f"survey_parcel_{batch_id}.csv", index=False, encoding="utf-8")
        raw.head(200).to_csv(SAMPLE_DIR / f"survey_parcel_{batch_id}_sample.csv", index=False, encoding="utf-8")
        all_labels.append(labels)

    dim_area, boundary, dim_lt, dim_batch, dim_team = build_dims(areas)
    dim_area.to_csv(RAW_DIR / "dim_area.csv", index=False, encoding="utf-8")
    boundary.to_csv(RAW_DIR / "area_boundary.csv", index=False, encoding="utf-8")
    dim_lt.to_csv(RAW_DIR / "dim_land_type.csv", index=False, encoding="utf-8")
    dim_batch.to_csv(RAW_DIR / "dim_survey_batch.csv", index=False, encoding="utf-8")
    dim_team.to_csv(RAW_DIR / "dim_source_team.csv", index=False, encoding="utf-8")
    for f in ("dim_area.csv", "dim_land_type.csv", "dim_survey_batch.csv", "dim_source_team.csv", "area_boundary.csv"):
        (SAMPLE_DIR / f).write_bytes((RAW_DIR / f).read_bytes())

    labels = pd.concat(all_labels, ignore_index=True)
    labels.to_csv(GT_DIR / "record_labels.csv", index=False, encoding="utf-8")
    pd.DataFrame(changes).to_csv(GT_DIR / "true_changes.csv", index=False, encoding="utf-8")
    params = dict(seed=SEED, cell_size_m=CELL, occupancy=OCCUPANCY, team_error_multiplier=TEAM_ERROR_MULT,
                  issue_rates=ISSUE_RATES, issue_class=ISSUE_CLASS,
                  true_change_rates=dict(removed=P_REMOVED, land_type_change=P_TYPE_CHANGE,
                                         boundary_remeasure=P_REMEASURE, new=P_NEW),
                  crs=dict(
                      analysis_crs="EPSG:4547 CGCS2000 / 3-degree Gauss-Kruger CM 114E（投影坐标，单位米）",
                      geographic_crs="EPSG:4490 CGCS2000（地理坐标，单位度，仅用于经纬度输出）",
                      wkt_crs="EPSG:4547",
                      anchor_lon_lat=ANCHOR_LON_LAT,
                      anchor_projected_en=[round(ANCHOR_E, 2), round(ANCHOR_N, 2)],
                      origin_lower_left_en=ORIGIN,
                      extent_m=[TOTAL_WIDTH_M, TOTAL_HEIGHT_M],
                      method="在 EPSG:4547 投影平面上按 250 m 网格生成地块，整体定位在模拟锚点周围；"
                             "锚点为广州中心附近的近似位置，不是测绘控制点，不代表实际地块"))
    (GT_DIR / "generation_params.json").write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")

    # 简要打印
    print("== 数据集生成完成 ==")
    for b in ("B001", "B002"):
        lb = labels[labels.batch_id == b]
        print(f"{b}: 记录 {len(lb)} 条，地块 {lb.parcel_id.nunique()} 个，"
              f"含植入异常记录 {(lb.planted_issue != 'NONE').sum()} 条")
    print(labels[labels.planted_issue != "NONE"].groupby(["planted_issue", "batch_id"]).size().unstack(fill_value=0))
    print(pd.DataFrame(changes).change_type.value_counts())


if __name__ == "__main__":
    main()
