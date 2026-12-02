"""
db.py — Banco de dados (SQLite, um arquivo só em data/radar.db).

Aqui ficam TODAS as consultas SQL do sistema, separadas por assunto.
O resto do código só chama estas funções, sem escrever SQL.

Tabelas:
  kv              -> "chave = valor" para coisas soltas (tokens, coordenadas, offset da Central...)
  watches         -> itens que você está monitorando
  prices          -> histórico de preço de cada item (1 linha por checagem)
  seen_vouchers   -> cupons que já vimos (para avisar só dos novos)
  vouchers_cache  -> última lista de cupons baixada (para o site abrir rápido)
  log             -> registro de atividade que aparece no rodapé do site
"""
import json
import os
import sqlite3
import threading
import time

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);

CREATE TABLE IF NOT EXISTS watches (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  merchant_id   TEXT NOT NULL,   -- ID da loja no iFood
  merchant_name TEXT,
  merchant_url  TEXT,            -- link que você colou (usado no botão "Abrir no iFood")
  item_id       TEXT NOT NULL,   -- ID do item no iFood
  item_name     TEXT NOT NULL,
  target_price  REAL,            -- preço alvo (opcional)
  last_price    REAL,            -- preço na última checagem
  last_original REAL,            -- preço "de" quando está em promoção
  available     INTEGER DEFAULT 1,
  last_checked  REAL,            -- timestamp da última checagem
  alert_state   TEXT,            -- "assinatura" do último alerta, para não repetir o mesmo aviso
  created_at    REAL,
  UNIQUE(merchant_id, item_id)
);

