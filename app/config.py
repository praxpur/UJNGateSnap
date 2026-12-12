# -*- coding: utf-8 -*-
"""全局常量、接口地址与静态资源路径配置。"""
import os
import sys

APP_NAME = "出入影记"
APP_NAME_EN = "UJNGateSnap"

REPO_URL = "https://github.com/PaleVerge/DormKeeper"
BLOG_URL = "https://blog.proletlib.xyz/"

BASE_URL = "https://ssgl.ujn.edu.cn"
LIST_API = BASE_URL + "/dams/wx/v1/student/attendance/status/list"
DETAIL_API = BASE_URL + "/dams/wx/v1/student/attendance/status/detail"
UID_API = BASE_URL + "/dcs/wx/v1/token/getWxLoginUniqueId"

# 1: 正常, 2: 晚归, 3: 请假, 4: 未出, 5: 未归（仅抓拍含照片的 1/2/5 状态）
WANT_STATUS = {1, 2, 5}
STATUS_NAMES = {1: "正常", 2: "晚归", 3: "请假", 4: "未出", 5: "未归"}

DEFAULT_SCAN_START = "2025/08"
DEFAULT_OUTDIR = "photos"
DEFAULT_STATE_FILE = "attendance_state.json"
DEFAULT_VIDEO_NAME = "attendance_video"

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_path(filename):
    """获取资源文件绝对路径，兼容源码运行与 PyInstaller 打包环境。"""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        candidate = os.path.join(base, filename)
        if os.path.exists(candidate):
            return candidate
    return os.path.join(PROJECT_ROOT, filename)
