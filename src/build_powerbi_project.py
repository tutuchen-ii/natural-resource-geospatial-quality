"""
生成 Power BI 项目（PBIP）：语义模型（TMDL）+ 报表（PBIR）。

为什么用 PBIP 而不是手工在 Power BI 里一张张拖：
- 表、关系、DAX 度量值、页面布局全部写在文本文件里，可以进 Git、可以审阅、可以重复生成；
- 在 Power BI Desktop 里打开 dashboard/powerbi/NaturalResourceDQ.pbip，刷新后就是完整看板，
  再"另存为"即可得到 .pbix。

运行：python src/build_powerbi_project.py
输出：dashboard/powerbi/

数据文件夹参数 DataFolder：
- 默认写入占位路径 DATA_FOLDER_PLACEHOLDER（不含任何本机用户目录），可以安全地提交到公开仓库；
  打开 PBIP 后在"转换数据 → 编辑参数"里改成本机 dashboard/data/ 的绝对路径，再点"刷新"。
- 只在自己电脑上调试时，可以用 --local 把当前机器的真实路径写进去（这样生成的文件不要提交）：
      python src/build_powerbi_project.py --local
"""

import json
import shutil
import uuid
import sys
from pathlib import Path

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "dashboard" / "data"
# Power Query 不支持相对路径，只能写绝对路径；仓库里只放这个通用占位值
DATA_FOLDER_PLACEHOLDER = "C:\\path\\to\\natural-resource-geospatial-quality\\dashboard\\data\\"
OUT = ROOT / "dashboard" / "powerbi"
NAME = "NaturalResourceDQ"
SM = OUT / f"{NAME}.SemanticModel"
RP = OUT / f"{NAME}.Report"
THEME_SRC = ROOT / "dashboard" / "theme.json"
BASE_THEME = "Fluent2-CY26SU11"
MT = "_度量值"   # 度量值表

NS = uuid.UUID("6f1c0a52-3d0e-4a39-9b7e-2f1f9a0c0d11")


def tag(*parts) -> str:
    """固定的 lineageTag：同样的对象每次生成都是同一个 GUID，Git 里不会出现无意义的变化。"""
    return str(uuid.uuid5(NS, "/".join(parts)))


