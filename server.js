'use strict';
/*
 * GRAM Miner Console — backend (zero dependencies, Node >= 18)
 *
 * Что умеет:
 *  - реестр GPU-серверов (демо-узлы + реальные агенты по URL)
 *  - живой «движок» майнинга для демо-узлов и опрос HTTP-агента на реальном GPU
 *  - баланс GRAM отдельно для демо (ускоренный, тестовый) и реального майнинга (x1)
 *  - кошелёк: проверка TON-адреса, заявки на вывод (минимум 10 GRAM, как у пулов),
 *    экспорт CSV для оператора выплат
 *  - генератор команд реального майнера (Gram Mining Pool CLI / lolMiner) для Linux/Windows/Colab
 *
 * Чего НЕ делает (сознательно):
 *  - не хранит seed-фразы, пароли SSH и приватные ключи
 *  - не подключается к чужим серверам по «найденным» паролям — только к вашему агенту по токену
 *  - не обещает доход: демо-баланс — это тестовая цифра, реальный GRAM начисляет только пул/гивер
 */
const http = require('http');
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');

const PORT = process.env.PORT || 3000;
const HOST = '0.0.0.0';
const DATA_DIR = path.join(__dirname, 'data');
const DATA_FILE = path.join(DATA_DIR, 'store.json');
const PUBLIC_DIR = path.join(__dirname, 'public');

const MIN_WITHDRAW = 10;              // GRAM — минимум вывода у Gram Mining Pool
const YIELD_PER_MHS_SEC = 0.000008;   // GRAM за (1 MH/s * 1 c) при реальном майнинге (оценка, x1)
const TICK_MS = 1000;

/* ---------------- хранилище ---------------- */
function seedStore() {
  const demo = (name, provider, gpu, nominal) => ({
    id: crypto.randomUUID(), name, provider, kind: 'demo',
    agentUrl: '', hasToken: false, gpu, nominalHashrate: nominal,
    status: 'idle', connected: false, mining: false,
    hashrate: 0, temp: 0, power: 0, fan: 0,
    sharesAccepted: 0, sharesRejected: 0, earnedGram: 0,
    uptimeSec: 0, lastSeen: null, error: '', lastAgentBalance: null, lastPoll: 0,
  });
  return {
    walletAddress: '',
    priceUsd: 0.03,
    demoAcceleration: 60,            // демо-ускорение, чтобы вывод можно было проверить за пару минут
    yieldPerMHsSec: YIELD_PER_MHS_SEC,
    servers: [
      demo('Demo · Colab T4', 'Google Colab', 'NVIDIA Tesla T4 · 16 GB', 120),
      demo('Demo · Kaggle P100', 'Kaggle', 'NVIDIA Tesla P100 · 16 GB', 150),
      demo('Demo · RTX 4090 (локальный ПК)', 'Мой компьютер', 'NVIDIA RTX 4090 · 24 GB', 620),
    ],
    totals: { earnedDemo: 0, earnedReal: 0 },
    payouts: [],
    events: [],
    history: [],                     // {ts, hashrate, balance}
    seq: 1,
  };
}

let store;
try {
  fs.mkdirSync(DATA_DIR, { recursive: true });
  store = fs.existsSync(DATA_FILE)
    ? { ...seedStore(), ...JSON.parse(fs.readFileSync(DATA_FILE, 'utf8')) }
    : seedStore();
} catch (e) {
  store = seedStore();
}

let saveTimer = null;
function save() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    try {
      fs.mkdirSync(DATA_DIR, { recursive: true });
      const tmp = DATA_FILE + '.tmp';
      fs.writeFileSync(tmp, JSON.stringify(store, null, 2));
      fs.renameSync(tmp, DATA_FILE);
    } catch (e) { console.error('save:', e.message); }
  }, 250);
}

function logEvent(text, type = 'info') {
  store.events.unshift({ ts: Date.now(), text, type });
  store.events = store.events.slice(0, 120);
  save();
}

