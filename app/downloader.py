# -*- coding: utf-8 -*-
"""考勤记录扫描、云端照片状态探测与增量下载模块。"""
import concurrent.futures as cf
import os
from datetime import datetime

from app.config import DEFAULT_OUTDIR, DETAIL_API, LIST_API, WANT_STATUS
from app.utils import (
    clean_filename,
    load_state,
    month_range,
    normalize_photo_url,
    parse_time,
    save_state,
)

_CLEANED_MARKERS = (b"get img", b"block info error", b"read data error")


def _is_cleaned_response(body):
    return any(marker in body for marker in _CLEANED_MARKERS)


def _target_photo_path(outdir, dt, dev, by_month):
    folder = os.path.join(outdir, dt.strftime("%Y-%m")) if by_month else outdir
    filename = "%s_%s.jpg" % (dt.strftime("%Y-%m-%d_%H%M%S"), dev)
    return folder, os.path.join(folder, filename)


def fetch_month_days(session, ym):
    """获取指定月份（YYYY/MM）的每日考勤概览列表。"""
    r = session.get(LIST_API, params={"date": ym}, timeout=30)
    return r.json().get("data") or []


def fetch_day(session, date):
    """获取指定日期的抓拍详情记录列表。"""
    try:
        r = session.get(DETAIL_API, params={"date": date}, timeout=30)
        return r.json().get("data") or []
    except Exception:
        return []


def scan_months(session, start, end):
    """快速扫描月份区间内包含有效抓拍状态的天数。"""
    result = {}
    for ym in month_range(start, end):
        try:
            days = fetch_month_days(session, ym)
        except Exception:
            days = []
        result[ym] = sum(1 for d in days if d.get("status") in WANT_STATUS)
    return result


def probe_photo(session, url):
    """探测单张云端抓拍照片是否仍可下载，或已被服务器清理。"""
    url = normalize_photo_url(url)
    try:
        with session.get(url, stream=True, timeout=30) as r:
            if r.status_code == 200:
                return "ok"
            if _is_cleaned_response(r.content):
                return "cleaned"
            return "error"
    except Exception:
        return "error"


def scan_detail(session, start, end, state_path, outdir=DEFAULT_OUTDIR, by_month=True, progress=None):
    """并发扫描指定月份区间内所有记录，核对本地与云端状态并统计可下载/已下载/已清理数量。"""
    state = load_state(state_path)
    months = month_range(start, end)

    def get_list(ym):
        try:
            return ym, fetch_month_days(session, ym)
        except Exception:
            return ym, []

    lists = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for ym, days in ex.map(get_list, months):
            lists[ym] = days

    dates = [d["date"] for days in lists.values() for d in days if d.get("status") in WANT_STATUS]

    recs_by_date = {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for date, recs in ex.map(lambda dt_str: (dt_str, fetch_day(session, dt_str)), dates):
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

                dt = parse_time(rec.get("lastAttendanceTime") or "")
                dev = clean_filename(rec.get("devName") or "未知设备")
                tgt = _target_photo_path(outdir, dt, dev, by_month)[1] if dt else None

                if prev and prev.get("status") == "ok" and tgt and os.path.exists(tgt):
                    result[ym]["ok"] += 1
                elif url_img:
                    to_probe.append((ym, rid, url_img))
                else:
                    result[ym]["cleaned"] += 1

    if progress:
        progress("共 %d 张照片需要核对云端状态, 请稍候..." % len(to_probe))

    urls = list(dict.fromkeys(u for _, _, u in to_probe))
    with cf.ThreadPoolExecutor(max_workers=16) as ex:
        statuses = dict(zip(urls, ex.map(lambda u: probe_photo(session, u), urls)))

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for ym, rid, u in to_probe:
        if statuses.get(u) == "cleaned":
            result[ym]["cleaned"] += 1
            state["records"][rid] = {"status": "cleaned", "noted_at": now_str}
        else:
            result[ym]["new"] += 1

    save_state(state_path, state)
    return result


def download_photo(url, path, session):
    """下载单张照片到本地文件。返回 (是否成功, 失败原因)。"""
    url = normalize_photo_url(url)
    try:
        r = session.get(url, timeout=60)
    except Exception as e:
        return False, "网络异常: %s" % e

    if r.status_code == 200 and len(r.content) > 1000:
        with open(path, "wb") as f:
            f.write(r.content)
        return True, ""

    if _is_cleaned_response(r.content):
        return False, "已清理"
    return False, "http=%d len=%d" % (r.status_code, len(r.content))


def run_download(session, start, end, outdir, state_path, log=print, by_month=True):
    """按起止月份执行增量照片下载，并实时更新状态清单。"""
    state = load_state(state_path)
    os.makedirs(outdir, exist_ok=True)
    ok = skip = cleaned = fail = 0

    for ym in month_range(start, end):
        try:
            lst = fetch_month_days(session, ym)
        except Exception as e:
            log("[%s] 列表获取失败: %s" % (ym, e))
            continue

        for day in lst:
            if day.get("status") not in WANT_STATUS:
                continue
            for rec in fetch_day(session, day["date"]):
                rid = rec.get("attendanceRecordId")
                dt = parse_time(rec.get("lastAttendanceTime") or "")
                url_img = rec.get("snappedPicUrl")
                if not rid or not dt or not url_img:
                    continue

                prev = state["records"].get(rid)
                if prev and prev.get("status") == "cleaned":
                    cleaned += 1
                    continue

                dev = clean_filename(rec.get("devName") or "未知设备")
                folder, path = _target_photo_path(outdir, dt, dev, by_month)
                os.makedirs(folder, exist_ok=True)
                time_str = dt.strftime("%Y-%m-%d %H:%M:%S")
                now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

                if os.path.exists(path):
                    state["records"][rid] = {
                        "status": "ok",
                        "file": path,
                        "time": time_str,
                        "device": dev,
                        "downloaded_at": now_str,
                    }
                    save_state(state_path, state)
                    skip += 1
                    continue

                succ, reason = download_photo(url_img, path, session)
                if succ:
                    state["records"][rid] = {
                        "status": "ok",
                        "file": path,
                        "time": time_str,
                        "device": dev,
                        "downloaded_at": now_str,
                    }
                    save_state(state_path, state)
                    ok += 1
                    log("OK    %s" % path)
                elif reason == "已清理":
                    state["records"][rid] = {
                        "status": "cleaned",
                        "time": time_str,
                        "device": dev,
                        "noted_at": now_str,
                    }
                    save_state(state_path, state)
                    cleaned += 1
                    log("跳过  %s  (服务器照片已清理)" % time_str)
                else:
                    fail += 1
                    log("失败  %s  (%s)" % (path, reason))

    log("-" * 40)
    log("本次: 新下载 %d, 跳过(已存在) %d, 已清理 %d, 失败 %d" % (ok, skip, cleaned, fail))
    return ok, skip, cleaned, fail
