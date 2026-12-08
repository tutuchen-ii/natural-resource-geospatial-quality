# Power BI 数据模型（星型模型）

数据文件：`dashboard/data/*.csv`，由 `python src/export_powerbi.py` 生成（已包含在 `src/run_pipeline.py` 最后一步）。
CSV 为 UTF-8（带 BOM）编码。

## 为什么用星型模型

- **事实表**记录"发生了什么"，行数多，只存编号（外键）和数值：一条上报记录、一个质量问题、一个片区的得分。
- **维度表**描述"是谁、在哪、属于什么"，行数少：片区、类别、批次、小组、规则、日期。
- 所有事实表通过同一组维度表连接。在看板上选一个片区或一个小组，所有图表会一起筛选。
- 名称、分类只在维度表里存一份。比如规则名称改了，只需要改 `dim_rule`。

## 表清单

| 表 | 类型 | 行数 | 粒度（一行代表什么） |
|---|---|---|---|
| dim_area | 维度 | 11 | 一个调查片区 |
| dim_land_type | 维度 | 9 | 一个土地类别 |
| dim_batch | 维度 | 2 | 一个调查批次 |
| dim_team | 维度 | 6 | 一个作业小组 |
| dim_rule | 维度 | 17 | 一条质检规则（含所属质量维度、严重程度） |
| dim_date | 维度 | 578 | 一天（2023-09-01 至 2025-03-31） |
| fact_parcel_record | 事实 | 6,894 | 一个地块在一个批次的一次上报 |
| fact_issue | 事实 | 665 | 一条记录触发一条规则（含优先级） |
| fact_area_quality | 事实 | 22 | 一个片区在一个批次的质量得分与等级 |
| fact_version_change | 事实 | 3,505 | 一个地块的 B001 → B002 比较结果 |
| fact_area_landtype | 事实 | 198 | 一个片区 × 类别组合在一个批次的统计 |
| geo_feature | 图形 | 7,005 | 一个地块图形（6,873 行），或一个片区边界（132 行 = 11 片区 × 2 批次 × 6 小组，保证任意切片下边界都在） |

## 关系（在 Power BI"模型"视图中建立）

全部为 **一对多、单向筛选（维度 → 事实）**。

| 维度表.字段 | → | 事实表.字段 |
|---|---|---|
| dim_area.area_id | → | fact_parcel_record.area_id、fact_issue.area_id、fact_area_quality.area_id、fact_version_change.area_id、fact_area_landtype.area_id |
| dim_batch.batch_id | → | fact_parcel_record.batch_id、fact_issue.batch_id、fact_area_quality.batch_id、fact_area_landtype.batch_id |
| dim_team.team_id | → | fact_parcel_record.team_id、fact_issue.team_id |
| dim_land_type.land_type_code | → | fact_parcel_record.land_type_code、fact_area_landtype.land_type_code |
| dim_rule.rule_id | → | fact_issue.rule_id |
| dim_date.date | → | fact_parcel_record.survey_date |
| dim_area / dim_batch / dim_team | → | geo_feature.area_id / batch_id / team_id（第 3b 页的地块图形跟随三个切片器） |

共 18 条关系。

注意：

- **不要**在 `fact_issue` 和 `fact_parcel_record` 之间建关系（虽然都有 record_id）。两张表都已经连着 dim_area、dim_batch、dim_team，再连一条会形成多条筛选路径，Power BI 会报"关系不明确"。需要"有问题的地块"时，直接用 `fact_parcel_record.has_issue` 和 `max_priority_level` 字段；需要列出某个地块的问题原因时，用度量值里的 `TREATAS ( VALUES ( fact_parcel_record[record_id] ), fact_issue[record_id] )` 临时对接（见 `异常原因` 度量值）。
- `fact_version_change` 本身就是跨批次的比较，所以**不连** dim_batch。
- `fact_parcel_record.survey_date` 中，日期不合理（V03）的记录已置空，避免 1900 年这类日期把时间轴拉长。
- `fact_parcel_record.area_id` 已用空间推断补全缺失值（`area_id_inferred = True` 的记录）。

## 地图怎么画

`fact_parcel_record` 为每个地块提供一个代表点（外包框中心），两套坐标：

| 字段 | 坐标系 | 单位 | 用途 |
|---|---|---|---|
| easting_m | EPSG:4547 东坐标 | 米 | 散点图 X 轴 |
| northing_m | EPSG:4547 北坐标 | 米 | 散点图 Y 轴 |
| longitude | EPSG:4490 经度 | 度 | 地理位置交换 |
| latitude | EPSG:4490 纬度 | 度 | 地理位置交换 |

推荐用**散点图**：X 轴放度量值 `东坐标`，Y 轴放 `北坐标`（都是 `SELECTEDVALUE`，按 record_id 逐点取值，不求和也不平均），详细信息放 `record_id`，图例放 `max_priority_level`，效果就是一张地块分布图，距离比例准确。

需要画出地块形状时用 `geo_feature.wkt`（EPSG:4547 多边形 WKT，坐标保留 2 位小数即厘米级），在 Python 视觉对象中解析绘制（第 3b 页）。

坐标一致性由 `src/verify_crs.py` 第 8 节检查：record_id 唯一；DuckDB 中的 WKT 与 GeoPackage 完全相同；easting/northing 等于 GeoPackage 图形外包框中心（最大差 0.005 m，为四舍五入）；longitude/latitude 由 4547 → 4490 转换而来（最大差 1e-7°），范围 113.17–113.36°E、23.06–23.20°N，在广州附近；geo_feature 与 GeoPackage 一致。

注意：

- `easting_m` / `northing_m` 是投影坐标，**不能**当作经纬度放进 Power BI 的地图控件。
- `longitude` / `latitude` 可以放进地图控件，但 Bing / Azure 底图使用 WGS84，与 CGCS2000 的差异在厘米到分米级，对展示没有影响；地块和片区是模拟对象，叠在底图上只代表大致位置，不对应真实地物。
- 叠加到高德地图需要另外转换为 GCJ-02（高德开放平台使用的坐标系），本项目未做。

## 外键检查

`src/export_powerbi.py` 导出后会自动检查：事实表里的每个编号都能在维度表中找到。当前全部为 0 个不匹配。
