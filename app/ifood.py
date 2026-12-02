"""
ifood.py — Cliente da API do iFood (a mesma que o site usa).

Como funciona o login:
  - Você copia do site o "refresh token" (dura ~6 meses).
  - Com ele, este cliente pega um "access token" (dura ~2 h) em POST /v2/access_tokens.
  - Toda requisição leva o access token no cabeçalho Authorization.
  - Quando o access token está perto de vencer, ele renova sozinho.

Cuidado: o iFood bloqueia (erro 429) quem renova demais, por ~20 min.
Por isso há travas de renovação mais abaixo.

As rotas foram mapeadas por engenharia reversa em github.com/hudsonbrendon/ha-ifood (nov/2026).
O host www.ifood.com.br/site-api tem Cloudflare; os hosts abaixo aceitam só o token.
É uma API NÃO oficial: pode mudar sem aviso.
"""
from __future__ import annotations

import base64
import json
import time
from typing import Any, Callable

import httpx

# Endereços da API
BASE_URL = "https://marketplace.ifood.com.br"     # login, itens, endereços
CW_URL = "https://cw-marketplace.ifood.com.br"    # cupons, info da loja

# Cabeçalhos que imitam o site no Chrome
APP_VERSION = "9.182.2"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/157.0.0.0 Safari/537.36")

# Travas de renovação do login
REFRESH_MARGIN = 30 * 60    # renova quando faltar menos de 30 min para o token vencer
MIN_FORCED_GAP = 10 * 60    # não força renovação mais de 1x a cada 10 min
RATE_LIMIT_WAIT = 21 * 60   # depois de um 429, espera isso antes de tentar renovar de novo


# ---------------------------------------------------------------------------
# Erros (o resto do sistema captura IfoodError e mostra a mensagem no site)
# ---------------------------------------------------------------------------
class IfoodError(Exception):
    """Erro genérico da API."""


class IfoodAuthError(IfoodError):
    """401/403: token recusado (ou rota não autorizada)."""

    def __init__(self, msg: str, status: int = 401):
        super().__init__(msg)
        self.status = status


class IfoodRateLimit(IfoodError):
    """429: muitas requisições."""


