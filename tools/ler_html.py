"""
tools/ler_html.py — Lê o HTML de uma loja do iFood (já salvo em arquivo) e extrai os preços.

Não abre navegador nem acessa a internet: só lê o arquivo.

Uso:
    python tools/ler_html.py tools/html_1.html            # prato aberto + cardápio inteiro
    python tools/ler_html.py tools/html_1.html --json     # mesma coisa em JSON

Ou importando:
    from tools.ler_html import ler_html
    dados = ler_html(open("html_1.html", encoding="utf-8").read())
    dados["prato"]    -> o prato aberto (?prato=) ou None
    dados["cardapio"] -> lista com todos os itens da loja

De onde sai cada informação (classes do site em dez/2026; se o iFood mudar o layout, ajuste aqui):
  Prato aberto (janela do prato, dentro de .dish-content):
    .nav-header__title       -> nome
    .dish-price__discount    -> preço atual (com desconto)
    .dish-price__original    -> preço "de" (riscado), só quando tem promoção
  Cardápio (cartões da loja):
    a.dish-card[href*=prato=]       -> ID do item (no link)
    .restaurant-menu-group__title   -> categoria (Destaques, Combos...)
    .dish-card__price--discount     -> preço atual em promoção ("A partir de R$ ...")
    .dish-card__price--original     -> preço "de"
    .dish-card__price               -> preço normal (quando não há promoção)

Obs.: o bloco <script type="application/ld+json"> (makesOffer) também tem preços,
mas SEM desconto (ex.: mostra R$ 49,99 quando a tela mostra R$ 32,49). Por isso não usamos.
"""
import json
import re
import sys
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup


# ---------------------------------------------------------------------------
# Ajudantes
# ---------------------------------------------------------------------------
def dinheiro(texto: str | None) -> float | None:
    """'A partir de R$ 1.038,97' -> 1038.97 (None se não houver valor)."""
    m = re.search(r"R\$\s*([\d.]+,\d{2})", texto or "")
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else None


def _texto(el) -> str:
    return " ".join(el.get_text(" ", strip=True).split()) if el else ""


def _id_do_link(href: str) -> str | None:
    return (parse_qs(urlparse(href or "").query).get("prato") or [None])[0]


def _desconto(preco, preco_de) -> int | None:
    return round((1 - preco / preco_de) * 100) if preco and preco_de and preco_de > preco else None


# ---------------------------------------------------------------------------
# Prato aberto (a janela que abre com ?prato=)
# ---------------------------------------------------------------------------
def ler_prato_aberto(soup: BeautifulSoup) -> dict | None:
    # Tudo do prato fica dentro de .dish-content (a janela). Fora dela há outros títulos iguais.
    janela = soup.select_one(".dish-content")
    if not janela:
        return None  # nenhum prato aberto nessa página
    preco_el = janela.select_one(".dish-price__discount") or janela.select_one("[class^=dish-price]")
    if not preco_el:
        return None

    # .dish-price__original pode ficar DENTRO do __discount; tira ele antes de ler o preço atual
    original_el = janela.select_one(".dish-price__original")
    preco_de = dinheiro(_texto(original_el))
    if original_el and original_el in preco_el.descendants:
        original_el = original_el.extract()
    preco = dinheiro(_texto(preco_el))

    # ID: vem do link canônico da página (og:url) ou do <link rel=canonical>
    url = (soup.select_one("meta[property='og:url']") or {}).get("content", "")
    return {
        "id": _id_do_link(url),
        "nome": _texto(janela.select_one(".nav-header__title")) or None,
        "preco": preco,
        "preco_de": preco_de if preco_de and preco and preco_de > preco else None,
        "desconto_pct": _desconto(preco, preco_de),
    }


# Grupos que só repetem itens de outras categorias
GRUPOS_VITRINE = {None, "", "Destaques", "Peça de novo"}


