/* ==========================================================================
   app.js — Lógica do site do iFood Radar (JavaScript puro, sem framework)

   Partes:
     1. Utilitários (formatação, chamadas à API, avisos)
     2. Abas (Monitorados / Cupons)
     3. Status no topo
     4. Adicionar item (link de prato -> monitorar direto | link de loja -> escolher item -> monitorar)
     5. Lista de itens monitorados (+ gráfico, alvo, remover)
     6. Promoções (itens com desconto nas lojas capturadas)
     7. Botões do topo e inicialização
   ========================================================================== */


/* ---------- 1. Utilitários ---------- */

// Atalho para document.querySelector
const $ = (seletor) => document.querySelector(seletor);

// 32.9 -> "R$ 32,90"
const brl = (v) => v == null ? '—' : v.toLocaleString('pt-BR', { style: 'currency', currency: 'BRL' });

// Escapa HTML para não quebrar a página com nomes estranhos (ex.: "<b>")
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) =>
  ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

// Timestamp (segundos) -> "há 5 min"
function ago(ts) {
  if (!ts) return 'nunca';
  const min = Math.round((Date.now() / 1000 - ts) / 60);
  if (min < 1) return 'agora';
  if (min < 60) return `há ${min} min`;
  return `há ${Math.round(min / 60)} h`;
}

// Converte "25,50" ou "25.50" em número (NaN se vazio)
const parseMoney = (texto) => parseFloat(String(texto).replace(',', '.'));

// Aviso flutuante no rodapé. erro=true deixa vermelho.
let toastTimer;
function toast(msg, erro = false) {
  const t = $('#toast');
  t.textContent = msg;
  t.className = 'toast show' + (erro ? ' err' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.className = 'toast'), 3200);
}

// Chama o backend. Em erro, lança Error com a mensagem que o servidor mandou.
async function api(caminho, opcoes = {}) {
  const r = await fetch(caminho, { headers: { 'content-type': 'application/json' }, ...opcoes });
  const dados = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(dados.detail || `Erro ${r.status}`);
  return dados;
}

// Liga/desliga o estado "carregando" de um botão
function busy(botao, ligado) {
  botao.disabled = ligado;
  botao.setAttribute('aria-busy', ligado);
}


/* ---------- 2. Abas ---------- */

const ABAS = [
  { aba: '#tab-w', painel: '#panel-w' },  // 0 = Monitorados
  { aba: '#tab-c', painel: '#panel-c' },  // 1 = Promoções
];

function selectTab(indice) {
  ABAS.forEach(({ aba, painel }, i) => {
    $(aba).setAttribute('aria-selected', i === indice);
    $(painel).hidden = i !== indice;
  });
  history.replaceState(null, '', indice ? '#promocoes' : '#');  // permite abrir direto em /#promocoes
  if (indice === 1) loadPromos();  // recarrega as promoções sempre que abre a aba
}

ABAS.forEach(({ aba }, i) => $(aba).addEventListener('click', () => selectTab(i)));

// Setas do teclado trocam de aba
$('[role=tablist]').addEventListener('keydown', (e) => {
  if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
  const proxima = $('#tab-w').getAttribute('aria-selected') === 'true' ? 1 : 0;
  selectTab(proxima);
  $(ABAS[proxima].aba).focus();
});


/* ---------- 3. Status no topo ---------- */

async function loadStatus() {
  try {
    const s = await api('/api/status');

    $('#testBtn').hidden = !s.central;  // sino só aparece se a Central estiver configurada

    // Faixa de aviso enquanto nenhum HTML do agendador foi lido
    $('#emptyBanner').hidden = !!s.last_html;
    $('#htmlDir').textContent = s.html_dir;

    // Bolinha: verde (ok), vermelha (erro), laranja piscando (lendo)
    $('#dot').className = 'dot' + (s.running ? ' busy' : s.last_error ? ' err' : '');
    if (s.running) {
      $('#statusText').textContent = 'Lendo capturas…';
    } else if (s.last_error) {
      $('#statusText').textContent = 'Erro: ' + s.last_error.slice(0, 80);
    } else if (s.last_html) {
      $('#statusText').innerHTML = `<span class="label">Última captura</span> ${ago(s.last_html.ts)}`;
      $('#statusText').title = s.last_html.result;  // passar o mouse mostra o resumo
    } else {
      $('#statusText').textContent = 'Aguardando a 1ª captura';
    }

    // Registro de atividade (rodapé)
    $('#logs').innerHTML = s.logs.length
      ? s.logs.map((l) => `<li class="${l.level}">${new Date(l.ts * 1000).toLocaleString('pt-BR')} · ${esc(l.msg)}</li>`).join('')
      : '<li>Nada por enquanto.</li>';
  } catch {
    $('#statusText').textContent = 'Servidor fora do ar';
    $('#dot').className = 'dot err';
  }
}


