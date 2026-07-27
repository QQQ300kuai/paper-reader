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

def collect_dir_entries(dir_path: Path, cat: str, rel_parts: tuple = ()) -> list:
    """Recursively collect (name, href, mtime, title, cat) entries under dir_path.

    A directory becomes its own entry if it has an index.html (e.g. a single
    paper, or a series landing page); its subdirectories are still walked so a
    "series" folder grouping several papers surfaces each paper as its own
    entry alongside the series landing page.
    """
    entries = []
    for p in sorted(dir_path.iterdir()):
        parts = rel_parts + (p.name,)
        if p.is_dir():
            idx = p / "index.html"
            if idx.exists():
                st = idx.stat()
                mtime = getattr(st, "st_birthtime", st.st_mtime)
                href = "/" + quote(cat) + "/" + "/".join(quote(x) for x in parts) + "/"
                entries.append((p.name, href, mtime, extract_title(idx), cat))
            entries.extend(collect_dir_entries(p, cat, parts))
        elif p.is_file() and p.suffix.lower() in (".html", ".htm") and p.name != "index.html":
            st = p.stat()
            mtime = getattr(st, "st_birthtime", st.st_mtime)
            href = "/" + quote(cat) + "/" + "/".join(quote(x) for x in parts)
            entries.append((p.stem, href, mtime, extract_title(p), cat))
    return entries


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
# Reverse proxy sub-path this app is mounted under. nginx strips this prefix
# before forwarding, so routing below stays prefix-free; only URLs embedded in
# generated HTML/JS need it prepended.
BASE_PATH = "/paper-reader"
# Categories in this whitelist track read status; others have no read feature.
# Order matters: the first one present becomes the default tab.
READ_CATEGORIES = ["paper"]
# Categories in this whitelist get a managed sub-category filter row.
SUBCATEGORY_CATEGORIES = ["paper"]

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

def get_categories() -> list:
    with db() as conn:
        rows = conn.execute(
            "SELECT id, name FROM category ORDER BY sort_order, id"
        ).fetchall()
    return [{"id": r["id"], "name": r["name"]} for r in rows]


def get_category_assignments() -> dict:
    with db() as conn:
        rows = conn.execute(
            "SELECT key, category_id FROM read_status WHERE category_id IS NOT NULL"
        ).fetchall()
    return {r["key"]: r["category_id"] for r in rows}


def set_category(key: str, category_id):
    now = datetime.now(TZ_CN).isoformat(timespec="seconds")
    with db() as conn:
        conn.execute(
            "INSERT INTO read_status (key, read, updated_at, category_id) VALUES (%s, 0, %s, %s) "
            "ON CONFLICT(key) DO UPDATE SET category_id=EXCLUDED.category_id, updated_at=EXCLUDED.updated_at",
            (key, now, category_id),
        )


def create_category(name: str) -> dict:
    with db() as conn:
        row = conn.execute(
            "INSERT INTO category (name, sort_order) "
            "VALUES (%s, COALESCE((SELECT MAX(sort_order) FROM category), 0) + 1) "
            "ON CONFLICT (name) DO NOTHING RETURNING id, name",
            (name,),
        ).fetchone()
        if row is None:
            row = conn.execute(
                "SELECT id, name FROM category WHERE name = %s", (name,)
            ).fetchone()
    return {"id": row["id"], "name": row["name"]}


def rename_category(category_id: int, name: str):
    with db() as conn:
        conn.execute("UPDATE category SET name=%s WHERE id=%s", (name, category_id))


