#!/usr/bin/env python3
"""Serve HTML papers from data/output via http://localhost:PORT/"""
import argparse
import http.server
import logging
import socketserver
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("paper-reader")

ROOT = Path(__file__).parent / "data" / "output"

LOGO_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="28" height="28" '
    'fill="none" stroke="#0366d6" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" '
    'aria-hidden="true">'
    '<path d="M6 3h9l4 4v14H6z"/>'
    '<path d="M15 3v4h4"/>'
    '<path d="M9 12h7M9 16h7"/>'
    '</svg>'
)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        if self.path in ("/", "/index", "/index.html"):
            return self._send_index()
        if self.path == "/favicon.svg":
            return self._send_favicon()
        # auto-serve index.html for /<paper>/
        rel = self.path.lstrip("/").split("?", 1)[0]
        target = ROOT / rel
        if target.is_dir():
            idx = target / "index.html"
            if idx.exists():
                self.path = "/" + rel.rstrip("/") + "/index.html"
        return super().do_GET()

    def log_message(self, format, *args):
        log.info("%s - %s", self.address_string(), format % args)

    def log_error(self, format, *args):
        log.warning("%s - %s", self.address_string(), format % args)

    def _send_favicon(self):
        body = LOGO_SVG.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "image/svg+xml")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        self.wfile.write(body)

    def _send_index(self):
        entries = []
        for p in ROOT.iterdir():
            if p.is_dir() and (p / "index.html").exists():
                mtime = (p / "index.html").stat().st_mtime
                entries.append((p.name, f"/{quote(p.name)}/", mtime))
            elif p.is_file() and p.suffix.lower() in (".html", ".htm"):
                entries.append((p.stem, f"/{quote(p.name)}", p.stat().st_mtime))
        entries.sort(key=lambda e: e[2], reverse=True)
        items = "\n".join(
            f'<li data-name="{name.lower()}" data-mtime="{mtime:.0f}">'
            f'<a href="{href}">{name}</a>'
            f'<time>{datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")}</time>'
            f'</li>'
            for name, href, mtime in entries
        )
        html = f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><title>Paper Reader</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:720px;margin:48px auto;padding:0 24px;color:#222}}
h1{{font-size:22px;border-bottom:1px solid #eee;padding-bottom:12px;display:flex;justify-content:space-between;align-items:baseline}}
h1 .brand{{display:inline-flex;align-items:center;gap:10px}}
h1 .brand svg{{flex:none}}
#count{{font-size:13px;color:#888;font-weight:normal}}
.toolbar{{display:flex;gap:8px;margin-bottom:8px}}
#q{{flex:1;padding:10px 14px;font-size:15px;border:1px solid #ddd;border-radius:6px;box-sizing:border-box;outline:none}}
#q:focus{{border-color:#0366d6}}
#sort{{padding:0 10px;font-size:14px;border:1px solid #ddd;border-radius:6px;background:#fff;color:#333;outline:none;cursor:pointer}}
#sort:focus{{border-color:#0366d6}}
ul{{list-style:none;padding:0;margin:0}}
li{{padding:10px 0;border-bottom:1px solid #f3f3f3;display:flex;justify-content:space-between;align-items:baseline;gap:12px}}
li time{{font-size:12px;color:#888;font-variant-numeric:tabular-nums;flex:none}}
li.hide{{display:none}}
a{{color:#0366d6;text-decoration:none;font-size:16px}}
a:hover{{text-decoration:underline}}
#empty{{color:#888;padding:16px 0;display:none}}
</style></head>
<body>
<h1><span class="brand">{LOGO_SVG}Paper Reader</span><span id="count">{len(entries)} 篇</span></h1>
<div class="toolbar">
  <input id="q" type="search" placeholder="搜索论文..." autofocus>
  <select id="sort">
    <option value="time-desc">最新优先</option>
    <option value="time-asc">最早优先</option>
    <option value="name-asc">名称 A→Z</option>
    <option value="name-desc">名称 Z→A</option>
  </select>
</div>
<ul id="list">{items}</ul>
<div id="empty">没有匹配的论文</div>
<script>
const q=document.getElementById('q'),sort=document.getElementById('sort'),
      list=document.getElementById('list'),empty=document.getElementById('empty'),
      count=document.getElementById('count'),
      items=[...list.querySelectorAll('li')];
function apply(){{
  const kw=q.value.trim().toLowerCase();
  let n=0;
  for(const li of items){{
    const hit=!kw||li.dataset.name.includes(kw);
    li.classList.toggle('hide',!hit);
    if(hit)n++;
  }}
  const [k,d]=sort.value.split('-'),asc=d==='asc';
  const sorted=[...items].sort((a,b)=>{{
    const va=k==='time'?+a.dataset.mtime:a.dataset.name;
    const vb=k==='time'?+b.dataset.mtime:b.dataset.name;
    return (va<vb?-1:va>vb?1:0)*(asc?1:-1);
  }});
  for(const li of sorted)list.appendChild(li);
  count.textContent=n+' 篇';
  empty.style.display=n?'none':'block';
}}
q.addEventListener('input',apply);
sort.addEventListener('change',apply);
</script>
</body></html>"""
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-p", "--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()

    if not ROOT.exists():
        raise SystemExit(f"missing {ROOT}")

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer((args.host, args.port), Handler) as srv:
        log.info("root: %s", ROOT)
        log.info("listening: http://%s:%d/", args.host, args.port)
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            log.info("shutting down")


if __name__ == "__main__":
    main()
