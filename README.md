# 多区域自然资源调查数据质量评估与空间异常识别

**Multi-region Natural Resources Survey Data Quality Assessment & Geospatial Anomaly Detection**

> ⚠ **数据声明**
> - 本项目所有数据均为 **Python 脚本生成的模拟数据**；区域、地块、外业小组均为虚构对象。
> - 区域编码以 `SIM` 开头，**不是**真实行政区划代码；坐标为虚构的局部平面坐标。
> - 数据中的异常由程序按规则注入，并保存了真值标签，用于评估检测规则。
> - 本项目**不是**广州市自然资源测绘有限公司的内部生产数据，也不代表其标准或做法。
> - 9 类土地类别、各类阈值与权重均为模拟设定，不是国家或行业标准。

## 项目进度

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 业务定义、数据字典、模拟数据生成（含异常注入与真值） | ✅ 完成 |
| 2 | DuckDB 建库、数据标准化、SQL 质量检查 | ⏳ |
| 3 | GeoPandas / Shapely 空间分析 | ⏳ |
| 4 | 版本比较、质量评分、异常分级、敏感性分析 | ⏳ |
| 5 | Power BI 看板、分析报告 | ⏳ |

## 数据概览（第一阶段）

![第一阶段预览](reports/figures/phase1_overview.png)

| 维度 | 规模 |
|---|---|
| 调查片区 | 11 个（模拟） |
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
python src/generate_data.py          # 生成模拟数据（固定随机种子，可完全复现）
python src/verify_generated_data.py  # 核对生成结果
python src/plot_preview.py           # 生成预览图
```

## 目录结构

```
├── data/
│   ├── raw/            原始层：模拟各小组提交的原样数据（由脚本生成，不入库）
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