def write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def wjson(path: Path, obj):
    write(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def q(name: str) -> str:
    """TMDL 对象名加单引号（中文、特殊字符都安全）。"""
    return "'" + name.replace("'", "''") + "'"


# ---------------------------------------------------------------------------
# 1. 语义模型
# ---------------------------------------------------------------------------

TABLES = [
    "dim_area", "dim_batch", "dim_date", "dim_land_type", "dim_rule", "dim_team",
    "fact_parcel_record", "fact_issue", "fact_area_quality",
    "fact_version_change", "fact_area_landtype", "geo_feature",
]

DATE_COLS = {"date", "survey_date", "detected_date", "survey_start_date",
             "survey_end_date", "import_date"}

# 隐藏外键列，避免报表作者误用事实表上的编号做切片
HIDE_COLS = {
    "fact_parcel_record": {"area_id", "batch_id", "team_id", "land_type_code", "survey_date"},
    "fact_issue": {"area_id", "batch_id", "team_id", "rule_id"},
    "fact_area_quality": {"batch_id"},
    "fact_area_landtype": {"area_id", "batch_id", "land_type_code"},
    "geo_feature": {"batch_id", "team_id"},
}

RELATIONSHIPS = [
    ("fact_parcel_record", "area_id", "dim_area", "area_id"),
    ("fact_issue", "area_id", "dim_area", "area_id"),
    ("fact_area_quality", "area_id", "dim_area", "area_id"),
    ("fact_version_change", "area_id", "dim_area", "area_id"),
    ("fact_area_landtype", "area_id", "dim_area", "area_id"),
    ("fact_parcel_record", "batch_id", "dim_batch", "batch_id"),
    ("fact_issue", "batch_id", "dim_batch", "batch_id"),
    ("fact_area_quality", "batch_id", "dim_batch", "batch_id"),
    ("fact_area_landtype", "batch_id", "dim_batch", "batch_id"),
    ("fact_parcel_record", "team_id", "dim_team", "team_id"),
    ("fact_issue", "team_id", "dim_team", "team_id"),
    ("fact_parcel_record", "land_type_code", "dim_land_type", "land_type_code"),
    ("fact_area_landtype", "land_type_code", "dim_land_type", "land_type_code"),
    ("fact_issue", "rule_id", "dim_rule", "rule_id"),
    ("fact_parcel_record", "survey_date", "dim_date", "date"),
    # 多边形表：跟随批次、片区、小组切片器
    ("geo_feature", "area_id", "dim_area", "area_id"),
    ("geo_feature", "batch_id", "dim_batch", "batch_id"),
    ("geo_feature", "team_id", "dim_team", "team_id"),
]

# (名称, DAX, 格式)
MEASURES = [
    ("记录数", "COUNTROWS ( fact_parcel_record )", "#,0"),
    ("问题记录数", "CALCULATE ( COUNTROWS ( fact_parcel_record ), fact_parcel_record[has_issue] = TRUE () )", "#,0"),
    ("问题记录率", "DIVIDE ( [问题记录数], [记录数] )", "0.00%"),
    ("问题数", "COUNTROWS ( fact_issue )", "#,0"),
    ("空间问题数", "CALCULATE ( [问题数], dim_rule[quality_dimension] = \"空间\" )", "#,0"),
    ("空间问题记录数", "CALCULATE ( DISTINCTCOUNT ( fact_issue[record_id] ), dim_rule[quality_dimension] = \"空间\" )", "#,0"),
    # + 0：筛到没有 High 问题的片区时显示 0，而不是空白
    ("High问题数", "CALCULATE ( [问题数], fact_issue[priority_level] = \"High\" ) + 0", "#,0"),
    ("综合得分",
     "DIVIDE ( SUMX ( fact_area_quality, fact_area_quality[quality_score] * fact_area_quality[n_records] ), "
     "SUM ( fact_area_quality[n_records] ) )", "0.0"),
    ("综合得分_B001", "CALCULATE ( [综合得分], dim_batch[batch_id] = \"B001\" )", "0.0"),
    ("综合得分_B002", "CALCULATE ( [综合得分], dim_batch[batch_id] = \"B002\" )", "0.0"),
    # 当前所选批次相对 B001：选 B002 时是 B002 − B001，选 B001 时为 0（自己和自己比），不再固定显示 B002 的变化
    ("得分变化", "[综合得分] - [综合得分_B001]", "+0.0;-0.0;0.0"),
    ("问题记录率_B001", "CALCULATE ( [问题记录率], dim_batch[batch_id] = \"B001\" )", "0.00%"),
    ("问题记录率_B002", "CALCULATE ( [问题记录率], dim_batch[batch_id] = \"B002\" )", "0.00%"),
    ("问题数_B001", "CALCULATE ( [问题数], dim_batch[batch_id] = \"B001\" )", "#,0"),
    ("问题数_B002", "CALCULATE ( [问题数], dim_batch[batch_id] = \"B002\" )", "#,0"),
    ("片区等级", "SELECTEDVALUE ( fact_area_quality[grade] )", None),
    ("最弱维度", "SELECTEDVALUE ( fact_area_quality[weakest_dimension] )", None),
    ("严重空间问题数", "SUM ( fact_area_quality[n_severe_spatial] )", "#,0"),
    ("无法解释变化率", "AVERAGE ( fact_version_change[unexplained_change_pct] )", "0.0"),
    # 表格按 fact_area_quality 的列分组时，筛选不会反向传到 dim_area，用 CALCULATE(…, 事实表) 借道扩展表
    ("片区类型", "CALCULATE ( SELECTEDVALUE ( dim_area[area_profile] ), fact_area_quality )", None),
    ("等级颜色",
     "SWITCH ( [片区等级], \"A\", \"#2E7D32\", \"B\", \"#6BA4D9\", \"C\", \"#E8A33D\", \"D\", \"#C62828\", \"#BDBDBD\" )",
     None),
    ("得分_完整性", "AVERAGE ( fact_area_quality[score_c] )", "0.0"),
    ("得分_唯一性", "AVERAGE ( fact_area_quality[score_u] )", "0.0"),
    ("得分_有效性", "AVERAGE ( fact_area_quality[score_v] )", "0.0"),
    ("得分_空间", "AVERAGE ( fact_area_quality[score_s] )", "0.0"),
    ("得分_时序", "AVERAGE ( fact_area_quality[score_t] )", "0.0"),
    ("空间问题率", "DIVIDE ( AVERAGE ( fact_area_quality[spatial_issue_rate_pct] ), 100 )", "0.00%"),
    # 坐标不能求和，也不应该平均：散点图按 record_id 逐点画，每个 record_id 只有一个代表点
    # （verify_crs.py 已检查 record_id 唯一）。SELECTEDVALUE 在多于一个值时返回空，不会画出"平均位置"
    ("东坐标", "SELECTEDVALUE ( fact_parcel_record[easting_m] )", "#,0.00"),
    ("北坐标", "SELECTEDVALUE ( fact_parcel_record[northing_m] )", "#,0.00"),
    ("地块编号", "SELECTEDVALUE ( fact_parcel_record[parcel_id] )", None),
    ("所属片区", "SELECTEDVALUE ( fact_parcel_record[area_id] )", None),
    # fact_issue 与 fact_parcel_record 之间不建关系（避免多条筛选路径），用 TREATAS 按 record_id 临时对接
    ("异常原因",
     "CALCULATE ( CONCATENATEX ( fact_issue, fact_issue[rule_id] & \" \" & fact_issue[issue_description], \"；\", "
     "fact_issue[priority_score], DESC ), TREATAS ( VALUES ( fact_parcel_record[record_id] ), fact_issue[record_id] ) )",
     None),
    ("空间异常原因",
     "CALCULATE ( CONCATENATEX ( fact_issue, fact_issue[rule_id] & \" \" & fact_issue[issue_description], \"；\", "
     "fact_issue[priority_score], DESC ), TREATAS ( VALUES ( fact_parcel_record[record_id] ), fact_issue[record_id] ), "
     "dim_rule[quality_dimension] = \"空间\" )", None),
    # 空间异常类型：把 S01–S04 翻译成业务词，表格里一眼能分出自相交 / 越界 / 重叠 / 偏移
    ("空间异常类型",
     "VAR t = CALCULATE ( CONCATENATEX ( VALUES ( fact_issue[rule_id] ), SWITCH ( fact_issue[rule_id], "
     "\"S01\", \"自相交\", \"S02\", \"越界\", \"S03\", \"重叠\", \"S04\", \"偏移\" ), \"、\", fact_issue[rule_id], ASC ), "
     "TREATAS ( VALUES ( fact_parcel_record[record_id] ), fact_issue[record_id] ), dim_rule[quality_dimension] = \"空间\" ) "
     "RETURN t", None),
    ("空间问题最高得分",
     "CALCULATE ( MAX ( fact_issue[priority_score] ), TREATAS ( VALUES ( fact_parcel_record[record_id] ), "
     "fact_issue[record_id] ), dim_rule[quality_dimension] = \"空间\" )", "0.00"),
    # 总览页结论：随批次、片区、小组切片器变化
    ("当前口径",
     "\"当前口径：\" & SELECTEDVALUE ( dim_batch[batch_id], \"全部批次\" ) "
     "& \" ｜ 片区 \" & IF ( ISFILTERED ( dim_area[area_id] ), CONCATENATEX ( VALUES ( dim_area[area_id] ), dim_area[area_id], \"、\" ), \"全部\" ) "
     "& \" ｜ 小组 \" & IF ( ISFILTERED ( dim_team[team_id] ), CONCATENATEX ( VALUES ( dim_team[team_id] ), dim_team[team_id], \"、\" ), \"全部\" )",
     None),
    ("结论文本",
     "VAR b = SELECTEDVALUE ( dim_batch[batch_id], \"全部批次\" ) "
     "VAR r = [问题记录率] VAR r1 = [问题记录率_B001] VAR d = ( r - r1 ) * 100 "
     "VAR cmp = SWITCH ( b, \"B002\", \"，较 B001 的 \" & FORMAT ( r1, \"0.00%\" ) "
     "& IF ( d >= 0, \" 上升 \", \" 下降 \" ) & FORMAT ( ABS ( d ), \"0.00\" ) & \" 个百分点\", "
     "\"B001\", \"（B001 为基准批次）\", \"\" ) "
     "VAR worst = TOPN ( 1, FILTER ( VALUES ( dim_area[area_id] ), NOT ISBLANK ( [综合得分] ) ), [综合得分], ASC ) "
     "VAR worstTxt = CONCATENATEX ( worst, dim_area[area_id] & \"（\" & FORMAT ( [综合得分], \"0.0\" ) & \" 分）\", \"、\" ) "
     # 得分按 片区 × 批次 计算，没有小组维度；选了小组时明说，避免"一半随筛选变、一半不变"却看不出来
     "VAR teamNote = IF ( ISFILTERED ( dim_team[team_id] ), \"（按片区计，不分小组）\", \"\" ) "
     "RETURN [当前口径] & \"。问题记录率 \" & FORMAT ( r, \"0.00%\" ) & cmp "
     "& \"；High 问题 \" & FORMAT ( [High问题数], \"#,0\" ) & \" 条；综合得分 \" & FORMAT ( [综合得分], \"0.0\" ) "
     "& teamNote & \"，最低片区 \" & worstTxt & \"，建议优先返工。\"",
     None),
    ("地块数", "COUNTROWS ( fact_version_change )", "#,0"),
    ("可比较地块数",
     "CALCULATE ( [地块数], fact_version_change[compare_status] IN { \"STABLE\", \"REAL_CHANGE\", \"SUSPECT_ERROR\" } )",
     "#,0"),
    ("真实变化地块数", "CALCULATE ( [地块数], fact_version_change[compare_status] = \"REAL_CHANGE\" )", "#,0"),
    ("疑似错误地块数", "CALCULATE ( [地块数], fact_version_change[compare_status] = \"SUSPECT_ERROR\" )", "#,0"),
    ("新增地块数", "CALCULATE ( [地块数], fact_version_change[compare_status] = \"NEW\" )", "#,0"),
    ("消失地块数", "CALCULATE ( [地块数], fact_version_change[compare_status] = \"REMOVED\" )", "#,0"),
    ("疑似错误率", "DIVIDE ( [疑似错误地块数], [可比较地块数] )", "0.00%"),
    ("图形面积变化率", "AVERAGE ( fact_version_change[geom_change_pct] )", "0.0"),
    ("上报面积变化率", "AVERAGE ( fact_version_change[reported_change_pct] )", "0.0"),
]


def col_types(table: str):
    """根据 CSV 推断每列类型：(列名, TMDL dataType, M 类型, 格式)。"""
    df = pd.read_csv(DATA_DIR / f"{table}.csv", encoding="utf-8-sig", nrows=2000)
    out = []
    for c, dt in df.dtypes.items():
        s = str(dt)
        if c in DATE_COLS:
            out.append((c, "dateTime", "type date", "yyyy-mm-dd"))
        elif s == "bool":
            out.append((c, "boolean", "type logical", None))
        elif s.startswith("int"):
            out.append((c, "int64", "Int64.Type", "0"))
        elif s.startswith("float"):
            out.append((c, "double", "type number", None))
        else:
            out.append((c, "string", "type text", None))
    return out


def table_tmdl(table: str) -> str:
    cols = col_types(table)
    hidden = HIDE_COLS.get(table, set())
    lines = [f"table {table}", f"\tlineageTag: {tag('t', table)}", ""]
    for c, dtype, _, fmt in cols:
        lines += [f"\tcolumn {q(c)}", f"\t\tdataType: {dtype}"]
        if fmt:
            lines.append(f"\t\tformatString: {fmt}")
        if c in hidden:
            lines.append("\t\tisHidden")
        lines += [f"\t\tlineageTag: {tag('c', table, c)}", "\t\tsummarizeBy: none",
                  f"\t\tsourceColumn: {c}", ""]
    type_list = ", ".join('{"%s", %s}' % (c, m) for c, _, m, _ in cols)
    num_cols = ", ".join('"%s"' % c for c, d, _, _ in cols if d in ("double", "int64", "dateTime"))
    m = [
        "let",
        f'    源 = Csv.Document(File.Contents(DataFolder & "{table}.csv"), [Delimiter = ",", Encoding = 65001, QuoteStyle = QuoteStyle.Csv]),',
        "    提升标题 = Table.PromoteHeaders(源, [PromoteAllScalars = true]),",
        f'    类型 = Table.TransformColumnTypes(提升标题, {{{type_list}}}, "en-US")' + ("," if num_cols else ""),
    ]
    if num_cols:
        # inf、空字符串等无法转换的值 → null（例如上报面积为 0 时的变化率）
        m.append("    去错误 = Table.ReplaceErrorValues(类型, List.Transform({%s}, each {_, null}))" % num_cols)
        m += ["in", "    去错误"]
    else:
        m += ["in", "    类型"]
    lines += [f"\tpartition {table} = m", "\t\tmode: import", "\t\tsource ="]
    lines += ["\t\t\t\t" + x for x in m]
    lines += ["", "\tannotation PBI_ResultType = Table", ""]
    return "\n".join(lines)


def measures_tmdl() -> str:
    lines = [f"table {q(MT)}", f"\tlineageTag: {tag('t', MT)}", ""]
    for name, dax, fmt in MEASURES:
        lines.append(f"\tmeasure {q(name)} = {dax}")
        if fmt:
            lines.append(f"\t\tformatString: {fmt}")
        lines += [f"\t\tlineageTag: {tag('m', name)}", ""]
    lines += [
        "\tcolumn _", "\t\tdataType: string", "\t\tisHidden",
        f"\t\tlineageTag: {tag('c', MT, '_')}", "\t\tsummarizeBy: none", "\t\tsourceColumn: _", "",
        f"\tpartition {q(MT)} = m", "\t\tmode: import", "\t\tsource =",
        '\t\t\t\t#table(type table [_ = text], {})', "",
        "\tannotation PBI_ResultType = Table", "",
    ]
    return "\n".join(lines)


LOCAL_PATH = False


def build_semantic_model():
    d = SM / "definition"
    write(d / "database.tmdl", "database\n\tcompatibilityLevel: 1606\n\n")
    write(d / "cultures" / "zh-CN.tmdl", "cultureInfo zh-CN\n\n")
    ref_tables = "\n".join(f"ref table {q(t) if t == MT else t}" for t in [MT] + TABLES)
    write(d / "model.tmdl", "\n".join([
        "model Model",
        "\tculture: zh-CN",
        "\tdefaultPowerBIDataSourceVersion: powerBI_V3",
        "\tsourceQueryCulture: zh-CN",
        "\tdataAccessOptions",
        "\t\tlegacyRedirects",
        "\t\treturnErrorValuesAsNull",
        "",
        "annotation __PBI_TimeIntelligenceEnabled = 0",
        "",
        'annotation PBI_QueryOrder = ["DataFolder",' + ",".join(f'"{t}"' for t in TABLES + [MT]) + "]",
        "",
        ref_tables,
        "",
        "ref cultureInfo zh-CN",
        "",
    ]))
    # 数据文件夹参数：换电脑后只需在"转换数据 → 编辑参数"里改这一处。
    # 默认写占位路径，避免把本机用户目录写进仓库；--local 时才写当前机器的真实路径
    folder = (str(DATA_DIR).rstrip("\\/") + "\\") if LOCAL_PATH else DATA_FOLDER_PLACEHOLDER
    folder_m = folder.replace('"', '""')
    write(d / "expressions.tmdl", "\n".join([
        f'expression DataFolder = "{folder_m}" meta [IsParameterQuery = true, Type = "Text", IsParameterQueryRequired = true]',
        f"\tlineageTag: {tag('e', 'DataFolder')}",
        "",
        "\tannotation PBI_ResultType = Text",
        "",
    ]))
    for t in TABLES:
        write(d / "tables" / f"{t}.tmdl", table_tmdl(t))
    write(d / "tables" / f"{MT}.tmdl", measures_tmdl())
    rel = []
    for ft, fc, tt, tc in RELATIONSHIPS:
        rel += [f"relationship {tag('r', ft, fc, tt)}", f"\tfromColumn: {ft}.{fc}", f"\ttoColumn: {tt}.{tc}", ""]
    write(d / "relationships.tmdl", "\n".join(rel))
    wjson(SM / "definition.pbism", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/semanticModel/definitionProperties/1.0.0/schema.json",
        "version": "4.2", "settings": {}})
    wjson(SM / ".platform", platform("SemanticModel", "自然资源调查数据质量"))