/* ---------- 4. Adicionar item ---------- */

let lojaAtual = null;  // resposta de /api/store da última busca

// Passo 1: colar o link e buscar os itens
$('#storeForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const link = $('#storeUrl').value.trim();
  const erro = $('#storeErr');
  erro.hidden = true;

  // Validação rápida: o link precisa ter o código da loja
  if (!/[0-9a-f]{8}-[0-9a-f]{4}-/i.test(link)) {
    erro.textContent = 'Cole o link completo da loja (ele termina com um código tipo 87082110-1c18-…).';
    erro.hidden = false;
    $('#storeUrl').focus();
    return;
  }

  const botao = $('#storeBtn');
  const pratoId = (link.match(/[?&]prato=([0-9a-f-]{36})/i) || [])[1];
  $('#linkForm').hidden = true;
  busy(botao, true);
  botao.lastChild.textContent = 'Buscando…';
  try {
    lojaAtual = await api('/api/store?url=' + encodeURIComponent(link));
    lojaAtual.url = link;
    renderStoreItems(pratoId);
  } catch (err) {
    // Sem API e sem captura da loja: se o link é de um prato, dá para monitorar direto
    if (pratoId) {
      $('#pickForm').hidden = true;
      $('#linkInfo').textContent = 'Essa loja ainda não foi capturada. Ao monitorar, o Radar abre o prato no iFood e pega o nome e o preço (leva uns 30 s).';
      $('#linkForm').hidden = false;
    } else {
      erro.textContent = err.message;
      erro.hidden = false;
    }
  } finally {
    busy(botao, false);
    botao.lastChild.textContent = 'Buscar itens';
  }
});

// Mostra os itens da loja como opções para escolher (já marca o prato do link, se houver)
function renderStoreItems(pratoId) {
  const { merchant_name, open, items, captured_at } = lojaAtual;
  const situacao = open === false ? ' · fechada na captura' : '';
  const origem = `${items.length} item(ns) da captura de ${ago(captured_at)}`;
  $('#storeInfo').textContent = `${merchant_name}${situacao} · ${origem}`;

  const marcado = Math.max(0, items.findIndex((it) => String(it.id) === pratoId));
  $('#items').innerHTML = items.length
    ? items.map((it, i) => `
        <label class="pick">
          <input type="radio" name="item" value="${i}" ${i === marcado ? 'checked' : ''}>
          <span class="name">${esc(it.name)}</span>
          ${it.original_price ? `<span class="badge deal">-${Math.round((1 - it.price / it.original_price) * 100)}%</span>` : ''}
          <span class="price-tag">${brl(it.price)}</span>
        </label>`).join('')
    : `<p class="empty" style="padding:16px">Você ainda não pediu nada nessa loja, então a API não mostra preços dela.
       Faça um pedido lá uma vez e tente de novo.</p>`;

  $('#pickForm').hidden = false;
  $('#addBtn').hidden = !items.length;
  document.querySelector('input[name=item]:checked')?.scrollIntoView({ block: 'nearest' });
}

