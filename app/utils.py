# -*- coding: utf-8 -*-
"""通用工具函数：日期处理、文件名清洗、URL 规范化与本地去重状态读写。"""
import json
import os
import re
from datetime import datetime


def norm_month(m):
    """统一月份分隔符为 YYYY/MM。"""
    return m.replace("-", "/")


def month_range(start, end):
    """生成从 start 到 end（含两端）的月份列表，格式 YYYY/MM。"""
    sy, sm = (int(x) for x in norm_month(start).split("/"))
    ey, em = (int(x) for x in norm_month(end).split("/"))
    out = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        out.append("%04d/%02d" % (y, m))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def clean_filename(name):
    """过滤文件名中的非法字符与空白。"""
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")


def parse_time(t):
    """解析接口返回的 ISO 格式抓拍时间。"""
    try:
        return datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def normalize_photo_url(url):
    """修正服务端返回的 http:443 等异常图片链接为标准 https。"""
    url = url.replace("http://ssgl.ujn.edu.cn:443/", "https://ssgl.ujn.edu.cn/")
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    return url


def load_state(path):
    """读取增量下载状态清单文件。"""
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"records": {}}


def save_state(path, state):
    """原子写入增量下载状态清单文件。"""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
