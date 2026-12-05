# -*- coding: utf-8 -*-
"""命令行交互与参数解析模块。"""
import argparse
import os
from datetime import datetime

from app.auth import login
from app.config import (
    APP_NAME,
    APP_NAME_EN,
    DEFAULT_OUTDIR,
    DEFAULT_SCAN_START,
    DEFAULT_STATE_FILE,
    DEFAULT_VIDEO_NAME,
)
from app.downloader import run_download, scan_months
from app.utils import norm_month
from app.video import make_video


def build_parser():
    ap = argparse.ArgumentParser(description="%s %s" % (APP_NAME, APP_NAME_EN))
    ap.add_argument("url", nargs="?", help="企业微信完整链接(含 code)")
    ap.add_argument("--start", help="起始月份 YYYY-MM 或 YYYY/MM")
    ap.add_argument("--end", help="截止月份 YYYY-MM 或 YYYY/MM")
    ap.add_argument("--outdir", default=DEFAULT_OUTDIR, help="输出目录, 默认 %s" % DEFAULT_OUTDIR)
    ap.add_argument("--state", default=DEFAULT_STATE_FILE, help="状态文件")
    ap.add_argument("--flat", action="store_true", help="平铺到同一文件夹(不按年月分文件夹)")
    ap.add_argument("--video", action="store_true", help="下载后把文件夹内所有图片按时间合成视频")
    ap.add_argument("--fps", type=float, default=2, help="视频帧率, 默认 2")
    ap.add_argument("--video-time", action="store_true", help="视频每帧左上角显示拍摄时间(照片名)")
    ap.add_argument("--video-text", default="", help="视频叠加的自定义文字")
    ap.add_argument("--video-name", default=DEFAULT_VIDEO_NAME, help="视频文件名(无需 .mp4)")
    return ap


def cli_main(argv=None):
    args = build_parser().parse_args(argv)

    url = args.url or input("请粘贴企业微信完整链接: ").strip()
    if not url:
        raise SystemExit("未提供链接。")

    print("登录中 ...")
    session = login(url)
    now = datetime.now()
    default_end = "%04d/%02d" % (now.year, now.month)

    if args.start and args.end:
        start, end = norm_month(args.start), norm_month(args.end)
    else:
        print("正在扫描可用月份 ...")
        scan = scan_months(session, DEFAULT_SCAN_START, default_end)
        avail = {m: c for m, c in scan.items() if c > 0}
        if not avail:
            raise SystemExit("未发现任何可下载的考勤记录。")
        for m, c in sorted(avail.items()):
            print("  %s : %d 条" % (m, c))
        start = input("请输入起始月份(如 2026/01, 回车=最早): ").strip() or min(avail)
        end = input("请输入截止月份(如 2026/07, 回车=当月): ").strip() or default_end

    run_download(
        session,
        norm_month(start),
        norm_month(end),
        args.outdir,
        args.state,
        by_month=not args.flat,
    )

    if args.video:
        name = args.video_name
        if not name.lower().endswith(".mp4"):
            name += ".mp4"
        make_video(
            args.outdir,
            video_path=os.path.join(args.outdir, name),
            fps=args.fps,
            show_name=args.video_time,
            custom_text=args.video_text,
        )
