# 多区域自然资源调查数据质量评估与空间异常识别

**Multi-region Natural Resources Survey Data Quality Assessment & Geospatial Anomaly Detection**

> **数据说明**：出于保密要求，本项目不使用原公司任何数据。数据集依据实习期间接触的业务场景重新构造：表结构、编码体系、批次流程和常见质量问题均参照实际业务设计，数值由可复现的脚本生成。区域编码以 `SIM` 开头、坐标采用项目自定义的局部平面坐标系（单位：米），不对应真实行政区或地理位置；9 类土地类别、各类阈值与权重为项目自定义口径。

## 项目进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 业务定义、数据字典、数据集构造（含异常注入与真值） | ✅ 完成 |
| 2 | DuckDB 建库、数据标准化、SQL 质量检查 | ✅ 完成 |
| 3 | GeoPandas / Shapely 空间分析 | ✅ 完成 |
| 4 | 版本比较、质量评分、异常分级、敏感性分析 | ✅ 完成 |
| 5 | Power BI 看板、分析报告 | 🔄 进行中 |

📄 **[分析报告](reports/analysis_report.md)**：六个业务问题的发现、规则可靠性、建议与局限。

## 数据概览（第一阶段）

![第一阶段预览](reports/figures/phase1_overview.png)

| 维度 | 规模 |
|---|---|
| 调查片区 | 11 个 |
| 土地类别 | 9 类（简化分类） |
| 区域-类别组合 | 99 个，全部有数据 |
| 调查批次 | 2 批（B001 基准 / B002 更新） |
| 记录数 | B001 3,430 条 / B002 3,464 条 |
| 植入异常 | 11 类，B001 约 7.7% 记录、B002 约 9.5% 记录 |
| 真实变化 | 类别变化 136、边界重测 102、新增 102、消失 68 个地块 |

详见：[数据字典](docs/data_dictionary.md) · [数据生成方法](docs/data_generation.md) · [第一阶段核对报告](reports/phase1_data_check.md)

## 快速复现

```bash
pip install -r requirements.txt
python src/generate_data.py          # 生成数据集（固定随机种子，可完全复现）
python src/verify_generated_data.py  # 核对生成结果
python src/plot_preview.py           # 生成预览图
```

## 质检流程（第二、三阶段）

```bash
python src/run_pipeline.py   # 按顺序运行全部步骤
```

| 顺序 | 文件 | 内容 |
|---|---|---|
| 1 | `sql/01_create_tables.sql` | 原始层入库 + 初步探查 |
| 2 | `sql/02_data_standardization.sql` | 标准化层：编码映射、单位换算、类型转换 |
| 3 | `src/spatial_validation.py` | 空间图层（GeoPackage）+ 空间规则（S01 几何有效性、S02 区域归属、S03 重叠、S04 偏移） |
| 4 | `sql/03_completeness_check.sql` | 完整性 |
| 5 | `sql/04_uniqueness_check.sql` | 唯一性 |
| 6 | `sql/05_validity_check.sql` | 有效性 |
| 7 | `sql/06_consistency_check.sql` | 一致性（纯 SQL 鞋带公式计算图形面积，排除几何无效记录） |
| 8 | `sql/07_version_compare.sql` | 版本比较：新增/消失、类别与面积变化、四种状态、T01 |
| 9 | `sql/08_quality_issue.sql` | 规则表、质量问题表、质量汇总、99 组合统计 |
| 10 | `sql/09_quality_score.sql` | 五维质量评分 + 权重敏感性分析 |
| 11 | `sql/10_grade_priority.sql` | 片区 A–D 分级、问题复核优先级、导出优先复核清单 |
| 12 | `sql/90_evaluate_rules.sql` | 用真值评估规则（唯一读取 ground_truth 的文件） |
| 13 | `src/spatial_analysis.py` | 片区空间质量统计 + 地类分布图、异常位置图 |
| 14 | `src/plot_quality_score.py` | 质量得分热力图、权重敏感性图 |
| 15 | `src/export_powerbi.py` | 导出 Power BI 星型模型到 `dashboard/data/`（见 [数据模型说明](docs/powerbi_model.md)） |
| 16 | `src/plot_dashboard_mockup.py` | 看板第 1 页设计预览图 |

