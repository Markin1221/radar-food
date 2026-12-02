import os
import sqlite3
import threading
import time

DB_PATH = os.getenv("DB_PATH", "data/radar.db")
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS watches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  merchant_id TEXT NOT NULL, merchant_name TEXT, merchant_url TEXT,
  item_id TEXT NOT NULL, item_name TEXT NOT NULL,
  target_price REAL, last_price REAL, last_original REAL, available INTEGER DEFAULT 1,
  last_checked REAL, alert_state TEXT, created_at REAL,
  UNIQUE(merchant_id, item_id)
);
CREATE TABLE IF NOT EXISTS prices (
  watch_id INTEGER, ts REAL, price REAL, original REAL
);
CREATE TABLE IF NOT EXISTS seen_vouchers (id TEXT PRIMARY KEY, ts REAL);
CREATE TABLE IF NOT EXISTS vouchers_cache (id INTEGER PRIMARY KEY CHECK (id = 1), json TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS log (ts REAL, level TEXT, msg TEXT);
"""


def conn():
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


_c = None


def db():
    global _c
    if _c is None:
        _c = conn()
        _c.executescript(SCHEMA)
    return _c


def q(sql, args=()):
    with _lock:
        return [dict(r) for r in db().execute(sql, args).fetchall()]


def x(sql, args=()):
    with _lock:
        cur = db().execute(sql, args)
        db().commit()
        return cur.lastrowid


def kv_get(k, default=None):
    r = q("SELECT v FROM kv WHERE k=?", (k,))
    return r[0]["v"] if r else default


def kv_set(k, v):
    x("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


def log(level, msg):
    x("INSERT INTO log VALUES(?,?,?)", (time.time(), level, msg))
    x("DELETE FROM log WHERE rowid NOT IN (SELECT rowid FROM log ORDER BY ts DESC LIMIT 200)")
    print(f"[{level}] {msg}", flush=True)
