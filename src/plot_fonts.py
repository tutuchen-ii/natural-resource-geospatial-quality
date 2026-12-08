"""
matplotlib 中文字体回退。

不同系统自带的中文字体不同（Windows：微软雅黑 / 黑体；macOS：苹方 / 冬青黑体；Linux：Noto / 文泉驿）。
直接把一串字体名写进 rcParams 时，本机没有的字体会触发 "findfont: Font family ... not found" 警告。
这里先查本机实际装了哪些，只把装了的写进去；一个中文字体都没有时只提示一次，图照常生成（中文会显示成方框）。

用法：在绘图脚本开头
    from plot_fonts import setup_chinese_font
    setup_chinese_font()
"""

import warnings

import matplotlib.pyplot as plt
from matplotlib import font_manager

CJK_CANDIDATES = [
    "Microsoft YaHei", "SimHei", "DengXian",                       # Windows
    "PingFang SC", "Hiragino Sans GB", "Heiti SC", "STHeiti",      # macOS
    "Noto Sans CJK SC", "Noto Sans SC", "Source Han Sans SC",      # Linux / 通用
    "WenQuanYi Micro Hei", "WenQuanYi Zen Hei", "Arial Unicode MS",
]


def setup_chinese_font():
    installed = {f.name for f in font_manager.fontManager.ttflist}
    found = [name for name in CJK_CANDIDATES if name in installed]
    if not found:
        warnings.warn("本机没有找到中文字体，图中的中文可能显示为方框。"
                      "可安装 Noto Sans CJK SC 或文泉驿微米黑后重新运行。", stacklevel=2)
    plt.rcParams["font.family"] = "sans-serif"
    plt.rcParams["font.sans-serif"] = found + ["DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    return found[0] if found else None
