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


def probe_photo(session, url):
    url = url.replace("http://ssgl.ujn.edu.cn:443/", "https://ssgl.ujn.edu.cn/")
    if url.startswith("http://"):
        url = "https://" + url[len("http://"):]
    try:
        with session.get(url, stream=True, timeout=30) as r:
            if r.status_code == 200:
                return "ok"
            body = r.content
            if b"get img" in body or b"block info error" in body or b"read data error" in body:
                return "cleaned"
            return "error"
    except Exception:
        return "error"


def scan_detail(session, start, end, state_path, outdir="photos", by_month=True, progress=None):
    import concurrent.futures as cf
    state = load_state(state_path)
    months = month_range(start, end)

    def get_list(ym):
        try:
            r = session.get(LIST_API, params={"date": ym}, timeout=30)
            return ym, r.json().get("data") or []
        except Exception:
            return ym, []

    lists = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for ym, days in ex.map(get_list, months):
            lists[ym] = days

    dates = [d["date"] for days in lists.values() for d in days if d.get("status") in WANT_STATUS]

    def get_detail(date):
        return date, fetch_day(session, date)

    recs_by_date = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for date, recs in ex.map(get_detail, dates):
            recs_by_date[date] = recs

    result = {ym: {"new": 0, "ok": 0, "cleaned": 0} for ym in months}
    to_probe = []

    for ym in months:
        for day in lists.get(ym, []):
            if day.get("status") not in WANT_STATUS:
                continue
            for rec in recs_by_date.get(day["date"], []):
                rid = rec.get("attendanceRecordId")
                if not rid:
                    continue
                prev = state["records"].get(rid)
                url_img = rec.get("snappedPicUrl")
                if prev and prev.get("status") == "cleaned":
                    result[ym]["cleaned"] += 1
                    continue
                dt2 = parse_time(rec.get("lastAttendanceTime") or "")
                dev2 = clean(rec.get("devName") or "未知设备")
                fld = os.path.join(outdir, dt2.strftime("%Y-%m")) if by_month else outdir
                tgt = os.path.join(fld, "%s_%s.jpg" % (dt2.strftime("%Y-%m-%d_%H%M%S"), dev2)) if dt2 else None
                if prev and prev.get("status") == "ok" and tgt and os.path.exists(tgt):
                    result[ym]["ok"] += 1
                elif url_img:
                    to_probe.append((ym, rid, url_img))
                else:
                    result[ym]["cleaned"] += 1

    if progress:
        progress("共 %d 张照片需要核对云端状态, 请稍候..." % len(to_probe))

    urls = list(dict.fromkeys(u for _, _, u in to_probe))
    statuses = {}
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        statuses = dict(zip(urls, ex.map(lambda u: probe_photo(session, u), urls)))

    for ym, rid, u in to_probe:
        if statuses.get(u) == "cleaned":
            result[ym]["cleaned"] += 1
            state["records"][rid] = {"status": "cleaned",
                                     "noted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        else:
            result[ym]["new"] += 1

    save_state(state_path, state)
    return result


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


def run(session, start, end, outdir, state_path, log=print, by_month=True):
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
                if prev and prev.get("status") == "cleaned":
                    cleaned += 1
                    continue
                dev = clean(rec.get("devName") or "未知设备")
                folder = os.path.join(outdir, dt.strftime("%Y-%m")) if by_month else outdir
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


def load_font(size):
    from PIL import ImageFont
    for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
               r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\arial.ttf"):
        try:
            return ImageFont.truetype(fp, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size)
    except Exception:
        return ImageFont.load_default()


def has_video_support():
    try:
        import imageio.v2  # noqa: F401
        import imageio_ffmpeg  # noqa: F401
        import numpy  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def make_video(outdir, video_path=None, fps=2, show_name=False, custom_text="", log=print):
    if not has_video_support():
        log("此版本不含视频合成功能, 请使用完整版 DormKeeper.exe。")
        return False
    import imageio.v2 as imageio
    import numpy as np
    from PIL import Image, ImageDraw

    imgs = []
    for root, _dirs, files in os.walk(outdir):
        for f in files:
            if f.lower().endswith((".jpg", ".jpeg", ".png")):
                imgs.append(os.path.join(root, f))
    imgs.sort()
    if not imgs:
        log("未找到任何图片, 无法合成视频。")
        return False
    if video_path is None:
        video_path = os.path.join(outdir, "attendance_video.mp4")

    log("共 %d 张图片, 开始合成视频(帧率 %s fps)..." % (len(imgs), fps))
    with Image.open(imgs[0]) as first:
        w, h = first.size
    log("统一尺寸为 %dx%d" % (w, h))

    fsize = max(16, w // 16)

    def draw_fit(d, text, x, y, max_w, size, fill):
        f = load_font(size)
        while size > 8:
            bb = d.textbbox((0, 0), text, font=f)
            if bb[2] - bb[0] <= max_w:
                break
            size -= 2
            f = load_font(size)
        d.text((x, y), text, fill=fill, font=f,
               stroke_width=max(1, size // 12), stroke_fill=(0, 0, 0))
        return y + size + 10

    writer = imageio.get_writer(video_path, fps=fps, quality=7)
    try:
        for p in imgs:
            with Image.open(p) as im:
                frame = im.convert("RGB").resize((w, h))
            if show_name or custom_text:
                d = ImageDraw.Draw(frame)
                y = 12
                if show_name:
                    label = os.path.basename(p)
                    if label.lower().endswith((".jpg", ".jpeg", ".png")):
                        label = os.path.splitext(label)[0]
                    y = draw_fit(d, label, 12, y, w - 24, fsize, (255, 255, 0))
                if custom_text:
                    draw_fit(d, custom_text, 12, y, w - 24, fsize, (255, 255, 255))
            writer.append_data(np.array(frame))
    finally:
        writer.close()
    log("视频已生成: %s" % video_path)
    return True


def cli_main():
    ap = argparse.ArgumentParser(description="%s %s" % (APP_NAME, APP_NAME_EN))
    ap.add_argument("url", nargs="?", help="企业微信完整链接(含 code)")
    ap.add_argument("--start", help="起始月份 YYYY-MM 或 YYYY/MM")
    ap.add_argument("--end", help="截止月份 YYYY-MM 或 YYYY/MM")
    ap.add_argument("--outdir", default="photos", help="输出目录, 默认 photos")
    ap.add_argument("--state", default="attendance_state.json", help="状态文件")
    ap.add_argument("--flat", action="store_true", help="平铺到同一文件夹(不按年月分文件夹)")
    ap.add_argument("--video", action="store_true", help="下载后把文件夹内所有图片按时间合成视频")
    ap.add_argument("--fps", type=float, default=2, help="视频帧率, 默认 2")
    ap.add_argument("--video-time", action="store_true", help="视频每帧左上角显示拍摄时间(照片名)")
    ap.add_argument("--video-text", default="", help="视频叠加的自定义文字")
    ap.add_argument("--video-name", default="attendance_video", help="视频文件名(无需 .mp4)")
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

    run(session, norm_month(start), norm_month(end), a.outdir, a.state, by_month=not a.flat)
    if a.video:
        name = a.video_name
        if not name.lower().endswith(".mp4"):
            name += ".mp4"
        make_video(a.outdir, video_path=os.path.join(a.outdir, name),
                   fps=a.fps, show_name=a.video_time, custom_text=a.video_text)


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
    import ctypes
    import queue
    import threading
    import tkinter as tk
    from tkinter import ttk, scrolledtext, messagebox

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    root = tk.Tk()
    root.title("%s %s" % (APP_NAME, APP_NAME_EN))
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    w = max(780, int(sw * 0.46))
    h = max(700, int(sh * 0.78))
    root.geometry("%dx%d+%d+%d" % (w, h, (sw - w) // 2, (sh - h) // 2))
    root.minsize(680, 560)
    try:
        root.iconbitmap(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"))
    except Exception:
        pass

    title_frm = tk.Frame(root)
    title_frm.pack(fill="x", padx=22, pady=(16, 0))
    tk.Label(title_frm, text="%s · %s" % (APP_NAME, APP_NAME_EN),
             font=("Microsoft YaHei", 16, "bold")).pack(side="left")
    about_cv = tk.Canvas(title_frm, width=36, height=36, highlightthickness=0,
                         bg=root.cget("bg"))
    about_cv.pack(side="right")
    about_cv.create_oval(2, 2, 34, 34, fill="#e8e8e8", outline="#cccccc")
    about_cv.create_text(18, 18, text="!", font=("Microsoft YaHei", 15, "bold"), fill="#555555")
    tk.Label(root, text="考勤抓拍照片自动归档",
             font=("Microsoft YaHei", 10), fg="#666666").pack(pady=(2, 14))

    frm = tk.Frame(root)
    frm.pack(fill="x", padx=22)
    tk.Label(frm, text="登录链接", font=("Microsoft YaHei", 10)).pack(anchor="w")
    url_var = tk.StringVar()
    tk.Entry(frm, textvariable=url_var, font=("Consolas", 9)).pack(fill="x", ipady=5, pady=(4, 0))

    bfrm = tk.Frame(root)
    bfrm.pack(fill="x", padx=22, pady=(8, 4))
    scan_btn = tk.Button(bfrm, text="扫描可用月份", font=("Microsoft YaHei", 11, "bold"),
                         bg="#2F6FEB", fg="white", activebackground="#2459c4",
                         activeforeground="white", relief="flat", padx=30, pady=6)
    scan_btn.pack(side="left")
    tk.Label(bfrm, text="先粘贴链接 → 点「扫描可用月份」→ 下拉框选起止 → 开始下载",
             font=("Microsoft YaHei", 8), fg="#999999").pack(side="left", padx=10)

    tk.Label(root, text="如何获取链接：微信 → 通讯录 → 智慧济大 → 宿舍系统 → 右上角 ··· → 复制链接",
             font=("Microsoft YaHei", 8), fg="#bbbbbb").pack(anchor="w", padx=22)

    dfrm = tk.Frame(root)
    dfrm.pack(fill="x", padx=22, pady=(14, 0))
    tk.Label(dfrm, text="起始月份", font=("Microsoft YaHei", 9)).grid(row=0, column=0, sticky="w")
    start_var = tk.StringVar()
    start_box = ttk.Combobox(dfrm, textvariable=start_var, state="readonly", width=20, font=("Consolas", 10))
    start_box.grid(row=0, column=1, padx=(6, 18))
    tk.Label(dfrm, text="截止月份", font=("Microsoft YaHei", 9)).grid(row=0, column=2, sticky="w")
    end_var = tk.StringVar()
    end_box = ttk.Combobox(dfrm, textvariable=end_var, state="readonly", width=20, font=("Consolas", 10))
    end_box.grid(row=0, column=3, padx=(6, 0))
    tk.Label(dfrm, text="未扫描时留空 = 自动(最早~当月)",
             font=("Microsoft YaHei", 8), fg="#999999").grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))

    ofrm = tk.Frame(root)
    ofrm.pack(fill="x", padx=22)
    tk.Label(ofrm, text="保存目录", font=("Microsoft YaHei", 9)).pack(side="left")
    out_var = tk.StringVar(value="photos")
    tk.Entry(ofrm, textvariable=out_var, width=20, font=("Consolas", 10)).pack(side="left", padx=6)
    style = ttk.Style(root)
    style.configure("Big.TCheckbutton", font=("Microsoft YaHei", 10), indicatorsize=22)
    by_month_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(ofrm, text="按年月分文件夹", variable=by_month_var,
                    style="Big.TCheckbutton").pack(side="left", padx=10)

    video_ok = has_video_support()

    vfrm = tk.Frame(root)
    if video_ok:
        vfrm.pack(fill="x", padx=22, pady=(8, 0))
    tk.Label(vfrm, text="视频:", font=("Microsoft YaHei", 9)).pack(side="left")
    video_time_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(vfrm, text="显示拍摄时间", variable=video_time_var,
                    style="Big.TCheckbutton").pack(side="left", padx=(8, 0))
    video_text_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(vfrm, text="叠加自定义文字", variable=video_text_var,
                    style="Big.TCheckbutton").pack(side="left", padx=(16, 0))
    tk.Label(vfrm, text="视频名称:", font=("Microsoft YaHei", 9)).pack(side="left", padx=(16, 0))
    video_name_var = tk.StringVar(value="attendance_video")
    tk.Entry(vfrm, textvariable=video_name_var, width=24, font=("Consolas", 10)).pack(side="left", padx=6)

    vfrm2 = tk.Frame(root)
    if video_ok:
        vfrm2.pack(fill="x", padx=22, pady=(4, 0))
    tk.Label(vfrm2, text="自定义文字:", font=("Microsoft YaHei", 9)).pack(side="left")
    custom_text_var = tk.StringVar()
    tk.Entry(vfrm2, textvariable=custom_text_var, font=("Consolas", 10)).pack(side="left", fill="x", expand=True, padx=6)

    log = scrolledtext.ScrolledText(root, state="disabled", height=18, font=("Consolas", 9))
    log.pack(fill="both", expand=True, padx=22, pady=(16, 6))

    status_var = tk.StringVar(value="就绪")
    tk.Label(root, textvariable=status_var, anchor="w", fg="#666666",
             font=("Microsoft YaHei", 9)).pack(fill="x", padx=22, pady=(0, 6))

    q = queue.Queue()
    session_box = {}
    btns = tk.Frame(root)
    btns.pack(pady=(0, 8))
    dl_btn = tk.Button(btns, text="开始下载", font=("Microsoft YaHei", 11, "bold"),
                       bg="#2F6FEB", fg="white", activebackground="#2459c4",
                       activeforeground="white", relief="flat", padx=30, pady=6)
    dl_btn.pack(side="left", padx=8)
    video_btn = tk.Button(btns, text="合成视频" if video_ok else "合成视频(仅完整版)",
                          font=("Microsoft YaHei", 11, "bold"),
                          bg="#8a8f98", fg="white", activebackground="#6f747d",
                          activeforeground="white", relief="flat", padx=30, pady=6)
    if not video_ok:
        video_btn.configure(state="disabled")
    video_btn.pack(side="left", padx=8)

    def append(txt):
        log.configure(state="normal")
        log.insert("end", txt + "\n")
        log.see("end")
        log.configure(state="disabled")

    def clear_log():
        log.configure(state="normal")
        log.delete("1.0", "end")
        log.configure(state="disabled")

    def parse_month(s):
        s = s.strip()
        if not s or s.startswith("自动"):
            return ""
        return s.split(" ")[0].split("(")[0].strip()

    def fill_months(avail):
        months = sorted(avail)
        labels = ["自动(全部)"] + ["%s (%d条)" % (m, avail[m]) for m in months]
        start_box["values"] = labels
        end_box["values"] = labels
        if months:
            start_var.set(labels[1])
            end_var.set(labels[-1])
        else:
            start_var.set(labels[0])
            end_var.set(labels[0])

    def poll():
        try:
            while True:
                msg = q.get_nowait()
                if isinstance(msg, tuple):
                    if msg[0] == "months":
                        fill_months(msg[1])
                    elif msg[0] == "scan_done":
                        scan_btn.configure(state="normal")
                        status_var.set("扫描完成, 请在下方选择起止月份")
                    elif msg[0] == "done":
                        dl_btn.configure(state="normal")
                        video_btn.configure(state="normal")
                        status_var.set("完成")
                    continue
                if msg is None:
                    dl_btn.configure(state="normal")
                    video_btn.configure(state="normal")
                    status_var.set("完成")
                    continue
                append(msg)
        except queue.Empty:
            pass
        root.after(100, poll)

    def scan_worker(url):
        old = sys.stdout
        sys.stdout = _QueueStream(q)
        try:
            q.put("登录中 ...")
            session = login(url)
            session_box["s"] = session
            now = datetime.now()
            d_end = "%04d/%02d" % (now.year, now.month)
            q.put("正在扫描(并发核对云端照片状态) ...")
            scan = scan_detail(session, "2025/08", d_end, "attendance_state.json",
                               outdir=out_var.get().strip() or "photos",
                               by_month=by_month_var.get(),
                               progress=lambda m: q.put(m))
            avail = {m: c["new"] for m, c in scan.items() if c["new"] > 0}
            cleaned = {m: c["cleaned"] for m, c in scan.items() if c["cleaned"] > 0}
            downloaded = {m: c["ok"] for m, c in scan.items() if c["ok"] > 0}
            if avail:
                q.put("可下载的月份:")
                for m in sorted(avail):
                    q.put("  %s : %d 条" % (m, avail[m]))
            if cleaned:
                q.put("照片已被服务器清理(无法下载):")
                for m in sorted(cleaned):
                    q.put("  %s : %d 条" % (m, cleaned[m]))
            if downloaded:
                q.put("已下载(本地已存在):")
                for m in sorted(downloaded):
                    q.put("  %s : %d 条" % (m, downloaded[m]))
            if not avail and not cleaned and not downloaded:
                q.put("未发现任何考勤记录。")
            q.put(("months", avail))
        except Exception as ex:
            q.put("出错: %s" % ex)
        finally:
            sys.stdout = old
            q.put(("scan_done",))

    def dl_worker(url, start, end, outdir, by_month):
        old = sys.stdout
        sys.stdout = _QueueStream(q)
        try:
            session = session_box.get("s")
            if session is None:
                q.put("登录中 ...")
                session = login(url)
            s = parse_month(start)
            e = parse_month(end)
            if s and e:
                s, e = norm_month(s), norm_month(e)
            else:
                now = datetime.now()
                d_end = "%04d/%02d" % (now.year, now.month)
                scan = scan_months(session, "2025/08", d_end)
                avail = [m for m, c in scan.items() if c > 0]
                if not avail:
                    q.put("未发现任何可下载的考勤记录。")
                    return
                s, e = min(avail), d_end
            run(session, s, e, outdir or "photos", "attendance_state.json", by_month=by_month)
        except Exception as ex:
            q.put("出错: %s" % ex)
        finally:
            sys.stdout = old
            q.put(("done",))

    def on_scan():
        url = url_var.get().strip()
        if not url:
            messagebox.showwarning(APP_NAME, "请先粘贴登录链接。")
            return
        scan_btn.configure(state="disabled")
        status_var.set("扫描中 ...")
        clear_log()
        threading.Thread(target=scan_worker, args=(url,), daemon=True).start()
        root.after(100, poll)

    def on_download():
        url = url_var.get().strip()
        if not url:
            messagebox.showwarning(APP_NAME, "请先粘贴登录链接。")
            return
        dl_btn.configure(state="disabled")
        status_var.set("下载中 ...")
        clear_log()
        threading.Thread(target=dl_worker, args=(url, start_var.get(), end_var.get(),
                                                out_var.get().strip(), by_month_var.get()),
                         daemon=True).start()
        root.after(100, poll)

    def video_worker(outdir):
        old = sys.stdout
        sys.stdout = _QueueStream(q)
        try:
            name = video_name_var.get().strip() or "attendance_video"
            if not name.lower().endswith(".mp4"):
                name += ".mp4"
            make_video(outdir or "photos", video_path=os.path.join(outdir or "photos", name),
                       show_name=video_time_var.get(),
                       custom_text=custom_text_var.get().strip() if video_text_var.get() else "")
        except Exception as ex:
            q.put("出错: %s" % ex)
        finally:
            sys.stdout = old
            q.put(("done",))

    def on_video():
        video_btn.configure(state="disabled")
        status_var.set("合成视频中 ...")
        clear_log()
        threading.Thread(target=video_worker, args=(out_var.get().strip(),), daemon=True).start()
        root.after(100, poll)

    def open_url(url):
        import webbrowser
        webbrowser.open(url)

    def show_about():
        win = tk.Toplevel(root)
        win.title("关于 %s" % APP_NAME)
        win.geometry("560x480")
        win.resizable(False, False)
        win.transient(root)
        win.grab_set()
        win.update_idletasks()
        sw2, sh2 = win.winfo_screenwidth(), win.winfo_screenheight()
        w2, h2 = 560, 480
        win.geometry("%dx%d+%d+%d" % (w2, h2, (sw2 - w2) // 2, (sh2 - h2) // 2))
        try:
            win.iconbitmap(os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico"))
        except Exception:
            pass

        tk.Label(win, text="%s · %s" % (APP_NAME, APP_NAME_EN),
                 font=("Microsoft YaHei", 17, "bold")).pack(pady=(30, 4))
        tk.Label(win, text="考勤抓拍照片自动归档工具",
                 font=("Microsoft YaHei", 11), fg="#666666").pack()

        tk.Label(win, text="开源仓库", font=("Microsoft YaHei", 11, "bold"),
                 fg="#333333").pack(anchor="w", padx=40, pady=(30, 4))
        repo_lbl = tk.Label(win, text="https://github.com/PaleVerge/DormKeeper",
                            font=("Consolas", 10), fg="#2F6FEB", cursor="hand2")
        repo_lbl.pack(anchor="w", padx=40)
        repo_lbl.bind("<Button-1>", lambda e: open_url("https://github.com/PaleVerge/DormKeeper"))

        tk.Label(win, text="作者官网", font=("Microsoft YaHei", 11, "bold"),
                 fg="#333333").pack(anchor="w", padx=40, pady=(20, 4))
        blog_lbl = tk.Label(win, text="https://blog.proletlib.xyz/",
                            font=("Consolas", 10), fg="#2F6FEB", cursor="hand2")
        blog_lbl.pack(anchor="w", padx=40)
        blog_lbl.bind("<Button-1>", lambda e: open_url("https://blog.proletlib.xyz/"))

        tk.Label(win, text="开源协议", font=("Microsoft YaHei", 11, "bold"),
                 fg="#333333").pack(anchor="w", padx=40, pady=(20, 4))
        tk.Label(win, text="MIT License",
                 font=("Consolas", 10), fg="#333333").pack(anchor="w", padx=40)
        tk.Label(win, text="允许自由使用、修改、分发本软件，保留版权声明即可。",
                 font=("Microsoft YaHei", 9), fg="#999999").pack(anchor="w", padx=40, pady=(4, 0))

    about_cv.bind("<Button-1>", lambda e: show_about())
    scan_btn.configure(command=on_scan)
    dl_btn.configure(command=on_download)
    video_btn.configure(command=on_video)
    root.mainloop()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli_main()
    else:
        run_gui()
