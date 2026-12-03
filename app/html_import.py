"""
html_import.py — Lê os HTMLs que o seu agendador salva (tools/htmls) e usa os preços deles.

Quem abre o iFood e salva os HTMLs é o tools/agendador.py (ligado pelo main.py).
A cada SCAN_INTERVAL_SEC segundos (dentro do loop do monitor.py):
  1. lista os .html da pasta HTML_DIR (config.py)
  2. pula os que já leu (tabela html_files)
  3. passa cada arquivo novo pelo tools/ler_html.py
  4. guarda o cardápio da loja (tabela menus) -> usado na tela "Adicionar item"
  5. para cada item monitorado dessa loja, registra o preço e avisa se for o caso
     (regras em alerts.py: promoção, queda, alvo)
"""
import asyncio
import glob
import os

from . import config, db
from .parsers import merchant_id_from_url, store_name_from_url

_trava = asyncio.Lock()  # o loop e a captura de link novo não leem o mesmo HTML ao mesmo tempo
MAX_POR_RODADA = 50  # limite de arquivos lidos por vez (a 1ª leitura de uma pasta cheia não trava o site)


def _ler_html(texto: str) -> dict:
    # import aqui dentro para o Radar funcionar mesmo se a pasta tools/ não estiver junto
    from tools.ler_html import ler_html
    return ler_html(texto)


def _para_item(i: dict) -> dict:
    """Converte um item do ler_html para o formato que o monitor usa."""
    return {"id": i["id"], "name": i["nome"], "price": i["preco"],
            "original_price": i["preco_de"], "available": True}  # loja fechada não muda o preço; fica só no log


async def processar_arquivo(caminho: str) -> str:
    """Lê um HTML e aplica os preços. Devolve um resumo curto (vai para o log)."""
    from . import monitor  # import tardio: monitor também importa este módulo

    with open(caminho, encoding="utf-8", errors="ignore") as f:
        dados = _ler_html(f.read())

    loja = dados["loja"]
    mid = merchant_id_from_url(loja.get("url") or "")
    if not mid:
        return "sem ID da loja (não parece uma página de loja do iFood)"

    # Junta o cardápio com o prato aberto (o prato aberto tem o preço mais confiável)
    itens = {i["id"]: i for i in dados["cardapio"] if i.get("id")}
    prato = dados.get("prato")
    if prato and prato.get("id") and prato.get("preco") is not None:
        itens[prato["id"]] = {**itens.get(prato["id"], {}), **prato}

    nome_loja = loja.get("nome") or store_name_from_url(loja.get("url") or "")
    convertidos = [_para_item(i) for i in itens.values()]
    db.save_menu(mid, nome_loja, loja.get("url"), loja["fechada"], convertidos)
    if loja.get("horarios"):
        db.save_store_hours(mid, loja["horarios"])  # usado pelo agendador (abertura + 10 min)

    # Atualiza os itens monitorados dessa loja que aparecem nesse HTML
    por_id = {str(i["id"]): i for i in convertidos}
    atualizados = 0
    for w in db.list_watches():
        if w["merchant_id"] != mid:
            continue
        item = por_id.get(str(w["item_id"]))
        if not item:
            continue  # o item não estava nessa página (não marca como indisponível)
        if w["item_name"].startswith("Prato ") and item["name"]:
            db.rename_watch(w["id"], item["name"], nome_loja)  # troca o nome provisório
            w = {**w, "item_name": item["name"], "merchant_name": nome_loja}
        await monitor.check_one(w, item)
        atualizados += 1

    fechada = " (loja fechada)" if loja["fechada"] else ""
    return f"{nome_loja}: {len(convertidos)} itens lidos, {atualizados} monitorado(s) atualizado(s){fechada}"


async def varrer_pasta() -> int:
    """Processa os HTMLs novos da pasta. Devolve quantos leu."""
    pasta = config.HTML_DIR
    if not os.path.isdir(pasta):
        return 0

    arquivos = sorted(glob.glob(os.path.join(pasta, "*.html")), key=os.path.getmtime)  # mais antigo primeiro
    lidos = 0
    for caminho in arquivos:
        if await processar_um(caminho) is not None:
            lidos += 1
            if lidos >= MAX_POR_RODADA:
                break
    return lidos


async def processar_um(caminho: str) -> str | None:
    """Lê um HTML se ainda não foi lido. Devolve o resumo, ou None se já tinha lido."""
    async with _trava:
        mtime = os.path.getmtime(caminho)
        if db.html_seen(caminho, mtime):
            return None
        try:
            resumo = await processar_arquivo(caminho)
            db.log("info", f"HTML {os.path.basename(caminho)}: {resumo}")
        except Exception as e:  # um HTML ruim não pode travar os outros
            resumo = f"erro: {e}"
            db.log("error", f"HTML {os.path.basename(caminho)}: {e}")
        db.mark_html(caminho, mtime, resumo)
        return resumo
