"""
main.py — O servidor web (FastAPI): entrega o site e as rotas /api/... que o site chama.

Para rodar:  uvicorn app.main:app --port 8000   (o start.bat já faz isso)

Rotas:
  GET    /                         -> o site (static/index.html)
  GET    /api/status               -> estado da última checagem + log
  GET    /api/store?url=...        -> itens de uma loja (tela "Adicionar item")
  GET    /api/watches              -> itens monitorados + histórico
  POST   /api/watches              -> começa a monitorar um item
  PATCH  /api/watches/{id}         -> muda o preço alvo
  DELETE /api/watches/{id}         -> para de monitorar
  GET    /api/coupons[?refresh=1]  -> cupons disponíveis
  POST   /api/check                -> força uma checagem agora
  POST   /api/test-notification    -> manda um teste para a Central
"""
import asyncio
import secrets
import sqlite3
import time
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import central, config, db, monitor
from .ifood import IfoodError

STATIC = Path(__file__).parent / "static"

# ---------------------------------------------------------------------------
# Senha opcional (APP_PASSWORD). Use no Render, onde o site fica público.
# O navegador pede usuário e senha; o usuário pode ser qualquer coisa.
# ---------------------------------------------------------------------------
_basic = HTTPBasic(auto_error=False)


def check_password(creds: HTTPBasicCredentials | None = Depends(_basic)) -> None:
    if not config.APP_PASSWORD:
        return
    if not creds or not secrets.compare_digest(creds.password, config.APP_PASSWORD):
        raise HTTPException(401, "Senha necessária", headers={"WWW-Authenticate": "Basic"})


app = FastAPI(title="iFood Radar", dependencies=[Depends(check_password)])
app.mount("/static", StaticFiles(directory=STATIC), name="static")  # css e js do site


@app.on_event("startup")
async def on_startup() -> None:
    """Ao ligar: cria o banco e inicia o monitor em segundo plano."""
    db.init()
    app.state.monitor = asyncio.create_task(monitor.loop())


def _fail(e: Exception):
    """Erro do iFood vira HTTP 502 com a mensagem (o site mostra ela)."""
    raise HTTPException(502, str(e))


# ---------------------------------------------------------------------------
# Site e status
# ---------------------------------------------------------------------------
@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
def get_status():
    return {
        **monitor.status,
        "interval_min": config.CHECK_INTERVAL_MIN,
        "demo": config.DEMO_MODE,
        "central": central.enabled(),
        "logs": db.recent_logs(),
    }


# ---------------------------------------------------------------------------
# Itens monitorados
# ---------------------------------------------------------------------------
@app.get("/api/store")
async def get_store(url: str):
    try:
        return await monitor.store_items(url)
    except IfoodError as e:
        _fail(e)


class NewWatch(BaseModel):
    """O que o site manda ao clicar em "Monitorar"."""
    merchant_id: str
    merchant_name: str | None = None
    merchant_url: str | None = None
    item_id: str
    item_name: str
    price: float | None = None          # preço visto agora (vira o 1º ponto do histórico)
    target_price: float | None = None


class TargetChange(BaseModel):
    target_price: float | None = None   # None = remover o alvo


@app.get("/api/watches")
def get_watches():
    watches = db.list_watches()
    for w in watches:
        w["history"] = db.price_history(w["id"])
        precos = [h["price"] for h in w["history"] if h["price"] is not None]
        w["min_price"] = min(precos) if precos else None
    return watches


@app.post("/api/watches")
def create_watch(w: NewWatch):
    try:
        wid = db.add_watch(w.merchant_id, w.merchant_name, w.merchant_url,
                           w.item_id, w.item_name, w.target_price, w.price)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Esse item já está sendo monitorado")
    return {"id": wid}


@app.patch("/api/watches/{wid}")
def update_target(wid: int, t: TargetChange):
    db.set_target(wid, t.target_price)
    return {"ok": True}


@app.delete("/api/watches/{wid}")
def remove_watch(wid: int):
    db.delete_watch(wid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Cupons
# ---------------------------------------------------------------------------
CACHE_MAX_AGE = 10 * 60  # cupons com menos de 10 min vêm do cache, sem chamar o iFood


@app.get("/api/coupons")
async def get_coupons(refresh: bool = False):
    cache = db.load_vouchers_cache()
    precisa_baixar = refresh or not cache or time.time() - cache[1] > CACHE_MAX_AGE
    if precisa_baixar:
        try:
            return {"coupons": await monitor.check_coupons(avisar=False), "ts": time.time()}
        except IfoodError as e:
            if not cache:
                _fail(e)
            db.log("warn", f"Cupons: {e} (mostrando cache)")
    return {"coupons": cache[0], "ts": cache[1]}


# ---------------------------------------------------------------------------
# Ações
# ---------------------------------------------------------------------------
@app.post("/api/check")
async def check_now():
    await monitor.run_once()
    return monitor.status


@app.post("/api/test-notification")
async def test_notification():
    if not central.enabled():
        raise HTTPException(400, "Configure CENTRAL_URL e CENTRAL_TOKEN no .env")
    if not await central.notify("✅ iFood Radar conectado à Central", prioridade="low"):
        raise HTTPException(502, "A Central recusou; veja o registro de atividade")
    return {"ok": True}
