# ⚠ Ground truth：只用于事后评估

这里保存的是生成数据时“植入”的异常标签和真实变化。

- **可以**用来：计算检测规则的 Precision / Recall / F1，核对生成结果。
- **不可以**用来：作为任何质量检测规则的输入。第二、三阶段的 SQL 和 Python 检测只能读 `data/raw/`。

文件说明见 `docs/data_dictionary.md` 第 7 节。
