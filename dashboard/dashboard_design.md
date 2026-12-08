# Power BI 看板设计说明

**自然资源调查数据质量监控看板**（Geospatial Data Quality Monitoring Dashboard）

看板围绕项目管理人员的五个问题组织，每页回答一个（空间问题分两页：散点图负责交互，多边形图负责看形状）：

| 页 | 名称 | 回答的问题 |
|---|---|---|
| 1 | 质量总览 | 这批数据整体能不能用？比上一批好还是差？ |
| 2 | 片区质量 | 哪个片区最差？差在哪一维？ |
| 3 | 空间异常 | 空间问题在哪里？是什么类型？ |
| 3b | 地块图形 | 有形状问题的地块长什么样、落在哪个片区、是哪类空间异常？ |
| 4 | 版本变化 | 哪些地块真的变了，哪些变化说不通？ |
| 5 | 复核清单 | 复核人员先处理哪一条？ |

---

## 0. 准备工作

成品已保存为 `dashboard/powerbi/natural_resource_dq.pbix`（含数据，打开即用），导出 PDF 为 `dashboard/powerbi/natural_resource_dq.pdf`，每页截图在 `dashboard/screenshots/`。

**版面原则**：除第 5 页复核清单外，不放需要滚动的逐条明细表。单个地块的信息放在散点图的悬停提示里，逐条处理统一到第 5 页。

看板由 `python src/build_powerbi_project.py` 生成 PBIP 项目（`dashboard/powerbi/`：TMDL 语义模型 + PBIR 报告定义，纯文本，可以用 Git 看差异），在 Power BI Desktop 中打开 `NaturalResourceDQ.pbip`、刷新后另存为 `.pbix`。注意：PBIP 不保存数据，每次打开都要先点"刷新"；Power BI 开着时不要在外部改 PBIP 文件，否则它会拒绝保存。数据文件夹通过参数 `DataFolder` 指定，换电脑时只需改这一个参数。下面的手工步骤保留作参考：

1. 安装 Power BI Desktop（免费，Windows）。
2. **获取数据 → 文本/CSV**，依次导入 `dashboard/data/` 下的 12 个 CSV（含第 3b 页用的 `geo_feature`）。
3. 在 Power Query 中检查数据类型：`survey_date`、`detected_date`、`date` 为日期；`has_issue` 等 True/False 列为 True/False；面积、得分为小数。
4. 在"模型"视图中按 [数据模型说明](../docs/powerbi_model.md) 建立关系。
5. **视图 → 主题 → 浏览主题**，选择 `dashboard/theme.json`（统一配色和字体）。
6. 新建一张空表 `_度量值`，把下面的 DAX 度量值都建在这张表里，方便查找。

### 每页通用

- 右上角固定三格下拉切片器（每格 120 × 48），每页位置相同：**批次**（x=880，`dim_batch[batch_id]`，单选，默认 B002）、**片区**（x=1010，`dim_area[area_id]`）、**小组**（x=1140，`dim_team[team_id]`）。第 5 页在左边再加优先级、质量维度两格。
- 三个切片器在第 1、2、3、3b、5 页同步（同步组 batch / area / team），切换页面后选择不变。
- 第 4 页是固定的 B001 → B002 比较、按地块比较，批次和小组格子换成文字说明"B001 → B002""不适用（按地块比较）"，只保留片区切片器。
- 得分按片区计、没有小组维度：选了小组时，第 1 页结论文字会注明"（按片区计，不分小组）"。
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

High问题数 = CALCULATE ( [问题数], fact_issue[priority_level] = "High" ) + 0

-- 综合得分：按片区记录数加权平均（大片区权重大）
综合得分 =
DIVIDE (
    SUMX ( fact_area_quality, fact_area_quality[quality_score] * fact_area_quality[n_records] ),
    SUM ( fact_area_quality[n_records] )
)

-- 与上一批次比较（忽略批次切片器）
综合得分_B001 = CALCULATE ( [综合得分], dim_batch[batch_id] = "B001" )
综合得分_B002 = CALCULATE ( [综合得分], dim_batch[batch_id] = "B002" )
得分变化 = [综合得分] - [综合得分_B001]   -- 跟随批次切片器：选 B002 时就是 B002 − B001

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

-- 坐标：不能求和，也不取平均。散点图按 record_id 逐点画，每个 record_id 只有一个代表点
-- （verify_crs.py 第 8 节已检查 record_id 唯一）；多于一个值时 SELECTEDVALUE 返回空，不会画出"平均位置"
东坐标 = SELECTEDVALUE ( fact_parcel_record[easting_m] )   -- EPSG:4547，米
北坐标 = SELECTEDVALUE ( fact_parcel_record[northing_m] )

