'use strict';
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
let state = null;
let lastCommands = null;

const FREE_GPUS = [
  {
    name: 'Google Colab', badge: 'GPU T4 · 16 GB', url: 'https://colab.research.google.com',
    limits: 'Бесплатный тариф: GPU T4, сессии ограничены по времени (обычно до ~12 ч) и могут прерываться. Нужен Google-аккаунт. Майнинг может запрещаться условиями провайдера: сессия способна завершиться принудительно.',
    steps: ['Runtime → Change runtime type → GPU (T4).', 'Ячейка 1: !nvidia-smi — проверить GPU.', 'Ячейка 2: готовая ячейка из вкладки «Майнер и команды» (блок Colab) — скачает репозиторий, запустит агента и майнер в фоне.', 'Ячейка 3: туннель (cloudflared, команда ниже) — полученный URL вставить в «GPU-серверы».'],
  },
  {
    name: 'Kaggle Notebooks', badge: 'GPU P100 / T4×2', url: 'https://www.kaggle.com/code',
    limits: 'Бесплатный тариф: до ~30 GPU-часов в неделю суммарно, сессии до ~9–12 ч. Нужен аккаунт Kaggle и подтверждение телефона.',
    steps: ['New Notebook → Settings → Accelerator: GPU P100 или T4×2.', 'Проверьте !nvidia-smi.', 'Вставьте готовую ячейку из вкладки «Майнер и команды»; путь /content/ff замените на /kaggle/working/ff.', 'Сессия завершается по таймеру — баланс пула сохраняйте на кошелёк заранее.'],
  },
  {
    name: 'Lightning AI', badge: 'Free кредиты', url: 'https://lightning.ai',
    limits: 'Стартовый бесплатный баланс/часы студии; объём зависит от тарифа на момент регистрации — проверяйте на сайте.',
    steps: ['Создайте Studio с GPU.', 'В терминале запустите майнер и агента.', 'Пробросьте порт агента туннелем, URL — в панель.'],
  },
  {
    name: 'Hugging Face Spaces', badge: 'малые GPU', url: 'https://huggingface.co/spaces',
    limits: 'Бесплатные Spaces дают ограниченные CPU/GPU-ресурсы; для майнинга подходит слабо (память/время режут сон). Годится для проверки агента.',
    steps: ['Создайте свой Space.', 'Запустите агента как часть приложения Space.', 'Уточните публичный URL Space и используйте его как Agent URL.'],
  },
];

const TUNNEL_CMD = `# Вариант A: Cloudflare Tunnel (без аккаунта, выдаёт временный https URL)
curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared
cloudflared tunnel --url http://localhost:8765

# Вариант B: ngrok (нужен бесплатный аккаунт и NGROK_AUTHTOKEN)
pip -q install pyngrok
python3 -c "from pyngrok import ngrok; print(ngrok.connect(8765, authtoken='ВАШ_ТОКЕН'))"`;

function toast(text, type = '') {
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.textContent = text;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), 5500);
}

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}
const fmt = (n, d = 4) => Number(n || 0).toLocaleString('ru-RU', { minimumFractionDigits: d, maximumFractionDigits: d });
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const uptime = s => { s |= 0; const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60); return h ? `${h}ч ${m}м` : `${m}м`; };

/* ---------- вкладки ---------- */
$$('.tab').forEach(btn => btn.addEventListener('click', () => {
  $$('.tab').forEach(b => b.classList.toggle('active', b === btn));
  $$('.view').forEach(v => v.classList.toggle('hidden', v.id !== 'tab-' + btn.dataset.tab));
}));
function gotoTab(name) { document.querySelector(`.tab[data-tab="${name}"]`)?.click(); }
$('#walletChip').addEventListener('click', () => gotoTab('wallet'));
$('#demoBannerX').addEventListener('click', () => $('#demoBanner').style.display = 'none');

