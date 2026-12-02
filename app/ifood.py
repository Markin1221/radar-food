"""Cliente da API de consumidor do iFood (mesma que o site usa).

Rotas mapeadas por engenharia reversa em github.com/hudsonbrendon/ha-ifood (nov/2026).
O host www.ifood.com.br/site-api fica atrás de Cloudflare; os hosts de origem abaixo
aceitam só o Bearer. API não oficial: pode mudar sem aviso.
"""
from __future__ import annotations

import base64
import json
import re
import time
from typing import Any

import httpx

BASE_URL = "https://marketplace.ifood.com.br"
CW_URL = "https://cw-marketplace.ifood.com.br"
APP_VERSION = "9.182.2"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36"
)
REFRESH_MARGIN = 1800  # renova quando faltar menos de 30 min (renovar demais dá 429 por ~20 min)

MERCHANT_RE = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})", re.I)


class IfoodError(Exception):
    pass


class IfoodAuthError(IfoodError):
    pass


class IfoodRateLimit(IfoodError):
    pass


def merchant_id_from_url(url: str) -> str | None:
    m = MERCHANT_RE.findall(url or "")
    return m[-1].lower() if m else None


def token_expiry(token: str | None) -> float:
    if not token:
        return 0
    try:
        payload = token.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(payload + "=="))["exp"])
    except Exception:
        return 0


class IfoodClient:
    def __init__(self, refresh_token: str, device_id: str, access_token: str | None = None,
                 on_tokens=None):
        self.refresh_token = refresh_token
        self.device_id = device_id
        self.access_token = access_token
        self.on_tokens = on_tokens  # callback(access, refresh) para persistir tokens novos
        self.http = httpx.AsyncClient(timeout=20)

    def _headers(self, auth: bool = True) -> dict[str, str]:
        h = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "platform": "Desktop",
            "app_version": APP_VERSION,
            "country": "br",
            "X-Ifood-Device-Id": self.device_id,
        }
        if auth and self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        return h

    async def _raw(self, method: str, path: str, params=None, body=None, base=BASE_URL,
                   headers=None, auth=True) -> Any:
        r = await self.http.request(method, base + path, params=params, json=body,
                                    headers={**self._headers(auth), **(headers or {})})
        if r.status_code in (401, 403):
            raise IfoodAuthError(f"{r.status_code} em {path}")
        if r.status_code == 429:
            raise IfoodRateLimit(f"429 em {path}")
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise IfoodError(f"{r.status_code} em {path}: {r.text[:200]}")
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError as e:  # HTML = bloqueio de WAF
            raise IfoodError(f"resposta não-JSON em {path} (bloqueio?)") from e

    async def refresh(self, force: bool = False) -> None:
        if not force and token_expiry(self.access_token) - time.time() > REFRESH_MARGIN:
            return
        try:
            data = await self._raw("POST", "/v2/access_tokens", body={"refresh_token": self.refresh_token},
                                   auth=False)
        except IfoodRateLimit:
            if not force and token_expiry(self.access_token) > time.time() + 30:
                return  # token atual ainda vale; tenta no próximo ciclo
            raise
        if not isinstance(data, dict) or not data.get("access_token"):
            raise IfoodAuthError("renovação sem access_token (refresh token inválido?)")
        self.access_token = data["access_token"]
        self.refresh_token = data.get("refresh_token") or self.refresh_token
        if self.on_tokens:
            self.on_tokens(self.access_token, self.refresh_token)

    async def _get(self, path, params=None, base=BASE_URL, headers=None):
        await self.refresh()
        try:
            return await self._raw("GET", path, params, base=base, headers=headers)
        except IfoodAuthError:
            await self.refresh(force=True)
            return await self._raw("GET", path, params, base=base, headers=headers)

    # ---- rotas ----
    async def addresses(self) -> list[dict]:
        return await self._get("/v1/customers/me/addresses") or []

    async def vouchers(self, lat: float, lon: float) -> list[dict]:
        data = await self._get("/v3/customers/me/wallet/benefits",
                               {"lat": lat, "lon": lon, "distanceInKm": 10},
                               base=CW_URL, headers={"X-ZoneId": "America/Sao_Paulo"})
        if isinstance(data, dict):
            return data.get("vouchers") or []
        return data or []

    async def merchant_live(self, merchant_id: str, lat: float, lon: float) -> dict:
        return await self._get(f"/v2/merchants/{merchant_id}",
                               {"latitude": lat, "longitude": lon, "channel": "IFOOD"}, base=CW_URL) or {}

    async def my_items(self, merchant_id: str) -> list[dict]:
        """Itens que você já pediu nessa loja, com preço atual."""
        return await self._get(f"/v1/customers/me/merchants/{merchant_id}/items") or []

    async def close(self):
        await self.http.aclose()


