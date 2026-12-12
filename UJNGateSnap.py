# -*- coding: utf-8 -*-
"""
出入影记 UJNGateSnap —— 考勤抓拍照片归档工具

用法:
    python UJNGateSnap.py                           # 图形界面(GUI)
    python UJNGateSnap.py "链接"                    # 命令行, 交互式选日期
    python UJNGateSnap.py "链接" --start 2026/01 --end 2026/07
"""
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from app.cli import cli_main  # noqa: E402
from app.gui import run_gui  # noqa: E402


def main():
    if len(sys.argv) > 1:
        cli_main()
    else:
        run_gui()


if __name__ == "__main__":
    main()
