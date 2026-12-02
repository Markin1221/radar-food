"""Envio de alertas para a Central de Notificações (API no formato da Bot API do Telegram)."""
import os

import httpx

from . import db


def enabled() -> bool:
    return bool(os.getenv("CENTRAL_URL") and os.getenv("CENTRAL_TOKEN"))


async def call(method: str, **params):
    if not enabled():
        return None
    url = f"{os.environ['CENTRAL_URL'].rstrip('/')}/bot{os.environ['CENTRAL_TOKEN']}/{method}"
    try:
        async with httpx.AsyncClient(timeout=15) as h:
            r = await h.post(url, json=params)
            data = r.json()
            if not data.get("ok"):
                db.log("warn", f"Central {method}: {data.get('description')}")
                return None
            return data.get("result")
    except Exception as e:  # alerta não pode derrubar o monitor
        db.log("warn", f"Central {method} falhou: {e}")
        return None


async def notify(text: str, priority: str = "normal", buttons=None, payload=None):
    params = {"text": text, "type": "notification", "priority": priority, "parse_mode": "Markdown"}
    if buttons:
        params["reply_markup"] = {"inline_keyboard": buttons}
    if payload:
        params["payload"] = payload
    return await call("sendMessage", **params)


async def poll_callbacks(handler):
    """Lê toques em botões (getUpdates, sem servidor público). handler(data) -> texto de resposta."""
    offset = int(db.kv_get("central_offset", "0"))
    ups = await call("getUpdates", offset=offset, timeout=0, limit=50) or []
    for u in ups:
        offset = max(offset, u["update_id"] + 1)
        cq = u.get("callback_query")
        if cq:
            msg = await handler(cq.get("data") or "")
            await call("answerCallbackQuery", callback_query_id=cq["id"], text=msg or "Ok")
            if msg and cq.get("message"):
                await call("editMessageText", message_id=cq["message"]["message_id"],
                           text=f"{cq['message'].get('text', '')}\n\n→ {msg}",
                           reply_markup={"inline_keyboard": []})
    db.kv_set("central_offset", str(offset))