-- fact_issue 与 fact_parcel_record 不建关系，用 TREATAS 按 record_id 临时对接，取该地块的全部问题
异常原因 =
CALCULATE (
    CONCATENATEX ( fact_issue, fact_issue[rule_id] & " " & fact_issue[issue_description], "；",
        fact_issue[priority_score], DESC ),
    TREATAS ( VALUES ( fact_parcel_record[record_id] ), fact_issue[record_id] )
)
-- 空间异常原因：同上，再加 dim_rule[quality_dimension] = "空间"
-- 空间异常类型：该地块命中的空间规则，S01→自相交、S02→越界、S03→重叠、S04→偏移，用"、"连接
空间异常类型 =
VAR t = CALCULATE (
    CONCATENATEX ( VALUES ( fact_issue[rule_id] ),
        SWITCH ( fact_issue[rule_id], "S01", "自相交", "S02", "越界", "S03", "重叠", "S04", "偏移" ), "、",
        fact_issue[rule_id], ASC ),
    TREATAS ( VALUES ( fact_parcel_record[record_id] ), fact_issue[record_id] ),
    dim_rule[quality_dimension] = "空间" )
RETURN t

-- 第 2、4 页用到的片区 / 版本字段
最弱维度 = SELECTEDVALUE ( fact_area_quality[weakest_dimension] )
严重空间问题数 = SUM ( fact_area_quality[n_severe_spatial] )
无法解释变化率 = AVERAGE ( fact_version_change[unexplained_change_pct] )

-- 第 1 页动态结论（随批次、片区、小组切片器变化）
结论文本 =
VAR b = SELECTEDVALUE ( dim_batch[batch_id], "全部批次" )
VAR r = [问题记录率]
VAR r1 = [问题记录率_B001]
VAR d = ( r - r1 ) * 100
VAR cmp = SWITCH ( b,
    "B002", "，较 B001 的 " & FORMAT ( r1, "0.00%" ) & IF ( d >= 0, " 上升 ", " 下降 " ) & FORMAT ( ABS ( d ), "0.00" ) & " 个百分点",
    "B001", "（B001 为基准批次）", "" )
VAR worst = TOPN ( 1, FILTER ( VALUES ( dim_area[area_id] ), NOT ISBLANK ( [综合得分] ) ), [综合得分], ASC )
VAR worstTxt = CONCATENATEX ( worst, dim_area[area_id] & "（" & FORMAT ( [综合得分], "0.0" ) & " 分）", "、" )
-- 得分按 片区 × 批次 计算，没有小组维度；选了小组时明说
VAR teamNote = IF ( ISFILTERED ( dim_team[team_id] ), "（按片区计，不分小组）", "" )
RETURN
    [当前口径] & "。问题记录率 " & FORMAT ( r, "0.00%" ) & cmp
    & "；High 问题 " & FORMAT ( [High问题数], "#,0" ) & " 条；综合得分 " & FORMAT ( [综合得分], "0.0" )
    & teamNote & "，最低片区 " & worstTxt & "，建议优先返工。"
