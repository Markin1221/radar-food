"""
db.py — Banco de dados (SQLite, um arquivo só em data/radar.db).

Aqui ficam TODAS as consultas SQL do sistema, separadas por assunto.
O resto do código só chama estas funções, sem escrever SQL.

Tabelas:
  kv              -> "chave = valor" para coisas soltas (ex.: offset dos botões da Central)
  watches         -> itens que você está monitorando
  prices          -> histórico de preço de cada item (1 linha por captura)
  menus           -> último cardápio lido de um HTML, por loja
  html_files      -> HTMLs da pasta que já foram lidos (para não ler de novo)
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
  last_checked  REAL,            -- timestamp da última captura com esse item
  alert_state   TEXT,            -- "assinatura" do último alerta, para não repetir o mesmo aviso
  created_at    REAL,
  UNIQUE(merchant_id, item_id)
);

CREATE TABLE IF NOT EXISTS prices (watch_id INTEGER, ts REAL, price REAL, original REAL);
CREATE TABLE IF NOT EXISTS log (ts REAL, level TEXT, msg TEXT);
CREATE TABLE IF NOT EXISTS menus (merchant_id TEXT PRIMARY KEY, name TEXT, closed INTEGER, json TEXT, ts REAL, url TEXT);
CREATE TABLE IF NOT EXISTS html_files (path TEXT PRIMARY KEY, mtime REAL, ts REAL, result TEXT);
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
        # Bancos criados por versões antigas não têm a coluna url em menus
        try:
            _conn.execute("ALTER TABLE menus ADD COLUMN url TEXT")
        except sqlite3.OperationalError:
            pass  # já existe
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


def store_hours(merchant_id: str) -> dict | None:
    """Horário da loja lido do último HTML: {"2": ["17:30", "23:59"], ...} (segunda=0)."""
    v = kv_get(f"horario:{merchant_id}")
    return json.loads(v) if v else None


def save_store_hours(merchant_id: str, horarios: dict) -> None:
    kv_set(f"horario:{merchant_id}", json.dumps(horarios))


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


def rename_watch(wid: int, item_name: str, merchant_name: str | None) -> None:
    """Troca o nome provisório ("Prato abc123") pelo nome real, quando ele aparece num HTML."""
    _exec("UPDATE watches SET item_name=?, merchant_name=COALESCE(?, merchant_name) WHERE id=?",
          (item_name, merchant_name, wid))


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
# cardápios capturados dos HTMLs
# ---------------------------------------------------------------------------
def save_menu(merchant_id: str, name: str | None, url: str | None, closed: bool, itens: list[dict]) -> None:
    _exec("INSERT INTO menus(merchant_id, name, closed, json, ts, url) VALUES(?,?,?,?,?,?) "
          "ON CONFLICT(merchant_id) DO UPDATE SET name=excluded.name, closed=excluded.closed, "
          "json=excluded.json, ts=excluded.ts, url=excluded.url",
          (merchant_id, name, int(closed), json.dumps(itens), time.time(), url))


def _menu_dict(m: dict) -> dict:
    return {"merchant_id": m["merchant_id"], "name": m["name"], "url": m.get("url"),
            "closed": bool(m["closed"]), "items": json.loads(m["json"]), "ts": m["ts"]}


def load_menu(merchant_id: str) -> dict | None:
    """Devolve {"merchant_id", "name", "url", "closed", "items", "ts"} ou None se a loja nunca foi capturada."""
    linhas = _query("SELECT * FROM menus WHERE merchant_id=?", (merchant_id,))
    return _menu_dict(linhas[0]) if linhas else None


def all_menus() -> list[dict]:
    """Todos os cardápios capturados (usado na aba Promoções)."""
    return [_menu_dict(m) for m in _query("SELECT * FROM menus ORDER BY ts DESC")]


# ---------------------------------------------------------------------------
# HTMLs já lidos
# ---------------------------------------------------------------------------
def html_seen(path: str, mtime: float) -> bool:
    return bool(_query("SELECT 1 FROM html_files WHERE path=? AND mtime=?", (path, mtime)))


def mark_html(path: str, mtime: float, result: str) -> None:
    _exec("INSERT INTO html_files VALUES(?,?,?,?) ON CONFLICT(path) DO UPDATE SET "
          "mtime=excluded.mtime, ts=excluded.ts, result=excluded.result", (path, mtime, time.time(), result))


def last_html() -> dict | None:
    linhas = _query("SELECT path, ts, result FROM html_files ORDER BY ts DESC LIMIT 1")
    return linhas[0] if linhas else None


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