/* ---------------- валидация TON-адреса ---------------- */
function validateTonAddress(addr) {
  if (!addr || typeof addr !== 'string') return { ok: false, error: 'Введите адрес кошелька' };
  const a = addr.trim();
  // raw-форма: 0:<64 hex>
  if (/^-?\d+:[0-9a-fA-F]{64}$/.test(a)) return { ok: true, address: a, form: 'raw' };
  // friendly base64url: 48 символов (EQ/UQ/Ef/Uf/k…), 36 байт после декодирования
  if (/^[A-Za-z0-9_-]{48}$/.test(a)) {
    try {
      const buf = Buffer.from(a.replace(/-/g, '+').replace(/_/g, '/'), 'base64');
      if (buf.length === 36 && (buf[0] === 0x11 || buf[0] === 0x51)) {
        return { ok: true, address: a, form: 'friendly' };
      }
    } catch (_) { /* fallthrough */ }
  }
  return { ok: false, error: 'Не похож на TON-адрес. Нужен адрес вида UQ…/EQ… (48 символов) из Tonkeeper / MyTonWallet или raw 0:…' };
}

/* ---------------- баланс и выплаты ---------------- */
function payoutSum(source) {
  return store.payouts.filter(p => p.source === source).reduce((s, p) => s + p.amount, 0);
}
function balances() {
  const demoOut = payoutSum('demo'), realOut = payoutSum('real');
  return {
    demoAvailable: Math.max(0, store.totals.earnedDemo - demoOut),
    realAvailable: Math.max(0, store.totals.earnedReal - realOut),
    demoWithdrawn: demoOut, realWithdrawn: realOut,
    earnedDemo: store.totals.earnedDemo, earnedReal: store.totals.earnedReal,
    totalEarned: store.totals.earnedDemo + store.totals.earnedReal,
  };
}
function totalHashrate() {
  return store.servers.filter(s => s.mining).reduce((s, x) => s + (x.hashrate || 0), 0);
}

/* ---------------- агент на реальном GPU ---------------- */
async function agentFetch(server, pathname, method = 'GET', timeoutMs = 3500) {
  const base = (server.agentUrl || '').replace(/\/+$/, '');
  const ctrl = new AbortController();
  const t = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const headers = {};
    if (server.token) headers['Authorization'] = 'Bearer ' + server.token;
    const res = await fetch(base + pathname, { method, headers, signal: ctrl.signal });
    const text = await res.text();
    let json = null; try { json = JSON.parse(text); } catch (_) {}
    if (!res.ok) throw new Error(json?.error || ('HTTP ' + res.status));
    return json || {};
  } finally { clearTimeout(t); }
}

async function pollAgent(server, force = false) {
  const now = Date.now();
  if (!force && now - (server.lastPoll || 0) < 4000) return;
  server.lastPoll = now;
  try {
    const st = await agentFetch(server, '/stats');
    server.connected = true;
    server.error = '';
    server.status = server.mining ? 'mining' : 'idle';
    server.lastSeen = now;
    if (st.gpuName) server.gpu = String(st.gpuName);
    server.hashrate = Number(st.hashrateMHs ?? st.hashrate ?? 0) || 0;
    server.temp = Number(st.tempC ?? st.temp ?? 0) || 0;
    server.power = Number(st.powerW ?? st.power ?? 0) || 0;
    server.fan = Number(st.fanPct ?? st.fan ?? 0) || 0;
    if (Number.isFinite(Number(st.sharesAccepted))) server.sharesAccepted = Number(st.sharesAccepted);
    if (Number.isFinite(Number(st.sharesRejected))) server.sharesRejected = Number(st.sharesRejected);
    // Агент может отдавать баланс пула — тогда начисляем только его прирост (подтверждено пулом).
    // NB: Number(null) === 0, поэтому null/undefined проверяем отдельно, иначе оценка по хешрейту не сработает.
    if (st.balanceGram !== null && st.balanceGram !== undefined && Number.isFinite(Number(st.balanceGram))) {
      const bal = Number(st.balanceGram);
      if (server.lastAgentBalance !== null && bal > server.lastAgentBalance) {
        const delta = bal - server.lastAgentBalance;
        server.earnedGram += delta;
        store.totals.earnedReal += delta;
      }
      server.lastAgentBalance = bal;
      server.balanceConfirmed = true;
    } else if (server.mining) {
      const earned = server.hashrate * store.yieldPerMHsSec * 4; // шаг опроса ~4 c, оценка по хешрейту
      server.earnedGram += earned;
      store.totals.earnedReal += earned;
      server.balanceConfirmed = false;
    }
  } catch (e) {
    server.connected = false;
    server.error = 'Агент недоступен: ' + e.message;
    if (server.mining) server.status = 'error';
    server.hashrate = 0;
  }
}