def delete_category(category_id: int):
    with db() as conn:
        conn.execute(
            "UPDATE read_status SET category_id=NULL WHERE category_id=%s", (category_id,)
        )
        conn.execute("DELETE FROM category WHERE id=%s", (category_id,))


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
        handlers = {
            "/api/read": self._api_read,
            "/api/category": self._api_category,
            "/api/categories": self._api_categories_create,
            "/api/categories/rename": self._api_categories_rename,
            "/api/categories/delete": self._api_categories_delete,
        }
        handler = handlers.get(self.path)
        if handler is None:
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            payload = json.loads(self.rfile.read(length) or b"{}")
        except (ValueError, TypeError):
            self.send_error(400, "bad request")
            return
        try:
            result = handler(payload)
        except (KeyError, TypeError, ValueError):
            self.send_error(400, "bad request")
            return
        body = json.dumps(result).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _api_read(self, payload):
        key = payload["key"]
        read = bool(payload["read"])
        set_read(key, read)
        return {"key": key, "read": read}

    def _api_category(self, payload):
        key = payload["key"]
        category_id = payload.get("category_id")
        category_id = int(category_id) if category_id not in (None, "") else None
        set_category(key, category_id)
        return {"key": key, "category_id": category_id}

    def _api_categories_create(self, payload):
        name = str(payload["name"]).strip()
        if not name:
            raise ValueError("empty name")
        return create_category(name)

    def _api_categories_rename(self, payload):
        category_id = int(payload["id"])
        name = str(payload["name"]).strip()
        if not name:
            raise ValueError("empty name")
        rename_category(category_id, name)
        return {"id": category_id, "name": name}

    def _api_categories_delete(self, payload):
        category_id = int(payload["id"])
        delete_category(category_id)
        return {"id": category_id}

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
            cat_entries = collect_dir_entries(cat_dir, cat)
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

        subcats = get_categories()
        subcat_assignments = get_category_assignments()
        subcat_name_by_id = {c["id"]: c["name"] for c in subcats}

        def esc(s: str) -> str:
            return html_lib.escape(s, quote=True)

        def render_item(name, href, mtime, title, cat):
            is_read = href in read_keys
            show_rd = cat in READ_CATEGORIES
            show_subcat = cat in SUBCATEGORY_CATEGORIES
            ts = added_ts(href, mtime)  # added time: stable sort/display key
            rd_html = (
                f'<input type="checkbox" class="rd" data-key="{esc(href)}"'
                f'{" checked" if is_read else ""} title="标记已读">'
                if show_rd else ""
            )
            subcat_id = subcat_assignments.get(href)
            subcat_name = subcat_name_by_id.get(subcat_id, "")
            subcat_html = ""
            if show_subcat:
                opts = '<option value="">未分类</option>' + "".join(
                    f'<option value="{c["id"]}"{" selected" if c["id"] == subcat_id else ""}>{esc(c["name"])}</option>'
                    for c in subcats
                )
                subcat_html = f'<select class="catsel" data-key="{esc(href)}">{opts}</select>'
            return (
                f'<li data-name="{esc((name + " " + title).lower())}" data-mtime="{ts:.0f}"'
                f' data-cat="{esc(cat)}"'
                f' data-subcat="{subcat_id if subcat_id is not None else ""}"'
                f' data-read="{1 if is_read else 0}"'
                f'{" class=\"read\"" if is_read else ""}>'
                f'<div class="meta">'
                f'<a href="{BASE_PATH}{href}">{esc(name)}</a>'
                f'{("<span class=\"title\">" + esc(title) + "</span>") if title else ""}'
                f'</div>'
                f'<time>{datetime.fromtimestamp(ts, TZ_CN).strftime("%Y-%m-%d %H:%M")}</time>'
                f'{subcat_html}'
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

        subcat_btns = (
            '<button class="subtab active" data-subcat="">全部</button>'
            + "".join(
                f'<button class="subtab" data-subcat="{c["id"]}">{esc(c["name"])}</button>'
                for c in subcats
            )
            + '<button class="subtab" data-subcat="none">未分类</button>'
            + '<button class="subtab gear" id="catGear" type="button" title="管理分类">⚙</button>'
        )
        subcat_manage_rows = "".join(
            f'<li data-id="{c["id"]}"><span>{esc(c["name"])}</span>'
            f'<button class="rename" data-id="{c["id"]}">改名</button>'
            f'<button class="del" data-id="{c["id"]}">删除</button></li>'
            for c in subcats
        )
        subcats_json = json.dumps([c for c in categories if c in SUBCATEGORY_CATEGORIES]).replace("</", "<\\/")

        placeholder = "搜索..." if len(categories) > 1 else "搜索论文..."

        html = f"""<!doctype html>
<html lang="zh"><head><meta charset="utf-8"><title>Paper Reader</title>
<link rel="icon" type="image/svg+xml" href="{BASE_PATH}/favicon.svg">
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
.subtabs{{display:flex;gap:6px;margin-bottom:10px;flex-wrap:wrap}}
.subtabs.hide{{display:none}}
.subtab{{padding:3px 12px;font-size:13px;border:1px solid #e2e2e2;border-radius:16px;background:#fafafa;color:#666;cursor:pointer;outline:none;transition:all .15s}}
.subtab:hover{{border-color:#0366d6;color:#0366d6}}
.subtab.active{{background:#e8f0fe;color:#0366d6;border-color:#0366d6}}
.subtab.gear{{margin-left:auto;color:#999}}
li .catsel{{flex:none;font-size:12px;padding:2px 6px;border:1px solid #ddd;border-radius:5px;background:#fff;color:#555;outline:none;cursor:pointer}}
#catManage{{display:none;border:1px solid #eee;border-radius:8px;padding:12px 14px;margin-bottom:10px;background:#fafafa}}
#catManage.show{{display:block}}
#catManage ul{{margin-bottom:10px}}
#catManage li{{display:flex;align-items:center;gap:8px;padding:6px 0;border-bottom:1px solid #eee}}
#catManage li span{{flex:1;font-size:14px}}
#catManage button{{font-size:12px;padding:3px 10px;border:1px solid #ddd;border-radius:5px;background:#fff;color:#555;cursor:pointer}}
#catManage button:hover{{border-color:#0366d6;color:#0366d6}}
#catAdd{{font-size:13px;padding:5px 12px;border:1px solid #ddd;border-radius:6px;background:#fff;color:#555;cursor:pointer}}
#catAdd:hover{{border-color:#0366d6;color:#0366d6}}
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
<div class="subtabs{" hide" if default_cat not in SUBCATEGORY_CATEGORIES else ""}" id="subtabs">{subcat_btns}</div>
<div id="catManage">
  <ul id="catList">{subcat_manage_rows}</ul>
  <button id="catAdd" type="button">+ 新增分类</button>
</div>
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
      subtabs=document.getElementById('subtabs'),catManage=document.getElementById('catManage'),
      catList=document.getElementById('catList'),catAdd=document.getElementById('catAdd'),
      items=[...list.querySelectorAll('li')];
const BASE={json.dumps(BASE_PATH)};
const SUBCAT_CATS={subcats_json};
let page=1,activeCat='{default_cat}',activeSubcat='';
function updateSubtabsVisibility(){{
  subtabs.classList.toggle('hide',!SUBCAT_CATS.includes(activeCat));
}}
updateSubtabsVisibility();
tabs.addEventListener('click',e=>{{
  const btn=e.target.closest('.tab');
  if(!btn)return;
  tabs.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  activeCat=btn.dataset.cat;
  activeSubcat='';
  subtabs.querySelectorAll('.subtab').forEach(b=>b.classList.remove('active'));
  subtabs.querySelector('.subtab[data-subcat=""]')?.classList.add('active');
  updateSubtabsVisibility();
  page=1;apply();
}});
subtabs.addEventListener('click',e=>{{
  const gear=e.target.closest('#catGear');
  if(gear){{catManage.classList.toggle('show');return;}}
  const btn=e.target.closest('.subtab');
  if(!btn)return;
  subtabs.querySelectorAll('.subtab').forEach(b=>b.classList.remove('active'));
  btn.classList.add('active');
  activeSubcat=btn.dataset.subcat;
  page=1;apply();
}});
catAdd.addEventListener('click',async()=>{{
  const name=prompt('新分类名称:');
  if(!name)return;
  const r=await fetch(BASE+'/api/categories',{{method:'POST',headers:{{'Content-Type':'application/json'}},
    body:JSON.stringify({{name}})}});
  if(r.ok)location.reload();else alert('创建失败');
}});
catList.addEventListener('click',async e=>{{
  const id=e.target.dataset.id;
  if(!id)return;
  if(e.target.classList.contains('rename')){{
    const name=prompt('新名称:');
    if(!name)return;
    const r=await fetch(BASE+'/api/categories/rename',{{method:'POST',headers:{{'Content-Type':'application/json'}},
      body:JSON.stringify({{id,name}})}});
    if(r.ok)location.reload();else alert('改名失败');
  }}else if(e.target.classList.contains('del')){{
    if(!confirm('删除该分类？其下论文会变为未分类。'))return;
    const r=await fetch(BASE+'/api/categories/delete',{{method:'POST',headers:{{'Content-Type':'application/json'}},
      body:JSON.stringify({{id}})}});
    if(r.ok)location.reload();else alert('删除失败');
  }}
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
    (!activeSubcat||(activeSubcat==='none'?!li.dataset.subcat:li.dataset.subcat===activeSubcat))&&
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
  if(cb){{
    const li=cb.closest('li'),read=cb.checked;
    li.classList.toggle('read',read);
    li.dataset.read=read?'1':'0';
    try{{
      const r=await fetch(BASE+'/api/read',{{method:'POST',headers:{{'Content-Type':'application/json'}},
        body:JSON.stringify({{key:cb.dataset.key,read}})}});
      if(!r.ok)throw new Error(r.status);
    }}catch(err){{
      cb.checked=!read;li.classList.toggle('read',!read);li.dataset.read=!read?'1':'0';
      alert('保存失败: '+err);
    }}
    return;
  }}
  const sel=e.target.closest('.catsel');
  if(sel){{
    const li=sel.closest('li'),prev=li.dataset.subcat,category_id=sel.value;
    li.dataset.subcat=category_id;
    try{{
      const r=await fetch(BASE+'/api/category',{{method:'POST',headers:{{'Content-Type':'application/json'}},
        body:JSON.stringify({{key:sel.dataset.key,category_id:category_id||null}})}});
      if(!r.ok)throw new Error(r.status);
      apply();
    }}catch(err){{
      sel.value=prev;li.dataset.subcat=prev;
      alert('保存失败: '+err);
    }}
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