def platform(kind, display):
    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/gitIntegration/platformProperties/2.0.0/schema.json",
        "metadata": {"type": kind, "displayName": display},
        "config": {"version": "2.0", "logicalId": tag("platform", kind)},
    }


# ---------------------------------------------------------------------------
# 2. 报表：字段引用和视觉对象的小工具
# ---------------------------------------------------------------------------

def C(table, column):
    return {"Column": {"Expression": {"SourceRef": {"Entity": table}}, "Property": column}}


def M(measure):
    return {"Measure": {"Expression": {"SourceRef": {"Entity": MT}}, "Property": measure}}


def ref(field):
    k = "Column" if "Column" in field else "Measure"
    return field[k]["Expression"]["SourceRef"]["Entity"] + "." + field[k]["Property"]


def proj(field, display=None):
    p = {"field": field, "queryRef": ref(field), "nativeQueryRef": field[next(iter(field))]["Property"]}
    if display:
        p["displayName"] = display
    return p


def lit(v):
    if isinstance(v, bool):
        s = "true" if v else "false"
    elif isinstance(v, (int, float)):
        s = f"{v}D"
    else:
        s = "'" + str(v).replace("'", "''") + "'"
    return {"expr": {"Literal": {"Value": s}}}


def color(hex_):
    return {"solid": {"color": lit(hex_)}}