# ---------- normalização ----------

def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def normalize_item(i: dict) -> dict:
    """Preços dessa rota vêm em reais. Preço "de" aparece com nomes variados; tentamos os conhecidos."""
    price = _num(i.get("unitPrice")) or _num(i.get("unitMinPrice")) or _num(i.get("price"))
    original = None
    for k in ("unitOriginalPrice", "originalPrice", "unitPriceWithoutDiscount", "fullPrice"):
        if _num(i.get(k)):
            original = _num(i.get(k))
            break
    promo = i.get("promotion") or i.get("tags") or None
    if original and price and original <= price:
        original = None
    return {
        "id": i.get("id") or i.get("code"),
        "name": " ".join(str(i.get("name") or i.get("description") or "Item").split()),
        "price": price,
        "original_price": original,
        "available": (i.get("availability") or "AVAILABLE") == "AVAILABLE",
        "image": i.get("logoUrl") or i.get("imageUrl"),
        "promo_tag": bool(promo),
    }


VERTICAL_PT = {"RESTAURANT": "Restaurantes", "MARKET": "Mercados", "PHARMACY": "Farmácias",
               "BEVERAGE": "Bebidas", "PET": "Pet", "SHOP": "Lojas", "WHOLESALE": "Atacado"}


def normalize_voucher(v: dict) -> dict:
    c = v.get("campaign") or {}
    eff = (c.get("effects") or [{}])[0]
    kind, value, max_credit = eff.get("type"), _num(eff.get("value")), _num(eff.get("maxCredit"))
    if kind == "FIXED" and value:
        label, worth = f"R$ {value / 100:.2f}".replace(".", ","), value / 100
    elif kind == "PERCENT" and value:
        label = f"{value:g}%" + (f" até R$ {max_credit:.2f}".replace(".", ",") if max_credit else "")
        worth = max_credit or 0
    else:
        label, worth = "Benefício", 0
    exp = str(v.get("expiresAt") or "")
    real_exp = exp if exp and "." not in exp else None  # fração de segundo = prazo deslizante, não vencimento
    code = str(c.get("code") or "")
    return {
        "id": v.get("id") or v.get("code"),
        "code": v.get("code"),
        "status": v.get("status"),
        "description": c.get("promoDescription") or "Cupom",
        "terms": c.get("promoTerms") or [],
        "label": label,
        "worth": round(worth, 2),
        "category": VERTICAL_PT.get(c.get("vertical"), c.get("vertical") or "Geral"),
        "expires_at": real_exp,
        "club": code.startswith("CLUBE") or (v.get("metadata") or {}).get("club") == "true",
    }


def address_coords(addresses: list[dict]) -> tuple[float, float] | None:
    for a in addresses:
        for src in (a.get("coordinates"), a.get("location"), a):
            if isinstance(src, dict):
                lat, lon = _num(src.get("latitude") or src.get("lat")), _num(src.get("longitude") or src.get("lon") or src.get("lng"))
                if lat and lon:
                    return lat, lon
    return None
