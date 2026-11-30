# -*- coding: utf-8 -*-
"""把 app/CHANGELOG.md 渲染成 docs/changelog.html。

不引第三方渲染器：CHANGELOG 用到的语法就那几种（标题 / 列表（两级）/ 表格 /
代码块 / 引用 / 行内代码与加粗、链接），自己解析比拖一个 CDN 依赖稳。

用法：python tools/build_changelog.py
"""

import html
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "app" / "CHANGELOG.md"
OUT = ROOT / "docs" / "changelog.html"

RE_HEAD = re.compile(r"^(#{1,4})\s+(.*)$")
RE_ULI = re.compile(r"^(\s*)[-*]\s+(.*)$")
RE_OLI = re.compile(r"^(\s*)\d+[.)]\s+(.*)$")
RE_HR = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")
RE_TABLE_SEP = re.compile(r"^\s*\|?[\s:|-]+\|[\s:|-]+\s*$")


def inline(text: str) -> str:
    codes = []

    def stash(m):
        codes.append(html.escape(m.group(1)))
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"`([^`]+)`", stash, text)
    text = html.escape(text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)",
                  r'<a href="\2" target="_blank" rel="noopener">\1</a>', text)
    text = re.sub(r"(?<![\"'=])(https?://[^\s<)）]+)", r'<a href="\1" target="_blank" rel="noopener">\1</a>', text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", text)
    for i, code in enumerate(codes):
        text = text.replace(f"\x00{i}\x00", f"<code>{code}</code>")
    return text


def slug(text: str) -> str:
    m = re.search(r"v?\d+\.\d+\.\d+(?:[-.][\w.]+)?", text)
    if m:
        return m.group(0).replace(".", "-")
    s = re.sub(r"[^\w\u4e00-\u9fa5-]+", "-", text).strip("-")
    return s or "sec"


def render_table(rows) -> str:
    def cells(line):
        return [c.strip() for c in line.strip().strip("|").split("|")]

    head = cells(rows[0])
    body = [cells(r) for r in rows[1:]]
    out = ["<div class='tbl'><table><thead><tr>"]
    out += [f"<th>{inline(c)}</th>" for c in head]
    out.append("</tr></thead><tbody>")
    for r in body:
        out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def build_list(items) -> str:
    """items: [(indent, text, ordered)] → 嵌套 <ul>/<ol>"""
    out = []
    stack = []  # [(indent, tag)]
    for indent, text, ordered in items:
        tag = "ol" if ordered else "ul"
        while stack and indent < stack[-1][0]:
            out.append(f"</li></{stack.pop()[1]}>")
        if not stack or indent > stack[-1][0]:
            out.append(f"<{tag}>")
            stack.append((indent, tag))
        elif stack[-1][1] != tag:
            out.append(f"</li></{stack.pop()[1]}><{tag}>")
            stack.append((indent, tag))
        else:
            out.append("</li>")
        out.append(f"<li>{inline(text)}")
    while stack:
        out.append(f"</li></{stack.pop()[1]}>")
    return "".join(out)


def render(md: str) -> str:
    lines = md.split("\n")
    out, toc = [], []
    i, n = 0, len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if stripped.startswith("```"):
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(html.escape(lines[i]))
                i += 1
            i += 1
            out.append("<pre><code>" + "\n".join(buf) + "</code></pre>")
            continue

        m = RE_HEAD.match(line)
        if m:
            level = len(m.group(1))
            text = m.group(2).strip()
            if level == 2:
                sid = slug(text)
                toc.append((sid, text))
                out.append(f"<h2 id='{sid}'>{inline(text)}</h2>")
            elif level == 3:
                out.append(f"<h3>{inline(text)}</h3>")
            elif level == 1:
                out.append(f"<h1>{inline(text)}</h1>")
            else:
                out.append(f"<h4>{inline(text)}</h4>")
            i += 1
            continue

        if RE_HR.match(line):
            if not (i + 1 < n and not stripped):
                pass
            out.append("<hr>")
            i += 1
            continue

        if stripped.startswith("|") and i + 1 < n and RE_TABLE_SEP.match(lines[i + 1]):
            rows = []
            while i < n and lines[i].strip().startswith("|"):
                if not RE_TABLE_SEP.match(lines[i]):
                    rows.append(lines[i])
                i += 1
            out.append(render_table(rows))
            continue

        if RE_ULI.match(line) or RE_OLI.match(line):
            items, last = [], None
            while i < n:
                cur = lines[i]
                mu, mo = RE_ULI.match(cur), RE_OLI.match(cur)
                if mu or mo:
                    mm = mu or mo
                    items.append((len(mm.group(1)), mm.group(2).strip(), bool(mo)))
                    last = len(items) - 1
                elif cur.strip() and items and not (
                    RE_HEAD.match(cur) or cur.strip().startswith(("|", "```", ">"))
                    or RE_HR.match(cur)
                ):
                    # 列表项的软换行：并到上一项
                    ind, txt, od = items[last]
                    items[last] = (ind, txt + " " + cur.strip(), od)
                else:
                    break
                i += 1
            out.append(build_list(items))
            continue

        if stripped.startswith("&gt;") or stripped.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append("<blockquote>" + inline(" ".join(buf)) + "</blockquote>")
            continue

        if not stripped:
            i += 1
            continue

        buf = []
        while i < n and lines[i].strip() and not (
            RE_HEAD.match(lines[i]) or RE_ULI.match(lines[i]) or RE_OLI.match(lines[i])
            or RE_HR.match(lines[i]) or lines[i].strip().startswith(("```", ">", "|"))
        ):
            buf.append(lines[i].strip())
            i += 1
        if buf:
            out.append("<p>" + inline(" ".join(buf)) + "</p>")

    return "".join(out), toc


CSS = """
:root{--bg:#080a09;--panel:#101312;--line:rgba(255,255,255,.075);
--line-strong:rgba(255,255,255,.14);--text:#e9efeb;--muted:#8b978f;
--dim:#5f6b64;--accent:#9fe1cb;--accent-soft:rgba(159,225,203,.12)}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font:400 15px/1.78 system-ui,-apple-system,
"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;-webkit-font-smoothing:antialiased}
a{color:var(--accent);text-decoration:none}
a:hover{text-decoration:underline}
.wrap{max-width:860px;margin:0 auto;padding:0 26px}
.nav{position:sticky;top:0;z-index:20;background:rgba(8,10,9,.86);
backdrop-filter:blur(14px);border-bottom:1px solid var(--line)}
.nav-in{max-width:860px;margin:0 auto;padding:0 26px;height:58px;
display:flex;align-items:center;gap:18px;font-size:13.5px}
.nav-in .dot{width:7px;height:7px;border-radius:50%;background:var(--accent);
box-shadow:0 0 12px var(--accent)}
.nav-in strong{font-weight:500}
.nav-in .sp{margin-left:auto}
.nav-in a.plain{color:var(--muted)}
.nav-in a.plain:hover{color:var(--text);text-decoration:none}
.head{padding:54px 0 10px}
.head h1{font-size:30px;font-weight:500;letter-spacing:-.01em}
.head p{color:var(--muted);font-size:14px;margin-top:12px}
.head .meta{color:var(--dim);font-size:12.5px;margin-top:16px}
.toc{margin:34px 0 0;border:1px solid var(--line);border-radius:14px;
background:var(--panel);padding:18px 20px;max-height:290px;overflow:auto}
.toc h2{font-size:11px;letter-spacing:.16em;text-transform:uppercase;
color:var(--accent);font-weight:500;margin-bottom:12px}
.toc ol{list-style:none;display:flex;flex-direction:column;gap:2px}
.toc a{color:var(--muted);font-size:13px;display:block;padding:3px 0}
.toc a:hover{color:var(--text);text-decoration:none}
.doc{padding:34px 0 90px}
.doc h1{font-size:24px;font-weight:500;margin:34px 0 16px}
.doc h2{font-size:20px;font-weight:500;margin:52px 0 16px;padding-top:22px;
border-top:1px solid var(--line);letter-spacing:-.01em}
.doc h3{font-size:15.5px;font-weight:500;margin:28px 0 10px;color:var(--accent)}
.doc h4{font-size:14px;font-weight:500;margin:20px 0 8px;color:var(--muted)}
.doc p{color:#c3ccc6;font-size:14px;margin:10px 0}
.doc ul,.doc ol{margin:10px 0 10px 4px;padding-left:20px;color:#c3ccc6;font-size:14px}
.doc li{margin:5px 0}
.doc li ul,.doc li ol{margin:5px 0}
.doc strong{color:var(--text);font-weight:500}
.doc code{font-family:ui-monospace,Consolas,monospace;font-size:12.5px;
background:rgba(255,255,255,.07);padding:1.5px 5px;border-radius:4px;color:var(--accent)}
.doc pre{background:#0c0f0e;border:1px solid var(--line);border-radius:10px;
padding:14px 16px;overflow:auto;margin:14px 0}
.doc pre code{background:none;padding:0;color:#a9b5ae;font-size:12.5px;line-height:1.7}
.doc blockquote{border-left:2px solid var(--accent);background:var(--accent-soft);
padding:10px 16px;margin:14px 0;border-radius:0 8px 8px 0;color:var(--muted);font-size:13.5px}
.doc hr{border:0;border-top:1px solid var(--line);margin:30px 0}
.tbl{overflow-x:auto;margin:16px 0}
.doc table{border-collapse:collapse;width:100%;font-size:13px}
.doc th,.doc td{border:1px solid var(--line);padding:8px 12px;text-align:left;vertical-align:top}
.doc th{background:rgba(255,255,255,.03);font-weight:500;color:var(--text);white-space:nowrap}
.doc td{color:var(--muted)}
.doc h2:target{animation:flash 1.6s ease}
article.ver.hide{display:none}
.search{display:flex;gap:12px;align-items:center;margin-top:22px;flex-wrap:wrap}
.search input{flex:1;min-width:240px;height:40px;padding:0 14px;border-radius:10px;
border:1px solid var(--line);background:var(--panel);color:var(--text);
font:inherit;font-size:13.5px;outline:none}
.search input:focus{border-color:rgba(159,225,203,.45)}
.search input::placeholder{color:var(--dim)}
.search .cnt{font-size:12.5px;color:var(--dim);white-space:nowrap}
.empty{display:none;padding:50px 0;text-align:center;color:var(--dim);font-size:13.5px}
@keyframes flash{0%{color:var(--accent)}100%{color:var(--text)}}
footer{border-top:1px solid var(--line);padding:28px 0 50px;color:var(--dim);font-size:12.5px}
footer a{color:var(--muted)}
@media(max-width:640px){.doc h2{font-size:18px}.head h1{font-size:24px}}
"""


def wrap_articles(body: str):
    """把每个 <h2 id=vX> 起的片段包成 <article class=ver>，供搜索整体显隐。

    只切分不重排：原有锚点跳转（#v1-9-36）继续有效，外链不会失效。
    """
    parts = re.split(r"(<h2 id='[^']*'>.*?</h2>)", body, flags=re.S)
    out = []
    if parts[0].strip():
        out.append(parts[0])                 # 导言（第一个版本之前的说明）
    count = 0
    for i in range(1, len(parts), 2):
        head = parts[i]
        inner = parts[i + 1] if i + 1 < len(parts) else ""
        plain = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", head + inner)).strip().lower()
        out.append(f"<article class='ver' data-text=\"{html.escape(plain, quote=True)}\">"
                   f"{head}{inner}</article>")
        count += 1
    return "".join(out), count


def main():
    md = SRC.read_text("utf-8", errors="replace")
    body, toc = render(md)
    body, nver = wrap_articles(body)
    latest = toc[0][1] if toc else "—"

    nav = "".join(
        f"<li><a href='#{sid}'>{html.escape(text)}</a></li>" for sid, text in toc[:400]
    )

    page = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>更新日志 — 噼里啪啦 · 独立客户端</title>
<link rel="icon" href="favicon.png">
<style>{CSS}</style>
</head>
<body>
<div class="nav"><div class="nav-in">
  <span class="dot"></span><strong>噼里啪啦 · 更新日志</strong>
  <span class="sp"></span>
  <a class="plain" href="./">返回官网</a>
  <a class="plain" href="https://github.com/ooohhhxxx/replayradio-client/releases" target="_blank" rel="noopener">Releases</a>
</div></div>
<div class="wrap head">
  <h1>版本更新公告</h1>
  <p>这是随软件一起分发的那份更新日志，由 <code>app/CHANGELOG.md</code> 自动渲染。
     客户端的业务代码完全来自上游，所以这里记录的是软件本身逐版改了什么。</p>
  <div class="meta">当前最新：{html.escape(latest)} · 共 {nver} 个版本</div>
  <div class="search">
    <input id="q" type="search" placeholder="搜索版本号或关键字，例如 弹幕、监控室、v1.9.3" autocomplete="off">
    <span class="cnt" id="cnt">共 {nver} 个版本</span>
  </div>
  <div class="toc"><h2>版本索引</h2><ol>{nav}</ol></div>
</div>
<div class="wrap doc">{body}<div class="empty" id="empty">没有匹配的版本，换个关键字试试。</div></div>
<footer><div class="wrap">
  非官方粉丝向工具 · 外壳代码 MIT · 业务代码版权归
  <a href="https://github.com/DcC176/replay-radio" target="_blank" rel="noopener">上游作者</a>
</div></footer>
<script>
const arts = [...document.querySelectorAll('article.ver')];
const q = document.getElementById('q');
const cnt = document.getElementById('cnt');
const empty = document.getElementById('empty');
const total = arts.length;
let timer = null;
q.addEventListener('input', () => {{
  clearTimeout(timer);
  timer = setTimeout(() => {{
    const k = q.value.trim().toLowerCase();
    let hit = 0;
    arts.forEach(a => {{
      const ok = !k || a.dataset.text.includes(k);
      a.classList.toggle('hide', !ok);
      if (ok) hit++;
    }});
    cnt.textContent = k ? `匹配 ${{hit}} / ${{total}} 个版本` : `共 ${{total}} 个版本`;
    empty.style.display = hit ? 'none' : 'block';
  }}, 120);
}});
</script>
</body>
</html>"""

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page, "utf-8")
    print(f"生成 {OUT.relative_to(ROOT)}：{len(page) / 1024:.0f} KB，{nver} 个版本，最新 {latest}")


if __name__ == "__main__":
    main()
