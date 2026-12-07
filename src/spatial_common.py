# -*- coding: utf-8 -*-
"""
空间分析的公共设置：路径、坐标系、读写函数。
"""
from pathlib import Path

import duckdb
import geopandas as gpd
import pandas as pd
import pyproj
import shapely

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "processed" / "survey.duckdb"
GPKG = ROOT / "data" / "spatial" / "survey.gpkg"
FIG_DIR = ROOT / "reports" / "figures"

# 项目统一的坐标参考系（整个项目只在这里定义一次）
#   ANALYSIS_CRS   EPSG:4547  CGCS2000 / 3-degree Gauss-Kruger CM 114E
#                  投影坐标，单位米。所有几何、面积、长度、距离、拓扑计算都在这里做。
#   GEOGRAPHIC_CRS EPSG:4490  CGCS2000 地理坐标，单位度。只用于输出经纬度、交换数据。
#                  不能在经纬度下直接算面积或距离（单位是度，不是米）。
# 注意：EPSG:4547 的官方轴顺序是"北、东"，但 GeoPandas / Shapely 内部一律是 x = 东、y = 北，
#       pyproj 转换时用 always_xy=True 保持这个顺序。
ANALYSIS_CRS = pyproj.CRS.from_epsg(4547)
GEOGRAPHIC_CRS = pyproj.CRS.from_epsg(4490)


def connect():
    return duckdb.connect(str(DB))


def read_parcels(con=None) -> gpd.GeoDataFrame:
    """从 DuckDB 标准化层读取地块，WKT -> Shapely 几何。缺几何的记录保留，geometry 为空。"""
    own = con is None
    con = con or connect()
    df = con.sql("""
        SELECT record_id, parcel_id, area_id, land_type_code, batch_id, source_team,
               reported_area_ha, geom_wkt
        FROM fact_survey_parcel
    """).df()
    if own:
        con.close()
    wkt = df.pop("geom_wkt")
    geom = shapely.from_wkt(wkt.astype(object).where(wkt.notna(), None))
    return gpd.GeoDataFrame(df, geometry=geom, crs=ANALYSIS_CRS)


def read_areas(con=None) -> gpd.GeoDataFrame:
    own = con is None
    con = con or connect()
    df = con.sql("""
        SELECT a.area_id, a.area_name, a.area_profile, a.total_area_ha, b.geom_wkt
        FROM dim_area a JOIN dim_area_boundary b USING (area_id)
        ORDER BY a.area_id
    """).df()
    if own:
        con.close()
    return gpd.GeoDataFrame(df.drop(columns="geom_wkt"), geometry=shapely.from_wkt(df["geom_wkt"]), crs=ANALYSIS_CRS)


def to_geographic(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """分析坐标（EPSG:4547）-> CGCS2000 经纬度（EPSG:4490）。"""
    if gdf.crs is None:
        raise ValueError("缺少 CRS，无法转换")
    return gdf.to_crs(GEOGRAPHIC_CRS)


def to_analysis(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """经纬度（EPSG:4490）或其他坐标 -> 分析坐标（EPSG:4547）。"""
    if gdf.crs is None:
        raise ValueError("缺少 CRS，无法转换")
    return gdf.to_crs(ANALYSIS_CRS)


def assert_analysis_crs(gdf: gpd.GeoDataFrame, name: str = "图层"):
    """米制计算之前调用：确认图层在 EPSG:4547 下，防止误用经纬度算面积。"""
    if gdf.crs is None or gdf.crs.to_epsg() != 4547:
        raise ValueError(f"{name} 的坐标系是 {gdf.crs}，米制计算必须使用 EPSG:4547")


def write_hits(con, table: str, hits: pd.DataFrame):
    """把命中结果写回 DuckDB（列：record_id, rule_id, issue_description）。"""
    con.register("_hits", hits)
    con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM _hits")
    con.unregister("_hits")
