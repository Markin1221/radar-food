# iFood Radar

Monitora o preço de itens do iFood e os cupons da sua conta. Avisa na sua Central de Notificações quando:
- um item entra em promoção, cai de preço ou chega no seu preço alvo (alvo = prioridade alta);
- aparece cupom novo (por padrão só de Restaurantes).

Usa a API não oficial do site, mapeada em [hudsonbrendon/ha-ifood](https://github.com/hudsonbrendon/ha-ifood). Ela pode mudar sem aviso.

## Estrutura do código
```
app/
  config.py    -> todas as configurações (.env) num lugar só
  db.py        -> banco SQLite: tabelas e todas as consultas
  ifood.py     -> cliente da API do iFood (login, renovação do token, rotas)
  parsers.py   -> converte respostas cruas do iFood em dados simples (itens, cupons)
  alerts.py    -> regras de QUANDO avisar e o TEXTO das notificações
  central.py   -> envio para a Central de Notificações + leitura dos botões
  monitor.py   -> o "motor": checa preços e cupons em loop
  main.py      -> servidor web e rotas /api/...
  demo.py      -> cliente falso para DEMO_MODE=1
  static/
    index.html -> estrutura do site
    style.css  -> visual (cores em :root)
    app.js     -> lógica do site
```
Para mudar quando chega alerta ou o texto da mensagem, edite `app/alerts.py`.
Se o iFood mudar o formato dos preços ou dos cupons, ajuste `app/parsers.py`.

## Limite importante
O iFood só libera o preço dos itens que **você já pediu** naquela loja. O cardápio completo não tem rota aberta.

## Rodar no Windows
1. Instale o Python 3.11+ (marque "Add to PATH").
2. Dê dois cliques em `start.bat`. Na primeira vez ele instala tudo e cria o `.env`.
3. Feche a janela, preencha o `.env` e rode o `start.bat` de novo. Ele abre http://localhost:8000.

Para testar sem token, coloque `DEMO_MODE=1` no `.env`.

### Pegar o token (uma vez, dura ~6 meses)
Logado em ifood.com.br: F12 > Application > Cookies > `https://www.ifood.com.br`. Copie:
- `aRefreshToken` para `IFOOD_REFRESH_TOKEN`
- `aDeviceId` para `IFOOD_DEVICE_ID`

O sistema renova o token sozinho e guarda o novo em `data/radar.db`. Se sair da conta no site e der erro de autenticação, copie de novo.
Nunca suba o `.env` para o GitHub (já está no `.gitignore`).

## Rodar no Render
1. Suba a pasta para um repositório **privado** no GitHub e crie um Blueprint no Render (ele lê o `render.yaml`).
2. Preencha as variáveis secretas no painel e defina `APP_PASSWORD`, porque o site fica público.
3. O plano Free dorme sem acesso e apaga o banco a cada deploy. Por isso o `render.yaml` usa o plano Starter com disco.

Atenção: os hosts de API do iFood podem bloquear IPs de datacenter. Se no Render aparecer "resposta não-JSON (bloqueio?)" nos logs, rode no seu PC.

## Variáveis
| Variável | Para quê |
|---|---|
| `IFOOD_REFRESH_TOKEN`, `IFOOD_DEVICE_ID` | Login no iFood |
| `LAT`, `LON` | Local para cupons. Vazio usa o 1º endereço da conta |
| `CENTRAL_URL`, `CENTRAL_TOKEN` | Sua Central de Notificações |
| `CHECK_INTERVAL_MIN` | Intervalo das checagens (mínimo 10; padrão 30) |
| `NOTIFY_COUPON_CATEGORIES` | Categorias de cupom que geram alerta (vazio = todas) |
| `APP_PASSWORD` | Senha do site (login HTTP; usuário qualquer) |
| `DEMO_MODE` | `1` = dados falsos |

## Na Central
Os alertas de preço têm os botões "Abrir no iFood" e "Parar de monitorar". O toque é lido por `getUpdates`, então não use webhook nesse bot. O sino no topo do site envia uma notificação de teste.