```

完整的 46 个度量值见 `src/build_powerbi_project.py` 中的 `MEASURES`。`High问题数` 末尾加 `+ 0`，筛选后没有 High 问题时显示 0 而不是空白。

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
| 第一行 | 5 张卡片 | `记录数`、`综合得分`、`得分变化`（较 B001）、`问题记录率`、`High问题数` | |
| 左中 | 条形图（横向） | Y 轴 `dim_area[area_id]`；X 轴 `综合得分` | 按得分降序；条形颜色用 `等级颜色` 条件格式 |
| 右中 | 簇状柱形图 | X 轴 `dim_rule[quality_dimension]`；Y 轴 `问题数`；图例 `dim_batch[batch_id]` | 两个批次各维度的问题数对比。此图需在"编辑交互"中关闭批次切片器的筛选 |
| 底部 | 卡片 | `结论文本` | 动态结论，例如无筛选时：*当前口径：B002 ｜ 片区 全部 ｜ 小组 全部。问题记录率 9.53%，较 B001 的 7.73% 上升 1.80 个百分点；High 问题 107 条；综合得分 75.4，最低片区 A010（63.9 分），建议优先返工。* 选片区 A004 时变为 7.02% vs 6.96%（上升 0.06 个百分点）、得分 82.0 |

## 3. 第 2 页：片区质量

**回答**：哪个片区最差？差在哪一维？

| 位置 | 视觉对象 | 字段 / 度量值 | 说明 |
|---|---|---|---|
| 左侧（宽 800） | 表（热力表） | `片区`、`片区等级`、五个维度得分、`综合得分`、`最弱维度`、`严重空间问题数` | 维度得分和综合得分：背景渐变白 → 深蓝（30 → 100），与 `reports/figures/phase4_quality_score_heatmap.png` 一致；等级文字用 `等级颜色` 着色；严重空间问题：白 → 浅红（0 → 10），综合分高也要关注硬伤。11 个片区全部显示，不需要滚动 |
| 右侧 | 簇状条形图 | Y 轴 `dim_team[team_id]`；X 轴 `问题记录率` | 按小组定位问题集中的来源（本数据集中 T05、T06 最高，为预设参数） |

条件格式的写法要点：PBIR 里渐变规则 `linearGradient2` 的 `min` / `max` / `nullColoringStrategy` 内部直接写 `{"Literal": ...}`，不能再套一层 `{"expr": ...}`。套了以后整张表画不出来，Power BI 的保存和另存为也会静默失败（这个坑踩过一次，生成脚本里的 `grad_rule()` 已按正确写法生成）。

## 4. 第 3 页：空间异常

**回答**：空间问题在哪里？是什么类型？

| 位置 | 视觉对象 | 字段 / 度量值 | 说明 |
|---|---|---|---|
| 左侧大图 | 散点图（当地图用） | X 轴 `东坐标`；Y 轴 `北坐标`；图例 `max_priority_level`；详细信息 `record_id`；工具提示 `地块编号`、`所属片区`、`异常原因` | 标记大小调到最小；颜色：无问题浅灰、Low 蓝、Medium 橙、High 红。关闭网格线和坐标轴标签，效果接近 `reports/figures/phase3_spatial_issue_map.png` |
| 右上 | 簇状条形图 | Y 轴 `dim_rule[rule_name]`；X 轴 `空间问题数` | 四类空间问题按数量降序（原先是环形图，改成条形图更容易比较） |
| 右下 | 条形图 | Y 轴 `dim_area[area_id]`；X 轴 `空间问题率` | 片区空间问题率，降序 |

点选散点图中的点，右侧两张图联动；单个地块的编号、片区、异常原因看悬停提示。坐标轴显示完整米数（`labelDisplayUnits = 1`）。

提示：`easting_m` / `northing_m` 是 EPSG:4547 投影坐标（米），用散点图时距离比例准确。表中也有 EPSG:4490 的 `longitude` / `latitude`，可以放进地图控件看大致位置，但地块是模拟对象，不对应真实地物。地块和片区的真实边界画在第 3b 页。

## 4b. 第 3b 页：地块图形

**回答**：高优先级地块长什么样、落在哪个片区？

| 位置 | 视觉对象 | 字段 | 说明 |
|---|---|---|---|
| 左侧大图 | Python 视觉对象（matplotlib） | `geo_feature` 的 `feature_type`、`feature_id`、`area_id`、`priority_level`、`wkt` | 解析 EPSG:4547 WKT，画片区边界（深蓝线 + 编号）和地块多边形（含内环）。底色 = 记录最高优先级（High 红、Medium 橙、Low 蓝、无问题浅灰）；符号 = 空间异常类型：S01 自相交交叉点 ×、S02 越出所填片区的部分 ▲（斜线填充）、S03 两地块重叠区域 ◆、S04 偏移（虚线为上一批位置）。图例里括号内是当前筛选下的个数；等比例坐标轴，刻度单位 km |
| 右上 | 文本框 | — | 怎么读这张图：符号含义；本图随切片器刷新但不能点选，单个地块看第 3 页悬停，逐条处理去第 5 页 |
| 右下 | 堆积条形图 | Y 轴 `dim_area[area_id]`；X 轴 空间问题记录数；图例 `dim_rule[rule_name]` | 各片区空间问题按异常类型拆开：几何无效 紫、越出所属片区 青、地块重叠 品红、空间偏移 深灰 |

局限：Python 视觉对象需要本机 Power BI 配置 Python（含 pandas、matplotlib），首次打开会提示"启用脚本视觉对象"；它是图片，不能点选或悬停。若要可交互的多边形，可换用 Shape Map（需转 TopoJSON）或 Icon Map 等自定义视觉对象。

## 5. 第 4 页：版本变化

**回答**：哪些地块真的变了（底图要更新），哪些变化说不通（要复核）？

| 位置 | 视觉对象 | 字段 / 度量值 | 说明 |
|---|---|---|---|
| 第一行 | 5 张卡片 | `真实变化地块数`、`疑似错误地块数`、新增数、消失数、疑似错误率（占可比较） | |
| 左中 | 条形图 | Y 轴 `compare_status_cn`；X 轴 行数 | 六种状态的数量 |
| 右中 | 散点图 | X 轴 `geom_change_pct`；Y 轴 `reported_change_pct`；图例 `compare_status_cn`；工具提示 `无法解释变化率` | **本页重点**：真实变化落在对角线（图形变多少，上报面积就变多少），疑似错误偏离对角线；疑似错误已列入第 5 页复核清单，本页不再放明细表 |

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

- 已保存为 `dashboard/powerbi/natural_resource_dq.pbix`，并导出 `dashboard/powerbi/natural_resource_dq.pdf`。
- 每页截图在 `dashboard/screenshots/`（page1_overview、page2_area、page3_spatial、page3b_polygon、page4_version、page5_review），由 PDF 导出页渲染，README 中引用。
- 数据更新：重新运行 `python src/run_pipeline.py`，然后在 Power BI 中点"刷新"。
