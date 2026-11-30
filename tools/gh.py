# -*- coding: utf-8 -*-
"""GitHub API 薄封装：令牌取用、直连优先 + 镜像兜底的请求与资产上传。

为什么直连优先：镜像（gh-proxy）是第三方，Authorization 头会经过它。
网络正常时宁愿走直连，别把 token 递给不相干的人。
"""

import json
import os
import subprocess
import urllib.error
import urllib.request

OWNER = "ooohhhxxx"
REPO = "replayradio-client"
UPSTREAM = ("DcC176", "replay-radio")

DIRECT = "https://api.github.com"
MIRROR = "https://gh-proxy.com/https://api.github.com"
UPLOAD_DIRECT = "https://uploads.github.com"
UPLOAD_MIRROR = "https://gh-proxy.com/https://uploads.github.com"

UA = "replayradio-client-sync"


def token() -> str:
    t = os.environ.get("GH_TOKEN")
    if t:
        return t
    try:
        out = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            capture_output=True, text=True, timeout=25, check=True,
        ).stdout
    except (subprocess.SubprocessError, OSError) as e:
        raise SystemExit(f"拿不到 GitHub 令牌：{e}")
    for line in out.splitlines():
        if line.startswith("password="):
            return line[9:].strip()
    raise SystemExit("git credential 没有返回 password，请先 gh auth login 或配置凭据")


def _request(url, tok, method="GET", payload=None, headers=None, raw=None, timeout=120):
    hdrs = {"Authorization": f"token {tok}", "Accept": "application/vnd.github+json",
            "User-Agent": UA}
    if headers:
        hdrs.update(headers)
    data = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
    if payload is not None:
        hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=hdrs,
                                 method=method or ("POST" if data is not None else "GET"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        return json.loads(body.decode()) if body else {}


def api(path, tok=None, method="GET", payload=None, allow_mirror=True, timeout=120):
    """对 api.github.com 发请求；直连失败才降级到镜像。"""
    tok = tok or token()
    url_path = path if path.startswith("/") else "/" + path
    bases = [DIRECT] + ([MIRROR] if allow_mirror else [])
    last = None
    for base in bases:
        try:
            return _request(base + url_path, tok, method, payload, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 403:
                raise                    # 业务错误直接抛，别拿镜像重试掩盖问题
            last = e
        except (urllib.error.URLError, OSError, TimeoutError) as e:
            last = e
    raise SystemExit(f"API 全部通道失败：{last}")


def upload(release_id, zip_path, tok=None, timeout=600):
    """上传发行资产。直连优先，镜像兜底。"""
    tok = tok or token()
    data = zip_path.read_bytes()
    name = zip_path.name
    last = None
    for base in (UPLOAD_DIRECT, UPLOAD_MIRROR):
        url = f"{base}/repos/{OWNER}/{REPO}/releases/{release_id}/assets?name={name}"
        try:
            return _request(url, tok, "POST", raw=data,
                            headers={"Content-Type": "application/zip",
                                     "Content-Length": str(len(data))},
                            timeout=timeout)
        except Exception as e:  # noqa: BLE001
            last = e
    raise SystemExit(f"资产上传全部通道失败：{last}")


def push(ref: str = "main", extra=(), tok=None) -> bytes:
    """推送到 GitHub。直连不通时走镜像，令牌必须内联（GCM 对镜像域名没凭据）。"""
    tok = tok or token()
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    attempts = [
        (f"https://github.com/{OWNER}/{REPO}.git", ["git", "-c", "credential.helper=", "push"]),
        (f"https://x-access-token:{tok}@gh-proxy.com/https://github.com/{OWNER}/{REPO}.git",
         ["git", "-c", "credential.helper=", "push"]),
    ]
    last = b""
    for url, cmd in attempts:
        p = subprocess.run(cmd + [url, ref, *extra], capture_output=True, env=env, timeout=300)
        if p.returncode == 0:
            return p.stdout + p.stderr
        last = p.stderr or p.stdout
    redacted = last.replace(tok.encode(), b"<redacted>")
    raise SystemExit("推送失败：" + redacted.decode("utf-8", "replace")[-800:])
