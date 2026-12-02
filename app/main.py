import asyncio
import json
import os
import secrets
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from fastapi import Depends, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.security import HTTPBasic, HTTPBasicCredentials  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from . import central, db, monitor  # noqa: E402
from .ifood import IfoodError  # noqa: E402

STATIC = Path(__file__).parent / "static"
security = HTTPBasic(auto_error=False)
PASSWORD = os.getenv("APP_PASSWORD")


def auth(creds: HTTPBasicCredentials | None = Depends(security)):
    """Senha opcional (use no Render: o site fica público)."""
    if not PASSWORD:
        return
    if not creds or not secrets.compare_digest(creds.password, PASSWORD):
        raise HTTPException(401, "Senha necessária", headers={"WWW-Authenticate": "Basic"})


app = FastAPI(title="iFood Radar", dependencies=[Depends(auth)])


@app.on_event("startup")
async def start():
    db.db()
    app.state.task = asyncio.create_task(monitor.loop())


def err(e: Exception):
    raise HTTPException(502, str(e))


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.get("/api/status")
def status():
    return {**monitor.status, "interval_min": monitor.INTERVAL_MIN, "demo": monitor.DEMO,
            "central": central.enabled(),
            "logs": db.q("SELECT ts, level, msg FROM log ORDER BY ts DESC LIMIT 15")}


@app.get("/api/store")
async def store(url: str):
    try:
        return await monitor.store_items(url)
    except IfoodError as e:
        err(e)


class WatchIn(BaseModel):
    merchant_id: str
    merchant_name: str | None = None
    merchant_url: str | None = None
    item_id: str
    item_name: str
    price: float | None = None
    target_price: float | None = None


@app.get("/api/watches")
def watches():
    ws = db.q("SELECT * FROM watches ORDER BY created_at DESC")
    for w in ws:
        hist = db.q("SELECT ts, price, original FROM prices WHERE watch_id=? ORDER BY ts DESC LIMIT 60", (w["id"],))
        w["history"] = list(reversed(hist))
        prices = [h["price"] for h in hist if h["price"] is not None]
        w["min_price"] = min(prices) if prices else None
    return ws


@app.post("/api/watches")
def add_watch(w: WatchIn):
    now = time.time()
    try:
        wid = db.x("INSERT INTO watches(merchant_id, merchant_name, merchant_url, item_id, item_name, target_price, "
                   "last_price, created_at, last_checked) VALUES(?,?,?,?,?,?,?,?,?)",
                   (w.merchant_id, w.merchant_name, w.merchant_url, w.item_id, w.item_name, w.target_price,
                    w.price, now, now if w.price else None))
    except Exception:
        raise HTTPException(409, "Esse item já está sendo monitorado")
    if w.price is not None:
        db.x("INSERT INTO prices VALUES(?,?,?,?)", (wid, now, w.price, None))
    return {"id": wid}


class TargetIn(BaseModel):
    target_price: float | None = None


@app.patch("/api/watches/{wid}")
def set_target(wid: int, t: TargetIn):
    db.x("UPDATE watches SET target_price=?, alert_state=NULL WHERE id=?", (t.target_price, wid))
    return {"ok": True}


@app.delete("/api/watches/{wid}")
def del_watch(wid: int):
    db.x("DELETE FROM watches WHERE id=?", (wid,))
    db.x("DELETE FROM prices WHERE watch_id=?", (wid,))
    return {"ok": True}


@app.get("/api/coupons")
async def coupons(refresh: bool = False):
    cache = db.q("SELECT json, ts FROM vouchers_cache WHERE id=1")
    if refresh or not cache or time.time() - cache[0]["ts"] > 600:
        try:
            return {"coupons": await monitor.fetch_vouchers(notify=False), "ts": time.time()}
        except IfoodError as e:
            if not cache:
                err(e)
            db.log("warn", f"Cupons: {e} (mostrando cache)")
    return {"coupons": json.loads(cache[0]["json"]), "ts": cache[0]["ts"]}


@app.post("/api/check")
async def check_now():
    await monitor.run_once()
    return monitor.status


@app.post("/api/test-notification")
async def test_notification():
    if not central.enabled():
        raise HTTPException(400, "Configure CENTRAL_URL e CENTRAL_TOKEN no .env")
    r = await central.notify("✅ iFood Radar conectado à Central", priority="low")
    if not r:
        raise HTTPException(502, "A Central recusou; veja os logs")
    return {"ok": True}
