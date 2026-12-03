"""
config.py — Todas as configurações do sistema num lugar só.

Os valores vêm do arquivo .env (na raiz do projeto).
Se quiser mudar um padrão, mude aqui.
"""
import os

from dotenv import load_dotenv

# Lê o arquivo .env da raiz do projeto (se existir) e joga os valores em os.environ.
load_dotenv()


def _get(nome: str, padrao: str = "") -> str:
    """Lê uma variável de ambiente, tirando espaços sobrando."""
    return (os.getenv(nome) or padrao).strip()


# ---------------------------------------------------------------------------
# De onde vêm os preços
# ---------------------------------------------------------------------------
# Pasta onde o seu agendador (tools/agendador.py) salva os HTMLs das páginas.
# O Radar lê os arquivos novos dessa pasta e usa os preços deles.
HTML_DIR = _get("HTML_DIR", "tools/htmls")

# De quantos em quantos segundos olhar a pasta (e os botões da Central).
SCAN_INTERVAL_SEC = max(5, int(_get("SCAN_INTERVAL_SEC", "30")))

# 1 = o Radar roda o agendador sozinho: abre cada prato monitorado na abertura da loja
# + 10 min e depois de hora em hora, e também logo que você cola o link de um prato novo.
AGENDADOR_ATIVO = _get("AGENDADOR_ATIVO", "1") == "1"

# ---------------------------------------------------------------------------
# Central de Notificações (para onde vão os alertas)
# ---------------------------------------------------------------------------
CENTRAL_URL = _get("CENTRAL_URL").rstrip("/")
CENTRAL_TOKEN = _get("CENTRAL_TOKEN")

# ---------------------------------------------------------------------------
# Site e banco
# ---------------------------------------------------------------------------
APP_PASSWORD = _get("APP_PASSWORD")          # senha do site (vazio = sem senha)
DB_PATH = _get("DB_PATH", "data/radar.db")   # arquivo SQLite
