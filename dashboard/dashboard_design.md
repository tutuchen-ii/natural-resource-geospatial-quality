# Power BI 看板设计说明

**自然资源调查数据质量监控看板**（Geospatial Data Quality Monitoring Dashboard）

看板围绕项目管理人员的五个问题组织，每页回答一个：

| 页 | 名称 | 回答的问题 |
|---|---|---|
| 1 | 质量总览 | 这批数据整体能不能用？比上一批好还是差？ |
| 2 | 片区质量 | 哪个片区最差？差在哪一维？ |
| 3 | 空间异常 | 空间问题在哪里？是什么类型？ |
| 4 | 版本变化 | 哪些地块真的变了，哪些变化说不通？ |
| 5 | 复核清单 | 复核人员先处理哪一条？ |

---

## 0. 准备工作

1. 安装 Power BI Desktop（免费，Windows）。
2. **获取数据 → 文本/CSV**，依次导入 `dashboard/data/` 下的 11 个 CSV。
3. 在 Power Query 中检查数据类型：`survey_date`、`detected_date`、`date` 为日期；`has_issue` 等 True/False 列为 True/False；面积、得分为小数。
4. 在"模型"视图中按 [数据模型说明](../docs/powerbi_model.md) 建立关系。
5. **视图 → 主题 → 浏览主题**，选择 `dashboard/theme.json`（统一配色和字体）。
6. 新建一张空表 `_度量值`，把下面的 DAX 度量值都建在这张表里，方便查找。

### 每页通用

- 顶部一行切片器：**批次**（`dim_batch[batch_id]`，单选，默认 B002）、**片区**（`dim_area[area_id]`）、**小组**（`dim_team[team_id]`）。
- 在"视图 → 同步切片器"里，把批次切片器同步到第 1、2、3、5 页。第 4 页是跨批次比较，不需要批次筛选。
- 页面右下角放一行小字：*数据集依据业务场景重新构造，不含原公司数据。阈值和权重为项目自定义。*

---

## 1. DAX 度量值

```DAX
记录数 = COUNTROWS ( fact_parcel_record )

问题记录数 =
CALCULATE ( COUNTROWS ( fact_parcel_record ), fact_parcel_record[has_issue] = TRUE () )

问题记录率 = DIVIDE ( [问题记录数], [记录数] )

问题数 = COUNTROWS ( fact_issue )

空间问题记录数 =
CALCULATE ( DISTINCTCOUNT ( fact_issue[record_id] ), dim_rule[quality_dimension] = "空间" )

High问题数 = CALCULATE ( [问题数], fact_issue[priority_level] = "High" )

-- 综合得分：按片区记录数加权平均（大片区权重大）
综合得分 =
DIVIDE (
    SUMX ( fact_area_quality, fact_area_quality[quality_score] * fact_area_quality[n_records] ),
    SUM ( fact_area_quality[n_records] )
)

-- 与上一批次比较（忽略批次切片器）
综合得分_B001 = CALCULATE ( [综合得分], dim_batch[batch_id] = "B001" )
综合得分_B002 = CALCULATE ( [综合得分], dim_batch[batch_id] = "B002" )
得分变化 = [综合得分_B002] - [综合得分_B001]

问题记录率_B001 = CALCULATE ( [问题记录率], dim_batch[batch_id] = "B001" )
问题记录率_B002 = CALCULATE ( [问题记录率], dim_batch[batch_id] = "B002" )

-- 片区等级（在按片区展开的表格里使用）
片区等级 = SELECTEDVALUE ( fact_area_quality[grade] )

-- 等级颜色：用于条件格式（格式 → 背景色 → 字段值）
等级颜色 =
SWITCH ( [片区等级],
    "A", "#2E7D32",
    "B", "#6BA4D9",
    "C", "#E8A33D",
    "D", "#C62828",
    "#BDBDBD" )

-- 版本变化
可比较地块数 =
CALCULATE ( COUNTROWS ( fact_version_change ),
    fact_version_change[compare_status] IN { "STABLE", "REAL_CHANGE", "SUSPECT_ERROR" } )
真实变化地块数 = CALCULATE ( COUNTROWS ( fact_version_change ), fact_version_change[compare_status] = "REAL_CHANGE" )
疑似错误地块数 = CALCULATE ( COUNTROWS ( fact_version_change ), fact_version_change[compare_status] = "SUSPECT_ERROR" )
疑似错误率 = DIVIDE ( [疑似错误地块数], [可比较地块数] )
```

