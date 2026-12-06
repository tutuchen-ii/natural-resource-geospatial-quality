# 多区域自然资源调查数据质量评估与空间异常识别

**Multi-region Natural Resources Survey Data Quality Assessment & Geospatial Anomaly Detection**

> **数据说明**：出于保密要求，本项目不使用原公司任何数据。数据集依据实习期间接触的业务场景重新构造：表结构、编码体系、批次流程和常见质量问题均参照实际业务设计，数值由可复现的脚本生成。区域编码以 `SIM` 开头、坐标采用项目自定义的局部平面坐标系（单位：米），不对应真实行政区或地理位置；9 类土地类别、各类阈值与权重为项目自定义口径。

## 项目进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 业务定义、数据字典、数据集构造（含异常注入与真值） | ✅ 完成 |
| 2 | DuckDB 建库、数据标准化、SQL 质量检查 | ✅ 完成 |
| 3 | GeoPandas / Shapely 空间分析 | ⏳ |
| 4 | 版本比较、质量评分、异常分级、敏感性分析 | ⏳ |
| 5 | Power BI 看板、分析报告 | ⏳ |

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

## 第二阶段：SQL 质量检查

```bash
python src/run_sql.py sql/01_create_tables.sql        # 原始层入库 + 初步探查
python src/run_sql.py sql/02_data_standardization.sql # 标准化层：编码映射、单位换算、类型转换
python src/run_sql.py sql/03_completeness_check.sql   # 完整性
python src/run_sql.py sql/04_uniqueness_check.sql     # 唯一性
python src/run_sql.py sql/05_validity_check.sql       # 有效性
python src/run_sql.py sql/06_consistency_check.sql    # 一致性（纯 SQL 鞋带公式计算图形面积）
python src/run_sql.py sql/07_quality_issue.sql        # 规则表、质量问题表、质量汇总、99 组合统计
python src/run_sql.py sql/90_evaluate_sql_rules.sql   # 用真值评估规则（唯一读取 ground_truth 的文件）
```

SQL 规则评估结果（记录级）：

| 规则 | 目标异常 | Precision | Recall | 说明 |
|---|---|---|---|---|
| M01–M03 完整性 | MISSING_FIELD | 1.00 | 1.00 | |
| U01 唯一性 | DUPLICATE_ID | 1.00 | 1.00 | |
| V01 非法编码 | INVALID_CODE | 1.00 | 1.00 | |
| V02 非法面积 | INVALID_AREA | 1.00 | 1.00 | |
| V03 日期不合理 | INVALID_DATE | 1.00 | 1.00 | |
| C01 面积不一致 | AREA_MISMATCH | 0.52 | 1.00 | 其余命中均为几何无效（41）和版本面积突变（34），没有命中正常记录 |

尚未被 SQL 规则覆盖的异常：地块重叠、越界、空间偏移，将在第三阶段用 GeoPandas / Shapely 检测。规则说明见 [质量规则](docs/quality_rules.md)。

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
