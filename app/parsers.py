"""
parsers.py — Lê IDs e nomes a partir dos links do iFood.

A leitura dos preços dentro do HTML fica em tools/ler_html.py.
"""
import re

# Um UUID do iFood, ex.: 87082110-1c18-4830-b676-b08450152d69
UUID = r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"
UUID_RE = re.compile(UUID, re.I)
# Link de loja: /delivery/<cidade>/<nome-da-loja>/<ID-da-loja>
STORE_PATH_RE = re.compile(r"/delivery/[^/?#]+/([^/?#]+)/" + UUID, re.I)


def merchant_id_from_url(url: str) -> str | None:
    """Pega o ID da loja do link. Usa o UUID logo após /delivery/<cidade>/<loja>/,
    porque o link pode ter outros UUIDs (ex.: ?prato=...). Aceita também só o ID."""
    m = STORE_PATH_RE.search(url or "")
    if m:
        return m.group(2).lower()
    m = UUID_RE.search(url or "")
    return m.group(1).lower() if m else None


def dish_id_from_url(url: str) -> str | None:
    """ID do prato no link (?prato=<id>)."""
    m = re.search(r"[?&]prato=" + UUID, url or "", re.I)
    return m.group(1).lower() if m else None


def store_url(url: str) -> str | None:
    """Link da loja sem parâmetros (tira o ?prato=...)."""
    m = STORE_PATH_RE.search(url or "")
    return f"https://www.ifood.com.br{m.group(0)}" if m else None


def dish_url(loja_url: str, prato_id: str) -> str:
    """Monta o link de um prato a partir do link da loja."""
    return f"{store_url(loja_url) or loja_url}?prato={prato_id}"


def store_name_from_url(url: str) -> str:
    """Nome "de reserva" da loja a partir do link (ex.: mister-ed-smash -> Mister Ed Smash)."""
    m = STORE_PATH_RE.search(url or "")
    return m.group(1).replace("-", " ").title() if m else "Loja"
