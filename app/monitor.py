"""
monitor.py — O "motor" do sistema.

Os preços vêm só dos HTMLs que o seu agendador salva (tools/htmls).
loop() roda para sempre e, a cada SCAN_INTERVAL_SEC segundos:
  1. html_import.varrer_pasta() lê os HTMLs novos -> chama check_one() para cada item monitorado
  2. lê os toques nos botões da Central (ex.: "Parar de monitorar")

check_one() é onde o preço é gravado e o alerta é decidido (regras em alerts.py).
"""
import asyncio
import os
import time
from datetime import datetime

from . import alerts, central, config, db, html_import
from .parsers import dish_id_from_url, dish_url, merchant_id_from_url, store_name_from_url


class RadarError(Exception):
    """Erro com mensagem para mostrar no site."""


# Estado da última varredura (aparece no topo do site)
status = {"last_run": None, "last_error": None, "running": False}


# ---------------------------------------------------------------------------
# Tela "Adicionar item"
# ---------------------------------------------------------------------------
def store_items(link: str) -> dict:
    """Cardápio da loja, a partir do último HTML capturado dela."""
    mid = merchant_id_from_url(link)
    if not mid:
        raise RadarError("Link inválido (não achei o ID da loja)")
    menu = db.load_menu(mid)
    if not menu:
        raise RadarError("Essa loja ainda não foi capturada. Use o link de um prato (com ?prato=) "
                         "para monitorar direto, ou espere o agendador salvar um HTML dela.")
    return {"merchant_id": mid, "merchant_name": menu["name"] or store_name_from_url(link),
            "open": not menu["closed"], "items": menu["items"], "captured_at": menu["ts"]}


def watch_from_link(link: str, target_price: float | None) -> int:
    """Monitora um prato pelo link (?prato=<id>).
    O nome vem do último HTML da loja; se ainda não tiver, fica "Prato <id>"
    e é trocado pelo nome real na primeira captura (html_import.py)."""
    mid, pid = merchant_id_from_url(link), dish_id_from_url(link)
    if not mid or not pid:
        raise RadarError("O link precisa ser de um prato (abra o prato no iFood e copie o link com ?prato=)")
    menu = db.load_menu(mid) or {}
    item = next((i for i in menu.get("items", []) if str(i["id"]) == pid), None)
    nome = (item or {}).get("name") or f"Prato {pid[:8]}"
    return db.add_watch(mid, menu.get("name") or store_name_from_url(link), dish_url(link, pid), pid, nome,
                        target_price, (item or {}).get("price"))


# ---------------------------------------------------------------------------
# Agendador (tools/agendador.py + tools/preco_prato.py)
# ---------------------------------------------------------------------------
def agendador():
    """O módulo do agendador, salvando os HTMLs na pasta que o Radar lê."""
    from tools import agendador as ag  # import aqui: só carrega o nodriver se for usar
    ag.PASTA_HTML = os.path.abspath(config.HTML_DIR)
    return ag


def horario_loja(link: str) -> dict | None:
    """Horário de funcionamento da loja do link (None = ainda não capturada)."""
    mid = merchant_id_from_url(link or "")
    return db.store_hours(mid) if mid else None


def proxima_coleta(link: str) -> float | None:
    """Quando o agendador vai abrir esse prato de novo (timestamp)."""
    if not config.AGENDADOR_ATIVO:
        return None
    try:
        ag = agendador()
        t = ag.proximo_horario(datetime.now(ag.FUSO), horario_loja(link))
        return t.timestamp() if t else None
    except Exception:
        return None


async def capturar_agora(link: str) -> dict:
    """Abre o prato no iFood agora, salva o HTML e já aplica o preço (leva ~30 s)."""
    r = await asyncio.to_thread(agendador().coletar, link)
    if r.get("html_arq"):
        # mesmo caminho que o varrer_pasta usa, para não ler o arquivo duas vezes
        await html_import.processar_um(os.path.join(config.HTML_DIR, os.path.basename(r["html_arq"])))
    return r


# ---------------------------------------------------------------------------
# Aba "Promoções": itens com preço "de" em todos os cardápios capturados
# ---------------------------------------------------------------------------
def promotions() -> list[dict]:
    monitorados = {(w["merchant_id"], str(w["item_id"])) for w in db.list_watches()}
    promos = []
    for menu in db.all_menus():
        for i in menu["items"]:
            if not i.get("original_price") or i.get("price") is None:
                continue
            promos.append({
                **i,
                "discount_pct": round((1 - i["price"] / i["original_price"]) * 100),
                "merchant_id": menu["merchant_id"],
                "merchant_name": menu["name"],
                "url": dish_url(menu["url"], i["id"]) if menu["url"] else None,
                "captured_at": menu["ts"],
                "watched": (menu["merchant_id"], str(i["id"])) in monitorados,
            })
    return sorted(promos, key=lambda p: -p["discount_pct"])


# ---------------------------------------------------------------------------
# Preço novo de um item monitorado
# ---------------------------------------------------------------------------
async def check_one(w: dict, item: dict) -> None:
    """Grava o preço no histórico e avisa na Central se tiver motivo.
    item: {"price", "original_price", "available"}"""
    price, original = item["price"], item["original_price"]
    if price is None:
        return
    db.add_price(w["id"], price, original)

    motivos = alerts.price_reasons(price, original, w["target_price"], w["last_price"])
    assinatura = alerts.alert_signature(price, original) if motivos else None
    db.update_watch_check(w["id"], price, original, item["available"], assinatura)

    # Só avisa se tem motivo E se não é o mesmo aviso da última vez.
    if motivos and assinatura != w["alert_state"]:
        msg = alerts.price_message(w, price, motivos)
        await central.notify(msg["texto"], msg["prioridade"], msg["botoes"], msg["payload"])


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
    """Uma varredura da pasta. Ignora se já tiver outra rodando."""
    if status["running"]:
        return
    status["running"] = True
    try:
        await html_import.varrer_pasta()
        status["last_error"] = None
    except Exception as e:
        status["last_error"] = str(e)
        db.log("error", f"Pasta de HTMLs: {e}")
    finally:
        status["running"] = False
        status["last_run"] = time.time()


async def loop() -> None:
    """Roda para sempre: lê a pasta e os botões da Central a cada SCAN_INTERVAL_SEC segundos."""
    while True:
        await run_once()
        if central.enabled():
            try:
                await central.poll_button_taps(on_button)
            except Exception as e:
                db.log("warn", f"getUpdates: {e}")
        await asyncio.sleep(config.SCAN_INTERVAL_SEC)
