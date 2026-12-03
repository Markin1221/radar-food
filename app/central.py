"""
central.py — Conversa com a sua Central de Notificações.

A Central segue o formato da Bot API do Telegram:
  POST {CENTRAL_URL}/bot{CENTRAL_TOKEN}/{método}   com JSON no corpo
  resposta: {"ok": true, "result": ...}  ou  {"ok": false, "description": "..."}

Aqui só há o "transporte". O TEXTO dos alertas é montado em alerts.py.
Sem CENTRAL_URL/CENTRAL_TOKEN no .env, nada é enviado (o resto funciona normal).
"""
import httpx

from . import config, db


def enabled() -> bool:
    """A Central só é usada se URL e token estiverem no .env."""
    return bool(config.CENTRAL_URL and config.CENTRAL_TOKEN)


async def call(metodo: str, **params):
    """Chama qualquer método da Central. Nunca derruba o sistema: em erro, loga e devolve None."""
    if not enabled():
        return None
    url = f"{config.CENTRAL_URL}/bot{config.CENTRAL_TOKEN}/{metodo}"
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            data = (await http.post(url, json=params)).json()
    except Exception as e:
        db.log("warn", f"Central {metodo} falhou: {e}")
        return None
    if not data.get("ok"):
        db.log("warn", f"Central {metodo}: {data.get('description')}")
        return None
    return data.get("result")


async def notify(texto: str, prioridade: str = "normal", botoes=None, payload=None):
    """Manda uma notificação.
    prioridade: "low" | "normal" | "high"
    botoes: lista de linhas, cada linha uma lista de {"text", "url"} ou {"text", "callback_data"}
    """
    params = {"text": texto, "type": "notification", "priority": prioridade, "parse_mode": "Markdown"}
    if botoes:
        params["reply_markup"] = {"inline_keyboard": botoes}
    if payload:
        params["payload"] = payload
    return await call("sendMessage", **params)


async def poll_button_taps(tratar) -> None:
    """Busca os toques em botões (getUpdates) e responde cada um.

    tratar(callback_data) -> texto curto que aparece para você (ex.: "Parei de monitorar").
    O "offset" fica salvo no banco para não processar o mesmo toque duas vezes.
    """
    offset = int(db.kv_get("central_offset", "0"))
    updates = await call("getUpdates", offset=offset, timeout=0, limit=50) or []

    for u in updates:
        offset = max(offset, u["update_id"] + 1)
        toque = u.get("callback_query")
        if not toque:
            continue  # mensagens de texto são ignoradas
        resposta = await tratar(toque.get("data") or "")
        await call("answerCallbackQuery", callback_query_id=toque["id"], text=resposta or "Ok")
        # Edita a mensagem original: acrescenta a resposta e tira os botões
        msg = toque.get("message")
        if resposta and msg:
            await call("editMessageText", message_id=msg["message_id"],
                       text=f"{msg.get('text', '')}\n\n→ {resposta}",
                       reply_markup={"inline_keyboard": []})

    db.kv_set("central_offset", str(offset))