/* ---------------- движок майнинга (демо + опрос агентов) ---------------- */
let ticking = false;
async function tick() {
  if (ticking) return;
  ticking = true;
  try {
    const needSave = { v: false };
    for (const s of store.servers) {
      if (s.mining) s.uptimeSec += 1;
      if (s.kind === 'demo') {
        if (s.connected && s.mining) {
          const wave = 1 + Math.sin(Date.now() / 9000 + s.nominalHashrate) * 0.05;
          s.hashrate = Math.round(s.nominalHashrate * wave * (0.94 + Math.random() * 0.1));
          const targetTemp = s.gpu.includes('4090') ? 68 : s.gpu.includes('P100') ? 64 : 58;
          s.temp = Math.round((s.temp || targetTemp) * 0.9 + (targetTemp + Math.random() * 4) * 0.1);
          s.power = Math.round(s.hashrate * (s.gpu.includes('4090') ? 0.55 : 0.9));
          s.fan = Math.min(95, 35 + Math.round(s.temp * 0.7));
          const earned = s.hashrate * store.yieldPerMHsSec * store.demoAcceleration * (TICK_MS / 1000);
          s.earnedGram += earned;
          store.totals.earnedDemo += earned;
          if (Math.random() < 0.55) s.sharesAccepted += 1 + Math.floor(Math.random() * 3);
          if (Math.random() < 0.05) s.sharesRejected += 1;
          needSave.v = true;
        } else if (!s.mining) {
          s.hashrate = 0;
        }
      } else if (s.connected || s.mining) {
        await pollAgent(s);
        needSave.v = true;
      }
    }
    store.history.push({
      ts: Date.now(),
      hashrate: Math.round(totalHashrate()),
      balance: +(balances().totalEarned).toFixed(4),
    });
    store.history = store.history.slice(-180);
    if (needSave.v) save();
  } finally { ticking = false; }
}
setInterval(tick, TICK_MS);

/* ---------------- публичное состояние ---------------- */
function publicState() {
  return {
    walletAddress: store.walletAddress,
    priceUsd: store.priceUsd,
    demoAcceleration: store.demoAcceleration,
    minWithdraw: MIN_WITHDRAW,
    balances: balances(),
    totalHashrate: Math.round(totalHashrate()),
    estimatedPerHour: +(totalHashrate() * store.yieldPerMHsSec * 3600 *
      (store.servers.some(s => s.mining && s.kind === 'demo') ? 1 : 1)).toFixed(4),
    servers: store.servers.map(s => ({
      id: s.id, name: s.name, provider: s.provider, kind: s.kind,
      agentUrl: s.kind === 'demo' ? '' : s.agentUrl, hasToken: !!s.token,
      gpu: s.gpu, nominalHashrate: s.nominalHashrate,
      status: s.status, connected: s.connected, mining: s.mining,
      hashrate: Math.round(s.hashrate || 0), temp: Math.round(s.temp || 0),
      power: Math.round(s.power || 0), fan: Math.round(s.fan || 0),
      sharesAccepted: s.sharesAccepted | 0, sharesRejected: s.sharesRejected | 0,
      earnedGram: +((s.earnedGram || 0)).toFixed(4),
      uptimeSec: s.uptimeSec | 0, lastSeen: s.lastSeen, error: s.error || '',
      balanceConfirmed: !!s.balanceConfirmed,
    })),
    payouts: store.payouts.slice(0, 50),
    events: store.events.slice(0, 40),
    history: store.history,
    pools: POOLS.map(p => ({ id: p.id, name: p.name, url: p.url, note: p.note })),
  };
}

