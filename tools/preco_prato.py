"""
tools/preco_prato.py - Le o preco de um prato do iFood.

Uso:
    from tools.preco_prato import login, buscar_preco

    login()   # 1a vez: abre o Chrome, voce loga e aperta ENTER no terminal
    r = buscar_preco("https://www.ifood.com.br/delivery/...?prato=<id>")
    # r = {"nome", "preco", "preco_de", "fonte", "html"}  ou  {"erro", "html"}

    # dentro de codigo async:  r = await buscar_preco_async(url)

O login fica salvo no perfil do Chrome em tools/uc-profile.
"""
import asyncio
import json
import os
import re
import sys
import threading
from urllib.parse import parse_qs, urlparse

import nodriver as uc

PASTA = os.path.dirname(os.path.abspath(__file__))
PERFIL = os.path.join(PASTA, "uc-profile")   # perfil do Chrome (guarda o login)
_UM_CHROME = threading.Lock()                # o perfil do Chrome so aceita um por vez
ESPERA_MAX_SEG = 25                          # tempo maximo esperando o preco aparecer

CAMPOS_POR = ("unitPrice", "unitMinPrice", "price", "value")
CAMPOS_DE = ("unitOriginalPrice", "originalPrice", "originalValue",
             "unitPriceWithoutDiscount", "fullPrice")
RE_CTX_INVALIDO = re.compile(
    r"taxa|entrega|delivery|m[ií]n|adicional|partir|servi[cç]o|gorjeta|"
    r"pedido|cupom|desconto|economiz|cashback", re.I)
JS_MODAL = ("(() => { const m = document.querySelector('[role=dialog]');"
            " return m ? m.innerText : ''; })()")


# ------------------------------------------------------------ util

def brl(v):
    """32.9 -> 'R$ 32,90'"""
    return "---" if v is None else "R$ {:,.2f}".format(v).replace(",", "X").replace(".", ",").replace("X", ".")


def id_do_prato(url):
    prato = (parse_qs(urlparse(url).query).get("prato") or [""])[0].lower()
    if not prato:
        raise ValueError(f"Link sem ?prato=: {url}")
    return prato


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _resultado(por, de, nome, fonte):
    return {"nome": nome, "preco": por, "preco_de": de if de and de > por else None, "fonte": fonte}


# ------------------------------------------------------------ extracao do preco

def _preco_no_json(html, prato):
    """1) JSON embutido na pagina (__NEXT_DATA__ etc.)."""
    blocos = re.findall(
        r'<script[^>]*(?:id=["\']__NEXT_DATA__["\']|type=["\']application/json["\'])[^>]*>(.*?)</script>',
        html, re.S)

    def percorrer(o):
        if isinstance(o, dict):
            yield o
            for v in o.values():
                yield from percorrer(v)
        elif isinstance(o, list):
            for v in o:
                yield from percorrer(v)

    for texto in blocos:
        try:
            dados = json.loads(texto)
        except ValueError:
            continue
        for d in percorrer(dados):
            if str(d.get("id") or d.get("code") or "").lower() != prato:
                continue
            por = next((_num(d[k]) for k in CAMPOS_POR if _num(d.get(k))), None)
            if por:
                de = next((_num(d[k]) for k in CAMPOS_DE if _num(d.get(k))), None)
                return _resultado(por, de, d.get("description") or d.get("name"), "json")
    return None


def _preco_perto_do_id(html, prato):
    """2) Campos de preco no HTML cru, perto do id do prato."""
    idx = html.lower().find(prato)
    if idx < 0:
        return None
    janela = html[max(0, idx - 2000):idx + 3000]

    def achar(campos):
        rx = r'"?(?:{})"?\s*[:=]\s*"?(\d+(?:[.,]\d+)?)"?'.format("|".join(campos))
        return next((_num(m) for m in re.findall(rx, janela) if _num(m)), None)

    por = achar(CAMPOS_POR)
    return _resultado(por, achar(CAMPOS_DE), None, "id-html") if por else None


def _preco_no_texto(texto):
    """3) Texto visivel do modal do prato (ignora taxas, minimos, etc.)."""
    texto = re.sub(r"(?<=[\d,.])\s+(?=[\d,.])", "", texto or "")
    candidatos = []   # (valor, eh_preco_antigo)
    for m in re.finditer(r"R\$\s*([\d.]+,\d{2})", texto):
        ctx = texto[max(0, m.start() - 30):m.start()]
        if RE_CTX_INVALIDO.search(ctx):
            continue
        valor = float(m.group(1).replace(".", "").replace(",", "."))
        candidatos.append((valor, bool(re.search(r"\bde\s*$", ctx, re.I))))
    if not candidatos:
        return None
    por = next((v for v, antigo in candidatos if not antigo), candidatos[0][0])
    de = next((v for v, antigo in candidatos if antigo and v > por), None)
    return _resultado(por, de, texto.strip().split("\n")[0][:80], "texto")


# ------------------------------------------------------------ browser

async def _abrir_browser():
    return await uc.start(user_data_dir=PERFIL, lang="pt-BR")


async def buscar_preco_async(url):
    """Abre o link do prato e devolve o preco. Versao async."""
    prato = id_do_prato(url)
    browser = await _abrir_browser()
    try:
        tab = await browser.get(url)

        # espera o modal do prato mostrar um preco
        modal = ""
        for _ in range(ESPERA_MAX_SEG * 2):
            await asyncio.sleep(0.5)
            try:
                modal = await tab.evaluate(JS_MODAL) or ""
            except Exception:
                modal = ""
            if isinstance(modal, str) and "R$" in modal:
                await asyncio.sleep(1)
                modal = await tab.evaluate(JS_MODAL) or modal
                break

        html = await tab.get_content()
        r = (_preco_no_json(html, prato)
             or _preco_perto_do_id(html, prato)
             or _preco_no_texto(modal if isinstance(modal, str) else "")
             or {"erro": "nao achei o preco (o layout pode ter mudado)"})
        r["html"] = html
        return r
    finally:
        try:
            browser.stop()
        except Exception:
            pass


def _rodar(coro):
    """Roda uma funcao async num event loop proprio (serve dentro de threads)."""
    loop = asyncio.ProactorEventLoop() if sys.platform == "win32" else asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


def buscar_preco(url):
    """Abre o link do prato e devolve o preco. Versao normal (sincrona)."""
    with _UM_CHROME:
        return _rodar(buscar_preco_async(url))


async def _login_async():
    browser = await _abrir_browser()
    try:
        await browser.get("https://www.ifood.com.br/")
        print(">>> Faca LOGIN na janela do Chrome e aperte ENTER aqui...")
        await asyncio.to_thread(input)
    finally:
        browser.stop()


def login():
    """Abre o iFood para voce logar. O login fica salvo em tools/uc-profile."""
    with _UM_CHROME:
        _rodar(_login_async())