### 核对值

建好后，用以下数字检查度量值是否正确（无片区、小组筛选时）：

| 度量值 | B001 | B002 |
|---|---|---|
| 记录数 | 3,430 | 3,464 |
| 问题记录数 | 265 | 330 |
| 问题记录率 | 7.73% | 9.53% |
| 问题数 | 265 | 400 |
| 空间问题记录数 | 68 | 97 |
| High问题数 | 68 | 107 |
| 综合得分 | 80.4 | 75.4 |

版本变化（不分批次）：稳定 2,762，真实变化 214，疑似错误 70，无法比较 281，新增 106，消失 72。

---

## 2. 第 1 页：质量总览

**回答**：这批数据整体能不能用？比上一批好还是差？

设计预览（用 matplotlib 按同样的版面和数据画出，不是 Power BI 截图）：

![第 1 页设计预览](mockups/page1_overview_mockup.png)

| 位置 | 视觉对象 | 字段 / 度量值 | 说明 |
|---|---|---|---|
| 第一行 | 4 张卡片 | `记录数`、`综合得分`、`问题记录率`、`High问题数` | 综合得分卡片下方用文本框写"较 B001 −5.0"（`得分变化`） |
| 左中 | 条形图（横向） | Y 轴 `dim_area[area_id]`；X 轴 `综合得分` | 按得分降序；条形颜色用 `等级颜色` 条件格式 |
| 右中 | 簇状柱形图 | X 轴 `dim_rule[quality_dimension]`；Y 轴 `问题数`；图例 `dim_batch[batch_id]` | 两个批次各维度的问题数对比。此图需在"编辑交互"中关闭批次切片器的筛选 |
| 底部 | 文本框 | — | 一句话结论，例如：*B002 问题记录率 9.5%，高于 B001 的 7.7%；新增问题主要来自跨批次规则（空间偏移、面积突变）。* |

## 3. 第 2 页：片区质量

**回答**：哪个片区最差？差在哪一维？

| 位置 | 视觉对象 | 字段 / 度量值 | 说明 |
|---|---|---|---|
| 左侧 | 矩阵（热力表） | 行 `dim_area[area_id]`；值 `score_c`、`score_u`、`score_v`、`score_s`、`score_t`、`quality_score`（均取"平均值"） | 条件格式 → 背景色 → 渐变（白 → 深蓝，最小 30、最大 100），与 `reports/figures/phase4_quality_score_heatmap.png` 一致 |
| 右上 | 表 | `area_id`、`area_profile`、`grade`、`grade_label`、`weakest_dimension`、`n_severe_spatial` | `grade` 列用 `等级颜色` 着色；`n_severe_spatial > 0` 的单元格标红：综合分高也要关注硬伤 |
| 右下 | 簇状条形图 | Y 轴 `dim_team[team_id]`；X 轴 `问题记录率` | 按小组定位问题集中的来源（本数据集中 T05、T06 最高，为预设参数） |

## 4. 第 3 页：空间异常

**回答**：空间问题在哪里？是什么类型？

