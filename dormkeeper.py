# -*- coding: utf-8 -*-
"""
我是宿管 DormKeeper —— 考勤抓拍照片归档工具

用法:
    python dormkeeper.py                           # 图形界面(GUI)
    python dormkeeper.py "链接"                    # 命令行, 交互式选日期
    python dormkeeper.py "链接" --start 2026/01 --end 2026/07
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

APP_NAME = "我是宿管"
APP_NAME_EN = "DormKeeper"

BASE = "https://ssgl.ujn.edu.cn"
LIST_API = BASE + "/dams/wx/v1/student/attendance/status/list"
DETAIL_API = BASE + "/dams/wx/v1/student/attendance/status/detail"
UID_API = BASE + "/dcs/wx/v1/token/getWxLoginUniqueId"

WANT_STATUS = {1, 2, 5}
STATUS_NAMES = {1: "正常", 2: "晚归", 3: "请假", 4: "未出", 5: "未归"}


def des_jsid(uniqueid, ts):
    key = ("dsmsqywx".encode("utf-8") * 3)[:24]
    raw = ("%s;%d" % (uniqueid, ts)).encode("utf-8")
    pad = 8 - len(raw) % 8
    raw += bytes([pad]) * pad
    enc = Cipher(algorithms.TripleDES(key), modes.ECB(), backend=default_backend()).encryptor()
    return (enc.update(raw) + enc.finalize()).hex()


def login(url):
    s = requests.Session()
    s.headers.update({"User-Agent": "Mozilla/5.0", "X-Requested-With": "XMLHttpRequest"})
    s.get(url, allow_redirects=True, timeout=30)
    code = parse_qs(urlparse(url).query).get("code", [""])[0]
    if not code:
        raise RuntimeError("链接里没有 code 参数, 请从企业微信复制完整链接")
    r = s.get(UID_API, params={"code": code, "type": 2}, timeout=30)
    data = r.json()
    if str(data.get("code")) != "0" or not data.get("data"):
        raise RuntimeError("登录失败, 链接可能已失效, 请重新复制: %s" % data)
    uniqueid = data["data"]
    s.cookies.set("JSID", des_jsid(uniqueid, int(time.time() * 1000)),
                  domain="ssgl.ujn.edu.cn", path="/")
    return s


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


def scan_months(session, start, end):
    result = {}
    for ym in month_range(start, end):
        try:
            r = session.get(LIST_API, params={"date": ym}, timeout=30)
            days = r.json().get("data") or []
        except Exception:
            days = []
        result[ym] = sum(1 for d in days if d.get("status") in WANT_STATUS)
    return result


def fetch_day(session, date):
    try:
        r = session.get(DETAIL_API, params={"date": date}, timeout=30)
        return r.json().get("data") or []
    except Exception:
        return []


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


def run(session, start, end, outdir, state_path, log=print):
    state = load_state(state_path)
    os.makedirs(outdir, exist_ok=True)
    ok = skip = cleaned = fail = 0
    for ym in month_range(start, end):
        try:
            r = session.get(LIST_API, params={"date": ym}, timeout=30)
            lst = r.json().get("data") or []
        except Exception as e:
            log("[%s] 列表获取失败: %s" % (ym, e))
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
                if os.path.exists(path):
                    state["records"][rid] = {"status": "ok", "file": path,
                                             "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                                             "device": dev,
                                             "downloaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
                    save_state(state_path, state)
                    skip += 1
                    continue
                succ, reason = download(url_img, path, session)
                if succ:
                    state["records"][rid] = {"status": "ok", "file": path,
                                             "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                                             "device": dev,
                                             "downloaded_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
                    save_state(state_path, state)
                    ok += 1
                    log("OK    %s" % path)
                elif reason == "已清理":
                    state["records"][rid] = {"status": "cleaned",
                                             "time": dt.strftime("%Y-%m-%d %H:%M:%S"),
                                             "device": dev,
                                             "noted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
                    save_state(state_path, state)
                    cleaned += 1
                    log("跳过  %s  (服务器照片已清理)" % dt.strftime("%Y-%m-%d %H:%M:%S"))
                else:
                    fail += 1
                    log("失败  %s  (%s)" % (path, reason))
    log("-" * 40)
    log("本次: 新下载 %d, 跳过(已存在) %d, 已清理 %d, 失败 %d" % (ok, skip, cleaned, fail))
    return ok, skip, cleaned, fail


def cli_main():
    ap = argparse.ArgumentParser(description="%s %s" % (APP_NAME, APP_NAME_EN))
    ap.add_argument("url", nargs="?", help="企业微信完整链接(含 code)")
    ap.add_argument("--start", help="起始月份 YYYY-MM 或 YYYY/MM")
    ap.add_argument("--end", help="截止月份 YYYY-MM 或 YYYY/MM")
    ap.add_argument("--outdir", default="photos", help="输出目录, 默认 photos")
    ap.add_argument("--state", default="attendance_state.json", help="状态文件")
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
        for m, c in sorted(avail.items()):
            print("  %s : %d 条" % (m, c))
        start = input("请输入起始月份(如 2026/01, 回车=最早): ").strip() or min(avail)
        end = input("请输入截止月份(如 2026/07, 回车=当月): ").strip() or default_end

    run(session, norm_month(start), norm_month(end), a.outdir, a.state)


# ---------------- GUI ----------------

class _QueueStream:
    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s and s.strip():
            self.q.put(s)

    def flush(self):
        pass


def run_gui():
    import queue
    import threading
    import tkinter as tk
    from tkinter import ttk, scrolledtext, messagebox

    root = tk.Tk()
    root.title("%s %s" % (APP_NAME, APP_NAME_EN))
    root.geometry("700x620")
    root.minsize(640, 560)
    try:
        root.iconbitmap(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"))
    except Exception:
        pass

    tk.Label(root, text="%s · %s" % (APP_NAME, APP_NAME_EN),
             font=("Microsoft YaHei", 16, "bold")).pack(pady=(16, 0))
    tk.Label(root, text="考勤抓拍照片自动归档",
             font=("Microsoft YaHei", 10), fg="#666666").pack(pady=(2, 14))

    frm = tk.Frame(root)
    frm.pack(fill="x", padx=22)
    tk.Label(frm, text="登录链接", font=("Microsoft YaHei", 10)).pack(anchor="w")
    url_var = tk.StringVar()
    tk.Entry(frm, textvariable=url_var, font=("Consolas", 9)).pack(fill="x", ipady=5, pady=(4, 6))

    hint = "如何获取链接：微信 → 通讯录 → 智慧济大 → 宿舍系统 → 右上角 ··· → 复制链接"
    tk.Label(root, text=hint, font=("Microsoft YaHei", 8), fg="#999999").pack(anchor="w", padx=22)

    dfrm = tk.Frame(root)
    dfrm.pack(fill="x", padx=22, pady=14)
    tk.Label(dfrm, text="起始月份", font=("Microsoft YaHei", 9)).grid(row=0, column=0, sticky="w")
    start_var = tk.StringVar()
    tk.Entry(dfrm, textvariable=start_var, width=12, font=("Consolas", 10)).grid(row=0, column=1, padx=(6, 18))
    tk.Label(dfrm, text="截止月份", font=("Microsoft YaHei", 9)).grid(row=0, column=2, sticky="w")
    end_var = tk.StringVar()
    tk.Entry(dfrm, textvariable=end_var, width=12, font=("Consolas", 10)).grid(row=0, column=3, padx=(6, 0))
    tk.Label(dfrm, text="留空 = 自动(最早~当月), 格式如 2026/01",
             font=("Microsoft YaHei", 8), fg="#999999").grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))

    ofrm = tk.Frame(root)
    ofrm.pack(fill="x", padx=22)
    tk.Label(ofrm, text="保存目录", font=("Microsoft YaHei", 9)).pack(side="left")
    out_var = tk.StringVar(value="photos")
    tk.Entry(ofrm, textvariable=out_var, width=20, font=("Consolas", 10)).pack(side="left", padx=6)

    log = scrolledtext.ScrolledText(root, state="disabled", height=14, font=("Consolas", 9))
    log.pack(fill="both", expand=True, padx=22, pady=(16, 6))

    status_var = tk.StringVar(value="就绪")
    tk.Label(root, textvariable=status_var, anchor="w", fg="#666666",
             font=("Microsoft YaHei", 9)).pack(fill="x", padx=22, pady=(0, 6))

    q = queue.Queue()
    btn = tk.Button(root, text="开始下载", font=("Microsoft YaHei", 11, "bold"),
                    bg="#2F6FEB", fg="white", activebackground="#2459c4",
                    activeforeground="white", relief="flat", padx=30, pady=6)

    def append(txt):
        log.configure(state="normal")
        log.insert("end", txt)
        log.see("end")
        log.configure(state="disabled")

    def poll():
        try:
            while True:
                msg = q.get_nowait()
                if msg is None:
                    btn.configure(state="normal")
                    status_var.set("完成")
                    return
                append(msg)
        except queue.Empty:
            pass
        root.after(100, poll)

    def worker(url, start, end, outdir):
        old = sys.stdout
        sys.stdout = _QueueStream(q)
        try:
            q.put("登录中 ...")
            session = login(url)
            if start and end:
                s, e = norm_month(start), norm_month(end)
            else:
                now = datetime.now()
                d_end = "%04d/%02d" % (now.year, now.month)
                q.put("正在扫描可用月份 ...")
                scan = scan_months(session, "2025/08", d_end)
                avail = [m for m, c in scan.items() if c > 0]
                if not avail:
                    q.put("未发现任何可下载的考勤记录。")
                    return
                s, e = min(avail), d_end
            run(session, s, e, outdir or "photos", "attendance_state.json")
        except Exception as ex:
            q.put("出错: %s" % ex)
        finally:
            sys.stdout = old
            q.put(None)

    def on_start():
        url = url_var.get().strip()
        if not url:
            messagebox.showwarning(APP_NAME, "请先粘贴登录链接。")
            return
        btn.configure(state="disabled")
        status_var.set("运行中 ...")
        log.configure(state="normal")
        log.delete("1.0", "end")
        log.configure(state="disabled")
        threading.Thread(target=worker, args=(url, start_var.get().strip(),
                                             end_var.get().strip(), out_var.get().strip()),
                         daemon=True).start()
        root.after(100, poll)

    btn.configure(command=on_start)
    btn.pack(pady=(0, 2))
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli_main()
    else:
        run_gui()
