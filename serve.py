#!/usr/bin/env python3
"""Serve HTML files from data/* via http://localhost:PORT/ with category filtering."""
import argparse
import html as html_lib
import http.server
import json
import logging
import os
import re
import socketserver
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote

# Load .env from project root if present
_env_file = Path(__file__).parent / ".env"
if _env_file.exists():
    for _line in _env_file.read_text().splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip())

import psycopg
from psycopg import conninfo, sql
from psycopg.rows import dict_row

TZ_CN = timezone(timedelta(hours=8))

TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def extract_title(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            chunk = f.read(8192)
    except OSError:
        return ""
    m = TITLE_RE.search(chunk)
    if not m:
        return ""
    return html_lib.unescape(re.sub(r"\s+", " ", m.group(1)).strip())

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger("paper-reader")

DATA_ROOT = Path(__file__).parent / "data"
ROOT = DATA_ROOT  # served as document root
MIGRATIONS_DIR = Path(__file__).parent / "db"
# Categories in this whitelist track read status; others have no read feature.
# Order matters: the first one present becomes the default tab.
READ_CATEGORIES = ["paper"]

_DATABASE_URL = os.environ.get("DATABASE_URL", "")


def db() -> psycopg.Connection:
    if not _DATABASE_URL:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    try:
        return psycopg.connect(_DATABASE_URL, row_factory=dict_row)
    except psycopg.OperationalError as e:
        log.error("database connection failed: %s", e)
        raise


def ensure_database():
    """Create the target database if missing.

    The shared PostgreSQL service is already running, so POSTGRES_DB-style
    first-init creation never fires. Connect to the maintenance database and
    create our own database on demand. Requires the role to have CREATEDB.
    """
    if not _DATABASE_URL:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    params = conninfo.conninfo_to_dict(_DATABASE_URL)
    dbname = params.get("dbname")
    if not dbname:
        return
    admin_url = conninfo.make_conninfo(**{**params, "dbname": "postgres"})
    try:
        admin_conn = psycopg.connect(admin_url, autocommit=True)
    except psycopg.OperationalError as e:
        log.error("database connection failed (admin/postgres): %s", e)
        raise
    with admin_conn as conn:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)
        ).fetchone()
        if exists:
            return
        # CREATE DATABASE can't run in a transaction (autocommit above) and the
        # identifier can't be parameterized, so quote it safely via sql.Identifier.
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
        log.info("created database %s", dbname)


def init_db():
    """Run ordered, idempotent SQL migrations from db/*.sql.

    Each file is applied once and tracked in schema_migrations. The SQL is also
    written idempotently (IF NOT EXISTS), so a re-run is harmless either way.
    """
    ensure_database()
    with db() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version TEXT PRIMARY KEY, "
            "applied_at TEXT NOT NULL)"
        )
        applied = {
            r["version"]
            for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }
        files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        for f in files:
            if f.name in applied:
                continue
            conn.execute(f.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations (version, applied_at) VALUES (%s, %s) "
                "ON CONFLICT (version) DO NOTHING",
                (f.name, datetime.now(TZ_CN).isoformat(timespec="seconds")),
            )
            log.info("applied migration %s", f.name)


def get_read_keys() -> set:
    with db() as conn:
        rows = conn.execute("SELECT key FROM read_status WHERE read=1").fetchall()
    return {r["key"] for r in rows}


def set_read(key: str, read: bool):
    now = datetime.now(TZ_CN).isoformat(timespec="seconds")
    with db() as conn:
        conn.execute(
            "INSERT INTO read_status (key, read, updated_at) VALUES (%s, %s, %s) "
            "ON CONFLICT(key) DO UPDATE SET read=EXCLUDED.read, updated_at=EXCLUDED.updated_at",
            (key, 1 if read else 0, now),
        )