CREATE TABLE IF NOT EXISTS prices (watch_id INTEGER, ts REAL, price REAL, original REAL);
CREATE TABLE IF NOT EXISTS seen_vouchers (id TEXT PRIMARY KEY, ts REAL);
CREATE TABLE IF NOT EXISTS vouchers_cache (id INTEGER PRIMARY KEY CHECK (id = 1), json TEXT, ts REAL);
CREATE TABLE IF NOT EXISTS log (ts REAL, level TEXT, msg TEXT);
"""

# ---------------------------------------------------------------------------
# Conexão
# ---------------------------------------------------------------------------
# Uma conexão só, compartilhada. O lock evita que duas tarefas escrevam ao mesmo tempo.
_lock = threading.Lock()
_conn: sqlite3.Connection | None = None


def _db() -> sqlite3.Connection:
    """Abre o banco na primeira chamada e cria as tabelas se não existirem."""
    global _conn
    if _conn is None:
        os.makedirs(os.path.dirname(config.DB_PATH) or ".", exist_ok=True)
        _conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
        _conn.row_factory = sqlite3.Row  # linhas viram "dicionários"
        _conn.executescript(SCHEMA)
    return _conn


def init() -> None:
    _db()


def _query(sql: str, args=()) -> list[dict]:
    """SELECT: devolve uma lista de dicionários."""
    with _lock:
        return [dict(r) for r in _db().execute(sql, args).fetchall()]


def _exec(sql: str, args=()) -> int:
    """INSERT/UPDATE/DELETE: grava e devolve o id da linha inserida."""
    with _lock:
        cur = _db().execute(sql, args)
        _db().commit()
        return cur.lastrowid


# ---------------------------------------------------------------------------
# kv: valores soltos
# ---------------------------------------------------------------------------
def kv_get(chave: str, padrao=None):
    linhas = _query("SELECT v FROM kv WHERE k=?", (chave,))
    return linhas[0]["v"] if linhas else padrao


def kv_set(chave: str, valor) -> None:
    _exec("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (chave, valor))


# ---------------------------------------------------------------------------
# watches: itens monitorados
# ---------------------------------------------------------------------------
def list_watches() -> list[dict]:
    return _query("SELECT * FROM watches ORDER BY created_at DESC")


def add_watch(merchant_id, merchant_name, merchant_url, item_id, item_name, target_price, price) -> int:
    """Cadastra um item. Dá erro (sqlite3.IntegrityError) se ele já estiver cadastrado."""
    agora = time.time()
    wid = _exec(
        "INSERT INTO watches(merchant_id, merchant_name, merchant_url, item_id, item_name, target_price, "
        "last_price, created_at, last_checked) VALUES(?,?,?,?,?,?,?,?,?)",
        (merchant_id, merchant_name, merchant_url, item_id, item_name, target_price,
         price, agora, agora if price is not None else None),
    )
    if price is not None:
        add_price(wid, price, None)  # primeiro ponto do histórico
    return wid


def update_watch_check(wid: int, price, original, available: bool, alert_state) -> None:
    """Salva o resultado de uma checagem."""
    _exec("UPDATE watches SET last_price=?, last_original=?, available=?, last_checked=?, alert_state=? WHERE id=?",
          (price, original, int(available), time.time(), alert_state, wid))


def mark_unavailable(wid: int) -> None:
    _exec("UPDATE watches SET available=0, last_checked=? WHERE id=?", (time.time(), wid))


def set_target(wid: int, target_price) -> None:
    # alert_state zerado: com alvo novo, o próximo alerta pode sair mesmo com o preço igual
    _exec("UPDATE watches SET target_price=?, alert_state=NULL WHERE id=?", (target_price, wid))


def delete_watch(wid: int) -> None:
    _exec("DELETE FROM watches WHERE id=?", (wid,))
    _exec("DELETE FROM prices WHERE watch_id=?", (wid,))


# ---------------------------------------------------------------------------
# prices: histórico
# ---------------------------------------------------------------------------
def add_price(wid: int, price, original) -> None:
    _exec("INSERT INTO prices VALUES(?,?,?,?)", (wid, time.time(), price, original))


def price_history(wid: int, limite: int = 60) -> list[dict]:
    """Últimos N preços, do mais antigo para o mais novo (ordem do gráfico)."""
    linhas = _query("SELECT ts, price, original FROM prices WHERE watch_id=? ORDER BY ts DESC LIMIT ?", (wid, limite))
    return list(reversed(linhas))


# ---------------------------------------------------------------------------
# cupons
# ---------------------------------------------------------------------------
def seen_voucher_ids() -> set[str]:
    return {r["id"] for r in _query("SELECT id FROM seen_vouchers")}


def mark_vouchers_seen(ids) -> None:
    for vid in ids:
        _exec("INSERT OR IGNORE INTO seen_vouchers VALUES(?,?)", (vid, time.time()))


def save_vouchers_cache(vouchers: list[dict]) -> None:
    _exec("INSERT INTO vouchers_cache(id,json,ts) VALUES(1,?,?) "
          "ON CONFLICT(id) DO UPDATE SET json=excluded.json, ts=excluded.ts",
          (json.dumps(vouchers), time.time()))


def load_vouchers_cache() -> tuple[list[dict], float] | None:
    """Devolve (cupons, quando_foram_baixados) ou None se nunca baixou."""
    linhas = _query("SELECT json, ts FROM vouchers_cache WHERE id=1")
    return (json.loads(linhas[0]["json"]), linhas[0]["ts"]) if linhas else None


# ---------------------------------------------------------------------------
# log de atividade (guarda só os 200 mais recentes)
# ---------------------------------------------------------------------------
def log(nivel: str, msg: str) -> None:
    """nivel: "info", "warn" ou "error". Também imprime no terminal."""
    _exec("INSERT INTO log VALUES(?,?,?)", (time.time(), nivel, msg))
    _exec("DELETE FROM log WHERE rowid NOT IN (SELECT rowid FROM log ORDER BY ts DESC LIMIT 200)")
    print(f"[{nivel}] {msg}", flush=True)


def recent_logs(limite: int = 15) -> list[dict]:
    return _query("SELECT ts, level, msg FROM log ORDER BY ts DESC LIMIT ?", (limite,))
