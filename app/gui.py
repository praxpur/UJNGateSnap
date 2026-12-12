# -*- coding: utf-8 -*-
"""Tkinter 图形界面模块。"""
import ctypes
import os
import queue
import sys
import threading
import webbrowser
from datetime import datetime

from app.auth import login
from app.config import (
    APP_NAME, APP_NAME_EN, BLOG_URL, DEFAULT_OUTDIR, DEFAULT_SCAN_START,
    DEFAULT_STATE_FILE, DEFAULT_VIDEO_NAME, REPO_URL, resource_path,
)
from app.downloader import run_download, scan_detail, scan_months
from app.utils import norm_month
from app.video import has_video_support, make_video

FONT_UI = "Microsoft YaHei"
FONT_MONO = "Consolas"


class _QueueStream:
    """将工作线程的标准输出转发至 GUI 消息队列。"""

    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s and s.strip():
            self.q.put(s)

    def flush(self):
        pass


def _enable_high_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _parse_selected_month(label):
    s = label.strip()
    if not s or s.startswith("自动"):
        return ""
    return s.split(" ")[0].split("(")[0].strip()


def show_about_dialog(parent, tk):
    """弹出「关于」信息窗口。"""
    win = tk.Toplevel(parent)
    win.title("关于 %s" % APP_NAME)
    w2, h2 = 560, 480
    win.resizable(False, False)
    win.transient(parent)
    win.grab_set()
    win.update_idletasks()
    sw2, sh2 = win.winfo_screenwidth(), win.winfo_screenheight()
    win.geometry("%dx%d+%d+%d" % (w2, h2, (sw2 - w2) // 2, (sh2 - h2) // 2))
    try:
        win.iconbitmap(resource_path("icon.ico"))
    except Exception:
        pass

    tk.Label(win, text="%s · %s" % (APP_NAME, APP_NAME_EN), font=(FONT_UI, 17, "bold")).pack(pady=(30, 4))
    tk.Label(win, text="考勤抓拍照片自动归档工具", font=(FONT_UI, 11), fg="#666666").pack()

    def add_link_section(title, url, top_pad):
        tk.Label(win, text=title, font=(FONT_UI, 11, "bold"), fg="#333333").pack(anchor="w", padx=40, pady=(top_pad, 4))
        lbl = tk.Label(win, text=url, font=(FONT_MONO, 10), fg="#2F6FEB", cursor="hand2")
        lbl.pack(anchor="w", padx=40)
        lbl.bind("<Button-1>", lambda _e: webbrowser.open(url))

    add_link_section("开源仓库", REPO_URL, 30)
    add_link_section("作者官网", BLOG_URL, 20)

    tk.Label(win, text="开源协议", font=(FONT_UI, 11, "bold"), fg="#333333").pack(anchor="w", padx=40, pady=(20, 4))
    tk.Label(win, text="MIT License", font=(FONT_MONO, 10), fg="#333333").pack(anchor="w", padx=40)
    tk.Label(win, text="允许自由使用、修改、分发本软件，保留版权声明即可。",
             font=(FONT_UI, 9), fg="#999999").pack(anchor="w", padx=40, pady=(4, 0))


class UJNGateSnapApp:
    """出入影记主窗口控制器。"""

    def __init__(self, root, tk, ttk, scrolledtext, messagebox):
        self.root = root
        self.tk = tk
        self.ttk = ttk
        self.scrolledtext = scrolledtext
        self.messagebox = messagebox

        self.q = queue.Queue()
        self.session = None
        self._session_url = None
        self.video_ok = has_video_support()

        self._configure_window()
        self._build_header()
        self._build_url_section()
        self._build_month_section()
        self._build_output_and_video_section()
        self._build_log_and_actions()

    def _make_btn(self, parent, text, command, primary=True):
        bg, active = ("#2F6FEB", "#2459c4") if primary else ("#8a8f98", "#6f747d")
        return self.tk.Button(
            parent, text=text, command=command, font=(FONT_UI, 11, "bold"),
            bg=bg, fg="white", activebackground=active, activeforeground="white",
            relief="flat", padx=30, pady=6,
        )

    def _configure_window(self):
        self.root.title("%s %s" % (APP_NAME, APP_NAME_EN))
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = max(780, int(sw * 0.46)), max(700, int(sh * 0.78))
        self.root.geometry("%dx%d+%d+%d" % (w, h, (sw - w) // 2, (sh - h) // 2))
        self.root.minsize(680, 560)
        try:
            self.root.iconbitmap(resource_path("icon.ico"))
        except Exception:
            pass

    def _build_header(self):
        tk = self.tk
        title_frm = tk.Frame(self.root)
        title_frm.pack(fill="x", padx=22, pady=(16, 0))
        tk.Label(title_frm, text="%s · %s" % (APP_NAME, APP_NAME_EN), font=(FONT_UI, 16, "bold")).pack(side="left")

        about_cv = tk.Canvas(title_frm, width=36, height=36, highlightthickness=0, bg=self.root.cget("bg"))
        about_cv.pack(side="right")
        about_cv.create_oval(2, 2, 34, 34, fill="#e8e8e8", outline="#cccccc")
        about_cv.create_text(18, 18, text="!", font=(FONT_UI, 15, "bold"), fill="#555555")
        about_cv.bind("<Button-1>", lambda _e: show_about_dialog(self.root, tk))

        tk.Label(self.root, text="考勤抓拍照片自动归档", font=(FONT_UI, 10), fg="#666666").pack(pady=(2, 14))

    def _build_url_section(self):
        tk = self.tk
        frm = tk.Frame(self.root)
        frm.pack(fill="x", padx=22)
        tk.Label(frm, text="登录链接", font=(FONT_UI, 10)).pack(anchor="w")
        self.url_var = tk.StringVar()
        tk.Entry(frm, textvariable=self.url_var, font=(FONT_MONO, 9)).pack(fill="x", ipady=5, pady=(4, 0))

        bfrm = tk.Frame(self.root)
        bfrm.pack(fill="x", padx=22, pady=(8, 4))
        self.scan_btn = self._make_btn(bfrm, "扫描可用月份", self.on_scan, primary=True)
        self.scan_btn.pack(side="left")
        tk.Label(bfrm, text="先粘贴链接 → 点「扫描可用月份」→ 下拉框选起止 → 开始下载",
                 font=(FONT_UI, 8), fg="#999999").pack(side="left", padx=10)

        tk.Label(self.root, text="如何获取链接：微信 → 通讯录 → 智慧济大 → 宿舍系统 → 右上角 ··· → 复制链接",
                 font=(FONT_UI, 8), fg="#bbbbbb").pack(anchor="w", padx=22)

    def _build_month_section(self):
        tk, ttk = self.tk, self.ttk
        dfrm = tk.Frame(self.root)
        dfrm.pack(fill="x", padx=22, pady=(14, 0))

        tk.Label(dfrm, text="起始月份", font=(FONT_UI, 9)).grid(row=0, column=0, sticky="w")
        self.start_var = tk.StringVar()
        self.start_box = ttk.Combobox(dfrm, textvariable=self.start_var, state="readonly", width=20, font=(FONT_MONO, 10))
        self.start_box.grid(row=0, column=1, padx=(6, 18))

        tk.Label(dfrm, text="截止月份", font=(FONT_UI, 9)).grid(row=0, column=2, sticky="w")
        self.end_var = tk.StringVar()
        self.end_box = ttk.Combobox(dfrm, textvariable=self.end_var, state="readonly", width=20, font=(FONT_MONO, 10))
        self.end_box.grid(row=0, column=3, padx=(6, 0))

        tk.Label(dfrm, text="未扫描时留空 = 自动(最早~当月)",
                 font=(FONT_UI, 8), fg="#999999").grid(row=1, column=0, columnspan=4, sticky="w", pady=(6, 0))

    def _build_output_and_video_section(self):
        tk, ttk = self.tk, self.ttk
        ofrm = tk.Frame(self.root)
        ofrm.pack(fill="x", padx=22)
        tk.Label(ofrm, text="保存目录", font=(FONT_UI, 9)).pack(side="left")
        self.out_var = tk.StringVar(value=DEFAULT_OUTDIR)
        tk.Entry(ofrm, textvariable=self.out_var, width=20, font=(FONT_MONO, 10)).pack(side="left", padx=6)

        style = ttk.Style(self.root)
        style.configure("Big.TCheckbutton", font=(FONT_UI, 10), indicatorsize=22)
        self.by_month_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(ofrm, text="按年月分文件夹", variable=self.by_month_var, style="Big.TCheckbutton").pack(side="left", padx=10)

        vfrm = tk.Frame(self.root)
        if self.video_ok:
            vfrm.pack(fill="x", padx=22, pady=(8, 0))
        tk.Label(vfrm, text="视频:", font=(FONT_UI, 9)).pack(side="left")
        self.video_time_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(vfrm, text="显示拍摄时间", variable=self.video_time_var, style="Big.TCheckbutton").pack(side="left", padx=(8, 0))
        self.video_text_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(vfrm, text="叠加自定义文字", variable=self.video_text_var, style="Big.TCheckbutton").pack(side="left", padx=(16, 0))
        tk.Label(vfrm, text="视频名称:", font=(FONT_UI, 9)).pack(side="left", padx=(16, 0))
        self.video_name_var = tk.StringVar(value=DEFAULT_VIDEO_NAME)
        tk.Entry(vfrm, textvariable=self.video_name_var, width=24, font=(FONT_MONO, 10)).pack(side="left", padx=6)

        vfrm2 = tk.Frame(self.root)
        if self.video_ok:
            vfrm2.pack(fill="x", padx=22, pady=(4, 0))
        tk.Label(vfrm2, text="自定义文字:", font=(FONT_UI, 9)).pack(side="left")
        self.custom_text_var = tk.StringVar()
        tk.Entry(vfrm2, textvariable=self.custom_text_var, font=(FONT_MONO, 10)).pack(side="left", fill="x", expand=True, padx=6)

    def _build_log_and_actions(self):
        tk = self.tk
        self.log_box = self.scrolledtext.ScrolledText(self.root, state="disabled", height=18, font=(FONT_MONO, 9))
        self.log_box.pack(fill="both", expand=True, padx=22, pady=(16, 6))

        self.status_var = tk.StringVar(value="就绪")
        tk.Label(self.root, textvariable=self.status_var, anchor="w", fg="#666666",
                 font=(FONT_UI, 9)).pack(fill="x", padx=22, pady=(0, 6))

        btns = tk.Frame(self.root)
        btns.pack(pady=(0, 8))
        self.dl_btn = self._make_btn(btns, "开始下载", self.on_download, primary=True)
        self.dl_btn.pack(side="left", padx=8)

        video_label = "合成视频" if self.video_ok else "合成视频(仅完整版)"
        self.video_btn = self._make_btn(btns, video_label, self.on_video, primary=False)
        if not self.video_ok:
            self.video_btn.configure(state="disabled")
        self.video_btn.pack(side="left", padx=8)

    def append_log(self, txt):
        self.log_box.configure(state="normal")
        self.log_box.insert("end", txt + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")

    def clear_log(self):
        self.log_box.configure(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.configure(state="disabled")

    def _fill_months(self, avail):
        months = sorted(avail)
        labels = ["自动(全部)"] + ["%s (%d条)" % (m, avail[m]) for m in months]
        self.start_box["values"] = labels
        self.end_box["values"] = labels
        self.start_var.set(labels[1] if months else labels[0])
        self.end_var.set(labels[-1] if months else labels[0])

    def _finish_task(self):
        self.dl_btn.configure(state="normal")
        if self.video_ok:
            self.video_btn.configure(state="normal")
        self.status_var.set("完成")

    def _poll_queue(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if isinstance(msg, tuple):
                    if msg[0] == "months":
                        self._fill_months(msg[1])
                    elif msg[0] == "scan_done":
                        self.scan_btn.configure(state="normal")
                        self.status_var.set("扫描完成, 请在下方选择起止月份")
                    elif msg[0] == "done":
                        self._finish_task()
                    continue
                if msg is None:
                    self._finish_task()
                    continue
                self.append_log(msg)
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)

    def _ensure_session(self, url):
        if self.session is None or self._session_url != url:
            self.q.put("登录中 ...")
            self.session = login(url)
            self._session_url = url

    def _scan_worker(self, url, outdir, by_month):
        old = sys.stdout
        sys.stdout = _QueueStream(self.q)
        try:
            self.q.put("登录中 ...")
            self.session = login(url)
            self._session_url = url
            now = datetime.now()
            d_end = "%04d/%02d" % (now.year, now.month)
            self.q.put("正在扫描(并发核对云端照片状态) ...")
            scan = scan_detail(
                self.session, DEFAULT_SCAN_START, d_end, DEFAULT_STATE_FILE,
                outdir=outdir or DEFAULT_OUTDIR, by_month=by_month,
                progress=lambda m: self.q.put(m),
            )
            avail = {m: c["new"] for m, c in scan.items() if c["new"] > 0}
            cleaned = {m: c["cleaned"] for m, c in scan.items() if c["cleaned"] > 0}
            downloaded = {m: c["ok"] for m, c in scan.items() if c["ok"] > 0}

            for title, data in (("可下载的月份:", avail),
                                ("照片已被服务器清理(无法下载):", cleaned),
                                ("已下载(本地已存在):", downloaded)):
                if data:
                    self.q.put(title)
                    for m in sorted(data):
                        self.q.put("  %s : %d 条" % (m, data[m]))
            if not (avail or cleaned or downloaded):
                self.q.put("未发现任何考勤记录。")
            self.q.put(("months", avail))
        except Exception as ex:
            self.q.put("出错: %s" % ex)
        finally:
            sys.stdout = old
            self.q.put(("scan_done",))

    def _dl_worker(self, url, start, end, outdir, by_month):
        old = sys.stdout
        sys.stdout = _QueueStream(self.q)
        try:
            self._ensure_session(url)
            s, e = _parse_selected_month(start), _parse_selected_month(end)
            if s and e:
                s, e = norm_month(s), norm_month(e)
            else:
                now = datetime.now()
                d_end = "%04d/%02d" % (now.year, now.month)
                scan = scan_months(self.session, DEFAULT_SCAN_START, d_end)
                avail = [m for m, c in scan.items() if c > 0]
                if not avail:
                    self.q.put("未发现任何可下载的考勤记录。")
                    return
                s, e = min(avail), d_end
            run_download(self.session, s, e, outdir or DEFAULT_OUTDIR, DEFAULT_STATE_FILE, by_month=by_month)
        except Exception as ex:
            self.q.put("出错: %s" % ex)
        finally:
            sys.stdout = old
            self.q.put(("done",))

    def _video_worker(self, outdir, video_name, show_name, custom_text):
        old = sys.stdout
        sys.stdout = _QueueStream(self.q)
        try:
            target_dir = outdir or DEFAULT_OUTDIR
            name = video_name or DEFAULT_VIDEO_NAME
            if not name.lower().endswith(".mp4"):
                name += ".mp4"
            make_video(target_dir, video_path=os.path.join(target_dir, name),
                       show_name=show_name, custom_text=custom_text)
        except Exception as ex:
            self.q.put("出错: %s" % ex)
        finally:
            sys.stdout = old
            self.q.put(("done",))

    def on_scan(self):
        url = self.url_var.get().strip()
        if not url:
            self.messagebox.showwarning(APP_NAME, "请先粘贴登录链接。")
            return
        self.scan_btn.configure(state="disabled")
        self.status_var.set("扫描中 ...")
        self.clear_log()
        threading.Thread(target=self._scan_worker,
                         args=(url, self.out_var.get().strip(), self.by_month_var.get()), daemon=True).start()
        self.root.after(100, self._poll_queue)

    def on_download(self):
        url = self.url_var.get().strip()
        if not url:
            self.messagebox.showwarning(APP_NAME, "请先粘贴登录链接。")
            return
        self.dl_btn.configure(state="disabled")
        self.status_var.set("下载中 ...")
        self.clear_log()
        args = (url, self.start_var.get(), self.end_var.get(), self.out_var.get().strip(), self.by_month_var.get())
        threading.Thread(target=self._dl_worker, args=args, daemon=True).start()
        self.root.after(100, self._poll_queue)

    def on_video(self):
        self.video_btn.configure(state="disabled")
        self.status_var.set("合成视频中 ...")
        self.clear_log()
        custom_txt = self.custom_text_var.get().strip() if self.video_text_var.get() else ""
        args = (self.out_var.get().strip(), self.video_name_var.get().strip(), self.video_time_var.get(), custom_txt)
        threading.Thread(target=self._video_worker, args=args, daemon=True).start()
        self.root.after(100, self._poll_queue)


def run_gui():
    """启动 Tkinter 图形界面。"""
    import tkinter as tk
    from tkinter import messagebox, scrolledtext, ttk

    _enable_high_dpi()
    root = tk.Tk()
    UJNGateSnapApp(root, tk, ttk, scrolledtext, messagebox)
    root.mainloop()