看板设计（5 页版面、DAX 度量值、核对值）见 [dashboard/dashboard_design.md](dashboard/dashboard_design.md)。

## 空间质量分析（第三阶段）

空间问题率 = 命中任一空间规则（S01–S04）的记录 / 有图形的记录。B001 为 1.99%，B002 为 2.81%（B002 多了跨批次偏移 S04 这一类）。

![各片区空间问题率](reports/figures/phase3_area_spatial_rate.png)

问题集中在 A005、A007、A009、A010。这几个片区都由误差较高的 T05、T06 参与作业；问题率最低的 A001–A003 由 T01、T02 负责。说明空间问题主要跟作业团队有关，后续复核应优先安排这几个片区。

![空间异常位置](reports/figures/phase3_spatial_issue_map.png)

![B002 地类分布](reports/figures/phase3_land_type_map.png)

## 版本比较（第四阶段）

按地块编号对比 B001 与 B002，两批都有的地块分为四种状态：

| 状态 | 判定 | 地块数 |
|---|---|---|
| 稳定 STABLE | 类别不变，图形变化 ≤ 5%，上报面积变化可由图形解释 | 2,762 |
| 真实变化 REAL_CHANGE | 类别变化，或图形变化 > 5% 且上报面积同步变化 | 214 |
| 疑似错误 SUSPECT_ERROR（T01） | 不可解释的面积变化 > 20% | 70 |
| 无法比较 NOT_COMPARABLE | 任一版本面积/图形/类别不可用、已有空间问题，或 B001 面积本身不一致 | 281 |

另有新增 106、消失 72 个地块（其中 4 个"新增"和 4 个"消失"由 parcel_id 缺失造成，不是真实变化）。

关键指标是**不可解释的面积变化** = (1 + 上报面积变化率) / (1 + 图形面积变化率) − 1。只看上报面积变化率的朴素做法，在 10% 阈值下会把 74 个边界重测地块误当成异常；改用不可解释变化后，214 个判为真实变化的地块全部正确，边界重测不再被误报。

## 质量评分（第四阶段）

每个片区按五个维度计算问题率，再换算成得分：

| 维度 | 规则 | 分母 | 权重 |
|---|---|---|---|
| 完整性 C | M01–M03 | 全部记录 | 0.20 |
| 唯一性 U | U01 | parcel_id 非空的记录 | 0.15 |
| 有效性 V | V01–V07、C01 | 全部记录 | 0.20 |
| 空间 S | S01–S04 | 有图形的记录 | 0.30 |
| 时序 T | T01 | 两批都有且可比较的地块 | 0.15 |

维度得分 = max(0, 100 − 10 × 问题率%)。问题率都在 0–6% 之间，直接用通过率会全部挤在 94–100 分，拉不开差距，所以采用扣分制。B001 没有时序维度，其余权重按比例放大。

![B002 质量得分](reports/figures/phase4_quality_score_heatmap.png)

B002 排名第一的是 A002（90 分），最后是 A010（64 分）。A008 的完整性很好（96 分），但有效性只有 41 分，说明"综合分中等"背后可能藏着单一维度的严重短板。

**权重敏感性**：换成等权重、去掉任一维度、扣分系数改为 5 或 20，前三名和后三名基本不变，排名最多移动 2 位。唯一的例外是去掉空间维度，排名最多移动 3 位、相关系数降到 0.79，说明空间质量是区分片区好坏的主要因素。

![权重敏感性](reports/figures/phase4_weight_sensitivity.png)

## 分级与复核优先级（第四阶段）

**片区分级**（项目自定义阈值）：A ≥ 90 质量良好 / B 80–89.9 基本合格 / C 70–79.9 需要复核 / D < 70 重点整改。

