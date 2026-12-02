"""
alerts.py — Regras de QUANDO avisar e o TEXTO de cada aviso.

Funções puras (não acessam rede nem banco), então é seguro mexer aqui
para mudar o que gera alerta ou como a mensagem aparece.
"""


def brl(v) -> str:
    """32.9 -> "R$ 32,90" """
    if v is None:
        return "—"
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def md(texto: str) -> str:
    """Escapa caracteres que o Markdown da Central interpretaria (ex.: * no nome do item)."""
    for ch in "*_`[":
        texto = texto.replace(ch, "\\" + ch)
    return texto


# ---------------------------------------------------------------------------
# Alerta de preço
# ---------------------------------------------------------------------------
def price_reasons(price, original, target, previous) -> list[str]:
    """Lista os motivos para avisar sobre um item. Lista vazia = não avisa.

    price    -> preço agora
    original -> preço "de" (só existe se o item estiver em promoção)
    target   -> seu preço alvo (pode ser None)
    previous -> preço da checagem anterior (pode ser None)
    """
    motivos = []
    if original:
        desconto = round((1 - price / original) * 100)
        motivos.append(f"promoção: de {brl(original)} por {brl(price)} (-{desconto}%)")
    if target and price <= target:
        motivos.append(f"abaixo do seu alvo de {brl(target)}")
    if previous and price < previous - 0.009:  # 0.009 ignora diferença de arredondamento
        motivos.append(f"caiu de {brl(previous)} para {brl(price)}")
    return motivos


def alert_signature(price, original) -> str:
    """"Assinatura" do alerta. Se for igual à do último aviso, não repetimos a notificação."""
    return f"{price:.2f}|{original or ''}"


def price_message(watch: dict, price, motivos: list[str]) -> dict:
    """Monta a notificação de preço (texto, prioridade e botões)."""
    titulo = f"🍔 *{md(watch['item_name'])}*"
    if watch.get("merchant_name"):
        titulo += f" — {md(watch['merchant_name'])}"
    texto = f"{titulo}\nAgora: *{brl(price)}*\n" + "\n".join(f"• {m}" for m in motivos)

    no_alvo = bool(watch.get("target_price") and price <= watch["target_price"])
    return {
        "texto": texto,
        "prioridade": "high" if no_alvo else "normal",   # alvo atingido = alerta urgente
        "botoes": [
            [{"text": "Abrir no iFood", "url": watch.get("merchant_url") or "https://www.ifood.com.br"}],
            [{"text": "Parar de monitorar", "callback_data": f"unwatch:{watch['id']}"}],
        ],
        "payload": {"watch_id": watch["id"], "price": price},
    }


# ---------------------------------------------------------------------------
# Alerta de cupons novos
# ---------------------------------------------------------------------------
def coupons_message(novos: list[dict]) -> dict:
    """Uma notificação só, listando até 10 cupons novos."""
    linhas = [f"• *{md(c['label'])}* — {md(c['description'])}" for c in novos[:10]]
    return {
        "texto": f"🎟️ {len(novos)} cupom(ns) novo(s) no iFood\n" + "\n".join(linhas),
        "prioridade": "normal",
        "botoes": [[{"text": "Abrir iFood", "url": "https://www.ifood.com.br"}]],
    }
