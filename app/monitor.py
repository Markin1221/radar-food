import asyncio
import json
import os
import time

from . import central, db
from .ifood import (IfoodClient, IfoodError, address_coords, merchant_id_from_url, normalize_item,
                    normalize_voucher)

DEMO = os.getenv("DEMO_MODE") == "1"
INTERVAL_MIN = max(10, int(os.getenv("CHECK_INTERVAL_MIN", "30")))  # mínimo 10 min: a API tem rate limit
NOTIFY_COUPON_CATEGORIES = {c.strip() for c in os.getenv("NOTIFY_COUPON_CATEGORIES", "Restaurantes").split(",") if c.strip()}

_client = None
status = {"last_run": None, "last_error": None, "running": False, "next_run": None}


def brl(v):
    return "—" if v is None else f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def md(s: str) -> str:
    for ch in "*_`[":
        s = s.replace(ch, "\\" + ch)
    return s


def _save_tokens(access, refresh):
    db.kv_set("access_token", access)
    db.kv_set("refresh_token", refresh)


def client():
    global _client
    if _client is None:
        if DEMO:
            from .demo import DemoClient
            _client = DemoClient()
        else:
            refresh = db.kv_get("refresh_token") or os.getenv("IFOOD_REFRESH_TOKEN")
            device = os.getenv("IFOOD_DEVICE_ID")
            if not refresh or not device:
                raise IfoodError("Configure IFOOD_REFRESH_TOKEN e IFOOD_DEVICE_ID no .env")
            # se o .env mudou (token novo colado), ele vence o salvo no banco
            if os.getenv("IFOOD_REFRESH_TOKEN") and os.getenv("IFOOD_REFRESH_TOKEN") != db.kv_get("env_refresh"):
                db.kv_set("env_refresh", os.getenv("IFOOD_REFRESH_TOKEN"))
                refresh = os.getenv("IFOOD_REFRESH_TOKEN")
                db.kv_set("access_token", "")
            _client = IfoodClient(refresh, device, db.kv_get("access_token") or None, on_tokens=_save_tokens)
    return _client


async def coords():
    if os.getenv("LAT") and os.getenv("LON"):
        return float(os.environ["LAT"]), float(os.environ["LON"])
    saved = db.kv_get("coords")
    if saved:
        return tuple(json.loads(saved))
    c = address_coords(await client().addresses())
    if not c:
        raise IfoodError("Não achei endereço na conta; defina LAT e LON no .env")
    db.kv_set("coords", json.dumps(c))
    return c


async def store_items(url_or_id: str) -> dict:
    mid = merchant_id_from_url(url_or_id)
    if not mid:
        raise IfoodError("Link de loja inválido (não achei o ID da loja)")
    lat, lon = await coords()
    live, items = await asyncio.gather(client().merchant_live(mid, lat, lon), client().my_items(mid))
    return {
        "merchant_id": mid,
        "merchant_name": (live or {}).get("name") or "Loja",
        "open": (live or {}).get("available"),
        "items": [normalize_item(i) for i in items],
    }


