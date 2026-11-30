# -*- coding: utf-8 -*-
"""检查上游发版，必要时同步代码、重建、发 Release。

    python tools/sync_upstream.py --check     只检查，有新版时最后一行输出 UPSTREAM_UPDATE <tag>
    python tools/sync_upstream.py --apply     同步并发布（失败不推、不发版）

约定：
  upstream.txt  记录当前 app/ 快照基于的上游 release tag
  version.txt   本客户端的版本号，每次同步 +1 个 patch
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gh  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "app"
VERSION_FILE = ROOT / "version.txt"
UPSTREAM_FILE = ROOT / "upstream.txt"
CHANGELOG = APP / "CHANGELOG.md"
DIST_EXE = ROOT / "build" / "dist" / "ReplayRadio" / "ReplayRadio.exe"

EXCLUDE_DIRS = {"docs", "site", ".github", ".git"}


def read(p: Path, default="") -> str:
    try:
        return p.read_text("utf-8").strip()
    except OSError:
        return default


def first_version_of_changelog(path: Path) -> str:
    try:
        for line in path.read_text("utf-8", errors="replace").splitlines():
            m = re.match(r"^##\s+(v\d+\.\d+\.\d+[\w.-]*)", line.strip())
            if m:
                return m.group(1)
    except OSError:
        pass
    return ""


def upstream_latest() -> tuple[str, str]:
    """返回 (tag, 发布说明)。优先 releases/latest，上游只打 tag 不发版时退到 tags。"""
    try:
        rel = gh.api(f"/repos/{gh.UPSTREAM[0]}/{gh.UPSTREAM[1]}/releases/latest")
        tag = (rel.get("tag_name") or "").strip()
        if tag:
            return tag, (rel.get("body") or "").strip()
    except (SystemExit, Exception) as e:  # noqa: BLE001
        print(f"  releases/latest 不可用（{e}），改用 tags")
    tags = gh.api(f"/repos/{gh.UPSTREAM[0]}/{gh.UPSTREAM[1]}/tags?per_page=10")
    for t in tags if isinstance(tags, list) else []:
        name = (t.get("name") or "").strip()
        if re.match(r"^v\d+\.\d+\.\d+", name):
            return name, ""
    return "", ""


def check() -> int:
    tag, _ = upstream_latest()
    local = read(UPSTREAM_FILE) or first_version_of_changelog(CHANGELOG)
    print(f"上游最新：{tag or '（拿不到）'}")
    print(f"本地基于：{local or '（未知）'}")
    if not tag:
        print("STATUS unknown")
        return 2
    if tag == local:
        print("STATUS up-to-date")
        return 0
    print(f"UPSTREAM_UPDATE {tag}")
    return 10


def download_source(tag: str) -> Path:
    url = (f"https://gh-proxy.com/https://github.com/{gh.UPSTREAM[0]}/"
           f"{gh.UPSTREAM[1]}/archive/refs/tags/{tag}.zip")
    dst = Path(tempfile.gettempdir()) / f"upstream-{tag}.zip"
    print(f"下载源码 {url}")
    import urllib.request
    with urllib.request.urlopen(url, timeout=300) as r, open(dst, "wb") as f:
        shutil.copyfileobj(r, f)
    print(f"  -> {dst.stat().st_size / 1048576:.1f} MB")
    return dst


def replace_app(zip_path: Path) -> None:
    """用上游快照更新 app/。

    刻意不整目录删了再拷：那会一次性删掉上百个文件，触发宿主机的批量删除保护
    （实测会中断到一半，留下半空的 app/）。改成覆盖式拷贝 + 只清理少量多余文件。
    """
    tmp = Path(tempfile.mkdtemp(prefix="rr-sync-"))
    with zipfile.ZipFile(zip_path) as z:
        z.extractall(tmp)
    roots = [p for p in tmp.iterdir() if p.is_dir()]
    if len(roots) != 1:
        raise SystemExit(f"压缩包结构异常：{roots}")
    src = roots[0]

    wanted = set()
    for item in src.rglob("*"):
        rel = item.relative_to(src)
        if rel.parts and rel.parts[0] in EXCLUDE_DIRS:
            continue
        if item.is_file():
            wanted.add(rel.as_posix())

    for item in src.iterdir():
        if item.name in EXCLUDE_DIRS:
            continue
        dst = APP / item.name
        if item.is_dir():
            shutil.copytree(item, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(item, dst)

    have = {p.relative_to(APP).as_posix() for p in APP.rglob("*") if p.is_file()}
    extra = sorted(have - wanted)
    if extra and len(extra) <= 20:
        for rel in extra:
            try:
                (APP / rel).unlink()
            except OSError:
                pass
        print(f"  app/ 已更新到 {src.name}，清理上游移除的文件 {len(extra)} 个")
    elif extra:
        print(f"  app/ 已更新到 {src.name}；上游移除 {len(extra)} 个本地残留文件，"
              f"数量过大未自动删除（不影响运行）：")
        for rel in extra[:8]:
            print("    -", rel)
    else:
        print(f"  app/ 已更新到 {src.name}")
    # 临时解包目录不主动删：整目录删除同样会撞批量删除保护，交给系统清 %TEMP% 就好。


def bump_version() -> str:
    cur = read(VERSION_FILE, "0.1.0")
    parts = [int(x) for x in re.findall(r"\d+", cur)[:3]] or [0, 1, 0]
    while len(parts) < 3:
        parts.append(0)
    parts[2] += 1
    new = ".".join(map(str, parts))
    VERSION_FILE.write_text(new + "\n", "utf-8")
    return new


def rewrite_refs(old: str, version: str, sha256: str, size_mb: float) -> None:
    """只替换本客户端自己的版本号，别碰到正文里提到的上游版本。"""
    for path in (ROOT / "README.md", ROOT / "docs" / "index.html"):
        if not path.is_file():
            continue
        text = path.read_text("utf-8")
        text = text.replace(f"v{old}", f"v{version}")
        text = re.sub(r"(SHA256\s+)[0-9a-f]{64}", r"\g<1>" + sha256, text)
        text = re.sub(r"\d+\.\d+ MB · x64", f"{size_mb:.1f} MB · x64", text)
        path.write_text(text, "utf-8")


def build() -> Path:
    ff = ROOT / "vendor" / "ffmpeg.exe"
    env = dict(os.environ)
    if ff.is_file():
        env["FFMPEG"] = str(ff)
    print("打包（PyInstaller onedir）…")
    p = subprocess.run([sys.executable, "build_exe.py"], cwd=ROOT, env=env,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0 or not DIST_EXE.is_file():
        tail = (p.stdout or "")[-2500:]
        raise SystemExit("打包失败，输出末段：\n" + tail)
    return DIST_EXE


def zip_bundle(version: str) -> Path:
    src = DIST_EXE.parent
    out = ROOT / "build" / f"ReplayRadio-v{version}-win64.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file():
                z.write(f, Path("ReplayRadio") / f.relative_to(src))
    return out


def smoke(exe: Path) -> None:
    """起一次后端，确认 200。挂了就别发版。"""
    import socket
    import urllib.request
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([str(exe), "--serve", "--port", str(port), "--no-browser"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=0x08000000 if sys.platform == "win32" else 0)
    try:
        deadline = time.time() + 45
        while time.time() < deadline:
            if proc.poll() is not None:
                raise SystemExit("冒烟失败：后端进程提前退出")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1.5) as r:
                    if r.status == 200:
                        print(f"  冒烟通过 {port}")
                        return
            except OSError:
                pass
            time.sleep(0.4)
        raise SystemExit("冒烟失败：45 秒内没有响应")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=6)
        except subprocess.TimeoutExpired:
            proc.kill()


def publish(version, new_tag, zip_path, body, upstream_tag) -> None:
    """new_tag 是本仓库的 tag，body 是发行说明，upstream_tag 只用于标题。"""
    rel = gh.api(f"/repos/{gh.OWNER}/{gh.REPO}/releases", method="POST",
                 payload={"tag_name": new_tag,
                          "name": f"v{version} · 跟随上游 {upstream_tag}".strip(),
                          "body": body, "draft": False, "prerelease": False})
    print("Release:", rel["html_url"])
    res = gh.upload(rel["id"], zip_path)
    print("资产:", res.get("browser_download_url"))


def ensure_clean() -> None:
    """工作区脏的时候不同步：--apply 会 git add -A，容易把用户没写完的改动一起提交。"""
    p = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    dirty = [ln for ln in (p.stdout or "").splitlines() if ln.strip()]
    if dirty:
        raise SystemExit("工作区有未提交的改动，先处理再同步：\n  " + "\n  ".join(dirty[:10]))


def apply() -> int:
    ensure_clean()
    tag, _ = upstream_latest()
    if not tag:
        raise SystemExit("拿不到上游最新版本")
    local = read(UPSTREAM_FILE)
    if tag == local:
        print(f"已是最新（{tag}），无需同步")
        return 0

    old = read(VERSION_FILE, "0.1.0")
    version = bump_version()
    print(f"同步 {local or '?'} -> {tag}，客户端版本 v{version}")

    zip_path = download_source(tag)
    replace_app(zip_path)
    UPSTREAM_FILE.write_text(tag + "\n", "utf-8")

    subprocess.run([sys.executable, "tools/build_changelog.py"], cwd=ROOT, check=True)
    build()

    out = zip_bundle(version)
    import hashlib
    sha = hashlib.sha256(out.read_bytes()).hexdigest()
    size_mb = out.stat().st_size / 1048576
    rewrite_refs(old, version, sha, size_mb)
    smoke(DIST_EXE)

    subprocess.run(["git", "add", "-A"], cwd=ROOT, check=True)
    subprocess.run(["git", "commit", "-q", "-m",
                    f"同步上游 {tag}：客户端 v{version}\n\n"
                    f"app/ 整体替换为 {tag} 快照，重建 changelog 与发行包，"
                    f"冒烟通过后发版。"], cwd=ROOT, check=True)

    new_tag = f"v{version}"
    subprocess.run(["git", "tag", "-f", new_tag], cwd=ROOT, check=True)
    try:
        gh.push("main")
        gh.push(new_tag)
    except SystemExit as e:
        raise SystemExit(f"推送失败，已本地提交但未发版：{e}")

    notes = (f"客户端 v{version}，跟随上游 {tag}。\n\n"
             f"- `app/` 整体替换为上游 {tag} 快照，业务逻辑与上游一致\n"
             f"- 重建更新日志与发行包，冒烟（后端 200）通过\n"
             f"- 上游改动详见 [CHANGELOG](https://github.com/{gh.OWNER}/{gh.REPO}/blob/main/docs/changelog.html)\n\n"
             f"下载：`{out.name}` · {size_mb:.1f} MB · SHA256 `{sha}`")
    publish(version, new_tag, out, notes, tag)
    print(f"完成：v{version}（上游 {tag}）")
    return 0


if __name__ == "__main__":
    try:
        # 子进程（打包、changelog）的输出会插到前面去，父进程 print 不缓冲才对得上顺序
        sys.stdout.reconfigure(line_buffering=True)
    except AttributeError:
        pass
    mode = sys.argv[1] if len(sys.argv) > 1 else "--check"
    if mode == "--check":
        sys.exit(check())
    if mode == "--apply":
        sys.exit(apply())
    raise SystemExit("用法：--check | --apply")