def title(text, size=11):
    return {
        "title": [{"properties": {"show": lit(True), "text": lit(text), "fontSize": lit(size),
                                  "bold": lit(True)}}],
        "subTitle": [{"properties": {"show": lit(False)}}],
    }


class Page:
    W, H = 1280, 720

    def __init__(self, key, display):
        self.key, self.display, self.visuals = key, display, []

    def add(self, name, vtype, x, y, w, h, roles=None, objects=None, vco=None, sort=None,
            filters=None, sync=None):
        v = {"visualType": vtype, "drillFilterOtherVisuals": True}
        if roles:
            v["query"] = {"queryState": {r: {"projections": ps} for r, ps in roles.items()}}
            if sort:
                v["query"]["sortDefinition"] = {
                    "sort": [{"field": f, "direction": d} for f, d in sort], "isDefaultSort": False}
        if objects:
            v["objects"] = objects
        if vco:
            v["visualContainerObjects"] = vco
        if sync:
            v["syncGroup"] = {"groupName": sync, "fieldChanges": True, "filterChanges": True}
        container = {
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/visualContainer/2.13.0/schema.json",
            "name": name,
            "position": {"x": x, "y": y, "z": len(self.visuals) * 1000, "height": h, "width": w,
                         "tabOrder": len(self.visuals) * 1000},
            "visual": v,
        }
        if filters:
            container["filterConfig"] = {"filters": filters}
        self.visuals.append(container)

    # -- 常用组件 --
    def text(self, name, x, y, w, h, runs):
        """runs: [(文字, 字号pt, 是否加粗, 颜色)] 每个元素一个段落。"""
        paras = []
        for t, size, bold, col in runs:
            style = {"fontSize": f"{size}pt", "fontFamily": "Microsoft YaHei"}
            if bold:
                style["fontWeight"] = "bold"
            if col:
                style["color"] = col
            paras.append({"textRuns": [{"value": t, "textStyle": style}]})
        self.add(name, "textbox", x, y, w, h, objects={"general": [{"properties": {"paragraphs": paras}}]})

    def header(self, title_text, question):
        self.text("title", 16, 8, 510, 62, [(title_text, 18, True, "#1F2933"),
                                             (question, 10, False, "#52606D")])

    def footer(self):
        self.text("footer", 16, 692, 1248, 24, [(
            "数据集依据业务场景重新构造，不含原公司数据；阈值和权重为项目自定义。坐标：EPSG:4547（CGCS2000 / 3° 高斯-克吕格，CM 114°E）。",
            8, False, "#7B8794")])

    def slicer(self, name, field, x, y, w, h, label, single=False, default=None, sync=None, dropdown=True):
        objects = {
            "data": [{"properties": {"mode": lit("Dropdown" if dropdown else "Basic")}}],
            "header": [{"properties": {"show": lit(True), "text": lit(label), "textSize": lit(8)}}],
            "items": [{"properties": {"textSize": lit(9)}}],
        }
        if single:
            objects["selection"] = [{"properties": {"singleSelect": lit(True)}}]
        if default is not None:
            ent = field["Column"]["Expression"]["SourceRef"]["Entity"]
            objects["general"] = [{"properties": {"filter": {"filter": {
                "Version": 2,
                "From": [{"Name": "s", "Entity": ent, "Type": 0}],
                "Where": [{"Condition": {"In": {
                    "Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "s"}},
                                                "Property": field["Column"]["Property"]}}],
                    "Values": [[{"Literal": {"Value": f"'{v}'"}}] for v in default]}}}],
            }}}}]
        self.add(name, "slicer", x, y, w, h, roles={"Values": [proj(field)]}, objects=objects, sync=sync)

    # 切片器统一放在页面右上角 y=10、高 44（原来高 56，下拉框底部会碰到下面的图表）
    SL_Y, SL_W, SL_H = 10, 120, 48

    def standard_slicers(self, batch=True):
        x, y, w, h = 880, self.SL_Y, self.SL_W, self.SL_H
        if batch:
            self.slicer("slicer_batch", C("dim_batch", "batch_id"), x, y, w, h, "批次",
                        single=True, default=["B002"], sync="batch")
        self.slicer("slicer_area", C("dim_area", "area_id"), x + 130, y, w, h, "片区", sync="area")
        self.slicer("slicer_team", C("dim_team", "team_id"), x + 260, y, w, h, "小组", sync="team")

    def card(self, name, measure, x, y, w, h, label):
        self.add(name, "card", x, y, w, h, roles={"Values": [proj(M(measure), label)]},
                 objects={"labels": [{"properties": {"fontSize": lit(26), "color": color("#1F2933")}}],
                          "categoryLabels": [{"properties": {"show": lit(True), "fontSize": lit(10)}}]},
                 vco={"background": [{"properties": {"show": lit(True), "color": color("#F5F7FA")}}],
                      "border": [{"properties": {"show": lit(True), "color": color("#D9E2EC"),
                                                 "radius": lit(6)}}]})


def cat_filter(name, table, column, values):
    return {
        "name": name,
        "field": C(table, column),
        "type": "Categorical",
        "filter": {
            "Version": 2,
            "From": [{"Name": "f", "Entity": table, "Type": 0}],
            "Where": [{"Condition": {"In": {
                "Expressions": [{"Column": {"Expression": {"SourceRef": {"Source": "f"}}, "Property": column}}],
                "Values": [[{"Literal": {"Value": f"'{v}'"}}] for v in values]}}}],
        },
    }


def series_colors(series_field, mapping):
    """按图例取值指定颜色（例如 High 红、Medium 橙）。"""
    out = []
    for value, hex_ in mapping.items():
        out.append({
            "properties": {"fill": color(hex_)},
            "selector": {"data": [{"scopeId": {"Comparison": {
                "ComparisonKind": 0, "Left": series_field,
                "Right": {"Literal": {"Value": f"'{value}'"}}}}}]},
        })
    return out