| 位置 | 视觉对象 | 字段 / 度量值 | 说明 |
|---|---|---|---|
| 左侧大图 | 散点图（当地图用） | X 轴 `fact_parcel_record[easting_m]`；Y 轴 `fact_parcel_record[northing_m]`；图例 `max_priority_level`；详细信息 `record_id` | 标记大小调到最小；颜色：无问题浅灰、Low 蓝、Medium 橙、High 红。关闭网格线和坐标轴标签，效果接近 `reports/figures/phase3_spatial_issue_map.png` |
| 右上 | 环形图 | 图例 `dim_rule[rule_name]`；值 `问题数` | 视觉级筛选器：`dim_rule[quality_dimension] = 空间` |
| 右中 | 条形图 | Y 轴 `dim_area[area_id]`；X 轴 `fact_area_quality[spatial_issue_rate_pct]`（平均值） | 片区空间问题率 |
| 右下 | 表 | `record_id`、`area_id`、`rule_id`、`issue_description` | 点击散点图中的点，表格联动显示该地块的问题明细 |

提示：`easting_m` / `northing_m` 是 EPSG:4547 投影坐标（米），用散点图时距离比例准确。表中也有 EPSG:4490 的 `longitude` / `latitude`，可以放进地图控件看大致位置，但地块是模拟对象，不对应真实地物。如需画出真实地块边界，可另外安装 Icon Map 等自定义视觉对象读取 WKT，这不是必需的。

## 5. 第 4 页：版本变化

**回答**：哪些地块真的变了（底图要更新），哪些变化说不通（要复核）？

| 位置 | 视觉对象 | 字段 / 度量值 | 说明 |
|---|---|---|---|
| 第一行 | 4 张卡片 | `真实变化地块数`、`疑似错误地块数`、新增数、消失数 | 新增、消失可用视觉级筛选器筛 `compare_status_cn` |
| 左中 | 条形图 | Y 轴 `compare_status_cn`；X 轴 行数 | 六种状态的数量 |
| 右中 | 散点图 | X 轴 `geom_change_pct`；Y 轴 `reported_change_pct`；图例 `compare_status_cn` | **本页重点**：真实变化落在对角线（图形变多少，上报面积就变多少），疑似错误偏离对角线。可加一条 y = x 的参考线 |
| 底部 | 表 | `parcel_id`、`area_id`、`compare_status_cn`、`land_type_b001`、`land_type_b002`、`reported_change_pct`、`geom_change_pct`、`unexplained_change_pct`、`not_comparable_reason` | 按 `unexplained_change_pct` 绝对值降序 |

## 6. 第 5 页：复核清单

**回答**：复核人员先处理哪一条？

| 位置 | 视觉对象 | 字段 / 度量值 | 说明 |
|---|---|---|---|
| 顶部 | 切片器 | `fact_issue[priority_level]`（按钮样式）、`dim_rule[quality_dimension]` | 默认选中 High |
| 左上 | 堆积条形图 | Y 轴 `dim_team[team_id]`；X 轴 `问题数`；图例 `priority_level` | 各小组的高优先级问题分布 |
| 右上 | 矩阵 | 行 `dim_rule[rule_name]`；列 `priority_level`；值 `问题数` | 每类问题的优先级分布 |
| 底部 | 表（主体） | `priority_level`、`priority_score`、`issue_id`、`area_id`、`team_id`、`rule_id`、`issue_description`、`s_severity`、`i_impact`、`r_recurrence`、`parcel_area_ha`、`review_status` | 按 `priority_sort` 升序、`priority_score` 降序；`priority_level` 列按 High 红 / Medium 橙 / Low 灰着色 |

`review_status` 目前全部是 PENDING（待复核）。实际使用时，复核人员在源表中更新为 CONFIRMED / FALSE_ALARM / FIXED，刷新后看板即可跟踪复核进度。

---

## 7. 完成后

- 保存为 `dashboard/natural_resource_dq.pbix`。
- 每页截图保存到 `dashboard/screenshots/`（page1_overview.png … page5_review.png），README 中引用。
- 数据更新：重新运行 `python src/run_pipeline.py`，然后在 Power BI 中点"刷新"。