async def check_watches():
    watches = db.q("SELECT * FROM watches")
    by_store: dict[str, list] = {}
    for w in watches:
        by_store.setdefault(w["merchant_id"], []).append(w)
    for mid, ws in by_store.items():
        try:
            items = {str(i["id"]): i for i in map(normalize_item, await client().my_items(mid))}
        except IfoodError as e:
            db.log("error", f"Loja {ws[0]['merchant_name']}: {e}")
            continue
        for w in ws:
            it = items.get(str(w["item_id"]))
            now = time.time()
            if not it or it["price"] is None:
                db.x("UPDATE watches SET available=0, last_checked=? WHERE id=?", (now, w["id"]))
                continue
            price, orig = it["price"], it["original_price"]
            db.x("INSERT INTO prices VALUES(?,?,?,?)", (w["id"], now, price, orig))
            reasons = []
            if orig:
                reasons.append(f"promoção: de {brl(orig)} por {brl(price)} (-{round((1 - price / orig) * 100)}%)")
            if w["target_price"] and price <= w["target_price"]:
                reasons.append(f"abaixo do seu alvo de {brl(w['target_price'])}")
            if w["last_price"] and price < w["last_price"] - 0.009:
                reasons.append(f"caiu de {brl(w['last_price'])} para {brl(price)}")
            state = f"{price:.2f}|{orig or ''}" if reasons else None
            db.x("UPDATE watches SET last_price=?, last_original=?, available=?, last_checked=?, alert_state=? "
                 "WHERE id=?", (price, orig, int(it["available"]), now, state, w["id"]))
            if reasons and state != w["alert_state"]:
                high = bool(w["target_price"] and price <= w["target_price"])
                await central.notify(
                    f"🍔 *{md(w['item_name'])}*" + (f" — {md(w['merchant_name'])}" if w['merchant_name'] else "") + "\n"
                    f"Agora: *{brl(price)}*\n" + "\n".join(f"• {r}" for r in reasons),
                    priority="high" if high else "normal",
                    buttons=[[{"text": "Abrir no iFood", "url": w["merchant_url"] or "https://www.ifood.com.br"}],
                             [{"text": "Parar de monitorar", "callback_data": f"unwatch:{w['id']}"}]],
                    payload={"watch_id": w["id"], "price": price},
                )


async def fetch_vouchers(notify=True) -> list[dict]:
    lat, lon = await coords()
    raw = await client().vouchers(lat, lon)
    vs = [normalize_voucher(v) for v in raw]
    avail = [v for v in vs if v["status"] == "AVAILABLE"]
    db.x("INSERT INTO vouchers_cache(id,json,ts) VALUES(1,?,?) ON CONFLICT(id) DO UPDATE SET json=excluded.json, ts=excluded.ts",
         (json.dumps(avail), time.time()))
    first = db.kv_get("vouchers_init") is None
    seen = {r["id"] for r in db.q("SELECT id FROM seen_vouchers")}
    new = [v for v in avail if v["id"] and v["id"] not in seen]
    for v in new:
        db.x("INSERT OR IGNORE INTO seen_vouchers VALUES(?,?)", (v["id"], time.time()))
    db.kv_set("vouchers_init", "1")
    relevant = [v for v in new if not NOTIFY_COUPON_CATEGORIES or v["category"] in NOTIFY_COUPON_CATEGORIES]
    if notify and not first and relevant:
        lines = [f"• *{md(v['label'])}* — {md(v['description'])}" for v in relevant[:10]]
        await central.notify(f"🎟️ {len(relevant)} cupom(ns) novo(s) no iFood\n" + "\n".join(lines),
                             buttons=[[{"text": "Abrir iFood", "url": "https://www.ifood.com.br"}]])
    return avail


async def run_once():
    if status["running"]:
        return
    status["running"] = True
    try:
        await check_watches()
        await fetch_vouchers()
        status["last_error"] = None
    except Exception as e:
        status["last_error"] = str(e)
        db.log("error", f"Checagem falhou: {e}")
    finally:
        status["running"] = False
        status["last_run"] = time.time()


async def handle_callback(data: str) -> str:
    if data.startswith("unwatch:"):
        wid = int(data.split(":")[1])
        db.x("DELETE FROM watches WHERE id=?", (wid,))
        db.x("DELETE FROM prices WHERE watch_id=?", (wid,))
        return "Parei de monitorar esse item."
    return "Ok"


async def loop():
    while True:
        await run_once()
        status["next_run"] = time.time() + INTERVAL_MIN * 60
        # durante a espera, lê os toques nos botões da Central a cada 30 s
        end = status["next_run"]
        while time.time() < end:
            if central.enabled():
                try:
                    await central.poll_callbacks(handle_callback)
                except Exception as e:
                    db.log("warn", f"getUpdates: {e}")
            await asyncio.sleep(30)