/* ---------- график ---------- */
function drawChart() {
  const cv = $('#chart'); if (!cv || !state) return;
  const ctx = cv.getContext('2d');
  const W = cv.width, H = cv.height, pad = 34;
  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = '#24314d'; ctx.lineWidth = 1;
  for (let i = 0; i <= 4; i++) {
    const y = pad + (H - pad * 2) * i / 4;
    ctx.beginPath(); ctx.moveTo(pad, y); ctx.lineTo(W - pad, y); ctx.stroke();
  }
  const hist = state.history || [];
  if (hist.length < 2) {
    ctx.fillStyle = '#93a4c3'; ctx.font = '15px system-ui';
    ctx.fillText('Запустите майнинг на любом сервере — график появится здесь.', pad + 8, H / 2);
    return;
  }
  const maxH = Math.max(...hist.map(h => h.hashrate), 1) * 1.15;
  const maxB = Math.max(...hist.map(h => h.balance), 0.01) * 1.15;
  const plot = (key, max, color, fill) => {
    ctx.beginPath();
    hist.forEach((h, i) => {
      const x = pad + (W - pad * 2) * i / (hist.length - 1);
      const y = H - pad - (h[key] / max) * (H - pad * 2);
      i ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
    });
    ctx.strokeStyle = color; ctx.lineWidth = 2.5; ctx.stroke();
    if (fill) {
      ctx.lineTo(pad + (W - pad * 2), H - pad); ctx.lineTo(pad, H - pad); ctx.closePath();
      ctx.fillStyle = fill; ctx.fill();
    }
  };
  plot('hashrate', maxH, '#59b7ff', 'rgba(89,183,255,.10)');
  plot('balance', maxB, '#2fd68f');
  ctx.fillStyle = '#93a4c3'; ctx.font = '12px system-ui';
  ctx.fillText(Math.round(maxH) + ' MH/s', 2, pad);
  ctx.fillText('0', 2, H - pad + 14);
}

/* ---------- рендер серверов ---------- */
function serverCard(s) {
  const st = s.mining ? ['mining', s.kind === 'demo' ? 'ДЕМО · mining' : 'MINING']
    : s.status === 'error' ? ['error', 'ошибка связи']
    : s.connected ? ['idle', 'подключён']
    : ['idle', s.kind === 'demo' ? 'демо · не подключён' : 'не подключён'];
  const tempPct = Math.min(100, s.temp);
  const hashPct = s.nominalHashrate ? Math.min(100, 100 * s.hashrate / s.nominalHashrate) : 0;
  return `<article class="card server-card">
    <div class="server-top">
      <div><div class="server-name">${esc(s.name)}</div><div class="server-provider">${esc(s.provider)} · ${s.kind === 'demo' ? '<span class="tag tag-demo">DEMO</span>' : '<span class="tag tag-real">АГЕНТ</span>'}</div></div>
      <span class="pill pill-${st[0]}">${st[1]}</span>
    </div>
    <div class="kv"><span>GPU</span><b>${esc(s.gpu)}</b></div>
    ${s.kind === 'agent' ? `<div class="kv"><span>Agent URL</span><b>${esc(s.agentUrl)}${s.hasToken ? ' · 🔒 токен' : ''}</b></div>` : ''}
    <div class="kv"><span>Хешрейт</span><b>${fmt(s.hashrate, 0)} / ${fmt(s.nominalHashrate, 0)} MH/s</b></div>
    <div class="meter"><div style="width:${hashPct}%"></div></div>
    <div class="kv"><span>Температура</span><b>${s.temp} °C</b></div>
    <div class="meter ${s.temp > 78 ? 'hot' : ''}"><div style="width:${tempPct}%"></div></div>
    <div class="kv"><span>Мощность / вентилятор</span><b>${s.power} W · ${s.fan}%</b></div>
    <div class="kv"><span>Шаров принято / отклонено</span><b>${s.sharesAccepted} / ${s.sharesRejected}</b></div>
    <div class="kv"><span>Начислено с сервера</span><b>${fmt(s.earnedGram)} GRAM${s.balanceConfirmed ? ' (подтверждено пулом)' : ''}</b></div>
    ${s.mining ? `<div class="kv"><span>Время работы</span><b>${uptime(s.uptimeSec)}</b></div>` : ''}
    ${s.error ? `<div class="err">⚠ ${esc(s.error)}</div>` : ''}
    <div class="server-actions">
      ${!s.connected
        ? `<button class="btn" data-act="connect" data-id="${s.id}" type="button">🔌 Подключить</button>`
        : `<button class="btn" data-act="disconnect" data-id="${s.id}" type="button">Отключить</button>`}
      ${s.kind === 'agent' ? `<button class="btn" data-act="ping" data-id="${s.id}" type="button">📡 Проверить агента</button>` : ''}
      ${s.mining
        ? `<button class="btn btn-danger" data-act="stop" data-id="${s.id}" type="button">■ Стоп майнинг</button>`
        : `<button class="btn btn-primary" data-act="start" data-id="${s.id}" type="button">▶ Старт майнинг</button>`}
      <button class="btn btn-danger" data-act="delete" data-id="${s.id}" type="button">🗑</button>
    </div>
  </article>`;
}

