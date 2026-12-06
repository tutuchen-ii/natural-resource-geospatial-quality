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

# 项目自定义的局部平面坐标系（工程坐标系），单位：米，X 向东、Y 向北。
# 用平面坐标系的好处：面积、距离可以直接用米/平方米计算，不需要经纬度投影换算。
PROJECT_CRS = pyproj.CRS.from_wkt(
    'ENGCRS["Project local grid",EDATUM["Project local datum"],CS[Cartesian,2],'
    'AXIS["easting (X)",east,ORDER[1],LENGTHUNIT["metre",1]],'
    'AXIS["northing (Y)",north,ORDER[2],LENGTHUNIT["metre",1]]]'
)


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
    return gpd.GeoDataFrame(df, geometry=geom, crs=PROJECT_CRS)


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
    return gpd.GeoDataFrame(df.drop(columns="geom_wkt"), geometry=shapely.from_wkt(df["geom_wkt"]), crs=PROJECT_CRS)


def write_hits(con, table: str, hits: pd.DataFrame):
    """把命中结果写回 DuckDB（列：record_id, rule_id, issue_description）。"""
    con.register("_hits", hits)
    con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM _hits")
    con.unregister("_hits")
