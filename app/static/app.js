/* ==========================================================================
   app.js — Lógica do site do iFood Radar (JavaScript puro, sem framework)

   Partes:
     1. Utilitários (formatação, chamadas à API, avisos)
     2. Abas (Monitorados / Cupons)
     3. Status no topo
     4. Adicionar item (buscar loja -> escolher item -> monitorar)
     5. Lista de itens monitorados (+ gráfico, alvo, remover)
     6. Cupons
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
  { aba: '#tab-c', painel: '#panel-c' },  // 1 = Cupons
];

function selectTab(indice) {
  ABAS.forEach(({ aba, painel }, i) => {
    $(aba).setAttribute('aria-selected', i === indice);
    $(painel).hidden = i !== indice;
  });
  history.replaceState(null, '', indice ? '#cupons' : '#');  // permite abrir direto em /#cupons
  if (indice === 1 && !cuponsCarregados) loadCoupons();       // cupons só carregam na 1ª vez que abre a aba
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

    $('#demoBanner').hidden = !s.demo;
    $('#testBtn').hidden = !s.central;  // sino só aparece se a Central estiver configurada

    // Bolinha: verde (ok), vermelha (erro), laranja piscando (checando)
    $('#dot').className = 'dot' + (s.running ? ' busy' : s.last_error ? ' err' : '');
    if (s.running) {
      $('#statusText').textContent = 'Checando…';
    } else if (s.last_error) {
      $('#statusText').textContent = 'Erro: ' + s.last_error.slice(0, 80);
    } else {
      $('#statusText').innerHTML = `<span class="label">Última checagem</span> ${ago(s.last_run)} · a cada ${s.interval_min} min`;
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
  busy(botao, true);
  botao.lastChild.textContent = 'Buscando…';
  try {
    lojaAtual = await api('/api/store?url=' + encodeURIComponent(link));
    lojaAtual.url = link;
    renderStoreItems();
  } catch (err) {
    erro.textContent = err.message;
    erro.hidden = false;
  } finally {
    busy(botao, false);
    botao.lastChild.textContent = 'Buscar itens';
  }
});

// Mostra os itens da loja como opções para escolher
function renderStoreItems() {
  const { merchant_name, open, items } = lojaAtual;
  const situacao = open === false ? ' · fechada agora' : open ? ' · aberta' : '';
  $('#storeInfo').textContent = `${merchant_name}${situacao} · ${items.length} item(ns) que você já pediu`;

  $('#items').innerHTML = items.length
    ? items.map((it, i) => `
        <label class="pick">
          <input type="radio" name="item" value="${i}" ${i === 0 ? 'checked' : ''}>
          <span class="name">${esc(it.name)}</span>
          ${it.original_price ? `<span class="badge deal">-${Math.round((1 - it.price / it.original_price) * 100)}%</span>` : ''}
          <span class="price-tag">${brl(it.price)}</span>
        </label>`).join('')
    : `<p class="empty" style="padding:16px">Você ainda não pediu nada nessa loja, então a API não mostra preços dela.
       Faça um pedido lá uma vez e tente de novo.</p>`;

  $('#pickForm').hidden = false;
  $('#addBtn').hidden = !items.length;
}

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
    return '<span class="spark" style="display:flex;align-items:center">Histórico aparece após 2 checagens</span>';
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
        <span>Checado ${ago(w.last_checked)}</span>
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


/* ---------- 6. Cupons ---------- */

let cupons = [];
let cuponsCarregados = false;
let categoriaAtual = 'Todos';

async function loadCoupons(forcar = false) {
  cuponsCarregados = true;
  const lista = $('#couponList'), botao = $('#cRefresh');
  if (!cupons.length) lista.innerHTML = '<div class="skeleton"></div>'.repeat(3);
  busy(botao, true);
  try {
    const r = await api('/api/coupons' + (forcar ? '?refresh=1' : ''));
    // Ordem: primeiro os que têm vencimento, depois os de maior valor
    cupons = r.coupons.sort((a, b) =>
      (a.expires_at ? 0 : 1) - (b.expires_at ? 0 : 1) || b.worth - a.worth);
    $('#cUpdated').textContent = `Atualizado ${ago(r.ts)}`;
    $('#cCount').textContent = cupons.length;
    renderCoupons();
  } catch (e) {
    lista.innerHTML = `<div class="empty card" style="grid-column:1/-1">Não consegui buscar cupons: ${esc(e.message)}</div>`;
  } finally {
    busy(botao, false);
  }
}

