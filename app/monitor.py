"""
monitor.py — O "motor" do sistema: junta iFood + banco + alertas.

Fluxo de cada checagem (run_once):
  1. check_watches(): para cada loja, baixa os itens e compara com o último preço
     -> salva no histórico e manda alerta se tiver motivo (alerts.py)
  2. check_coupons(): baixa os cupons e avisa dos que ainda não tínhamos visto

loop() roda isso para sempre, a cada CHECK_INTERVAL_MIN minutos, e no meio do caminho
lê os toques nos botões da Central (ex.: "Parar de monitorar").
"""
import asyncio
import json
import time

from . import alerts, central, config, db
from .ifood import IfoodClient, IfoodError
from .parsers import address_coords, merchant_id_from_url, parse_item, parse_voucher, store_name_from_url

# Estado da última checagem (aparece no topo do site)
status = {"last_run": None, "last_error": None, "running": False, "next_run": None}

_client = None  # cliente do iFood, criado uma vez só


# ---------------------------------------------------------------------------
# Cliente do iFood
# ---------------------------------------------------------------------------
def _save_tokens(access: str, refresh: str) -> None:
    """Guarda os tokens renovados no banco, para sobreviver a reinícios."""
    db.kv_set("access_token", access)
    db.kv_set("refresh_token", refresh)


def client():
    """Devolve o cliente do iFood (ou o falso, em modo demo)."""
    global _client
    if _client is not None:
        return _client

    if config.DEMO_MODE:
        from .demo import DemoClient
        _client = DemoClient()
        return _client

    if not config.IFOOD_REFRESH_TOKEN and not db.kv_get("refresh_token"):
        raise IfoodError("Configure IFOOD_REFRESH_TOKEN e IFOOD_DEVICE_ID no .env")
    if not config.IFOOD_DEVICE_ID:
        raise IfoodError("Configure IFOOD_DEVICE_ID no .env")

    # Qual refresh token usar? O do banco é o mais novo (o iFood troca a cada renovação).
    # Mas se você colou um token NOVO no .env, ele vence o do banco.
    refresh = db.kv_get("refresh_token") or config.IFOOD_REFRESH_TOKEN
    if config.IFOOD_REFRESH_TOKEN and config.IFOOD_REFRESH_TOKEN != db.kv_get("env_refresh"):
        db.kv_set("env_refresh", config.IFOOD_REFRESH_TOKEN)
        db.kv_set("access_token", "")
        refresh = config.IFOOD_REFRESH_TOKEN

    _client = IfoodClient(refresh, config.IFOOD_DEVICE_ID,
                          access_token=db.kv_get("access_token") or None, on_tokens=_save_tokens)
    return _client


async def coords() -> tuple[float, float]:
    """Latitude/longitude: do .env, ou do cache, ou do 1º endereço da conta."""
    if config.LAT is not None and config.LON is not None:
        return config.LAT, config.LON
    salvo = db.kv_get("coords")
    if salvo:
        return tuple(json.loads(salvo))
    c = address_coords(await client().addresses())
    if not c:
        raise IfoodError("Não achei endereço na conta; defina LAT e LON no .env")
    db.kv_set("coords", json.dumps(c))
    return c


# ---------------------------------------------------------------------------
# Buscar loja (tela "Adicionar item")
# ---------------------------------------------------------------------------
async def store_items(link: str) -> dict:
    """Recebe o link da loja e devolve o nome dela e os itens com preço."""
    mid = merchant_id_from_url(link)
    if not mid:
        raise IfoodError("Link de loja inválido (não achei o ID da loja)")

    itens = await client().my_items(mid)

    # Info da loja (nome, aberta/fechada) é só enfeite: se falhar, seguimos com os itens.
    info = {}
    try:
        lat, lon = await coords()
        info = await client().merchant_live(mid, lat, lon) or {}
    except IfoodError as e:
        db.log("warn", f"Info da loja {mid[:8]}: {e}")

    return {
        "merchant_id": mid,
        "merchant_name": info.get("name") or store_name_from_url(link),
        "open": info.get("available"),
        "items": [parse_item(i) for i in itens],
    }


