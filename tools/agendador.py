"""
tools/agendador.py - Coleta o preco dos pratos nos horarios de cada loja:
na abertura + 10 min e depois de hora em hora, ate a loja fechar.
Loja sem horario conhecido usa o padrao: qua a dom, 17:40 ... 23:40.

Uso:
    from tools.agendador import coletar, agendar, proximo_horario

    r = coletar(url)      # busca 1 vez, salva o HTML em tools/htmls, devolve o resultado
    agendar(urls)         # fica rodando nos horarios (bloqueia; use uma thread)

    agendar(funcao_links, ao_coletar=f, horario_de=g)
        funcao_links()      -> lista de links (relida a cada 30 s)
        ao_coletar(url, r)  -> chamada a cada resultado (em erro, r = {"erro": "..."})
        horario_de(url)     -> {"2": ["17:30", "23:59"], ...} (dia: segunda=0) ou None
"""
import os
import time
from datetime import datetime, timedelta, timezone

try:
    from .preco_prato import brl, buscar_preco, id_do_prato      # import como tools.agendador
except ImportError:
    from preco_prato import brl, buscar_preco, id_do_prato       # rodando de dentro de tools/

try:
    from zoneinfo import ZoneInfo
    FUSO = ZoneInfo("America/Sao_Paulo")
except Exception:                       # Windows sem o pacote tzdata
    FUSO = timezone(timedelta(hours=-3))

MIN_APOS_ABRIR = 10                   # 1a coleta: abertura + 10 min; depois de hora em hora
DIAS_PADRAO = {2, 3, 4, 5, 6}         # sem horario da loja: qua a dom (segunda=0)
HORARIO_PADRAO = ("17:30", "23:59")   # sem horario da loja: 17:40 ... 23:40
TOLERANCIA_MIN = 15                   # horario perdido ha mais que isso (PC dormindo) e pulado
PASTA_HTML = os.path.join(os.path.dirname(os.path.abspath(__file__)), "htmls")

estado = {"proxima": None}            # proxima coleta (datetime), para mostrar no site


def coletar(url):
    """Busca o preco, salva o HTML em tools/htmls e devolve o resultado (sem o HTML)."""
    agora = datetime.now(FUSO)
    r = buscar_preco(url)

    html = r.pop("html", None)
    r["html_arq"] = None
    if html:
        os.makedirs(PASTA_HTML, exist_ok=True)
        nome = f"html_{agora:%Y%m%d_%H%M}_{id_do_prato(url)[:8]}.html"
        r["html_arq"] = os.path.join(PASTA_HTML, nome)
        with open(r["html_arq"], "w", encoding="utf-8") as f:
            f.write(html)

    if "erro" in r:
        print(f"[{agora:%d/%m %H:%M}] erro: {r['erro']}", flush=True)
    else:
        promo = f" (de {brl(r['preco_de'])})" if r["preco_de"] else ""
        print(f"[{agora:%d/%m %H:%M}] {r['nome'] or 'Prato'}: {brl(r['preco'])}{promo}", flush=True)
    return r


def _hm(txt):
    h, m = str(txt).split(":")[:2]
    return int(h), int(m)


def horarios_do_dia(dia, horario=None):
    """Horarios de coleta de um dia. horario = {"dia": [abre, fecha]} ou None (padrao)."""
    wd = dia.weekday()
    if horario:
        faixa = horario.get(str(wd)) or horario.get(wd)
    else:
        faixa = HORARIO_PADRAO if wd in DIAS_PADRAO else None
    if not faixa:
        return []
    base = dia.replace(hour=0, minute=0, second=0, microsecond=0)
    (ah, am), (fh, fm) = _hm(faixa[0]), _hm(faixa[1])
    abre, fecha = base.replace(hour=ah, minute=am), base.replace(hour=fh, minute=fm)
    if fecha <= abre:
        fecha += timedelta(days=1)   # fecha depois da meia-noite
    t, saida = abre + timedelta(minutes=MIN_APOS_ABRIR), []
    while t <= fecha:
        saida.append(t)
        t += timedelta(hours=1)
    return saida


def proximo_horario(depois_de, horario=None):
    """Proximo horario de coleta depois de 'depois_de' (None se a loja nunca abre)."""
    for d in range(-1, 8):   # -1: loja que fecha depois da meia-noite
        for t in horarios_do_dia(depois_de + timedelta(days=d), horario):
            if t > depois_de:
                return t
    return None


def _links(urls):
    lista = urls() if callable(urls) else urls
    return [lista] if isinstance(lista, str) else list(lista or [])


def agendar(urls, ao_coletar=None, horario_de=None):
    """Chama coletar() para cada link nos horarios da loja dele. Nao retorna."""
    ultimo = datetime.now(FUSO)
    while True:
        time.sleep(30)
        agora = datetime.now(FUSO)
        try:
            lista = _links(urls)
        except Exception as e:
            print(f"Erro lendo os links: {e}", flush=True)
            lista = []

        devidos, proximas = [], []
        for url in lista:
            try:
                h = horario_de(url) if horario_de else None
            except Exception:
                h = None
            slot = proximo_horario(ultimo, h)
            if slot and slot <= agora:
                while (seg := proximo_horario(slot, h)) and seg <= agora:
                    slot = seg   # o mais recente que passou
                if agora - slot > timedelta(minutes=TOLERANCIA_MIN):
                    print(f"Pulei {slot:%H:%M} de {url} (PC estava dormindo)", flush=True)
                else:
                    devidos.append(url)
                slot = proximo_horario(agora, h)
            if slot:
                proximas.append(slot)
        estado["proxima"] = min(proximas) if proximas else None
        ultimo = agora

        for url in devidos:
            try:
                r = coletar(url)
            except Exception as e:   # erro num produto nao para os outros
                print(f"Erro em {url}: {e}", flush=True)
                r = {"erro": str(e)}
            if ao_coletar:
                try:
                    ao_coletar(url, r)
                except Exception as e:
                    print(f"Erro no ao_coletar: {e}", flush=True)