| 批次 | A | B | C | D |
|---|---|---|---|---|
| B002 | A002 | A001、A003、A004、A011 | A005、A006、A008 | A007、A009、A010 |

综合分只适合片区之间比较，不能替代具体规则。例如 A002 评为 A 级，但仍有 2 条严重空间错误（几何无效或越界），在 `fact_area_grade.n_severe_spatial` 中单独列出。分级表同时给出每个片区最弱的维度，作为整改方向。

**问题优先级** = 0.5 × 严重程度 S + 0.3 × 影响范围 I + 0.2 × 重复程度 R（均为 1–5 分）：

- S：规则表中的严重程度分（几何无效、越界为 5 分）
- I：地块面积在本批次中的五等分位（大地块出错影响的统计面积更大）
- R：同一片区同一规则出现的次数（越多越可能是系统性问题）

≥ 4.0 为 High（优先处理），3.0–3.99 为 Medium（安排复核），< 3.0 为 Low（常规监控）。B002 的 400 条问题中 High 107 条（26.8%）。High 问题有 77 条来自 T05、T06 两个小组，T02 为 0 条。改为三项等权重时，107 条 High 中有 103 条仍为 High。

清单见 [reports/review_priority_list_B002.csv](reports/review_priority_list_B002.csv)。

几何有效性必须在面积一致性之前检查：自相交多边形的面积没有意义。第二阶段初版没有这一顺序，C01 曾把 41 条几何无效记录也报成面积不一致（Precision 0.52）；加入 S01 并排除无效几何后，C01 的 Precision 提升到 0.71。

规则评估结果（记录级）：

| 规则 | 目标异常 | Precision | Recall | 说明 |
|---|---|---|---|---|
| M01–M03 完整性 | MISSING_FIELD | 1.00 | 1.00 | |
| U01 唯一性 | DUPLICATE_ID | 1.00 | 1.00 | |
| V01 非法编码 | INVALID_CODE | 1.00 | 1.00 | |
| V02 非法面积 | INVALID_AREA | 1.00 | 1.00 | |
| V03 日期不合理 | INVALID_DATE | 1.00 | 1.00 | |
| C01 面积不一致 | AREA_MISMATCH | 0.71 | 1.00 | 其余 34 条命中为 B002 版本面积突变，同样是真实问题 |
| S01 几何无效 | GEOMETRY_INVALID | 1.00 | 1.00 | |
| S02 越出所属片区 | OUTSIDE_BOUNDARY | 1.00 | 1.00 | 另为 25 条缺失 area_id 的记录推断片区，全部正确 |
| S03 地块重叠 | OVERLAP | 1.00 | 1.00 | 空间索引把约 580 万对候选压缩到 41 对 |
| S04 空间偏移 | SPATIAL_SHIFT | 1.00 | 1.00 | 真实边界重测质心几乎不动（IoU ≥ 0.80），不会被误报 |
| T01 面积异常变化 | VERSION_AREA_JUMP | 0.49 | 1.00 | 其余 36 条为 B002 面积不一致，同样是真实问题；T01 的价值是说明问题“出现在本批次” |

所有植入异常均至少被一条规则发现。规则说明见 [质量规则](docs/quality_rules.md)。

## 目录结构

```
├── data/
│   ├── raw/            原始层：各小组提交的原样数据（由脚本生成，不入库）
│   ├── ground_truth/   植入异常与真实变化的真值（仅用于评估）
│   ├── sample/         小样本，便于直接浏览
│   ├── processed/      标准化数据（第二阶段）
│   └── spatial/        GeoPackage（第三阶段）
├── docs/               项目背景、数据字典、生成方法
├── src/                Python 脚本
├── sql/                SQL 脚本（第二阶段）
├── notebooks/          分析 Notebook
├── dashboard/          Power BI 数据与截图
└── reports/            核对报告、分析报告、图表
```
