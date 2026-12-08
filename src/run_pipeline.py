#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
一键按顺序运行全部质检流程（数据生成之后）。
    python src/run_pipeline.py
顺序很重要：几何有效性（Python）要在面积一致性（SQL 06）之前，
因为几何无效的地块面积没有意义。
"""
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8")
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STEPS = [
    ["sql", "sql/01_create_tables.sql"],
    ["sql", "sql/02_data_standardization.sql"],
    ["py", "src/spatial_validation.py"],
    ["sql", "sql/03_completeness_check.sql"],
    ["sql", "sql/04_uniqueness_check.sql"],
    ["sql", "sql/05_validity_check.sql"],
    ["sql", "sql/06_consistency_check.sql"],
    ["sql", "sql/07_version_compare.sql"],
    ["sql", "sql/08_quality_issue.sql"],
    ["sql", "sql/09_quality_score.sql"],
    ["sql", "sql/10_grade_priority.sql"],
    ["sql", "sql/90_evaluate_rules.sql"],
    ["py", "src/spatial_analysis.py"],
    ["py", "src/plot_quality_score.py"],
    ["py", "src/export_powerbi.py"],
    ["py", "src/plot_dashboard_mockup.py"],
    ["py", "src/verify_crs.py"],
    ["py", "src/build_powerbi_project.py"],
]

for kind, path in STEPS:
    cmd = [sys.executable, "src/run_sql.py", path] if kind == "sql" else [sys.executable, path]
    print(f"==> {path}", flush=True)
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    if r.returncode != 0:  # run_sql.py 出错时返回退出码 1
        print(r.stdout[-3000:], r.stderr[-3000:])
        sys.exit(f"失败：{path}")
    if path.endswith("90_evaluate_rules.sql") or kind == "py":
        print(r.stdout[-2500:])
print("全部完成 ✅")