# ---------------------------------------------------------------------------
# Checagem de preços
# ---------------------------------------------------------------------------
async def check_watches() -> None:
    # Agrupa os itens por loja: 1 requisição por loja, não por item.
    por_loja: dict[str, list[dict]] = {}
    for w in db.list_watches():
        por_loja.setdefault(w["merchant_id"], []).append(w)

    for mid, watches in por_loja.items():
        try:
            itens = {str(i["id"]): i for i in map(parse_item, await client().my_items(mid))}
        except IfoodError as e:
            db.log("error", f"Loja {watches[0]['merchant_name']}: {e}")
            continue  # uma loja com erro não impede as outras

        for w in watches:
            await _check_one(w, itens.get(str(w["item_id"])))


async def _check_one(w: dict, item: dict | None) -> None:
    """Atualiza um item monitorado e avisa se for o caso."""
    if not item or item["price"] is None:
        db.mark_unavailable(w["id"])  # sumiu do cardápio ou está sem preço
        return

    price, original = item["price"], item["original_price"]
    db.add_price(w["id"], price, original)

    motivos = alerts.price_reasons(price, original, w["target_price"], w["last_price"])
    assinatura = alerts.alert_signature(price, original) if motivos else None
    db.update_watch_check(w["id"], price, original, item["available"], assinatura)

    # Só avisa se tem motivo E se não é o mesmo aviso da última vez.
    if motivos and assinatura != w["alert_state"]:
        msg = alerts.price_message(w, price, motivos)
        await central.notify(msg["texto"], msg["prioridade"], msg["botoes"], msg["payload"])


# ---------------------------------------------------------------------------
# Cupons
# ---------------------------------------------------------------------------
async def check_coupons(avisar: bool = True) -> list[dict]:
    """Baixa os cupons disponíveis, salva no cache e avisa dos novos."""
    lat, lon = await coords()
    cupons = [parse_voucher(v) for v in await client().vouchers(lat, lon)]
    disponiveis = [c for c in cupons if c["status"] == "AVAILABLE"]
    db.save_vouchers_cache(disponiveis)

    primeira_vez = db.kv_get("vouchers_init") is None  # na 1ª vez só registra, não avisa (evita spam)
    ja_vistos = db.seen_voucher_ids()
    novos = [c for c in disponiveis if c["id"] and c["id"] not in ja_vistos]
    db.mark_vouchers_seen(c["id"] for c in novos)
    db.kv_set("vouchers_init", "1")

    # Filtra pelas categorias escolhidas no .env (NOTIFY_COUPON_CATEGORIES)
    if config.NOTIFY_COUPON_CATEGORIES:
        novos = [c for c in novos if c["category"] in config.NOTIFY_COUPON_CATEGORIES]

    if avisar and not primeira_vez and novos:
        msg = alerts.coupons_message(novos)
        await central.notify(msg["texto"], msg["prioridade"], msg["botoes"])
    return disponiveis


# ---------------------------------------------------------------------------
# Botões da Central
# ---------------------------------------------------------------------------
async def on_button(dado: str) -> str:
    """Trata o toque num botão da notificação. "unwatch:5" = parar de monitorar o item 5."""
    if dado.startswith("unwatch:"):
        db.delete_watch(int(dado.split(":")[1]))
        return "Parei de monitorar esse item."
    return "Ok"


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------
async def run_once() -> None:
    """Uma checagem completa. Ignora se já tiver outra rodando."""
    if status["running"]:
        return
    status["running"] = True
    try:
        await check_watches()
        await check_coupons()
        status["last_error"] = None
    except Exception as e:
        status["last_error"] = str(e)
        db.log("error", f"Checagem falhou: {e}")
    finally:
        status["running"] = False
        status["last_run"] = time.time()


async def loop() -> None:
    """Roda para sempre: checa, espera o intervalo (lendo botões a cada 30 s), repete."""
    while True:
        await run_once()
        status["next_run"] = time.time() + config.CHECK_INTERVAL_MIN * 60
        while time.time() < status["next_run"]:
            if central.enabled():
                try:
                    await central.poll_button_taps(on_button)
                except Exception as e:
                    db.log("warn", f"getUpdates: {e}")
            await asyncio.sleep(30)
