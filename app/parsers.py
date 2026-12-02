"""
parsers.py — Transforma as respostas cruas do iFood em dados simples para o sistema.

A API do iFood muda nomes de campos de vez em quando. Se um preço ou cupom
começar a vir errado, provavelmente é aqui que precisa ajustar.
"""
import re
from typing import Any

# Um UUID do iFood, ex.: 87082110-1c18-4830-b676-b08450152d69
UUID = r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
UUID_RE = re.compile(UUID, re.I)
# Link de loja: /delivery/<cidade>/<nome-da-loja>/<ID-da-loja>
STORE_PATH_RE = re.compile(r"/delivery/[^/?#]+/([^/?#]+)/" + UUID, re.I)

# Nome das categorias de cupom em português
CATEGORIAS = {"RESTAURANT": "Restaurantes", "MARKET": "Mercados", "PHARMACY": "Farmácias",
              "BEVERAGE": "Bebidas", "PET": "Pet", "SHOP": "Lojas", "WHOLESALE": "Atacado"}


def _num(v: Any) -> float | None:
    """Devolve v como número, ou None se não for número."""
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# ---------------------------------------------------------------------------
# Links de loja
# ---------------------------------------------------------------------------
def merchant_id_from_url(url: str) -> str | None:
    """Pega o ID da loja do link. Usa o UUID logo após /delivery/<cidade>/<loja>/,
    porque o link pode ter outros UUIDs (ex.: ?item=...). Aceita também só o ID."""
    m = STORE_PATH_RE.search(url or "")
    if m:
        return m.group(2).lower()
    m = UUID_RE.search(url or "")
    return m.group(1).lower() if m else None


def store_name_from_url(url: str) -> str:
    """Nome "de reserva" da loja a partir do link (ex.: mister-ed-smash -> Mister Ed Smash)."""
    m = STORE_PATH_RE.search(url or "")
    return m.group(1).replace("-", " ").title() if m else "Loja"


# ---------------------------------------------------------------------------
# Itens (rota /v1/customers/me/merchants/{id}/items)
# ---------------------------------------------------------------------------
def parse_item(i: dict) -> dict:
    """Converte um item cru em: id, nome, preço, preço "de" (se em promoção), disponível."""
    price = _num(i.get("unitPrice")) or _num(i.get("unitMinPrice")) or _num(i.get("price"))

    # O preço "de" (antes do desconto) não tem nome confirmado; tentamos os conhecidos.
    original = None
    for campo in ("unitOriginalPrice", "originalPrice", "unitPriceWithoutDiscount", "fullPrice"):
        if _num(i.get(campo)):
            original = _num(i.get(campo))
            break
    if original and price and original <= price:
        original = None  # só conta como promoção se o "de" for maior que o "por"

    return {
        "id": i.get("id") or i.get("code"),
        "name": " ".join(str(i.get("name") or i.get("description") or "Item").split()),
        "price": price,
        "original_price": original,
        "available": (i.get("availability") or "AVAILABLE") == "AVAILABLE",
    }


# ---------------------------------------------------------------------------
# Cupons (rota /v3/customers/me/wallet/benefits)
# ---------------------------------------------------------------------------
def _brl(v: float) -> str:
    return f"R$ {v:.2f}".replace(".", ",")


def parse_voucher(v: dict) -> dict:
    """Converte um cupom cru em: descrição, rótulo do desconto, categoria, validade, regras..."""
    camp = v.get("campaign") or {}
    efeito = (camp.get("effects") or [{}])[0]
    tipo, valor, teto = efeito.get("type"), _num(efeito.get("value")), _num(efeito.get("maxCredit"))

    # FIXED vem em centavos; PERCENT vem em % com teto (maxCredit) em reais.
    if tipo == "FIXED" and valor:
        rotulo, vale = _brl(valor / 100), valor / 100
    elif tipo == "PERCENT" and valor:
        rotulo = f"{valor:g}%" + (f" até {_brl(teto)}" if teto else "")
        vale = teto or 0
    else:
        rotulo, vale = "Benefício", 0

    # Validade: se vier com fração de segundo (…:20.53Z) é um prazo "deslizante" que muda a
    # cada consulta, não o vencimento real. Vencimento real vem redondo (…:59:59Z).
    exp = str(v.get("expiresAt") or "")
    vencimento = exp if exp and "." not in exp else None

    codigo_campanha = str(camp.get("code") or "")
    return {
        "id": v.get("id") or v.get("code"),
        "code": v.get("code"),
        "status": v.get("status"),                         # AVAILABLE ou USED
        "description": camp.get("promoDescription") or "Cupom",
        "terms": camp.get("promoTerms") or [],
        "label": rotulo,                                   # ex.: "R$ 15,00" ou "20% até R$ 25,00"
        "worth": round(vale, 2),                           # valor máximo em reais (para ordenar)
        "category": CATEGORIAS.get(camp.get("vertical"), camp.get("vertical") or "Geral"),
        "expires_at": vencimento,
        "club": codigo_campanha.startswith("CLUBE") or (v.get("metadata") or {}).get("club") == "true",
    }


# ---------------------------------------------------------------------------
# Endereços
# ---------------------------------------------------------------------------
def address_coords(enderecos: list[dict]) -> tuple[float, float] | None:
    """Acha latitude/longitude no 1º endereço que tiver (o formato varia)."""
    for a in enderecos:
        for fonte in (a.get("coordinates"), a.get("location"), a):
            if isinstance(fonte, dict):
                lat = _num(fonte.get("latitude") or fonte.get("lat"))
                lon = _num(fonte.get("longitude") or fonte.get("lon") or fonte.get("lng"))
                if lat and lon:
                    return lat, lon
    return None
