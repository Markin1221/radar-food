# iFood Radar

Acompanha o preço de pratos do iFood a partir dos HTMLs que o seu agendador salva
(`tools/agendador.py` -> `tools/htmls`). Avisa na sua Central de Notificações quando:
- o prato entra em promoção;
- o preço cai em relação à captura anterior;
- o preço chega no seu preço alvo (alvo = prioridade alta).

Não usa token nem API do iFood: tudo sai dos HTMLs.

## Como funciona
```
Radar --liga--> tools/agendador.py --abre o prato (preco_prato.py)--> tools/htmls/*.html --lê a cada 30 s--> Radar (site + alertas)
```
O `start.bat` liga o Radar, e o Radar liga o agendador junto. Ele fica ativo enquanto a janela estiver aberta.

- **Colou um link novo:** o Radar abre o prato na hora e já mostra o nome e o preço (uns 30 s).
- **Horários:** cada prato é coletado na abertura da loja + 10 min e depois de hora em hora até a loja fechar.
  O horário vem do próprio HTML da loja (ex.: abre 17:30 → 17:40, 18:40 … 23:40).
  Enquanto a loja não foi capturada, vale o padrão: qua a dom, 17:40 às 23:40.
- Para desligar o agendador: `AGENDADOR_ATIVO=0` no `.env`.

## Rodar no Windows
1. Instale o Python 3.11+ (marque "Add to PATH").
2. Dê dois cliques em `start.bat`. Na primeira vez ele instala tudo e cria o `.env`.
3. Preencha `CENTRAL_URL` e `CENTRAL_TOKEN` no `.env` e rode o `start.bat` de novo. Ele abre http://localhost:8000.
4. Na 1ª vez (ou quando o login expirar), rode `login.bat`, faça login no iFood e aperte ENTER.

## Usando o site
- **Monitorados:** cole o link de um prato (com `?prato=`) e clique em "Monitorar este prato".
  Se a loja já foi capturada, o mesmo link mostra o cardápio inteiro para escolher.
  Cada item mostra o preço da última captura, o preço "de", o menor preço já visto e um gráfico.
- **Promoções:** todos os itens com desconto nas lojas já capturadas, do maior desconto para o menor.
  Dá para filtrar por loja e monitorar com um clique.
- **Ler capturas:** lê agora os HTMLs novos, sem esperar os 30 s.
- **Sino:** manda uma notificação de teste para a Central.

`GET /api/links` devolve os links dos pratos monitorados, caso queira usar como lista de URLs do agendador.

## Na Central
Os alertas têm os botões "Abrir no iFood" e "Parar de monitorar". O toque é lido por `getUpdates`,
então não use webhook nesse bot.

## Estrutura do código
```
app/
  config.py      -> todas as configurações (.env) num lugar só
  db.py          -> banco SQLite: tabelas e todas as consultas
  html_import.py -> lê os HTMLs novos da pasta e aplica os preços
  parsers.py     -> IDs e nomes a partir dos links do iFood
  alerts.py      -> regras de QUANDO avisar e o TEXTO das notificações
  central.py     -> envio para a Central + leitura dos botões
  monitor.py     -> o "motor": loop que olha a pasta, promoções, monitorar por link
  main.py        -> servidor web e rotas /api/...
  static/
    index.html   -> estrutura do site
    style.css    -> visual (cores em :root)
    app.js       -> lógica do site
tools/
  ler_html.py    -> extrai loja, prato aberto e cardápio de um HTML do iFood
  agendador.py, preco_prato.py -> seus (captura dos HTMLs)
```
Para mudar quando chega alerta ou o texto da mensagem, edite `app/alerts.py`.
Se o iFood mudar o layout da página, ajuste `tools/ler_html.py`.

## Variáveis (.env)
| Variável | Para quê |
|---|---|
| `HTML_DIR` | Pasta dos HTMLs (padrão `tools/htmls`) |
| `SCAN_INTERVAL_SEC` | De quantos em quantos segundos olhar a pasta (padrão 30) |
| `CENTRAL_URL`, `CENTRAL_TOKEN` | Sua Central de Notificações |
| `APP_PASSWORD` | Senha do site (opcional) |