# ---------------------------------------------------------------------------
# Cardápio inteiro (cartões da loja)
# ---------------------------------------------------------------------------
def ler_cardapio(soup: BeautifulSoup) -> list[dict]:
    itens: dict[str, dict] = {}  # por ID: o mesmo item aparece em "Destaques" e na categoria dele

    for card in soup.select("a.dish-card[href*='prato=']"):
        item_id = _id_do_link(card.get("href"))
        if not item_id:
            continue

        # categoria = título do grupo onde o cartão está
        grupo = card.find_parent(class_="restaurant-menu-group")
        categoria = _texto(grupo.select_one(".restaurant-menu-group__title")) if grupo else ""

        caixa_preco = card.select_one(".dish-card__price")
        com_desc = card.select_one(".dish-card__price--discount")
        original = card.select_one(".dish-card__price--original")
        preco_de = dinheiro(_texto(original))
        if original:
            original.extract()  # tira o "de" de dentro antes de ler o preço atual
        preco = dinheiro(_texto(com_desc or caixa_preco))

        item = {
            "id": item_id,
            "nome": _texto(card.select_one("h3")) or None,
            "descricao": _texto(card.select_one(".dish-card__details")) or None,
            "categoria": categoria or None,
            "preco": preco,
            "preco_de": preco_de if preco_de and preco and preco_de > preco else None,
            "desconto_pct": _desconto(preco, preco_de),
            "a_partir_de": "a partir de" in _texto(caixa_preco).lower(),  # preço mínimo (tem opções)
        }
        # O mesmo item pode aparecer em grupos "de vitrine" (Destaques, Peça de novo).
        # Nesse caso fica a categoria "de verdade" do cardápio.
        anterior = itens.get(item_id)
        if anterior and anterior["categoria"] not in GRUPOS_VITRINE and item["categoria"] in GRUPOS_VITRINE:
            item["categoria"] = anterior["categoria"]
        itens[item_id] = item

    return list(itens.values())


# ---------------------------------------------------------------------------
# Loja (nome, se está fechada)
# ---------------------------------------------------------------------------
DIAS_EN = {"Monday": 0, "Tuesday": 1, "Wednesday": 2, "Thursday": 3, "Friday": 4, "Saturday": 5, "Sunday": 6}


def ler_loja(soup: BeautifulSoup) -> dict:
    """Nome, link, se esta fechada e horarios ({"2": ["17:30", "23:59"], ...}; segunda=0)."""
    url = (soup.select_one("meta[property='og:url']") or {}).get("content")
    loja = {"nome": None, "url": url, "fechada": bool(soup.select_one(".dish-card__closed-overlay")),
            "horarios": {}}
    for bloco in soup.select("script[type='application/ld+json']"):
        try:
            d = json.loads(bloco.string or "")
        except ValueError:
            continue
        if d.get("@type") == "Restaurant":
            loja["nome"] = d.get("name")
            for h in d.get("openingHoursSpecification") or []:
                dia = DIAS_EN.get(str(h.get("dayOfWeek", "")).split("/")[-1])
                if dia is not None and h.get("opens") and h.get("closes"):
                    loja["horarios"][str(dia)] = [h["opens"][:5], h["closes"][:5]]
    return loja


def ler_html(html: str) -> dict:
    """Função principal: devolve {"loja", "prato", "cardapio"}."""
    soup = BeautifulSoup(html, "html.parser")
    return {"loja": ler_loja(soup), "prato": ler_prato_aberto(soup), "cardapio": ler_cardapio(soup)}


# ---------------------------------------------------------------------------
# Linha de comando
# ---------------------------------------------------------------------------
def _brl(v):
    return "—" if v is None else f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _linha(i: dict) -> str:
    preco = ("a partir de " if i.get("a_partir_de") else "") + _brl(i["preco"])
    promo = f"  (de {_brl(i['preco_de'])}, -{i['desconto_pct']}%)" if i.get("preco_de") else ""
    return f"{preco}{promo}"


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Uso: python tools/ler_html.py <arquivo.html> [--json]")
    with open(sys.argv[1], encoding="utf-8", errors="ignore") as f:
        dados = ler_html(f.read())

    if "--json" in sys.argv:
        print(json.dumps(dados, ensure_ascii=False, indent=2))
        sys.exit()

    loja = dados["loja"]
    print(f"Loja: {loja['nome'] or '?'}" + ("  [FECHADA]" if loja["fechada"] else ""))
    if dados["prato"]:
        p = dados["prato"]
        print(f"\nPrato aberto: {p['nome']}\n  {_linha(p)}")
    cardapio = dados["cardapio"]
    em_promo = [i for i in cardapio if i["preco_de"]]
    print(f"\nCardápio: {len(cardapio)} itens, {len(em_promo)} em promoção")
    categoria = None
    for i in sorted(cardapio, key=lambda x: (x["categoria"] or "", x["nome"] or "")):
        if i["categoria"] != categoria:
            categoria = i["categoria"]
            print(f"\n## {categoria or 'Sem categoria'}")
        print(f"  {i['nome']}: {_linha(i)}")