def labels_on(size=9):
    # labelDisplayUnits = 1：显示原始数字，不要自动换算成"千"
    return [{"properties": {"show": lit(True), "fontSize": lit(size), "labelDisplayUnits": lit(1)}}]


PRIORITY_COLORS = {"High": "#C62828", "Medium": "#E8A33D", "Low": "#6BA4D9", "无问题": "#D3D8DE"}


# ---------------------------------------------------------------------------
# 3. 六个页面（5 个分析页 + 1 个多边形页）
# ---------------------------------------------------------------------------

def page1():
    p = Page("p1_overview", "1 质量总览")
    p.header("质量总览", "这批数据整体能不能用？比上一批好还是差？")
    p.standard_slicers()
    cards = [("记录数", "记录数"), ("综合得分", "综合得分（加权）"), ("得分变化", "较 B001 得分变化"),
             ("问题记录率", "问题记录率"), ("High问题数", "High 优先级问题数")]
    for i, (m, label) in enumerate(cards):
        p.card(f"card_{i}", m, 16 + i * 251, 84, 239, 96, label)
    area = C("dim_area", "area_id")
    p.add("bar_area_score", "clusteredBarChart", 16, 196, 616, 430,
          roles={"Category": [proj(area)], "Y": [proj(M("综合得分"))]},
          sort=[(M("综合得分"), "Descending")],
          objects={"dataPoint": [{"properties": {"fill": {"solid": {"color": {"expr": M("等级颜色")}}}},
                                  "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}}],
                   "labels": labels_on(),
                   "valueAxis": [{"properties": {"start": lit(0), "end": lit(100)}}]},
          vco=title("各片区综合得分（颜色 = 等级：A 绿 / B 蓝 / C 橙 / D 红）"))
    p.add("col_dim_compare", "clusteredColumnChart", 648, 196, 616, 430,
          roles={"Category": [proj(C("dim_rule", "quality_dimension"))],
                 "Y": [proj(M("问题数_B001"), "B001 问题数"), proj(M("问题数_B002"), "B002 问题数")]},
          sort=[(M("问题数_B002"), "Descending")],
          objects={"labels": labels_on(),
                   "dataPoint": [
                       {"properties": {"fill": color("#9FB3C8")}, "selector": {"metadata": f"{MT}.问题数_B001"}},
                       {"properties": {"fill": color("#2B5C99")}, "selector": {"metadata": f"{MT}.问题数_B002"}}]},
          vco=title("各质量维度问题数：B001 vs B002"))
    # 结论用 DAX 拼出来，切换批次 / 片区 / 小组时会跟着变（不再是写死的文字）
    p.add("conclusion", "card", 16, 634, 1248, 54, roles={"Values": [proj(M("结论文本"), "结论")]},
          objects={"labels": [{"properties": {"fontSize": lit(10), "color": color("#1F2933")}}],
                   "categoryLabels": [{"properties": {"show": lit(False)}}],
                   "wordWrap": [{"properties": {"show": lit(True)}}]},
          vco={"background": [{"properties": {"show": lit(True), "color": color("#EEF4FA")}}]})
    p.footer()
    return p


def grad_rule(m, c_min, c_max, v_min=None, v_max=None):
    """表格 / 矩阵的单元格底色渐变。
    注意：FillRule 内部直接写 {"Literal": ...}，不能再套一层 {"expr": ...}，
    否则 Power BI 整张表画不出来，而且保存 / 另存为会静默失败。"""
    def stop(c, v):
        d = {"color": lit(c)["expr"]}
        if v is not None:
            d["value"] = lit(v)["expr"]
        return d
    return {"properties": {"backColor": {"solid": {"color": {"expr": {"FillRule": {
        "Input": M(m),
        "FillRule": {"linearGradient2": {"min": stop(c_min, v_min), "max": stop(c_max, v_max),
                                         "nullColoringStrategy": {"strategy": lit("noColor")["expr"]}}}}}}}}},
        "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}], "metadata": f"{MT}.{m}"}}


def page2():
    p = Page("p2_area", "2 片区质量")
    p.header("片区质量", "哪个片区最差？差在哪一维？")
    p.standard_slicers()
    area = C("dim_area", "area_id")
    dims = ["得分_完整性", "得分_唯一性", "得分_有效性", "得分_空间", "得分_时序", "综合得分"]

    p.add("matrix_heat", "tableEx", 16, 84, 800, 602,
          roles={"Values": [proj(area, "片区"), proj(M("片区等级"), "等级")]
                 + [proj(M(m), m.replace("得分_", "")) for m in dims]
                 + [proj(M("最弱维度"), "最弱维度"), proj(M("严重空间问题数"), "严重空间问题")]},
          sort=[(M("综合得分"), "Descending")],
          objects={"values": [grad_rule(m, "#FFFFFF", "#2B5C99", 30, 100) for m in dims]
                   # 等级文字按 A 绿 / B 蓝 / C 橙 / D 红 上色
                   + [{"properties": {"fontColor": {"solid": {"color": {"expr": M("等级颜色")}}}},
                       "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}],
                                    "metadata": f"{MT}.片区等级"}}]
                   + [grad_rule("严重空间问题数", "#FFFFFF", "#E8A39B", 0, 10)],
                   "total": [{"properties": {"totals": lit(False)}}]},
          vco=title("片区五维度得分与等级（蓝色越深得分越高；严重空间问题 > 0 的片区需优先关注）"))
    p.add("bar_team", "clusteredBarChart", 832, 84, 432, 602,
          roles={"Category": [proj(C("dim_team", "team_id"))], "Y": [proj(M("问题记录率"))]},
          sort=[(M("问题记录率"), "Descending")],
          objects={"labels": labels_on(), "dataPoint": [{"properties": {"fill": color("#3A9E8F")}}]},
          vco=title("各小组问题记录率"))
    p.footer()
    return p


def page3():
    p = Page("p3_spatial", "3 空间异常")
    p.header("空间异常", "空间问题在哪里？是什么类型？")
    p.standard_slicers()
    pr = "fact_parcel_record"
    lvl = C(pr, "max_priority_level")
    p.add("scatter_map", "scatterChart", 16, 84, 700, 600,
          roles={"Category": [proj(C(pr, "record_id"))], "Series": [proj(lvl, "优先级")],
                 "X": [proj(M("东坐标"), "东坐标 E (m)")], "Y": [proj(M("北坐标"), "北坐标 N (m)")],
                 "Tooltips": [proj(M("地块编号"), "地块编号"), proj(M("所属片区"), "所属片区"),
                              proj(M("异常原因"), "异常原因")]},
          objects={"dataPoint": series_colors(lvl, PRIORITY_COLORS),
                   # labelDisplayUnits = 1：坐标显示完整米数，不要被自动缩成"千"
                   "categoryAxis": [{"properties": {"showAxisTitle": lit(True), "gridlineShow": lit(False),
                                                    "labelDisplayUnits": lit(1)}}],
                   "valueAxis": [{"properties": {"showAxisTitle": lit(True), "gridlineShow": lit(False),
                                                 "labelDisplayUnits": lit(1)}}],
                   "legend": [{"properties": {"show": lit(True), "position": lit("Top")}}]},
          vco=title("地块代表点（EPSG:4547）：悬停看地块编号、片区、异常原因，点选联动右侧"))
    # 名字沿用 donut_rule，实际是条形图：四类问题按数量排序，比环形图更好比较
    p.add("donut_rule", "clusteredBarChart", 732, 84, 532, 220,
          roles={"Category": [proj(C("dim_rule", "rule_name"))], "Y": [proj(M("空间问题数"))]},
          sort=[(M("空间问题数"), "Descending")],
          objects={"labels": labels_on(), "dataPoint": [{"properties": {"fill": color("#C4574B")}}]},
          vco=title("空间问题类型（按问题数排序）"))
    p.add("bar_area_spatial", "clusteredBarChart", 732, 316, 532, 370,
          roles={"Category": [proj(C("dim_area", "area_id"))], "Y": [proj(M("空间问题率"))]},
          sort=[(M("空间问题率"), "Descending")],
          objects={"labels": labels_on(8), "dataPoint": [{"properties": {"fill": color("#C4574B")}}]},
          vco=title("各片区空间问题率"))
    # 不再放逐条明细表：单个地块的编号、片区、异常原因在散点的悬停提示里；逐条处理去第 5 页复核清单
    p.footer()
    return p


POLYGON_SCRIPT = r"""
# Power BI 的 Python 视觉对象：把 geo_feature 表里的 WKT 画成真实多边形（EPSG:4547，单位米）。
# dataset 由 Power BI 传入（已按所选字段去重），随批次 / 片区 / 小组切片器刷新。
# 底图按记录最高优先级着色；上面叠加 S01 自相交、S02 越界部分、S03 重叠区域、S04 旧位置四类空间异常图层。
# 只用 shapely.wkt.loads / .exterior / .interiors，Shapely 1.8 和 2.x 都能运行。
import matplotlib.pyplot as plt
from matplotlib.collections import PathCollection
from matplotlib.lines import Line2D
from matplotlib.patches import Patch
from matplotlib.path import Path
from matplotlib.ticker import FuncFormatter
from shapely import wkt as shp_wkt
from shapely.geometry.polygon import orient

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False
PRIORITY = {"无问题": "#E4E7EB", "Low": "#6BA4D9", "Medium": "#E8A33D", "High": "#C62828"}
S01, S02, S03, S04 = "#6A1B9A", "#00796B", "#D81B60", "#37474F"
d = dataset


def polygons(g):
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [x for x in getattr(g, "geoms", []) if x.geom_type == "Polygon"]


def to_paths(wkts):
    # 外环 + 内环（孔洞）合成一条路径；orient 让外环逆时针、内环顺时针，填充时孔洞留空
    paths, geoms = [], []
    for w in wkts:
        g = shp_wkt.loads(w)
        geoms.append(g)
        for poly in polygons(g):
            if poly.is_valid:
                poly = orient(poly, 1.0)
            verts, codes = [], []
            for ring in [poly.exterior] + list(poly.interiors):
                xy = list(ring.coords)
                verts += xy
                codes += [Path.MOVETO] + [Path.LINETO] * (len(xy) - 2) + [Path.CLOSEPOLY]
            paths.append(Path(verts, codes))
    return paths, geoms


def layer(ftype):
    return d[d["feature_type"] == ftype].drop_duplicates("feature_id")


fig, ax = plt.subplots()
par = d[d["feature_type"] == "parcel"]
for lvl in ["无问题", "Low", "Medium", "High"]:
    s = par[par["priority_level"] == lvl]
    if len(s):
        ax.add_collection(PathCollection(
            to_paths(s["wkt"])[0], facecolors=PRIORITY[lvl], edgecolors="#9AA5B1",
            linewidths=0.15, alpha=1 if lvl == "无问题" else 0.55, zorder=2))
area = layer("area")
if len(area):
    ax.add_collection(PathCollection(to_paths(area["wkt"])[0], facecolors="none", edgecolors="#2B5C99",
                                     linewidths=1.4, zorder=4))
    for fid, w in zip(area["feature_id"], area["wkt"]):
        c = shp_wkt.loads(w).centroid
        ax.text(c.x, c.y, fid, ha="center", va="center", fontsize=9, color="#2B5C99", weight="bold",
                zorder=5, bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.6))

# 空间异常图层：形状 + 位置标记（全图比例下小面积异常也能看见）
n = {}
s4 = layer("s04_previous")
n["S04"] = len(s4)
if len(s4):
    paths, geoms = to_paths(s4["wkt"])
    ax.add_collection(PathCollection(paths, facecolors="none", edgecolors=S04, linewidths=0.9,
                                     linestyles="--", zorder=6))
    pts = [g.centroid for g in geoms]
    ax.scatter([q.x for q in pts], [q.y for q in pts], marker="o", s=30, facecolors="none", edgecolors=S04,
               linewidths=1.1, zorder=10)
s2 = layer("s02_outside")
n["S02"] = len(s2)
if len(s2):
    paths, geoms = to_paths(s2["wkt"])
    ax.add_collection(PathCollection(paths, facecolors="none", edgecolors=S02, linewidths=0.9,
                                     hatch="////", zorder=7))
    pts = [g.representative_point() for g in geoms]
    ax.scatter([q.x for q in pts], [q.y for q in pts], marker="^", s=46, c=S02, edgecolors="white",
               linewidths=0.6, zorder=10)
s3 = layer("s03_overlap")
n["S03"] = len(s3)
if len(s3):
    paths, geoms = to_paths(s3["wkt"])
    ax.add_collection(PathCollection(paths, facecolors=S03, edgecolors="black", linewidths=0.6, zorder=8))
    pts = [g.representative_point() for g in geoms]
    ax.scatter([q.x for q in pts], [q.y for q in pts], marker="D", s=34, c=S03, edgecolors="white",
               linewidths=0.6, zorder=10)
s1 = layer("s01_self_intersection")
n["S01"] = len(s1)
if len(s1):
    ax.add_collection(PathCollection(to_paths(s1["wkt"])[0], facecolors="none", edgecolors=S01,
                                     linewidths=1.6, zorder=9))
s1p = layer("s01_point")
if len(s1p):
    pts = [shp_wkt.loads(w) for w in s1p["wkt"]]
    ax.scatter([q.x for q in pts], [q.y for q in pts], marker="X", s=60, c=S01, edgecolors="white",
               linewidths=0.6, zorder=11)

ax.autoscale_view()
ax.set_aspect("equal")
fmt = FuncFormatter(lambda v, _: f"{v / 1000:,.0f} km")
ax.xaxis.set_major_formatter(fmt)
ax.yaxis.set_major_formatter(fmt)
ax.set_xlabel("东坐标 E（EPSG:4547）", fontsize=9)
ax.set_ylabel("北坐标 N（EPSG:4547）", fontsize=9)
ax.tick_params(labelsize=8)
h1 = [Patch(fc=PRIORITY[k], ec="#9AA5B1", lw=0.4, alpha=1 if k == "无问题" else 0.55, label=k)
      for k in ["High", "Medium", "Low", "无问题"]]
h1.append(Patch(fc="none", ec="#2B5C99", lw=1.4, label="片区边界"))
h2 = [Line2D([], [], marker="X", ls="", ms=8, mfc=S01, mec="white", label=f"S01 自相交（{n['S01']}）"),
      Line2D([], [], marker="^", ls="", ms=8, mfc=S02, mec="white", label=f"S02 越界部分（{n['S02']}）"),
      Line2D([], [], marker="D", ls="", ms=7, mfc=S03, mec="white", label=f"S03 重叠区域（{n['S03']}）"),
      Line2D([], [], marker="o", ls="--", ms=6, mfc="none", mec=S04, color=S04, lw=1.0,
             label=f"S04 偏移：上批位置（{n['S04']}）")]
fig.legend(handles=h1, loc="upper center", bbox_to_anchor=(0.5, 1.0), ncol=5, frameon=False, fontsize=8.5,
           title="底色 = 记录最高优先级", title_fontsize=8.5)
fig.legend(handles=h2, loc="lower center", bbox_to_anchor=(0.5, 0.0), ncol=2, frameon=False, fontsize=8.5,
           title="空间异常类型（括号内为当前筛选下的个数）", title_fontsize=8.5)
for sp in ax.spines.values():
    sp.set_color("#CBD2D9")
plt.tight_layout(rect=(0, 0.13, 1, 0.9))
plt.show()
""".strip()


def page3b():
    p = Page("p3b_polygon", "3b 地块多边形")
    p.header("地块多边形与片区边界", "形状上的问题（自相交、重叠、越界）在哪里？")
    p.standard_slicers()
    g = "geo_feature"
    fields = ["feature_type", "feature_id", "area_id", "priority_level", "wkt"]
    p.add("python_polygons", "pythonVisual", 16, 84, 760, 600,
          roles={"Values": [proj(C(g, f)) for f in fields]},
          objects={"script": [{"properties": {"source": lit(POLYGON_SCRIPT), "provider": lit("Python")}}]},
          vco=title("地块多边形与空间异常（EPSG:4547）：底色为优先级，符号为异常类型"))
    p.text("explain", 792, 84, 472, 92, [
        ("怎么读这张图", 11, True, "#1F2933"),
        ("✖ 自相交交叉点　▲ 越出所填片区的部分（斜线）　◆ 两块地的重叠区域　○ 虚线为偏移地块上一批的位置。", 9, False, "#3E4C59"),
        ("本图随切片器刷新但不能点选；选片区可放大看形状。单个地块看第 3 页悬停，逐条处理去第 5 页复核清单。", 9, False, "#3E4C59"),
    ])
    rule = C("dim_rule", "rule_name")
    # 颜色和左图符号一致：几何无效（自相交）紫、越界青、重叠洋红、偏移深灰
    p.add("bar_spatial_type", "barChart", 792, 188, 472, 496,
          roles={"Category": [proj(C("dim_area", "area_id"), "片区")], "Series": [proj(rule, "异常类型")],
                 "Y": [proj(M("空间问题数"), "空间问题数")]},
          sort=[(M("空间问题数"), "Descending")],
          objects={"dataPoint": series_colors(rule, {"几何无效": "#6A1B9A", "地块越出所属片区": "#00796B",
                                                     "地块重叠": "#D81B60", "地块空间偏移": "#37474F"}),
                   "labels": labels_on(8),
                   "legend": [{"properties": {"show": lit(True), "position": lit("Top")}}]},
          filters=[cat_filter("f_spatial", "dim_rule", "quality_dimension", ["空间"])],
          vco=title("各片区空间问题记录数（按异常类型）"))
    p.footer()
    return p


def batch_slot(p, x, w, title_text, note):
    """跨批次页面没有批次 / 小组切片器时，在同一位置放说明，保持各页筛选区一致。"""
    p.text(f"slot_{x}", x, Page.SL_Y, w, Page.SL_H, [(title_text, 9, False, "#1F2933"), (note, 9, False, "#7B8794")])


def page4():
    p = Page("p4_version", "4 版本变化")
    p.header("版本变化（B001 → B002）", "哪些地块真的变了（底图要更新），哪些变化说不通（要复核）？")
    # 与其他页同样的三个筛选位：本页比较 B001 → B002，按地块对比，不分批次、不分小组
    batch_slot(p, 880, 120, "批次", "B001 → B002")
    p.slicer("slicer_area", C("dim_area", "area_id"), 1010, Page.SL_Y, Page.SL_W, Page.SL_H, "片区", sync="area")
    batch_slot(p, 1140, 124, "小组", "不适用（按地块比较）")
    cards = [("真实变化地块数", "真实变化"), ("疑似错误地块数", "疑似错误"), ("新增地块数", "新增"),
             ("消失地块数", "消失"), ("疑似错误率", "疑似错误率（占可比较）")]
    for i, (m, label) in enumerate(cards):
        p.card(f"card_{i}", m, 16 + i * 251, 80, 239, 100, label)
    vc = "fact_version_change"
    st = C(vc, "compare_status_cn")
    status_colors = {"稳定": "#9FB3C8", "真实变化": "#2B5C99", "疑似错误": "#C62828",
                     "无法比较": "#8C8C8C", "新增": "#3A9E8F", "消失": "#E8A33D"}
    p.add("bar_status", "clusteredBarChart", 16, 188, 400, 498,
          roles={"Category": [proj(st, "比较状态")], "Y": [proj(M("地块数"))]},
          sort=[(M("地块数"), "Descending")],
          objects={"labels": labels_on(), "dataPoint": [{"properties": {"fill": color("#2B5C99")}}],
                   "valueAxis": [{"properties": {"labelDisplayUnits": lit(1)}}]},
          vco=title("六种比较状态的地块数"))
    p.add("scatter_change", "scatterChart", 432, 188, 832, 498,
          roles={"Category": [proj(C(vc, "parcel_id"))], "Series": [proj(st, "比较状态")],
                 "X": [proj(M("图形面积变化率"), "图形面积变化 %")],
                 "Y": [proj(M("上报面积变化率"), "上报面积变化 %")],
                 "Tooltips": [proj(M("无法解释变化率"), "无法解释的变化 %")]},
          objects={"dataPoint": series_colors(st, status_colors),
                   "categoryAxis": [{"properties": {"start": lit(-80), "end": lit(320)}}],
                   "valueAxis": [{"properties": {"start": lit(-80), "end": lit(320)}}],
                   "legend": [{"properties": {"show": lit(True), "position": lit("Top")}}]},
          filters=[cat_filter("f_cmp", vc, "compare_status", ["STABLE", "REAL_CHANGE", "SUSPECT_ERROR"])],
          vco=title("图形面积变化 vs 上报面积变化：真实变化在对角线上，疑似错误偏离（已列入第 5 页复核清单）"))
    p.footer()
    return p


def page5():
    p = Page("p5_review", "5 复核清单")
    p.header("复核清单", "复核人员先处理哪一条？")
    # 本页专属筛选放在左边，批次 / 片区 / 小组与其他页同一位置、同步
    p.slicer("slicer_priority", C("fact_issue", "priority_level"), 620, Page.SL_Y, Page.SL_W, Page.SL_H, "优先级",
             default=["High"])
    p.slicer("slicer_dim", C("dim_rule", "quality_dimension"), 750, Page.SL_Y, Page.SL_W, Page.SL_H, "质量维度")
    p.standard_slicers()
    lvl = C("fact_issue", "priority_level")
    p.add("bar_team_priority", "barChart", 16, 84, 500, 250,
          roles={"Category": [proj(C("dim_team", "team_id"))], "Series": [proj(lvl, "优先级")],
                 "Y": [proj(M("问题数"))]},
          objects={"dataPoint": series_colors(lvl, PRIORITY_COLORS), "labels": labels_on(8)},
          vco=title("各小组问题数（按优先级）"))
    p.add("matrix_rule", "pivotTable", 532, 84, 732, 250,
          roles={"Rows": [proj(C("dim_rule", "rule_name"), "规则")], "Columns": [proj(lvl, "优先级")],
                 "Values": [proj(M("问题数"))]},
          objects={"values": [grad_rule("问题数", "#FFFFFF", "#E8A39B")]},
          vco=title("每类问题的优先级分布"))
    fi = "fact_issue"
    cols = [("priority_level", "优先级"), ("priority_score", "得分"), ("issue_id", "问题编号"),
            ("area_id", "片区"), ("team_id", "小组"), ("rule_id", "规则"),
            ("issue_description", "问题描述"), ("s_severity", "S"), ("i_impact", "I"),
            ("r_recurrence", "R"), ("parcel_area_ha", "面积 ha"), ("review_status", "复核状态")]
    p.add("table_review", "tableEx", 16, 348, 1248, 338,
          roles={"Values": [proj(C(fi, c), d) for c, d in cols]},
          sort=[(C(fi, "priority_sort"), "Ascending"), (C(fi, "priority_score"), "Descending")],
          vco=title("复核清单（优先级 = 0.5×严重度 S + 0.3×影响面积 I + 0.2×重复出现 R）"))
    p.footer()
    return p


# ---------------------------------------------------------------------------
# 4. 报表外壳
# ---------------------------------------------------------------------------

def build_report(pages):
    d = RP / "definition"
    wjson(RP / "definition.pbir", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definitionProperties/2.0.0/schema.json",
        "version": "4.0",
        "datasetReference": {"byPath": {"path": f"../{NAME}.SemanticModel"}}})
    wjson(RP / ".platform", platform("Report", "自然资源调查数据质量监控看板"))
    wjson(d / "version.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/versionMetadata/1.0.0/schema.json",
        "version": "2.0.0"})

    # 主题：Power BI 自带的基础主题 + 本项目的自定义主题（配色、字体）
    base_src = TEMPLATE_BASE_THEME
    base_dst = RP / "StaticResources" / "SharedResources" / "BaseThemes" / f"{BASE_THEME}.json"
    base_dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(base_src, base_dst)
    custom = "GeospatialDQ.json"
    cdst = RP / "StaticResources" / "RegisteredResources" / custom
    cdst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(THEME_SRC, cdst)
    version_at_import = {"visual": "2.15.0", "report": "3.4.0", "page": "2.3.1"}
    wjson(d / "report.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/report/3.4.0/schema.json",
        "themeCollection": {
            "baseTheme": {"name": BASE_THEME, "reportVersionAtImport": version_at_import, "type": "SharedResources"},
            "customTheme": {"name": custom, "reportVersionAtImport": version_at_import, "type": "RegisteredResources"},
        },
        "objects": {"section": [{"properties": {"verticalAlignment": lit("Top")}}]},
        "resourcePackages": [
            {"name": "SharedResources", "type": "SharedResources",
             "items": [{"name": BASE_THEME, "path": f"BaseThemes/{BASE_THEME}.json", "type": "BaseTheme"}]},
            {"name": "RegisteredResources", "type": "RegisteredResources",
             "items": [{"name": custom, "path": custom, "type": "CustomTheme"}]},
        ],
        "settings": {
            "useStylableVisualContainerHeader": True, "exportDataMode": "AllowSummarized",
            "defaultDrillFilterOtherVisuals": True, "allowChangeFilterTypes": True,
            "useEnhancedTooltips": True, "useDefaultAggregateDisplayName": True},
    })
    wjson(d / "pages" / "pages.json", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/pagesMetadata/1.1.0/schema.json",
        "pageOrder": [p.key for p in pages], "activePageName": pages[0].key})
    for p in pages:
        pd_ = d / "pages" / p.key
        wjson(pd_ / "page.json", {
            "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/page/2.1.0/schema.json",
            "name": p.key, "displayName": p.display, "displayOption": "FitToPage",
            "height": Page.H, "width": Page.W})
        for v in p.visuals:
            wjson(pd_ / "visuals" / v["name"] / "visual.json", v)