// Atalho: monitorar o prato do link direto (sem escolher na lista)
$('#linkForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const alvo = parseMoney($('#linkTarget').value);
  const botao = $('#linkBtn');
  busy(botao, true);
  botao.textContent = 'Buscando o produto…';
  try {
    const r = await api('/api/watches/from-link', {
      method: 'POST',
      body: JSON.stringify({ url: $('#storeUrl').value.trim(), target_price: isNaN(alvo) ? null : alvo }),
    });
    if (r.price != null) toast(`${r.item_name}: ${brl(r.price)}`);
    else if (r.aviso) toast('Prato adicionado, mas não consegui ler o preço: ' + r.aviso, true);
    else toast('Prato adicionado. O preço aparece na próxima captura.');
    $('#linkForm').hidden = true;
    $('#storeUrl').value = '';
    $('#linkTarget').value = '';
    loadWatches();
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(botao, false);
    botao.textContent = 'Monitorar este prato';
  }
});

// Passo 2: escolher o item, definir alvo (opcional) e salvar
$('#pickForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const escolhido = document.querySelector('input[name=item]:checked');
  if (!escolhido) return toast('Escolha um item', true);

  const item = lojaAtual.items[+escolhido.value];
  const alvo = parseMoney($('#target').value);
  const botao = $('#addBtn');
  busy(botao, true);
  try {
    await api('/api/watches', {
      method: 'POST',
      body: JSON.stringify({
        merchant_id: lojaAtual.merchant_id,
        merchant_name: lojaAtual.merchant_name,
        merchant_url: lojaAtual.url,
        item_id: String(item.id),
        item_name: item.name,
        price: item.price,
        target_price: isNaN(alvo) ? null : alvo,
      }),
    });
    toast(`Monitorando ${item.name}`);
    // limpa o formulário
    $('#pickForm').hidden = true;
    $('#storeUrl').value = '';
    $('#target').value = '';
    loadWatches();
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(botao, false);
  }
});


/* ---------- 5. Itens monitorados ---------- */

