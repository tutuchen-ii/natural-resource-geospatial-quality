# 数据字典（Data Dictionary）

> **数据说明**：出于保密要求，本项目不使用原公司任何数据。数据集依据实习期间接触的业务场景重新构造：表结构、编码体系、批次流程和常见质量问题均参照实际业务设计，数值由可复现的脚本生成。区域编码以 `SIM` 开头，不对应真实行政区；地块坐标采用 CGCS2000 投影坐标系 EPSG:4547，整体定位在广州附近的一个模拟锚点周围，锚点只用于空间定位，地块和片区不对应任何真实地块或测绘成果；9 类土地类别、各类阈值与权重为项目自定义口径。

## 0. 数据分层与文件位置

| 层 | 目录 | 说明 | 状态 |
|---|---|---|---|
| 原始层 Raw | `data/raw/` | “各小组提交上来的原样数据”，带编码、单位不统一等问题 | 运行 `src/generate_data.py` 后生成（不入库） |
| 真值 Ground truth | `data/ground_truth/` | 植入异常与真实变化的标签，**只用于事后评估，严禁作为检测输入** | ✅ 已入库 |
| 样例 Sample | `data/sample/` | 每批次前 200 行 + 全部维度表，便于在 GitHub 直接浏览 | ✅ 已入库 |
| 标准化层 Clean | `data/processed/` | 统一编码、单位、类型后的数据（DuckDB） | 运行 `src/run_pipeline.py` 后生成（不入库，仓库中为空目录） |
| 空间层 Spatial | `data/spatial/` | GeoPackage（EPSG:4547） | 运行 `src/run_pipeline.py` 后生成（不入库，仓库中为空目录） |

几何字段在第一阶段以 **WKT 文本**（`POLYGON ((x y, ...))`）保存在 CSV 中，这样只用 pandas 就能读，第三阶段再转换成 GeoPackage。

---

## 1. `dim_area.csv`：区域维度表（11 行）

| 字段 | 类型 | 说明 | 示例 |
|---|---|---|---|
| area_id | VARCHAR | 区域唯一编号（主键） | A001 |
| area_name | VARCHAR | 区域名称 | 调查片区01 |
| area_code | VARCHAR | 区域编码：`SIM` + `99`（不与真实省级码冲突）+ 序号 | SIM990101 |
| area_level | VARCHAR | 区域层级 | 调查片区 |
| area_profile | VARCHAR | 片区功能定位，决定土地类别比例 | 城市核心区 |
| boundary_id | VARCHAR | 对应空间边界 ID（关联 `area_boundary.csv`） | BND_A001 |
| total_area_ha | DOUBLE | 区域总面积（公顷），由边界几何计算 | 2500.0 |

## 2. `area_boundary.csv`：区域边界（11 行）

| 字段 | 类型 | 说明 |
|---|---|---|
| boundary_id | VARCHAR | 边界 ID（主键） |
| area_id | VARCHAR | 所属区域 |
| geom_wkt | GEOMETRY(WKT) | 区域边界多边形（矩形，简化处理）；坐标系 EPSG:4547，单位米，顺序为（东坐标 北坐标） |

## 3. `dim_land_type.csv`：调查类别维度表（9 行）

| 字段 | 类型 | 说明 |
|---|---|---|
| land_type_code | VARCHAR | 标准类别编码 L01–L09（主键） |
| land_type_name | VARCHAR | 中文名称 |
| land_type_name_en | VARCHAR | 英文名称 |
| parent_type | VARCHAR | 上级分类：农用地 / 生态用地 / 建设用地（项目自定义分组） |
| unit | VARCHAR | 统计单位，统一为 ha |
| is_active | BOOLEAN | 是否有效 |

| 编码 | 类别 | 英文 | 上级分类 |
|---|---|---|---|
| L01 | 耕地 | Cultivated Land | 农用地 |
| L02 | 园地 | Orchard Land | 农用地 |
| L03 | 林地 | Forest Land | 农用地 |
| L04 | 草地 | Grassland | 农用地 |
| L05 | 湿地 | Wetland | 生态用地 |
| L06 | 水域 | Water Area | 生态用地 |
| L07 | 居住用地 | Residential Land | 建设用地 |
| L08 | 工业用地 | Industrial Land | 建设用地 |
| L09 | 交通及其他建设用地 | Transport & Other Construction | 建设用地 |

## 4. `dim_survey_batch.csv`：调查批次表（2 行）

| 字段 | 类型 | 说明 |
|---|---|---|
| batch_id | VARCHAR | 批次编号（主键） |
| batch_name | VARCHAR | 批次名称 |
| survey_start_date | DATE | 外业调查开始日期 |
| survey_end_date | DATE | 外业调查结束日期 |
| import_date | DATE | 数据导入日期 |
| source_type | VARCHAR | 数据来源 |
| version_no | VARCHAR | 数据版本 |

| batch_id | 名称 | 调查期 | 导入日期 | 版本 |
|---|---|---|---|---|
| B001 | 基准调查（Baseline） | 2024-03-01 ~ 2024-06-28 | 2024-07-15 | v1.0 |
| B002 | 更新调查（Update） | 2024-10-08 ~ 2024-12-20 | 2025-01-13 | v2.0 |

> 与原方案的差异：原方案只有一个 `survey_date`，这里拆成开始/结束日期，方便做“调查日期是否落在批次调查期内”的有效性检查。
> 调查日期与导入日期分开，可以分析数据更新是否及时。

## 5. `dim_source_team.csv`：外业小组（6 行）

| 字段 | 类型 | 说明 |
|---|---|---|
| team_id | VARCHAR | 小组编号 T01–T06 |
| team_name | VARCHAR | 小组名称 |