/* ---------------- пулы и команды майнера ---------------- */
const POOLS = [
  { id: 'gram-pool', name: 'Gram Mining Pool (pool.gramcoin.org)', url: 'https://pool.gramcoin.org',
    note: 'CLI-майнер пула, вывод от 10 GRAM. Команда загрузки — из документации пула.' },
  { id: 'lolminer', name: 'lolMiner · TON (IceMining и др.)', url: 'https://github.com/Lolliedieb/lolMiner-releases',
    note: 'Алгоритм TON в lolMiner. Пул и порт задаются в форме ниже, сверьтесь с --help вашей версии.' },
  { id: 'custom', name: 'Свой пул / своя команда', url: '',
    note: 'Шаблон с плейсхолдерами {wallet} и {pool}.' },
];

function minerCommands({ poolId, wallet, poolHost, template }) {
  const w = wallet || '<ВАШ_TON_АДРЕС>';
  if (poolId === 'lolminer') {
    const pool = poolHost || 'eu.icemining.ca:26333';
    const cmd = `./lolMiner --algo TON --pool ${pool} --user ${w}`;
    return {
      linux: cmd,
      windows: `@echo off\nlolMiner.exe --algo TON --pool ${pool} --user ${w}\npause`,
      colab: `# 1) скачайте lolMiner с GitHub releases и распакуйте в /content\n# 2) запустите:\n!cd /content/lolMiner && ./lolMiner --algo TON --pool ${pool} --user ${w}`,
    };
  }
  if (poolId === 'custom' && template) {
    const out = template.replaceAll('{wallet}', w).replaceAll('{pool}', poolHost || '');
    return { linux: out, windows: out, colab: out };
  }
  // gram-pool по умолчанию: curl|bash из документации пула + запуск CLI
  return {
    linux: `curl -L https://pool.gramcoin.org/download.bash | bash\n./gram-mining-pool --address ${w} --gpu-auto --miner cuda`,
    windows: `:: Windows: скачайте gram-mining-pool с https://pool.gramcoin.org, положите run_miner.bat рядом и замените адрес:\ngram-mining-pool.exe --address ${w} --gpu-auto --miner cuda\npause`,
    colab: `# Ячейка Colab (нужен GPU: Runtime → Change runtime type → GPU)\ncurl -L https://pool.gramcoin.org/download.bash | bash\n!./gram-mining-pool --address ${w} --gpu-auto --miner cuda`,
  };
}