async function serverAction(act, id) {
  try {
    if (act === 'delete') {
      if (!confirm('Удалить сервер из панели? (на самом GPU ничего не произойдёт)')) return;
      state = (await api(`/api/servers/${id}`, { method: 'DELETE' })).state;
    } else {
      state = (await api(`/api/servers/${id}/${act}`, { method: 'POST' })).state;
      toast(act === 'start' ? 'Майнинг запущен' : act === 'connect' || act === 'ping' ? 'Сервер подключён' : 'Выполнено', 'ok');
    }
    render();
  } catch (e) { toast(e.message, 'bad'); await refresh(); }
}
$('#serversGrid').addEventListener('click', e => {
  const btn = e.target.closest('[data-act]');
  if (btn) serverAction(btn.dataset.act, btn.dataset.id);
});

$('#addServerForm').addEventListener('submit', async e => {
  e.preventDefault();
  try {
    const body = {
      name: $('#srvName').value.trim(), provider: $('#srvProvider').value,
      gpu: $('#srvGpu').value.trim(), hashrate: Number($('#srvHashrate').value || 100),
      agentUrl: $('#srvUrl').value.trim(), token: $('#srvToken').value.trim(),
    };
    if (/seed|mnemonic|пароль|password/i.test(body.agentUrl + body.token + body.name))
      return toast('В панель нельзя вводить пароли и seed-фразы — только URL агента и его токен.', 'bad');
    state = (await api('/api/servers', { method: 'POST', body: JSON.stringify(body) })).state;
    e.target.reset(); $('#srvHashrate').value = 100;
    toast('Сервер добавлен', 'ok'); render();
  } catch (err) { toast(err.message, 'bad'); }
});

/* ---------- бесплатные GPU ---------- */
function renderFree() {
  $('#freeGrid').innerHTML = FREE_GPUS.map(g => `<article class="card server-card free-card">
    <div class="server-top"><div><div class="server-name">${esc(g.name)}</div><div class="server-provider">${esc(g.badge)}</div></div>
    <a class="btn" href="${g.url}" target="_blank" rel="noopener">Открыть ↗</a></div>
    <p class="limits">${esc(g.limits)}</p>
    <ol class="steps">${g.steps.map(s => `<li>${esc(s)}</li>`).join('')}</ol>
  </article>`).join('');
  $('#tunnelCmd').textContent = TUNNEL_CMD;
}

