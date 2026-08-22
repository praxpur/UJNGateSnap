# -*- coding: utf-8 -*-
"""
济南大学宿舍管理系统 —— 考勤抓拍照片归档工具

功能:
    - 根据企业微信链接登录, 下载"正常/晚归/未归"的刷脸抓拍照片
    - 按年月分文件夹, 文件名 = 抓拍时间_设备名.jpg
    - 增量下载: 已下载的记录自动跳过, 不会重复下载或覆盖
    - 支持命令行参数, 也支持交互式(无参数时逐项提示)

用法:
    python download_attendance.py                          # 交互式
    python download_attendance.py "<完整链接>"              # 默认全量增量
    python download_attendance.py "<链接>" --start 2026-01 --end 2026-07
    python download_attendance.py "<链接>" --start 2026/01 --end 2026/07 --outdir photos

参数:
    url          企业微信完整链接(含 code), 不填则交互式输入
    --start      起始月份, 格式 YYYY-MM 或 YYYY/MM
    --end        截止月份, 默认当月
    --outdir     输出目录, 默认 photos
    --state      状态文件(用于去重), 默认 attendance_state.json

注意:
    链接里的 code 一次性且有时效, 每次重新使用请从企业微信重新复制一条新链接。
"""
import argparse
import json
import os
import re
import sys
import time
import warnings
from datetime import datetime
from urllib.parse import urlparse, parse_qs

import requests

warnings.filterwarnings("ignore")
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.backends import default_backend

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

BASE = "https://ssgl.ujn.edu.cn"
LIST_API = BASE + "/dams/wx/v1/student/attendance/status/list"
DETAIL_API = BASE + "/dams/wx/v1/student/attendance/status/detail"
UID_API = BASE + "/dcs/wx/v1/token/getWxLoginUniqueId"

WANT_STATUS = {1, 2, 5}  # 正常 / 晚归 / 未归
STATUS_NAMES = {1: "正常", 2: "晚归", 3: "请假", 4: "未出", 5: "未归"}


# ---------- 登录 ----------

def des_jsid(uniqueid: str, ts: int) -> str:
    key = ("dsmsqywx".encode("utf-8") * 3)[:24]
    raw = ("%s;%d" % (uniqueid, ts)).encode("utf-8")
    pad = 8 - len(raw) % 8
    raw += bytes([pad]) * pad
    enc = Cipher(algorithms.TripleDES(key), modes.ECB(), backend=default_backend()).encryptor()
    return (enc.update(raw) + enc.finalize()).hex()


def login(url: str):
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0", "X-Requested-With": "XMLHttpRequest"})
    s.get(url, allow_redirects=True, timeout=30)
    code = parse_qs(urlparse(url).query).get("code", [""])[0]
    if not code:
        raise SystemExit("链接里没有 code 参数, 请从企业微信复制完整链接")
    r = s.get(UID_API, params={"code": code, "type": 2}, timeout=30)
    data = r.json()
    if str(data.get("code")) != "0" or not data.get("data"):
        raise SystemExit("登录失败: %s\n可能是链接已失效, 请从企业微信重新复制一条新链接。" % data)
    uniqueid = data["data"]
    s.cookies.set("JSID", des_jsid(uniqueid, int(time.time() * 1000)),
                  domain="ssgl.ujn.edu.cn", path="/")
    return s


# ---------- 工具函数 ----------

def norm_month(m):
    return m.replace("-", "/")


def month_range(start, end):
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


def clean(name):
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")