/* ---------------- HTTP helpers ---------------- */
function sendJson(res, code, obj) {
  const body = JSON.stringify(obj);
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' });
  res.end(body);
}
function readBody(req) {
  return new Promise((resolve, reject) => {
    let data = '';
    req.on('data', c => { data += c; if (data.length > 1_000_000) req.destroy(); });
    req.on('end', () => {
      if (!data) return resolve({});
      try { resolve(JSON.parse(data)); } catch (e) { reject(e); }
    });
    req.on('error', reject);
  });
}
const MIME = { '.html': 'text/html; charset=utf-8', '.css': 'text/css; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.json': 'application/json', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon' };
function serveStatic(res, pathname) {
  const rel = pathname === '/' ? 'index.html' : pathname.slice(1);
  const file = path.normalize(path.join(PUBLIC_DIR, rel));
  if (!file.startsWith(PUBLIC_DIR) || !fs.existsSync(file) || fs.statSync(file).isDirectory()) {
    res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' }); return res.end('Not found');
  }
  res.writeHead(200, { 'Content-Type': MIME[path.extname(file)] || 'application/octet-stream' });
  fs.createReadStream(file).pipe(res);
}

/* ---------------- API ---------------- */
async function api(req, res, url) {
  const p = url.pathname;
  const method = req.method;

  if (p === '/api/health') return sendJson(res, 200, { ok: true, ts: Date.now() });
  if (p === '/api/state' && method === 'GET') return sendJson(res, 200, publicState());

  if (p === '/api/wallet' && method === 'POST') {
    const b = await readBody(req);
    const v = validateTonAddress(b.address);
    if (!v.ok) return sendJson(res, 400, { error: v.error });
    store.walletAddress = v.address;
    logEvent(`Кошелёк сохранён: ${v.address.slice(0, 6)}…${v.address.slice(-4)}`, 'wallet');
    save();
    return sendJson(res, 200, { ok: true, address: v.address, state: publicState() });
  }

  if (p === '/api/settings' && method === 'POST') {
    const b = await readBody(req);
    if (Number.isFinite(Number(b.priceUsd)) && Number(b.priceUsd) >= 0) store.priceUsd = Number(b.priceUsd);
    if ([1, 10, 60].includes(Number(b.demoAcceleration))) store.demoAcceleration = Number(b.demoAcceleration);
    save();
    return sendJson(res, 200, { ok: true, state: publicState() });
  }

  if (p === '/api/servers' && method === 'POST') {
    const b = await readBody(req);
    const name = String(b.name || '').trim().slice(0, 80);
    if (!name) return sendJson(res, 400, { error: 'Укажите название сервера' });
    let agentUrl = '';
    if (b.agentUrl) {
      try { const u = new URL(String(b.agentUrl)); if (!['http:', 'https:'].includes(u.protocol)) throw 0; agentUrl = u.origin + u.pathname.replace(/\/+$/, ''); }
      catch (_) { return sendJson(res, 400, { error: 'Agent URL должен начинаться с http:// или https://' }); }
    }
    const server = {
      id: crypto.randomUUID(), name, provider: String(b.provider || 'Мой сервер').slice(0, 60),
      kind: agentUrl ? 'agent' : 'demo',
      agentUrl, token: String(b.token || '').slice(0, 200),
      gpu: String(b.gpu || 'GPU (уточнится из агента)').slice(0, 120),
      nominalHashrate: Math.max(1, Number(b.hashrate) || 100),
      status: 'idle', connected: false, mining: false,
      hashrate: 0, temp: 0, power: 0, fan: 0, sharesAccepted: 0, sharesRejected: 0,
      earnedGram: 0, uptimeSec: 0, lastSeen: null, error: '', lastAgentBalance: null, lastPoll: 0,
    };
    store.servers.unshift(server);
    logEvent(`Добавлен сервер «${name}» (${server.kind === 'agent' ? 'реальный агент' : 'демо'})`, 'server');
    save();
    return sendJson(res, 200, { ok: true, id: server.id, state: publicState() });
  }

  const m = p.match(/^\/api\/servers\/([^/]+)(?:\/(connect|disconnect|ping|start|stop))?$/);
  if (m) {
    const server = store.servers.find(s => s.id === m[1]);
    if (!server) return sendJson(res, 404, { error: 'Сервер не найден' });
    const action = m[2];
    if (method === 'DELETE' && !action) {
      store.servers = store.servers.filter(s => s.id !== server.id);
      logEvent(`Сервер «${server.name}» удалён`, 'server');
      save();
      return sendJson(res, 200, { ok: true, state: publicState() });
    }
    if (method !== 'POST') return sendJson(res, 405, { error: 'Method not allowed' });

    if (action === 'ping' || action === 'connect') {
      if (server.kind === 'demo') {
        server.connected = true; server.status = server.mining ? 'mining' : 'idle'; server.error = '';
        logEvent(`Демо-сервер «${server.name}» подключён`, 'server');
      } else {
        try {
          const h = await agentFetch(server, '/health');
          server.connected = true; server.status = server.mining ? 'mining' : 'idle'; server.error = '';
          if (h.gpuName) server.gpu = String(h.gpuName);
          server.lastSeen = Date.now();
          logEvent(`Агент «${server.name}» ответил: ${h.ok ? 'OK' : JSON.stringify(h).slice(0, 80)}`, 'server');
        } catch (e) {
          server.connected = false; server.error = e.message; server.status = 'error';
          logEvent(`Нет связи с агентом «${server.name}»: ${e.message}`, 'error');
          save();
          return sendJson(res, 502, { error: `Агент недоступен: ${e.message}. Проверьте URL, токен и что агент запущен (agent/miner-agent.py).`, state: publicState() });
        }
      }
      save();
      return sendJson(res, 200, { ok: true, state: publicState() });
    }

    if (action === 'disconnect') {
      server.connected = false; server.mining = false; server.hashrate = 0;
      server.status = 'idle'; server.error = '';
      logEvent(`Сервер «${server.name}» отключён`, 'server');
      save();
      return sendJson(res, 200, { ok: true, state: publicState() });
    }

    if (action === 'start') {
      if (!store.walletAddress && server.kind === 'agent') {
        return sendJson(res, 400, { error: 'Сначала укажите TON-кошелёк во вкладке «Кошелёк» — без него майнить некуда', state: publicState() });
      }
      server.connected = true;
      if (server.kind === 'agent') {
        try { await agentFetch(server, '/start', 'POST', 5000); }
        catch (e) { logEvent(`Агент «${server.name}» не подтвердил старт: ${e.message} (продолжаем опрос /stats)`, 'error'); }
      }
      server.mining = true; server.status = 'mining';
      logEvent(server.kind === 'demo'
        ? `▶ Майнинг запущен на демо-сервере «${server.name}»`
        : `▶ Майнинг запущен на «${server.name}»`, 'mining');
      save();
      return sendJson(res, 200, { ok: true, state: publicState() });
    }

    if (action === 'stop') {
      server.mining = false; server.hashrate = 0;
      server.status = server.connected ? 'idle' : 'idle';
      if (server.kind === 'agent' && server.connected) {
        try { await agentFetch(server, '/stop', 'POST', 3000); } catch (_) {}
      }
      logEvent(`■ Майнинг остановлен на «${server.name}»`, 'mining');
      save();
      return sendJson(res, 200, { ok: true, state: publicState() });
    }
  }

  if ((p === '/api/mining/start-all' || p === '/api/mining/stop-all') && method === 'POST') {
    const start = p.endsWith('start-all');
    for (const s of store.servers) {
      if (start) { s.connected = true; s.mining = true; s.status = 'mining'; }
      else { s.mining = false; s.hashrate = 0; s.status = 'idle'; }
    }
    logEvent(start ? '▶ Майнинг запущен на всех серверах' : '■ Майнинг остановлен везде', 'mining');
    save();
    return sendJson(res, 200, { ok: true, state: publicState() });
  }

  if (p === '/api/miner-command' && method === 'GET') {
    const cmds = minerCommands({
      poolId: url.searchParams.get('pool') || 'gram-pool',
      wallet: url.searchParams.get('wallet') || store.walletAddress,
      poolHost: url.searchParams.get('host') || '',
      template: url.searchParams.get('template') || '',
    });
    const format = url.searchParams.get('format');
    if (format === 'bat' || format === 'sh') {
      const body = format === 'bat' ? cmds.windows : '#!/usr/bin/env bash\nset -e\n' + cmds.linux;
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8', 'Content-Disposition': `attachment; filename="mine_gram.${format}"` });
      return res.end(body);
    }
    return sendJson(res, 200, { ok: true, commands: cmds, pools: POOLS });
  }

  if (p === '/api/withdraw' && method === 'POST') {
    const b = await readBody(req);
    const amount = Number(b.amount);
    const source = b.source === 'real' ? 'real' : 'demo';
    const addrRaw = String(b.address || store.walletAddress || '').trim();
    const v = validateTonAddress(addrRaw);
    if (!v.ok) return sendJson(res, 400, { error: 'Укажите корректный TON-адрес для вывода: ' + v.error });
    if (!Number.isFinite(amount) || amount <= 0) return sendJson(res, 400, { error: 'Укажите сумму вывода' });
    if (amount < MIN_WITHDRAW) return sendJson(res, 400, { error: `Минимум вывода — ${MIN_WITHDRAW} GRAM (ограничение пулов)` });
    const bal = balances();
    const available = source === 'real' ? bal.realAvailable : bal.demoAvailable;
    if (amount > available + 1e-9) {
      return sendJson(res, 400, { error: `Недостаточно ${source === 'real' ? 'реального' : 'демо'} баланса: доступно ${available.toFixed(4)} GRAM` });
    }
    const payout = {
      id: 'OUT-' + (++store.seq).toString().padStart(4, '0'),
      ts: Date.now(), amount: +amount.toFixed(4), address: v.address, source,
      status: source === 'demo' ? 'DEMO · тестовая заявка, монеты не отправляются' : 'В очереди оператора',
      txRef: '',
    };
    store.payouts.unshift(payout);
    logEvent(`Заявка на вывод ${payout.id}: ${payout.amount} GRAM (${source === 'demo' ? 'демо' : 'реальный баланс'})`, 'wallet');
    save();
    return sendJson(res, 200, { ok: true, payout, state: publicState() });
  }

  if (p === '/api/payouts/export.csv' && method === 'GET') {
    const rows = [['id', 'datetime_iso', 'amount_gram', 'address', 'source', 'status', 'tx_ref']];
    for (const x of store.payouts) rows.push([x.id, new Date(x.ts).toISOString(), x.amount, x.address, x.source, x.status, x.txRef || '']);
    const csv = rows.map(r => r.map(c => `"${String(c).replaceAll('"', '""')}"`).join(',')).join('\n');
    res.writeHead(200, { 'Content-Type': 'text/csv; charset=utf-8', 'Content-Disposition': 'attachment; filename="gram_payouts.csv"' });
    return res.end('﻿' + csv);
  }

  if (p === '/api/pool-status' && method === 'GET') {
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 4000);
      const r = await fetch('https://pool.gramcoin.org/', { signal: ctrl.signal, redirect: 'follow' });
      clearTimeout(t);
      return sendJson(res, 200, { ok: true, reachable: r.ok, status: r.status, url: 'https://pool.gramcoin.org', ts: Date.now() });
    } catch (e) {
      return sendJson(res, 200, { ok: true, reachable: false, error: e.message, url: 'https://pool.gramcoin.org', ts: Date.now() });
    }
  }

  return sendJson(res, 404, { error: 'Not found' });
}

/* ---------------- сервер ---------------- */
const server = http.createServer(async (req, res) => {
  try {
    const url = new URL(req.url, 'http://localhost');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    if (url.pathname.startsWith('/api/')) return await api(req, res, url);
    if (req.method !== 'GET') { res.writeHead(405); return res.end('Method not allowed'); }
    serveStatic(res, url.pathname);
  } catch (e) {
    console.error(e);
    if (!res.headersSent) sendJson(res, 500, { error: e.message });
  }
});

server.listen(PORT, HOST, () => {
  console.log(`GRAM Miner Console: http://${HOST}:${PORT}  (data: ${DATA_FILE})`);
  if (!store.events.length) logEvent('Консоль запущена. Демо-серверы готовы — нажмите «Старт» на любом из них.', 'info');
});