TEMPLATE_BASE_THEME = ROOT / "dashboard" / "powerbi_assets" / f"{BASE_THEME}.json"


def main():
    global LOCAL_PATH
    LOCAL_PATH = "--local" in sys.argv[1:]
    if not TEMPLATE_BASE_THEME.exists():
        raise SystemExit(f"缺少基础主题文件：{TEMPLATE_BASE_THEME}")
    # 只清理本脚本生成的部分；.pbi 缓存和本机设置不动
    for sub in [SM / "definition", RP / "definition"]:
        if sub.exists():
            shutil.rmtree(sub)
    build_semantic_model()
    pages = [page1(), page2(), page3(), page3b(), page4(), page5()]
    build_report(pages)
    wjson(OUT / f"{NAME}.pbip", {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/pbip/pbipProperties/1.0.0/schema.json",
        "version": "1.0",
        "artifacts": [{"report": {"path": f"{NAME}.Report"}}],
        "settings": {"enableAutoRecovery": True}})
    write(OUT / ".gitignore", "**/.pbi/localSettings.json\n**/.pbi/cache.abf\n")
    n_vis = sum(len(p.visuals) for p in pages)
    print(f"已生成 {OUT}")
    if LOCAL_PATH:
        print("  DataFolder = 本机路径（--local）：这样生成的 expressions.tmdl 不要提交")
    else:
        print(f"  DataFolder = 占位路径 {DATA_FOLDER_PLACEHOLDER}")
        print("  打开 PBIP 后：转换数据 → 编辑参数，改成本机 dashboard/data/ 的绝对路径（末尾带反斜杠），再点刷新")
    print(f"  表 {len(TABLES)} 张 + 度量值表（{len(MEASURES)} 个度量值），关系 {len(RELATIONSHIPS)} 条")
    print(f"  页面 {len(pages)} 个，视觉对象 {n_vis} 个")


if __name__ == "__main__":
    main()
