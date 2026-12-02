"""
config.py — Todas as configurações do sistema num lugar só.

Os valores vêm do arquivo .env (no seu PC) ou das "Environment Variables" (no Render).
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
# iFood — login (copiado dos cookies do site, ver README)
# ---------------------------------------------------------------------------
IFOOD_REFRESH_TOKEN = _get("IFOOD_REFRESH_TOKEN")  # cookie aRefreshToken (dura ~6 meses)
IFOOD_DEVICE_ID = _get("IFOOD_DEVICE_ID")          # cookie aDeviceId

# Coordenadas usadas para buscar cupons e info da loja.
# Se ficarem vazias, o sistema usa o 1º endereço salvo na sua conta do iFood.
LAT = float(_get("LAT")) if _get("LAT") else None
LON = float(_get("LON")) if _get("LON") else None

# ---------------------------------------------------------------------------
# Central de Notificações (para onde vão os alertas)
# ---------------------------------------------------------------------------
CENTRAL_URL = _get("CENTRAL_URL").rstrip("/")
CENTRAL_TOKEN = _get("CENTRAL_TOKEN")

# ---------------------------------------------------------------------------
# Comportamento do monitor
# ---------------------------------------------------------------------------
# De quantos em quantos minutos checar preços e cupons.
# Mínimo de 10 porque a API do iFood tem limite de requisições.
CHECK_INTERVAL_MIN = max(10, int(_get("CHECK_INTERVAL_MIN", "30")))

# Categorias de cupom que geram alerta (ex.: "Restaurantes,Mercados"). Vazio = todas.
NOTIFY_COUPON_CATEGORIES = {c.strip() for c in _get("NOTIFY_COUPON_CATEGORIES", "Restaurantes").split(",") if c.strip()}

# ---------------------------------------------------------------------------
# Site e banco
# ---------------------------------------------------------------------------
APP_PASSWORD = _get("APP_PASSWORD")          # senha do site (vazio = sem senha)
DB_PATH = _get("DB_PATH", "data/radar.db")   # arquivo SQLite
DEMO_MODE = _get("DEMO_MODE") == "1"         # 1 = usa dados falsos (para testar sem token)
