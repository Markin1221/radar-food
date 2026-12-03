"""
main.py — O servidor web (FastAPI): entrega o site e as rotas /api/... que o site chama.

Para rodar:  uvicorn app.main:app --port 8000   (o start.bat já faz isso)

Rotas:
  GET    /                         -> o site (static/index.html)
  GET    /api/status               -> estado da última varredura + log
  GET    /api/store?url=...        -> cardápio capturado de uma loja (tela "Adicionar item")
  GET    /api/watches              -> itens monitorados + histórico
  POST   /api/watches              -> monitora um item escolhido no cardápio
  POST   /api/watches/from-link    -> monitora um prato pelo link (?prato=) e já busca nome e preço
  PATCH  /api/watches/{id}         -> muda o preço alvo
  DELETE /api/watches/{id}         -> para de monitorar
  GET    /api/promos               -> itens em promoção nos cardápios capturados
  GET    /api/links                -> links dos pratos monitorados (para passar ao seu agendador)
  POST   /api/check                -> lê a pasta de HTMLs agora
  POST   /api/test-notification    -> manda um teste para a Central
"""
import asyncio
import secrets
import sqlite3
import threading

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pathlib import Path

from . import central, config, db, monitor
from .monitor import RadarError
from .parsers import dish_url

STATIC = Path(__file__).parent / "static"

# ---------------------------------------------------------------------------
# Senha opcional (APP_PASSWORD). O navegador pede usuário e senha; o usuário pode ser qualquer um.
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
    if config.AGENDADOR_ATIVO:
        _ligar_agendador()


def _ligar_agendador() -> None:
    """Roda o agendador numa thread: nos horários de cada loja (abertura + 10 min, depois de
    hora em hora), abre os pratos monitorados e salva o HTML. O monitor lê esses HTMLs."""
    try:
        ag = monitor.agendador()
    except Exception as e:
        db.log("error", f"Agendador não iniciou: {e}")
        return

    def ao_coletar(url: str, r: dict) -> None:
        if "erro" in r:
            db.log("warn", f"Agendador: {r['erro']} ({url})")

    threading.Thread(target=ag.agendar, args=(get_links,),
                     kwargs={"ao_coletar": ao_coletar, "horario_de": monitor.horario_loja},
                     daemon=True, name="agendador").start()
    db.log("info", "Agendador ligado: abertura da loja + 10 min, depois de hora em hora")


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
        "central": central.enabled(),
        "html_dir": config.HTML_DIR,
        "agendador": config.AGENDADOR_ATIVO,
        "last_html": db.last_html(),
        "logs": db.recent_logs(),
    }


# ---------------------------------------------------------------------------
# Itens monitorados
# ---------------------------------------------------------------------------
@app.get("/api/store")
def get_store(url: str):
    try:
        return monitor.store_items(url)
    except RadarError as e:
        raise HTTPException(404, str(e))


class NewWatch(BaseModel):
    """O que o site manda ao escolher um item do cardápio."""
    merchant_id: str
    merchant_name: str | None = None
    merchant_url: str | None = None     # link da loja ou do prato
    item_id: str
    item_name: str
    price: float | None = None          # preço da captura (vira o 1º ponto do histórico)
    target_price: float | None = None


class LinkWatch(BaseModel):
    url: str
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
        w["next_capture"] = monitor.proxima_coleta(w["merchant_url"])
        w["hours"] = monitor.horario_loja(w["merchant_url"])
    return watches


@app.post("/api/watches")
def create_watch(w: NewWatch):
    link = dish_url(w.merchant_url, w.item_id) if w.merchant_url else None  # guarda sempre o link do prato
    try:
        wid = db.add_watch(w.merchant_id, w.merchant_name, link, w.item_id, w.item_name, w.target_price, w.price)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Esse item já está sendo monitorado")
    return {"id": wid}


@app.post("/api/watches/from-link")
async def create_watch_from_link(w: LinkWatch):
    """Cadastra o prato e, se ainda não tem preço (loja nunca capturada),
    abre o link no iFood na hora para pegar o nome e o preço."""
    try:
        wid = monitor.watch_from_link(w.url, w.target_price)
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Esse prato já está sendo monitorado")
    except RadarError as e:
        raise HTTPException(400, str(e))

    def item():
        return next((x for x in db.list_watches() if x["id"] == wid), {})

    aviso = None
    if config.AGENDADOR_ATIVO and item().get("last_price") is None:
        try:
            r = await monitor.capturar_agora(item()["merchant_url"])
            aviso = r.get("erro")
        except Exception as e:
            aviso = str(e)
        if aviso:
            db.log("warn", f"Captura do link: {aviso}")
    it = item()
    return {"id": wid, "item_name": it.get("item_name"), "price": it.get("last_price"), "aviso": aviso}


@app.patch("/api/watches/{wid}")
def update_target(wid: int, t: TargetChange):
    db.set_target(wid, t.target_price)
    return {"ok": True}


@app.delete("/api/watches/{wid}")
def remove_watch(wid: int):
    db.delete_watch(wid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Promoções e links
# ---------------------------------------------------------------------------
@app.get("/api/promos")
def get_promos():
    return monitor.promotions()


@app.get("/api/links")
def get_links():
    """Lista simples (um link de prato por item monitorado) para usar como entrada do agendador."""
    return [w["merchant_url"] for w in db.list_watches() if w["merchant_url"] and "prato=" in w["merchant_url"]]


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