/* ---------- команды майнера ---------- */
async function loadCommands() {
  const params = new URLSearchParams({
    pool: $('#poolSelect').value || 'etc-2miners',
    wallet: $('#cmdWallet').value.trim()
      || document.querySelector('#walletInput').value.trim()
      || (state ? state.walletAddress : ''),
    host: $('#poolHost').value.trim(),
    template: $('#cmdTemplate').value.trim(),
    poolUser: $('#poolUser')?.value.trim() || '',
    worker: $('#workerName')?.value.trim() || 'rig1',
  });
  try {
    const data = await api('/api/miner-command?' + params);
    lastCommands = data.commands;
    $('#cmdLinux').textContent = data.commands.linux;
    $('#cmdColab').textContent = data.commands.colab;
    $('#cmdWin').textContent = data.commands.windows;
    const setupEl = $('#cmdSetup');
    if (setupEl) setupEl.textContent = data.commands.setup || data.commands.linux;
    const q = params.toString();
    $('#dlSh').href = '/api/miner-command?format=sh&' + q;
    $('#dlBat').href = '/api/miner-command?format=bat&' + q;
    updateAgentCmd();
  } catch (e) { toast(e.message, 'bad'); }
}
function updateAgentCmd() {
  const selPool = $('#poolSelect').value || '';
  const directPool = ['etc-2miners', 'ethw-2miners', 'rvn-2miners'].includes(selPool);
  const wIn = $('#cmdWallet').value.trim() || (state && state.walletAddress) || '';
  const w = directPool && wIn && !/^(UQ|EQ)/.test(wIn) ? wIn : (wIn || '<ВАШ_АДРЕС>');
  const pu = directPool ? w : ($('#poolUser')?.value.trim() || '<USERNAME_ИЗ_БОТА>');
  const wk = $('#workerName')?.value.trim() || 'rig1';
  const cmd = lastCommands ? lastCommands.linux.split('\n').filter(Boolean).pop() : '';
  $('#agentCmd').textContent =
`# Вариант 1 — одной командой на GPU (скачивает lolMiner, запускает агент и майнер):
POOL_USER="${pu}" WORKER="${wk}" WALLET="${w}" AGENT_TOKEN="ПРИДУМАЙТЕ_СЕКРЕТ" bash agent/setup-and-mine.sh

# Вариант 2 — вручную, Python 3:
# ${cmd || ''}
python3 agent/miner-agent.py --port 8765 --token "ПРИДУМАЙТЕ_СЕКРЕТ" --wallet "${w}" \\
  --pool-user "${pu}" --worker "${wk}" --nominal-mhs 120 \\
  --miner-cmd "${cmd || './lolMiner --algo ETCHASH --pool etc.2miners.com:1010 --user {poolUser}.{worker} --pass x'}"

# После запуска пробросьте порт 8765 туннелем (cloudflared/ngrok) и вставьте URL + токен во вкладку «GPU-серверы».`;
}
function renderPools() {
  if (!state) return;
  const sel = $('#poolSelect');
  if (!sel.options.length) {
    sel.innerHTML = state.pools.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('');
    sel.value = 'etc-2miners';
  }
  const cur = state.pools.find(p => p.id === sel.value);
  if (cur) $('#poolNote').textContent = cur.note;
  const isInf = sel.value.startsWith('inf-');
  const isDirect = sel.value.includes('2miners');
  $('#cmdWallet').placeholder = isDirect ? '0x… / R… — адрес монеты пула (не TON)' : 'UQ… (48 символов) — или заполнится из вкладки «Кошелёк»';
  $('#templateWrap').classList.toggle('hidden', sel.value !== 'custom');
  $('#poolHostWrap')?.classList.toggle('hidden', isInf);
  $('#poolUserWrap')?.classList.toggle('hidden', !(isInf || sel.value === 'custom'));
}
['poolSelect', 'poolHost', 'cmdWallet', 'cmdTemplate', 'poolUser', 'workerName'].forEach(id =>
  document.getElementById(id)?.addEventListener('input', () => { renderPools(); loadCommands(); }));

$('#poolStatusBtn').addEventListener('click', async () => {
  $('#poolStatus').textContent = 'проверка…';
  const archived = $('#poolSelect').value === 'gram-pool';
  try {
    const s = await api('/api/pool-status?target=' + (archived ? 'gram-pool' : 'infinityton'));
    $('#poolStatus').textContent = s.reachable
      ? `✅ ${archived ? 'pool.gramcoin.org' : 'infinityton.com'} доступен (HTTP ${s.status})`
      : `⚠ недоступен (${esc(s.error || 'ошибка сети')}) — проверьте интернет/блокировки, панель это не чинит`;
  } catch (e) { $('#poolStatus').textContent = '⚠ ' + e.message; }
});

/* ---------- копирование ---------- */
document.addEventListener('click', async e => {
  const btn = e.target.closest('[data-copy]');
  if (!btn) return;
  const text = document.querySelector(btn.dataset.copy)?.textContent || '';
  try { await navigator.clipboard.writeText(text); toast('Скопировано в буфер обмена', 'ok'); }
  catch (_) { toast('Не удалось скопировать — выделите текст вручную', 'bad'); }
});

/* ---------- кошелёк и вывод ---------- */
$('#saveWalletBtn').addEventListener('click', async () => {
  const msg = $('#walletMsg');
  try {
    const data = await api('/api/wallet', { method: 'POST', body: JSON.stringify({ address: $('#walletInput').value.trim() }) });
    state = data.state;
    msg.className = 'msg ok'; msg.textContent = '✅ Кошелёк сохранён. Теперь его можно использовать для майнинга и вывода.';
    toast('Кошелёк сохранён', 'ok'); render(); loadCommands();
  } catch (e) { msg.className = 'msg bad'; msg.textContent = '⛔ ' + e.message; }
});