每个片区由 1 个主小组（西半部）和 1 个次小组（东半部）负责。各小组的“隐藏质量水平”不同，这是生成参数，
只记录在 `ground_truth/generation_params.json` 中，分析阶段要通过数据自己发现。

## 6. `survey_parcel_B001.csv` / `survey_parcel_B002.csv`：调查记录（原始层）

一条记录 = 一个地块在某一批次中的一次上报。这就是方案中的 `fact_survey_parcel`，但保留了“原样提交”的状态。

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| record_id | VARCHAR | 是 | 记录唯一 ID。`R1xxxxxx` = B001，`R2xxxxxx` = B002。记录顺序已打乱，ID 不泄露异常位置 |
| parcel_id | VARCHAR | 是 | 地块业务 ID，**跨批次追踪同一地块的关键字段**。同一批次内应唯一 |
| area_id | VARCHAR | 是 | 上报的所属区域 |
| land_type_code | VARCHAR | 是 | 上报的土地类别（**原始写法，未标准化**，见下文） |
| batch_id | VARCHAR | 是 | 调查批次 |
| survey_date | DATE(文本) | 是 | 调查日期 YYYY-MM-DD |
| reported_area | DOUBLE | 是 | 上报面积，单位见 `area_unit` |
| area_unit | VARCHAR | 是 | 面积单位：`ha`（公顷）或 `mu`（亩，1 ha = 15 亩） |
| perimeter_m | DOUBLE | 否 | 上报周长（米） |
| source_team | VARCHAR | 是 | 数据采集小组 |
| record_status | VARCHAR | 是 | 记录状态枚举：`SUBMITTED` / `VERIFIED` / `REVISED` |
| geom_wkt | GEOMETRY(WKT) | 是 | 地块多边形；坐标系 EPSG:4547，单位米，顺序为（东坐标 北坐标） |

### 原始层中故意保留的“标准化问题”（不是质量异常）

| 批次 | 小组 | 现象 | 第二阶段处理方式 |
|---|---|---|---|
| B001 | T05 | 类别写中文名，如 `耕地` | 映射表 → L01 |
| B001 | T06 | 类别写成 `01` | 映射表 → L01；读 CSV 时必须按字符串读，否则变成整数 1 |
| B002 | T03 | 类别写英文名，耕地有 `Cultivated Land` / `Farmland` 两种写法 | 映射表 → L01 |
| B002 | T04 | 面积用“亩”上报（`area_unit = mu`） | ÷15 换算为公顷 |

标准化之后，`reported_area` + `area_unit` 会合并成方案中的 `reported_area_ha`。

---

## 7. 真值表（`data/ground_truth/`）——只用于评估

### `record_labels.csv`：每条记录一个标签

| 字段 | 说明 |
|---|---|
| record_id / batch_id / parcel_id | 对应原始记录 |
| true_area_id | 真实所属区域（即使原始记录中 area_id 被置空也能按区域评估） |
| source_team | 采集小组 |
| planted_issue | 植入的异常类型；`NONE` 表示正常 |
| issue_class | `DETERMINISTIC`（确定性错误）或 `SUSPECT`（疑似异常，需人工核查） |
| detail | 注入细节，例如“上报面积 = 几何面积 ×1.42” |

### `true_changes.csv`：两批次之间的**真实变化**（不是错误）

| change_type | 含义 |
|---|---|
| LAND_TYPE_CHANGE | 土地类别真实变化（如耕地 → 居住用地） |
| BOUNDARY_REMEASURE | 边界重测，面积变化 5%–30%，质心基本不动 |
| NEW | B002 新增地块 |
| REMOVED | B002 中消失的地块 |

用途：版本一致性规则如果把这些真实变化也标成“疑似异常”，就能量化它的误报。

### `generation_params.json`

随机种子、各类异常注入比例、小组质量倍数等生成参数。

---

## 8. 植入异常一览

| planted_issue | 类别 | 注入方式 | 预期检测方法 |
|---|---|---|---|
| MISSING_FIELD | 确定性 | 随机置空一个必填字段（parcel_id / area_id / land_type_code / survey_date / reported_area / geom） | SQL / Pandas |
| DUPLICATE_ID | 确定性 | 同一批次内复制记录（60% 完全重复，40% 日期/面积略有差异），原记录和复制记录都标注 | SQL GROUP BY |
| INVALID_CODE | 确定性 | 类别编码设为 L99 / L10 / L00 / X01 | SQL 关联维度表 |
| INVALID_AREA | 确定性 | 上报面积为 0 或负数 | SQL |
| INVALID_DATE | 确定性 | 调查日期晚于导入日期，或为 1900-01-01 | SQL 关联批次表 |
| AREA_MISMATCH | 疑似 | 上报面积 = 几何面积 × (0.45–0.85 或 1.15–1.8) | GeoPandas 面积对比 |
| OUTSIDE_BOUNDARY | 确定性 | 片区边缘地块向外平移，部分或全部越出所属片区 | Shapely within / intersects |
| GEOMETRY_INVALID | 确定性 | 交换顶点顺序，形成自相交的“蝴蝶结”多边形 | Shapely is_valid |
| OVERLAP | 确定性 | 地块右边界推进到右侧相邻地块内部（成对标注） | 空间索引 + 交集面积 |
| VERSION_AREA_JUMP | 疑似（仅 B002） | 几何不变，上报面积 ×(0.3–0.6 或 1.6–3.0) | SQL / Python 版本对比 |
| SPATIAL_SHIFT | 疑似（仅 B002） | 未变化地块整体平移 25–90 m | 两批次质心距离 |

每条记录最多只植入一种异常（便于评估），但**一条记录可能触发多条检测规则**，例如面积突变的记录同时也会触发面积一致性规则。