// Mini gráfico (SVG) com o histórico de preços
function sparkline(historico) {
  const precos = historico.map((h) => h.price).filter((v) => v != null);
  if (precos.length < 2) {
    return '<span class="spark" style="display:flex;align-items:center">Histórico aparece após 2 capturas</span>';
  }
  const min = Math.min(...precos), max = Math.max(...precos);
  const largura = 200, altura = 36, faixa = max - min || 1;
  // converte cada preço num ponto x,y (preço maior = mais alto)
  const pontos = precos.map((v, i) => {
    const x = (i / (precos.length - 1)) * largura;
    const y = altura - 4 - ((v - min) / faixa) * (altura - 8);
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
  return `<svg class="spark" viewBox="0 0 ${largura} ${altura}" preserveAspectRatio="none" role="img"
            aria-label="Histórico: mínimo ${brl(min)}, máximo ${brl(max)}">
            <polyline points="${pontos}" fill="none" stroke="var(--primary)" stroke-width="2"
                      vector-effect="non-scaling-stroke" stroke-linejoin="round"/>
          </svg>`;
}

// HTML de um cartão de item monitorado
function watchCard(w) {
  const desconto = w.last_original ? Math.round((1 - w.last_price / w.last_original) * 100) : 0;
  const noAlvo = w.target_price && w.last_price != null && w.last_price <= w.target_price;
  const nome = esc(w.item_name);

  return `
    <article class="card watch" aria-label="${nome}">
      <div>
        <div class="title">${nome}</div>
        <div class="store">${esc(w.merchant_name || '')}</div>
        <div class="badges">
          ${desconto ? `<span class="badge deal">Promoção -${desconto}%</span>` : ''}
          ${noAlvo ? '<span class="badge hot">No seu alvo</span>' : ''}
          ${!w.available ? '<span class="badge off">Indisponível</span>' : ''}
          ${w.target_price ? `<span class="badge">Alvo ${brl(w.target_price)}</span>` : ''}
          ${w.min_price != null ? `<span class="badge">Mínimo ${brl(w.min_price)}</span>` : ''}
        </div>
      </div>
      <div>
        <div class="price">${brl(w.last_price)}</div>
        ${w.last_original ? `<div class="was">${brl(w.last_original)}</div>` : ''}
      </div>
      <div class="meta">
        ${sparkline(w.history)}
        <span>Capturado ${ago(w.last_checked)}</span>
        ${w.next_capture ? `<span title="${esc(horarioTexto(w.hours))}">Próxima coleta ${quando(w.next_capture)}</span>` : ''}
        <span class="actions">
          <button class="btn icon ghost" data-target="${w.id}" data-cur="${w.target_price ?? ''}" aria-label="Definir preço alvo de ${nome}">
            <svg width="18" height="18" aria-hidden="true"><use href="#i-target"/></svg>
          </button>
          <button class="btn icon ghost" data-del="${w.id}" data-name="${nome}" aria-label="Parar de monitorar ${nome}">
            <svg width="18" height="18" aria-hidden="true"><use href="#i-trash"/></svg>
          </button>
        </span>
      </div>
    </article>`;
}

// "qui., 17:40"
function quando(ts) {
  return new Date(ts * 1000).toLocaleString('pt-BR', { weekday: 'short', hour: '2-digit', minute: '2-digit' });
}

// Horário da loja para o tooltip
function horarioTexto(h) {
  if (!h || !Object.keys(h).length) return 'Horário da loja ainda não lido: usando o padrão (qua a dom, 17:40 às 23:40)';
  const nomes = ['seg', 'ter', 'qua', 'qui', 'sex', 'sáb', 'dom'];
  const dias = Object.keys(h).map(Number).sort((a, b) => a - b);
  const [abre, fecha] = h[dias[0]];
  return `Loja abre ${abre}–${fecha} (${dias.map((d) => nomes[d]).join(', ')}). Coleta: abertura + 10 min, depois de hora em hora.`;
}

async function loadWatches() {
  const lista = $('#watchList');
  if (!lista.children.length) lista.innerHTML = '<div class="skeleton"></div><div class="skeleton"></div>';
  try {
    const watches = await api('/api/watches');
    $('#wCount').textContent = watches.length;
    lista.innerHTML = watches.length
      ? watches.map(watchCard).join('')
      : `<div class="empty card">
           <svg width="40" height="40" aria-hidden="true"><use href="#i-radar"/></svg>
           <p><strong>Nenhum item monitorado ainda.</strong><br>Cole o link de uma loja acima para começar.</p>
         </div>`;
  } catch (e) {
    lista.innerHTML = `<div class="empty card">Não consegui carregar: ${esc(e.message)}</div>`;
  }
}

// Cliques nos botões dos cartões (um listener só para a lista toda)
$('#watchList').addEventListener('click', async (e) => {
  const botaoRemover = e.target.closest('[data-del]');
  const botaoAlvo = e.target.closest('[data-target]');

  if (botaoRemover) {
    if (!confirm(`Parar de monitorar "${botaoRemover.dataset.name}"? O histórico de preço será apagado.`)) return;
    await api('/api/watches/' + botaoRemover.dataset.del, { method: 'DELETE' });
    toast('Removido');
    loadWatches();
  }

  if (botaoAlvo) {
    const resposta = prompt('Preço alvo em R$ (deixe vazio para remover):', botaoAlvo.dataset.cur);
    if (resposta === null) return;  // cancelou
    const alvo = parseMoney(resposta);
    await api('/api/watches/' + botaoAlvo.dataset.target, {
      method: 'PATCH',
      body: JSON.stringify({ target_price: isNaN(alvo) ? null : alvo }),
    });
    toast(isNaN(alvo) ? 'Alvo removido' : `Alvo: ${brl(alvo)}`);
    loadWatches();
  }
});


/* ---------- 6. Promoções ---------- */

let promos = [];
let promosCarregadas = false;  // a aba já foi aberta?
let lojaFiltro = 'Todas';

async function loadPromos() {
  promosCarregadas = true;
  const lista = $('#couponList'), botao = $('#cRefresh');
  if (!promos.length) lista.innerHTML = '<div class="skeleton"></div>'.repeat(3);
  busy(botao, true);
  try {
    promos = await api('/api/promos');  // já vem ordenado do maior desconto para o menor
    $('#cCount').textContent = promos.length;
    const maisRecente = Math.max(0, ...promos.map((p) => p.captured_at));
    $('#cUpdated').textContent = promos.length ? `Captura mais recente ${ago(maisRecente)}` : '';
    renderPromos();
  } catch (e) {
    lista.innerHTML = `<div class="empty card" style="grid-column:1/-1">Não consegui carregar: ${esc(e.message)}</div>`;
  } finally {
    busy(botao, false);
  }
}

// HTML de um cartão de promoção
function promoCard(p, i) {
  return `
    <article class="card coupon">
      <div class="value">-${p.discount_pct}%</div>
      <div class="desc">${esc(p.name)}</div>
      <div class="badges"><span class="badge">${esc(p.merchant_name || 'Loja')}</span></div>
      <div class="foot">
        <span><strong style="color:var(--fg)">${brl(p.price)}</strong> <s>${brl(p.original_price)}</s></span>
        ${p.url ? `<a class="code" href="${esc(p.url)}" target="_blank" rel="noopener">Abrir</a>` : ''}
        ${p.watched
          ? '<span class="badge deal">Monitorando</span>'
          : `<button class="code" data-watch="${i}" aria-label="Monitorar ${esc(p.name)}">Monitorar</button>`}
      </div>
    </article>`;
}

function renderPromos() {
  // Filtros: "Todas" + cada loja que tem promoção
  const lojas = ['Todas', ...new Set(promos.map((p) => p.merchant_name || 'Loja'))];
  $('#chips').innerHTML = lojas.map((l) => {
    const qtd = l === 'Todas' ? promos.length : promos.filter((p) => (p.merchant_name || 'Loja') === l).length;
    return `<button class="chip" aria-pressed="${l === lojaFiltro}" data-cat="${esc(l)}">${esc(l)} ${qtd}</button>`;
  }).join('');

  const visiveis = promos.map((p, i) => [p, i]).filter(([p]) => lojaFiltro === 'Todas' || (p.merchant_name || 'Loja') === lojaFiltro);
  $('#couponList').innerHTML = visiveis.length
    ? visiveis.map(([p, i]) => promoCard(p, i)).join('')
    : '<div class="empty card" style="grid-column:1/-1">Nenhuma promoção nas capturas ainda.</div>';
}

$('#chips').addEventListener('click', (e) => {
  const chip = e.target.closest('[data-cat]');
  if (chip) { lojaFiltro = chip.dataset.cat; renderPromos(); }
});

// Botão "Monitorar" no cartão de promoção
$('#couponList').addEventListener('click', async (e) => {
  const botao = e.target.closest('[data-watch]');
  if (!botao) return;
  const p = promos[+botao.dataset.watch];
  busy(botao, true);
  try {
    await api('/api/watches/from-link', { method: 'POST', body: JSON.stringify({ url: p.url }) });
    toast(`Monitorando ${p.name}`);
    p.watched = true;
    renderPromos();
    loadWatches();
  } catch (err) {
    toast(err.message, true);
    busy(botao, false);
  }
});

$('#cRefresh').addEventListener('click', () => loadPromos());


/* ---------- 7. Botões do topo e inicialização ---------- */

// "Ler capturas": lê agora os HTMLs novos da pasta (sem esperar o próximo ciclo)
$('#checkBtn').addEventListener('click', async (e) => {
  const botao = e.currentTarget;
  busy(botao, true);
  $('#dot').className = 'dot busy';
  $('#statusText').textContent = 'Lendo capturas…';
  try {
    const s = await api('/api/check', { method: 'POST' });
    if (s.last_error) toast('Erro: ' + s.last_error, true);
    else toast('Capturas lidas');
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(botao, false);
    loadStatus();
    loadWatches();
    if (promosCarregadas) loadPromos();
  }
});

// Sino: manda uma notificação de teste para a Central
$('#testBtn').addEventListener('click', async () => {
  try {
    await api('/api/test-notification', { method: 'POST' });
    toast('Notificação enviada');
  } catch (e) {
    toast(e.message, true);
  }
});

// Ao abrir a página
if (location.hash === '#promocoes') selectTab(1);
loadStatus();
loadWatches();
api('/api/promos').then((p) => ($('#cCount').textContent = p.length)).catch(() => {});  // número na aba

// Atualiza sozinho a cada 1 min (a lista só se a aba do navegador estiver visível)
setInterval(() => {
  loadStatus();
  if (!document.hidden) loadWatches();
}, 60000);