$('#withdrawBtn').addEventListener('click', async () => {
  const msg = $('#withdrawMsg');
  try {
    const body = {
      amount: Number($('#withdrawAmount').value),
      source: $('#withdrawSource').value,
      address: $('#withdrawAddress').value.trim() || $('#walletInput').value.trim(),
    };
    const data = await api('/api/withdraw', { method: 'POST', body: JSON.stringify(body) });
    state = data.state;
    msg.className = 'msg ok';
    msg.textContent = body.source === 'demo'
      ? `🧪 Создана демо-заявка ${data.payout.id} — это тест формы, настоящие GRAM не отправляются. Майните через InfinityTON на реальном агенте, чтобы зарабатывать настоящие GRAM.`
      : `✅ Заявка ${data.payout.id} создана (минимума нет). Для InfinityTON фактический вывод баланса пула — в боте @infiniteTON_bot на кошелёк регистрации; статус — в истории ниже и в CSV.`;
    render();
  } catch (e) { msg.className = 'msg bad'; msg.textContent = '⛔ ' + e.message; }
});

/* ---------- синк баланса пула и ончейн-проверка ---------- */
$('#poolSyncBtn')?.addEventListener('click', async () => {
  const msg = $('#syncMsg');
  try {
    const amount = Number($('#poolBalanceInput').value);
    const data = await api('/api/balance-sync', { method: 'POST', body: JSON.stringify({ amount }) });
    state = data.state;
    msg.className = 'msg ok';
    msg.textContent = data.credited > 0
      ? `✅ Зачислено +${fmt(data.credited, 6)} GRAM на реальный баланс (по балансу из бота пула).`
      : 'Снимок баланса сохранён, прироста относительно прошлого нет.';
    render();
  } catch (e) { msg.className = 'msg bad'; msg.textContent = '⛔ ' + e.message; }
});
$('#onchainBtn')?.addEventListener('click', async () => {
  const msg = $('#syncMsg');
  msg.className = 'msg'; msg.textContent = 'Запрашиваю TonAPI…';
  try {
    const addr = $('#walletInput').value.trim() || (state && state.walletAddress) || '';
    const s = await api('/api/onchain-balance?address=' + encodeURIComponent(addr));
    if (!s.reachable) { msg.className = 'msg bad'; msg.textContent = '⚠ TonAPI недоступен: ' + (s.error || 'ошибка сети'); return; }
    msg.className = 'msg ok';
    msg.textContent = `🔍 Ончейн-баланс GRM на кошельке: ${fmt(s.grmBalance, 6)} GRM (jetton EQC4709…mG_O).`;
  } catch (e) { msg.className = 'msg bad'; msg.textContent = '⛔ ' + e.message; }
});

/* ---------- общие действия ---------- */
$('#startAllBtn').addEventListener('click', async () => {
  try { state = (await api('/api/mining/start-all', { method: 'POST' })).state; toast('Майнинг запущен на всех серверах', 'ok'); render(); }
  catch (e) { toast(e.message, 'bad'); }
});
$('#stopAllBtn').addEventListener('click', async () => {
  try { state = (await api('/api/mining/stop-all', { method: 'POST' })).state; render(); }
  catch (e) { toast(e.message, 'bad'); }
});
let priceTimer = null;
$('#priceInput').addEventListener('input', e => {
  clearTimeout(priceTimer);
  priceTimer = setTimeout(async () => {
    try { state = (await api('/api/settings', { method: 'POST', body: JSON.stringify({ priceUsd: Number(e.target.value || 0) }) })).state; render(false); }
    catch (_) {}
  }, 600);
});

