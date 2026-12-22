#!/usr/bin/env python3
"""兼容入口：运行当前的架构配置比较命令行冒烟检查。"""

from pathlib import Path
import runpy


if __name__ == "__main__":
    runpy.run_path(
        str(Path(__file__).with_name("smoke_architecture_compare.py")),
        run_name="__main__",
    )
