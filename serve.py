#!/usr/bin/env python3
"""Serve HTML files from data/* via http://localhost:PORT/ with category filtering."""
import argparse
import html as html_lib
import http.server
import json
import logging
import mimetypes
import os
import re
import socketserver
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import quote

# Load .env from deploy/ if present
_env_file = Path(__file__).parent / "deploy" / ".env"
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
PAPER_TITLE_RE = re.compile(
    r"<meta\s+name=[\"']paper-title[\"']\s+content=[\"'](.*?)[\"']",
    re.IGNORECASE | re.DOTALL,
)


def extract_titles(path: Path) -> tuple:
    """Return (paper_title, title) from the file head; either may be ''."""
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as f:
            chunk = f.read(8192)
    except OSError:
        return "", ""

    def clean(m):
        return html_lib.unescape(re.sub(r"\s+", " ", m.group(1)).strip()) if m else ""

    return clean(PAPER_TITLE_RE.search(chunk)), clean(TITLE_RE.search(chunk))

def collect_dir_entries(dir_path: Path, cat: str, rel_parts: tuple = ()) -> list:
    """Recursively collect (name, href, mtime, title, cat) entries under dir_path.

    name is the display name: the file's <meta name="paper-title"> (original
    paper title) when present, else the filename stem / directory name.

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
                ptitle, title = extract_titles(idx)
                entries.append((ptitle or p.name, href, mtime, title, cat))
            entries.extend(collect_dir_entries(p, cat, parts))
        elif p.is_file() and p.suffix.lower() in (".html", ".htm") and p.name != "index.html":
            st = p.stat()
            mtime = getattr(st, "st_birthtime", st.st_mtime)
            href = "/" + quote(cat) + "/" + "/".join(quote(x) for x in parts)
            ptitle, title = extract_titles(p)
            entries.append((ptitle or p.stem, href, mtime, title, cat))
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
STATIC_DIR = Path(__file__).parent / "static"
TEMPLATES_DIR = Path(__file__).parent / "templates"
# Reverse proxy sub-path this app is mounted under. nginx strips this prefix
# before forwarding, so routing below stays prefix-free; only URLs embedded in
# generated HTML/JS need it prepended.
BASE_PATH = os.environ.get("BASE_PATH", "/paper-reader")  # local: BASE_PATH= (empty)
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


def asset_version() -> str:
    """Cache-busting token: changes whenever any static file changes."""
    return str(max((int(f.stat().st_mtime) for f in STATIC_DIR.iterdir() if f.is_file()), default=0))


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        if self.path in ("/", "/index", "/index.html"):
            return self._send_index()
        if self.path == "/favicon.svg":
            return self._send_favicon()
        if self.path.startswith("/static/"):
            return self._send_static(self.path[len("/static/"):])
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

    def _send_static(self, rel: str):
        path = (STATIC_DIR / rel).resolve()
        if STATIC_DIR.resolve() not in path.parents or not path.is_file():
            self.send_error(404)
            return
        ctype, _ = mimetypes.guess_type(str(path))
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype or "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=86400")
        self.end_headers()
        self.wfile.write(body)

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

        # A "series": a directory entry (href ends with "/") that has other
        # entries nested under it. Members fold under their series head.
        dir_hrefs = [e[1] for e in entries if e[1].endswith("/")]
        heads = {
            h for h in dir_hrefs
            if any(o[1] != h and o[1].startswith(h) for o in entries)
        }

        def parent_of(href: str) -> str:
            cands = [h for h in heads if h != href and href.startswith(h)]
            return max(cands, key=len) if cands else ""

        def render_item(name, href, mtime, title, cat):
            is_read = href in read_keys
            is_head = href in heads
            parent = parent_of(href)
            # heads show a read counter instead of a checkbox; members inherit
            # the head's sub-category, so they get no selector of their own
            show_rd = cat in READ_CATEGORIES and not is_head
            show_subcat = cat in SUBCATEGORY_CATEGORIES and not parent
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
                f'{" data-head=\"" + esc(href) + "\"" if is_head else ""}'
                f'{" data-parent=\"" + esc(parent) + "\"" if parent else ""}'
                f' data-subcat="{subcat_id if subcat_id is not None else ""}"'
                f' data-read="{1 if is_read else 0}"'
                f'{" class=\"read\"" if is_read else ""}>'
                f'<div class="meta">'
                f'<span class="line">'
                f'{"<button type=\"button\" class=\"fold\" title=\"展开/收起\">▸</button>" if is_head else ""}'
                f'<a href="{BASE_PATH}{href}">{esc(name)}</a>'
                f'{"<span class=\"badge\"></span>" if is_head else ""}'
                f'</span>'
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
        placeholder = "搜索..." if len(categories) > 1 else "搜索论文..."

        app_config_json = json.dumps({
            "BASE": BASE_PATH,
            "SUBCAT_CATS": [c for c in categories if c in SUBCATEGORY_CATEGORIES],
            "defaultCat": default_cat,
        }).replace("</", "<\\/")

        template = TEMPLATES_DIR.joinpath("index.html").read_text(encoding="utf-8")
        html = (
            template
            .replace("__ASSET_V__", asset_version())
            .replace("__BASE_PATH__", BASE_PATH)
            .replace("__LOGO_SVG__", LOGO_SVG)
            .replace("__COUNT__", str(len(entries)))
            .replace("__TAB_BTNS__", tab_btns)
            .replace("__SUBTABS_HIDE_CLASS__", " hide" if default_cat not in SUBCATEGORY_CATEGORIES else "")
            .replace("__SUBCAT_BTNS__", subcat_btns)
            .replace("__SUBCAT_MANAGE_ROWS__", subcat_manage_rows)
            .replace("__PLACEHOLDER__", placeholder)
            .replace("__ITEMS__", items)
            .replace("__APP_CONFIG_JSON__", app_config_json)
        )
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
