#!/usr/bin/env python3
"""Serve HTML papers from data/output via http://localhost:PORT/"""
import argparse
import http.server
import socketserver
from pathlib import Path
from urllib.parse import quote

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
        for p in sorted(ROOT.iterdir()):
            if p.is_dir() and (p / "index.html").exists():
                entries.append((p.name, f"/{quote(p.name)}/"))
            elif p.is_file() and p.suffix.lower() in (".html", ".htm"):
                entries.append((p.stem, f"/{quote(p.name)}"))
        items = "\n".join(
            f'<li data-name="{name.lower()}"><a href="{href}">{name}</a></li>'
            for name, href in entries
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
#q{{width:100%;padding:10px 14px;font-size:15px;border:1px solid #ddd;border-radius:6px;box-sizing:border-box;margin-bottom:8px;outline:none}}
#q:focus{{border-color:#0366d6}}
ul{{list-style:none;padding:0;margin:0}}
li{{padding:10px 0;border-bottom:1px solid #f3f3f3}}
li.hide{{display:none}}
a{{color:#0366d6;text-decoration:none;font-size:16px}}
a:hover{{text-decoration:underline}}
#empty{{color:#888;padding:16px 0;display:none}}
</style></head>
<body>
<h1><span class="brand">{LOGO_SVG}Paper Reader</span><span id="count">{len(entries)} 篇</span></h1>
<input id="q" type="search" placeholder="搜索论文..." autofocus>
<ul id="list">{items}</ul>
<div id="empty">没有匹配的论文</div>
<script>
const q=document.getElementById('q'),list=document.getElementById('list'),
      empty=document.getElementById('empty'),count=document.getElementById('count'),
      items=[...list.querySelectorAll('li')];
q.addEventListener('input',()=>{{
  const kw=q.value.trim().toLowerCase();
  let n=0;
  for(const li of items){{
    const hit=!kw||li.dataset.name.includes(kw);
    li.classList.toggle('hide',!hit);
    if(hit)n++;
  }}
  count.textContent=n+' 篇';
  empty.style.display=n?'none':'block';
}});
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
        print(f"Serving {ROOT} at http://{args.host}:{args.port}/")
        try:
            srv.serve_forever()
        except KeyboardInterrupt:
            print("\nbye")


if __name__ == "__main__":
    main()