def get_or_create_added(keys_mtimes: dict) -> dict:
    """Return {key: added_at} for the given files, registering unseen ones.

    First sighting backfills added_at from the file mtime so existing files keep
    a sensible initial order; the value is then fixed regardless of later edits.
    """
    now = datetime.now(TZ_CN).isoformat(timespec="seconds")
    with db() as conn:
        rows = conn.execute(
            "SELECT key, added_at FROM read_status WHERE added_at IS NOT NULL"
        ).fetchall()
        added = {r["key"]: r["added_at"] for r in rows}
        for key, mtime in keys_mtimes.items():
            if key in added:
                continue
            backfill = datetime.fromtimestamp(mtime, TZ_CN).isoformat(timespec="seconds")
            conn.execute(
                "INSERT INTO read_status (key, read, updated_at, added_at) "
                "VALUES (%s, 0, %s, %s) "
                "ON CONFLICT(key) DO UPDATE SET added_at=COALESCE(read_status.added_at, EXCLUDED.added_at)",
                (key, now, backfill),
            )
            added[key] = backfill
    return added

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
        # auto-serve index.html for directories
        rel = self.path.lstrip("/").split("?", 1)[0]
        target = DATA_ROOT / rel
        if target.is_dir():
            idx = target / "index.html"
            if idx.exists():
                self.path = "/" + rel.rstrip("/") + "/index.html"
        return super().do_GET()

    def do_POST(self):
        if self.path != "/api/read":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length) or b"{}")
            key = payload["key"]
            read = bool(payload["read"])
        except (ValueError, KeyError, TypeError):
            self.send_error(400, "bad request")
            return
        set_read(key, read)
        body = json.dumps({"key": key, "read": read}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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
        # Collect entries from each category subdirectory
        entries = []  # (name, href, mtime, title, category)
        categories = []
        for cat_dir in sorted(DATA_ROOT.iterdir()):
            if not cat_dir.is_dir():
                continue
            cat = cat_dir.name
            cat_entries = []
            for p in cat_dir.iterdir():
                if p.is_dir() and (p / "index.html").exists():
                    idx = p / "index.html"
                    st = idx.stat()
                    mtime = getattr(st, "st_birthtime", st.st_mtime)
                    href = f"/{quote(cat)}/{quote(p.name)}/"
                    cat_entries.append((p.name, href, mtime, extract_title(idx), cat))
                elif p.is_file() and p.suffix.lower() in (".html", ".htm"):
                    st = p.stat()
                    mtime = getattr(st, "st_birthtime", st.st_mtime)
                    href = f"/{quote(cat)}/{quote(p.name)}"
                    cat_entries.append((p.stem, href, mtime, extract_title(p), cat))
            if cat_entries:
                categories.append(cat)
                entries.extend(cat_entries)

        entries.sort(key=lambda e: e[2], reverse=True)
        read_keys = get_read_keys()
        # Register first sightings, then sort/display by the fixed added_at.
        added = get_or_create_added({e[1]: e[2] for e in entries})

        def added_ts(href: str, mtime: float) -> float:
            iso = added.get(href)
            if not iso:
                return mtime
            return datetime.fromisoformat(iso).timestamp()

        entries.sort(key=lambda e: added_ts(e[1], e[2]), reverse=True)

        def esc(s: str) -> str:
            return html_lib.escape(s, quote=True)

        def render_item(name, href, mtime, title, cat):
            is_read = href in read_keys
            show_rd = cat in READ_CATEGORIES
            ts = added_ts(href, mtime)  # added time: stable sort/display key
            rd_html = (
                f'<input type="checkbox" class="rd" data-key="{esc(href)}"'
                f'{" checked" if is_read else ""} title="标记已读">'
                if show_rd else ""
            )
            return (
                f'<li data-name="{esc((name + " " + title).lower())}" data-mtime="{ts:.0f}"'
                f' data-cat="{esc(cat)}"'
                f' data-read="{1 if is_read else 0}"'
                f'{" class=\"read\"" if is_read else ""}>'
                f'<div class="meta">'
                f'<a href="{href}">{esc(name)}</a>'
                f'{("<span class=\"title\">" + esc(title) + "</span>") if title else ""}'
                f'</div>'
                f'<time>{datetime.fromtimestamp(ts, TZ_CN).strftime("%Y-%m-%d %H:%M")}</time>'
                f'{rd_html}'
                f'</li>'
            )

        items = "\n".join(render_item(*e) for e in entries)

        default_cat = next((c for c in READ_CATEGORIES if c in categories), "")
        tab_btns = (
            f'<button class="tab{" active" if not default_cat else ""}" data-cat="">全部</button>'
            + "".join(
                f'<button class="tab{" active" if c == default_cat else ""}" data-cat="{esc(c)}">{esc(c)}</button>'
                for c in categories
            )
        )

        placeholder = "搜索..." if len(categories) > 1 else "搜索论文..."

        html = f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><title>Paper Reader</title>
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:720px;margin:48px auto;padding:0 24px;color:#222}}
h1{{font-size:22px;border-bottom:1px solid #eee;padding-bottom:12px;display:flex;justify-content:space-between;align-items:baseline}}
h1 .brand{{display:inline-flex;align-items:center;gap:10px}}
h1 .brand svg{{flex:none}}
#count{{font-size:13px;color:#888;font-weight:normal}}
.tabs{{display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap}}
.tab{{padding:5px 14px;font-size:14px;border:1px solid #ddd;border-radius:20px;background:#fff;color:#555;cursor:pointer;outline:none;transition:all .15s}}
.tab:hover{{border-color:#0366d6;color:#0366d6}}
.tab.active{{background:#0366d6;color:#fff;border-color:#0366d6}}
.toolbar{{display:flex;gap:8px;margin-bottom:8px}}
#q{{flex:1;padding:10px 14px;font-size:15px;border:1px solid #ddd;border-radius:6px;box-sizing:border-box;outline:none}}
#q:focus{{border-color:#0366d6}}
#sort,#size{{padding:0 10px;font-size:14px;border:1px solid #ddd;border-radius:6px;background:#fff;color:#333;outline:none;cursor:pointer}}
#sort:focus,#size:focus{{border-color:#0366d6}}
ul{{list-style:none;padding:0;margin:0}}
li{{padding:10px 0;border-bottom:1px solid #f3f3f3;display:flex;justify-content:space-between;align-items:baseline;gap:12px}}
li .meta{{flex:1;min-width:0;display:flex;flex-direction:column;gap:2px}}
li .title{{font-size:12px;color:#666;line-height:1.4;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
li time{{font-size:12px;color:#888;font-variant-numeric:tabular-nums;flex:none}}
li .rd{{flex:none;width:16px;height:16px;cursor:pointer;accent-color:#0366d6}}
li.read .meta a{{color:#999}}
li.read{{opacity:.65}}
li.hide{{display:none}}
a{{color:#0366d6;text-decoration:none;font-size:16px}}
a:hover{{text-decoration:underline}}
#empty{{color:#888;padding:16px 0;display:none}}
.pager{{display:flex;justify-content:center;align-items:center;gap:6px;margin:18px 0 0;flex-wrap:wrap}}
.pager button{{min-width:32px;height:32px;padding:0 10px;font-size:14px;border:1px solid #ddd;border-radius:6px;background:#fff;color:#333;cursor:pointer;font-variant-numeric:tabular-nums}}
.pager button:hover:not(:disabled){{border-color:#0366d6;color:#0366d6}}
.pager button.active{{background:#0366d6;color:#fff;border-color:#0366d6}}
.pager button:disabled{{color:#bbb;cursor:not-allowed}}
.pager .ellipsis{{color:#888;padding:0 4px}}
</style></head>
<body>
<h1><span class="brand">{LOGO_SVG}Paper Reader</span><span id="count">{len(entries)} 篇</span></h1>
<div class="tabs" id="tabs">{tab_btns}</div>
<div class="toolbar">
  <input id="q" type="search" placeholder="{placeholder}" autofocus>
  <select id="sort">
    <option value="time-desc">最新优先</option>
    <option value="time-asc">最早优先</option>
    <option value="name-asc">名称 A→Z</option>
    <option value="name-desc">名称 Z→A</option>
  </select>
  <select id="size">
    <option value="10">10/页</option>
    <option value="20" selected>20/页</option>
    <option value="50">50/页</option>
    <option value="100">100/页</option>
    <option value="0">全部</option>
  </select>
</div>
<ul id="list">{items}</ul>
<div id="empty">没有匹配的内容</div>
<div class="pager" id="pager"></div>
<script>
const q=document.getElementById('q'),sort=document.getElementById('sort'),
      size=document.getElementById('size'),pager=document.getElementById('pager'),
      list=document.getElementById('list'),empty=document.getElementById('empty'),
      count=document.getElementById('count'),tabs=document.getElementById('tabs'),
      items=[...list.querySelectorAll('li')];
let page=1,activeCat='{default_cat}';
tabs.addEventListener('click',e=>{{
  const btn=e.target.closest('.tab');
  if(!btn)return;
  tabs.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  activeCat=btn.dataset.cat;
  page=1;apply();
}});
function renderPager(total,per){{
  pager.innerHTML='';
  if(!per||total<=per)return;
  const pages=Math.ceil(total/per);
  const mk=(label,p,opts={{}})=>{{
    const b=document.createElement('button');
    b.textContent=label;
    if(opts.active)b.classList.add('active');
    if(opts.disabled)b.disabled=true;
    else b.addEventListener('click',()=>{{page=p;apply();window.scrollTo(0,0);}});
    pager.appendChild(b);
  }};
  const dot=()=>{{const s=document.createElement('span');s.className='ellipsis';s.textContent='…';pager.appendChild(s);}};
  mk('‹',page-1,{{disabled:page<=1}});
  const nums=new Set();
  if(pages<10){{
    for(let i=1;i<=pages;i++)nums.add(i);
  }}else{{
    for(let i=1;i<=3;i++)nums.add(i);
    for(let i=pages-2;i<=pages;i++)nums.add(i);
    for(let i=page-1;i<=page+1;i++)nums.add(i);
  }}
  let prev=0;
  for(let i=1;i<=pages;i++){{
    if(!nums.has(i))continue;
    if(i-prev>1)dot();
    mk(String(i),i,{{active:i===page}});
    prev=i;
  }}
  mk('›',page+1,{{disabled:page>=pages}});
}}
function apply(){{
  const kw=q.value.trim().toLowerCase();
  const filtered=items.filter(li=>
    (!activeCat||li.dataset.cat===activeCat)&&
    (!kw||li.dataset.name.includes(kw))
  );
  const [k,d]=sort.value.split('-'),asc=d==='asc';
  filtered.sort((a,b)=>{{
    const va=k==='time'?+a.dataset.mtime:a.dataset.name;
    const vb=k==='time'?+b.dataset.mtime:b.dataset.name;
    return (va<vb?-1:va>vb?1:0)*(asc?1:-1);
  }});
  for(const li of items)li.classList.add('hide');
  const per=+size.value;
  const total=filtered.length;
  const pages=per?Math.max(1,Math.ceil(total/per)):1;
  if(page>pages)page=pages;
  if(page<1)page=1;
  const start=per?(page-1)*per:0,end=per?start+per:total;
  const visible=filtered.slice(start,end);
  for(const li of visible){{li.classList.remove('hide');list.appendChild(li);}}
  count.textContent=total+(activeCat?'':' 篇');
  empty.style.display=total?'none':'block';
  renderPager(total,per);
}}
list.addEventListener('change',async e=>{{
  const cb=e.target.closest('.rd');
  if(!cb)return;
  const li=cb.closest('li'),read=cb.checked;
  li.classList.toggle('read',read);
  li.dataset.read=read?'1':'0';
  try{{
    const r=await fetch('/api/read',{{method:'POST',headers:{{'Content-Type':'application/json'}},
      body:JSON.stringify({{key:cb.dataset.key,read}})}});
    if(!r.ok)throw new Error(r.status);
  }}catch(err){{
    cb.checked=!read;li.classList.toggle('read',!read);li.dataset.read=!read?'1':'0';
    alert('保存失败: '+err);
  }}
}});
q.addEventListener('input',()=>{{page=1;apply();}});
sort.addEventListener('change',()=>{{page=1;apply();}});
size.addEventListener('change',()=>{{page=1;apply();}});
apply();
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

    if not DATA_ROOT.exists():
        raise SystemExit(f"missing {DATA_ROOT}")

    init_db()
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