def parse_time(t):
    try:
        return datetime.strptime(t[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


# ---------- 状态文件(去重) ----------

def load_state(path):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"records": {}}


def save_state(path, state):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


# ---------- 扫描与采集 ----------

def scan_months(session, start, end):
    """扫描月份范围, 返回 {月份: 可下载天数}"""
    result = {}
    for ym in month_range(start, end):
        try:
            r = session.get(LIST_API, params={"date": ym}, timeout=30)
            days = r.json().get("data") or []
        except Exception:
            days = []
        cnt = sum(1 for d in days if d.get("status") in WANT_STATUS)
        result[ym] = cnt
    return result


def fetch_day(session, date):
    try:
        r = session.get(DETAIL_API, params={"date": date}, timeout=30)
        return r.json().get("data") or []
    except Exception:
        return []


# ---------- 下载 ----------

def download(url, path, session):
    url = url.replace("http://ssgl.ujn.edu.cn:443/", "https://ssgl.ujn.edu.cn/")
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    try:
        r = session.get(url, timeout=60)
    except Exception as e:
        return False, "网络异常: %s" % e
    if r.status_code == 200 and len(r.content) > 1000:
        with open(path, "wb") as f:
            f.write(r.content)
        return True, ""
    if b"get img" in r.content or b"block info error" in r.content or b"read data error" in r.content:
        return False, "已清理"
    return False, "http=%d len=%d" % (r.status_code, len(r.content))


# ---------- 主流程 ----------

def run(session, start, end, outdir, state_path):
    state = load_state(state_path)
    os.makedirs(outdir, exist_ok=True)

    ok = skip = cleaned = fail = 0
    for ym in month_range(start, end):
        try:
            r = session.get(LIST_API, params={"date": ym}, timeout=30)
            lst = r.json().get("data") or []
        except Exception as e:
            print("[%s] 列表获取失败: %s" % (ym, e))
            continue
        for day in lst:
            if day.get("status") not in WANT_STATUS:
                continue
            date = day["date"]
            for rec in fetch_day(session, date):
                rid = rec.get("attendanceRecordId")
                dt = parse_time(rec.get("lastAttendanceTime") or "")
                url_img = rec.get("snappedPicUrl")
                if not rid or not dt or not url_img:
                    continue

                # 去重: 已下载(且文件仍在) / 已清理 都跳过
                prev = state["records"].get(rid)
                if prev and prev.get("status") == "ok" and os.path.exists(prev.get("file", "")):
                    skip += 1
                    continue
                if prev and prev.get("status") == "cleaned":
                    cleaned += 1
                    continue

                dev = clean(rec.get("devName") or "未知设备")
                folder = os.path.join(outdir, dt.strftime("%Y-%m"))
                os.makedirs(folder, exist_ok=True)
                path = os.path.join(folder, "%s_%s.jpg" % (dt.strftime("%Y-%m-%d_%H%M%S"), dev))

                # 文件已存在(历史下载)则回填清单并跳过
                if os.path.exists(path):
                    state["records"][rid] = {
                        "status": "ok",
                        "file": path,
                        "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "device": dev,
                        "downloaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    save_state(state_path, state)
                    skip += 1
                    continue

                succ, reason = download(url_img, path, session)
                if succ:
                    state["records"][rid] = {
                        "status": "ok",
                        "file": path,
                        "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "device": dev,
                        "downloaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    save_state(state_path, state)
                    ok += 1
                    print("OK    %s" % path)
                elif reason == "已清理":
                    state["records"][rid] = {
                        "status": "cleaned",
                        "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                        "device": dev,
                        "noted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    save_state(state_path, state)
                    cleaned += 1
                    print("跳过  %s  (服务器照片已清理)" % dt.strftime("%Y-%m-%d %H:%M:%S"))
                else:
                    fail += 1
                    print("失败  %s  (%s)" % (path, reason))

    print("-" * 40)
    print("本次: 新下载 %d, 跳过(已存在) %d, 已清理 %d, 失败 %d" % (ok, skip, cleaned, fail))
    print("输出目录: %s" % outdir)


def main():
    ap = argparse.ArgumentParser(description="考勤抓拍照片归档工具", add_help=True)
    ap.add_argument("url", nargs="?", help="企业微信完整链接(含 code)")
    ap.add_argument("--start", help="起始月份 YYYY-MM 或 YYYY/MM")
    ap.add_argument("--end", help="截止月份 YYYY-MM 或 YYYY/MM")
    ap.add_argument("--outdir", default="photos", help="输出目录, 默认 photos")
    ap.add_argument("--state", default="attendance_state.json", help="状态文件, 默认 attendance_state.json")
    a = ap.parse_args()

    url = a.url or input("请粘贴企业微信完整链接: ").strip()
    if not url:
        raise SystemExit("未提供链接。")

    print("登录中 ...")
    session = login(url)

    now = datetime.now()
    default_end = "%04d/%02d" % (now.year, now.month)

    if a.start and a.end:
        start, end = norm_month(a.start), norm_month(a.end)
    else:
        print("正在扫描可用月份 ...")
        scan = scan_months(session, "2025/08", default_end)
        avail = {m: c for m, c in scan.items() if c > 0}
        if not avail:
            raise SystemExit("未发现任何可下载的考勤记录。")
        print("各月可下载的记录数:")
        for m, c in sorted(avail.items()):
            print("  %s : %d 条" % (m, c))
        start = input("请输入起始月份(如 2026/01, 回车=最早): ").strip() or min(avail)
        end = input("请输入截止月份(如 2026/07, 回车=当月): ").strip() or default_end

    run(session, norm_month(start), norm_month(end), a.outdir, a.state)


if __name__ == "__main__":
    main()