/* ---------- рендер ---------- */
function render(updateInputs = true) {
  if (!state) return;
  const b = state.balances;
  const mining = state.servers.filter(s => s.mining);
  $('#serversBadge').textContent = mining.length + '/' + state.servers.length;
  $('#demoAccelLabel').textContent = state.demoAcceleration;
  const snapLabel = $('#poolSnapshotLabel');
  if (snapLabel) snapLabel.textContent = state.poolSnapshot
    ? `${fmt(state.poolSnapshot.amount, 6)} GRAM (${new Date(state.poolSnapshot.ts).toLocaleString('ru-RU')})`
    : '—';
  $('#statBalance').textContent = fmt(b.realAvailable + b.demoAvailable);
  $('#statBalanceSub').textContent = `реальный: ${fmt(b.realAvailable)} · демо: ${fmt(b.demoAvailable)}`;
  $('#statHashrate').innerHTML = `${fmt(state.totalHashrate, 0)} <small>MH/s</small>`;
  $('#statHashrateSub').textContent = `серверов в майнинге: ${mining.length} · подключено: ${state.servers.filter(s => s.connected).length}`;
  const realH = state.servers.filter(s => s.mining && s.kind === 'agent').reduce((a, s) => a + s.hashrate, 0);
  const demoH = state.totalHashrate - realH;
  const perHour = realH * 0.000008 * 3600 + demoH * 0.000008 * state.demoAcceleration * 3600;
  $('#statPerHour').textContent = fmt(perHour, 2) + ' GRAM/ч';
  $('#statUsd').textContent = `≈ $${fmt(perHour * state.priceUsd, 2)}${demoH ? ' (с учётом демо-ускорения)' : ''} · только оценка`;
  $('#statShares').textContent =
    `${state.servers.reduce((a, s) => a + s.sharesAccepted, 0)} / ${state.servers.reduce((a, s) => a + s.sharesRejected, 0)}`;
  $('#statEarned').textContent = `заработано всего: ${fmt(b.totalEarned)} GRAM (реально ${fmt(b.earnedReal)}, демо ${fmt(b.earnedDemo)})`;

  const chip = $('#walletChip');
  chip.textContent = state.walletAddress ? `👛 ${state.walletAddress.slice(0, 6)}…${state.walletAddress.slice(-4)}` : '👛 кошелёк не задан';
  chip.classList.toggle('chip-ok', !!state.walletAddress);

  const hasRealMining = state.servers.some(s => s.kind === 'agent' && s.connected);
  const net = $('#netChip');
  net.textContent = hasRealMining ? '● реальный агент подключён' : '● демо-режим';
  net.classList.toggle('chip-ok', hasRealMining);
  net.classList.toggle('chip-warn', !hasRealMining);

  $('#serversGrid').innerHTML = state.servers.map(serverCard).join('')
    || '<div class="card">Серверов нет. Добавьте свой GPU выше или начните с демо-узлов.</div>';

  $('#events').innerHTML = (state.events || []).map(ev =>
    `<div class="event ${esc(ev.type)}"><span class="dot"></span><time>${new Date(ev.ts).toLocaleTimeString('ru-RU')}</time><span>${esc(ev.text)}</span></div>`).join('')
    || '<div class="muted">Пока пусто.</div>';

  if (updateInputs) {
    if (document.activeElement !== $('#walletInput')) $('#walletInput').value = state.walletAddress || '';
    if (document.activeElement !== $('#withdrawAddress')) $('#withdrawAddress').placeholder =
      state.walletAddress ? `По умолчанию: ${state.walletAddress.slice(0, 8)}…` : 'По умолчанию — сохранённый кошелёк';
    if (document.activeElement !== $('#priceInput')) $('#priceInput').value = state.priceUsd;
    if (document.activeElement !== $('#cmdWallet') && state.walletAddress) $('#cmdWallet').value = state.walletAddress;
  }

  $('#balReal').textContent = fmt(b.realAvailable) + ' GRAM';
  $('#balDemo').textContent = fmt(b.demoAvailable) + ' GRAM';
  $('#balPending').textContent = fmt(b.realWithdrawn + b.demoWithdrawn) + ' GRAM';

  $('#payouts').innerHTML = state.payouts.length ? `<table><thead><tr><th>ID</th><th>Дата</th><th>Сумма</th><th>Адрес</th><th>Тип</th><th>Статус</th></tr></thead><tbody>${
    state.payouts.map(p => `<tr><td>${esc(p.id)}</td><td>${new Date(p.ts).toLocaleString('ru-RU')}</td><td><b>${fmt(p.amount)} GRAM</b></td><td>${esc(p.address)}</td><td><span class="tag ${p.source === 'demo' ? 'tag-demo' : 'tag-real'}">${p.source === 'demo' ? 'DEMO' : 'REAL'}</span></td><td>${esc(p.status)}</td></tr>`).join('')
  }</tbody></table>` : '<div class="muted">Заявок пока нет. Добытые GRAM появятся здесь после вывода.</div>';

  renderPools();
  drawChart();
}

async function refresh() {
  try { state = await api('/api/state'); render(); }
  catch (e) { console.warn(e); }
}

(async function init() {
  renderFree();
  await refresh();
  await loadCommands();
  setInterval(refresh, 2000);
})();
