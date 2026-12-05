# -*- coding: utf-8 -*-
"""企业微信链接鉴权与会话构建模块。"""
import time
import warnings
from urllib.parse import parse_qs, urlparse

from app.config import UID_API


def _load_auth_deps():
    try:
        import requests

        warnings.filterwarnings("ignore")
        from cryptography.hazmat.backends import default_backend
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

        return requests, Cipher, algorithms, modes, default_backend
    except ImportError as exc:
        raise RuntimeError(
            "缺少依赖库 (%s)，请先运行: pip install requests cryptography" % exc.name
        ) from exc


def des_jsid(uniqueid, ts):
    """使用 TripleDES(ECB) 生成宿舍系统所需的 JSID Cookie。"""
    _, Cipher, algorithms, modes, default_backend = _load_auth_deps()
    key = ("dsmsqywx".encode("utf-8") * 3)[:24]
    raw = ("%s;%d" % (uniqueid, ts)).encode("utf-8")
    pad = 8 - len(raw) % 8
    raw += bytes([pad]) * pad
    enc = Cipher(algorithms.TripleDES(key), modes.ECB(), backend=default_backend()).encryptor()
    return (enc.update(raw) + enc.finalize()).hex()


def login(url):
    """解析企业微信登录链接中的 code 并换取已认证的 requests.Session。"""
    requests, _, _, _, _ = _load_auth_deps()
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
    s.cookies.set(
        "JSID",
        des_jsid(uniqueid, int(time.time() * 1000)),
        domain="ssgl.ujn.edu.cn",
        path="/",
    )
    return s