// HTML de um cartão de cupom
function couponCard(c) {
  const vence = c.expires_at ? new Date(c.expires_at) : null;
  const venceLogo = vence && vence - Date.now() < 3 * 864e5;  // menos de 3 dias
  return `
    <article class="card coupon ${c.club ? 'club' : ''}">
      <div class="value">${esc(c.label)}</div>
      <div class="desc">${esc(c.description)}</div>
      <div class="badges">
        <span class="badge">${esc(c.category)}</span>
        ${c.club ? '<span class="badge">Clube</span>' : ''}
        ${venceLogo ? '<span class="badge hot">Vence logo</span>' : ''}
      </div>
      ${c.terms.length ? `<details><summary>Regras</summary><ul>${c.terms.map((t) => `<li>${esc(t)}</li>`).join('')}</ul></details>` : ''}
      <div class="foot">
        <span>${vence ? 'Vence ' + vence.toLocaleDateString('pt-BR', { day: '2-digit', month: 'short' }) : 'Sem prazo fixo'}</span>
        ${c.code ? `<button class="code" data-code="${esc(c.code)}" aria-label="Copiar código ${esc(c.code)}">${esc(c.code)}</button>` : ''}
      </div>
    </article>`;
}

function renderCoupons() {
  // Filtros: "Todos" + cada categoria que apareceu
  const categorias = ['Todos', ...new Set(cupons.map((c) => c.category))];
  $('#chips').innerHTML = categorias.map((cat) => {
    const qtd = cat === 'Todos' ? cupons.length : cupons.filter((c) => c.category === cat).length;
    return `<button class="chip" aria-pressed="${cat === categoriaAtual}" data-cat="${esc(cat)}">${esc(cat)} ${qtd}</button>`;
  }).join('');

  const visiveis = cupons.filter((c) => categoriaAtual === 'Todos' || c.category === categoriaAtual);
  $('#couponList').innerHTML = visiveis.length
    ? visiveis.map(couponCard).join('')
    : '<div class="empty card" style="grid-column:1/-1">Nenhum cupom nessa categoria.</div>';
}

$('#chips').addEventListener('click', (e) => {
  const chip = e.target.closest('[data-cat]');
  if (chip) { categoriaAtual = chip.dataset.cat; renderCoupons(); }
});

// Clicar no código copia
$('#couponList').addEventListener('click', (e) => {
  const botao = e.target.closest('[data-code]');
  if (botao) navigator.clipboard.writeText(botao.dataset.code).then(() => toast('Código copiado'));
});

$('#cRefresh').addEventListener('click', () => loadCoupons(true));


/* ---------- 7. Botões do topo e inicialização ---------- */

// "Checar agora": roda uma checagem completa no servidor
$('#checkBtn').addEventListener('click', async (e) => {
  const botao = e.currentTarget;
  busy(botao, true);
  $('#dot').className = 'dot busy';
  $('#statusText').textContent = 'Checando…';
  try {
    const s = await api('/api/check', { method: 'POST' });
    if (s.last_error) toast('Checagem com erro: ' + s.last_error, true);
    else toast('Checagem concluída');
  } catch (err) {
    toast(err.message, true);
  } finally {
    busy(botao, false);
    loadStatus();
    loadWatches();
    if (cuponsCarregados) loadCoupons();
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
if (location.hash === '#cupons') selectTab(1);
loadStatus();
loadWatches();

// Atualiza sozinho a cada 1 min (a lista só se a aba do navegador estiver visível)
setInterval(() => {
  loadStatus();
  if (!document.hidden) loadWatches();
}, 60000);
