#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
小工具：执行一个 .sql 文件，把每条 SELECT 的结果打印出来。
数据库文件：data/processed/survey.duckdb（不存在会自动创建）

用法：
    python src/run_sql.py sql/01_create_tables.sql
"""
import sys
from pathlib import Path

import duckdb

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "processed" / "survey.duckdb"


def main(sql_file: str):
    text = Path(sql_file).read_text(encoding="utf-8")
    con = duckdb.connect(str(DB))
    # 相对路径（如 'data/raw/xxx.csv'）都以项目根目录为起点
    con.execute(f"SET file_search_path = '{ROOT.as_posix()}'")
    for i, stmt in enumerate(s.strip() for s in text.split(";")):
        lines = [l for l in stmt.splitlines() if not l.strip().startswith("--")]
        if not "".join(lines).strip():
            continue
        print(f"\n--- 语句 {i + 1} ---\n{stmt[:200]}{' ...' if len(stmt) > 200 else ''}")
        try:
            rel = con.sql(stmt)
            if rel is not None:
                rel.show(max_rows=40)
            else:
                print("（已执行）")
        except duckdb.Error as e:
            print(f"!! 出错了：{e}")
            con.close()
            sys.exit(1)  # 返回非零退出码，自动化流程（run_pipeline.py、CI）才能识别失败
    con.close()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "sql/01_create_tables.sql")