def token_expiry(token: str | None) -> float:
    """Lê a data de vencimento ("exp") de dentro do token JWT. 0 se não conseguir."""
    if not token:
        return 0
    try:
        payload = token.split(".")[1]
        return float(json.loads(base64.urlsafe_b64decode(payload + "=="))["exp"])
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------
class IfoodClient:
    def __init__(self, refresh_token: str, device_id: str, access_token: str | None = None,
                 on_tokens: Callable[[str, str], None] | None = None):
        self.refresh_token = refresh_token
        self.device_id = device_id
        self.access_token = access_token
        self.on_tokens = on_tokens          # chamado quando chegam tokens novos (para salvar no banco)
        self.http = httpx.AsyncClient(timeout=20)
        self.cooldown_until = 0.0           # até quando não podemos renovar (após 429)
        self.last_refresh = 0.0             # quando foi a última tentativa de renovar

    # ----- requisição crua -------------------------------------------------
    def _headers(self, com_login: bool = True) -> dict[str, str]:
        h = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
            "platform": "Desktop",
            "app_version": APP_VERSION,
            "country": "br",
            "X-Ifood-Device-Id": self.device_id,
        }
        if com_login and self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        return h

    async def _raw(self, method: str, path: str, params=None, body=None, base: str = BASE_URL,
                   headers: dict | None = None, auth: bool = True) -> Any:
        """Faz a requisição e transforma códigos HTTP em erros com mensagem clara."""
        r = await self.http.request(method, base + path, params=params, json=body,
                                    headers={**self._headers(auth), **(headers or {})})

        if r.status_code in (401, 403):
            texto = r.text[:300]
            # 403 com HTML = firewall do iFood (não é problema de token)
            if r.status_code == 403 and not texto.lstrip().startswith(("{", "[")):
                raise IfoodError(f"403 em {path}: bloqueado pelo firewall do iFood (resposta HTML, não é o token)")
            raise IfoodAuthError(f"{r.status_code} em {path}: {texto[:150]}", r.status_code)
        if r.status_code == 429:
            raise IfoodRateLimit(f"429 em {path}")
        if r.status_code == 404:
            return None                      # "não encontrado" vira vazio
        if r.status_code >= 400:
            raise IfoodError(f"{r.status_code} em {path}: {r.text[:200]}")
        if r.status_code == 204 or not r.content:
            return None
        try:
            return r.json()
        except ValueError as e:
            raise IfoodError(f"resposta não-JSON em {path} (bloqueio?)") from e

    # ----- login ------------------------------------------------------------
    async def refresh(self, force: bool = False) -> None:
        """Renova o access token se estiver perto de vencer (ou se force=True)."""
        agora = time.time()

        # Token ainda bom e ninguém mandou forçar: nada a fazer.
        if not force and token_expiry(self.access_token) - agora > REFRESH_MARGIN:
            return

        # Estamos de castigo por 429?
        if agora < self.cooldown_until:
            if token_expiry(self.access_token) > agora + 30:
                return  # o token atual ainda vale, segue com ele
            mins = round((self.cooldown_until - agora) / 60) or 1
            raise IfoodRateLimit(f"iFood limitou a renovação do login; tente de novo em ~{mins} min")

        # Renovou há pouco? Não insiste (evita 429).
        if force and agora - self.last_refresh < MIN_FORCED_GAP:
            return

        self.last_refresh = agora
        try:
            data = await self._raw("POST", "/v2/access_tokens",
                                   body={"refresh_token": self.refresh_token}, auth=False)
        except IfoodRateLimit:
            self.cooldown_until = time.time() + RATE_LIMIT_WAIT
            if not force and token_expiry(self.access_token) > time.time() + 30:
                return
            raise IfoodRateLimit("iFood limitou a renovação do login (429); espere ~20 min sem clicar em buscar/checar")

        if not isinstance(data, dict) or not data.get("access_token"):
            raise IfoodAuthError("renovação sem access_token (refresh token inválido? copie de novo do site)")

        # O iFood devolve um refresh token novo também; guardamos os dois.
        self.access_token = data["access_token"]
        self.refresh_token = data.get("refresh_token") or self.refresh_token
        if self.on_tokens:
            self.on_tokens(self.access_token, self.refresh_token)

    async def _get(self, path: str, params=None, base: str = BASE_URL, headers: dict | None = None) -> Any:
        """GET com login. Se o token for recusado, tenta renovar UMA vez e repetir."""
        await self.refresh()
        try:
            return await self._raw("GET", path, params, base=base, headers=headers)
        except IfoodAuthError as e:
            # 403 com token ainda válido = rota não autorizada; renovar não resolve.
            if e.status == 403 and token_expiry(self.access_token) > time.time() + 60:
                raise
            token_antes = self.access_token
            await self.refresh(force=True)
            if self.access_token == token_antes:
                raise  # não renovou (trava ativa): devolve o erro original
            return await self._raw("GET", path, params, base=base, headers=headers)

    # ----- rotas que o sistema usa -----------------------------------------
    async def addresses(self) -> list[dict]:
        """Endereços salvos na sua conta (usamos o 1º para pegar latitude/longitude)."""
        return await self._get("/v1/customers/me/addresses") or []

    async def my_items(self, merchant_id: str) -> list[dict]:
        """Itens que você JÁ PEDIU nessa loja, com o preço de hoje (preços em reais)."""
        return await self._get(f"/v1/customers/me/merchants/{merchant_id}/items") or []

    async def merchant_live(self, merchant_id: str, lat: float, lon: float) -> dict:
        """Info da loja agora: aberta?, taxa, tempo de entrega, pedido mínimo."""
        return await self._get(f"/v2/merchants/{merchant_id}",
                               {"latitude": lat, "longitude": lon, "channel": "IFOOD"}, base=CW_URL) or {}

    async def vouchers(self, lat: float, lon: float) -> list[dict]:
        """Cupons da sua carteira válidos perto dessa localização."""
        data = await self._get("/v3/customers/me/wallet/benefits",
                               {"lat": lat, "lon": lon, "distanceInKm": 10},
                               base=CW_URL, headers={"X-ZoneId": "America/Sao_Paulo"})
        if isinstance(data, dict):
            return data.get("vouchers") or []
        return data or []

    async def close(self) -> None:
        await self.http.aclose()
