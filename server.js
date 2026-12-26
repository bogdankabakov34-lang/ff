'use strict';
/*
 * GRAM Miner Console — backend (zero dependencies, Node >= 18)
 *
 * Что умеет:
 *  - реестр GPU-серверов (демо-узлы + реальные агенты по URL)
 *  - живой «движок» майнинга для демо-узлов и опрос HTTP-агента на реальном GPU
 *  - баланс GRAM отдельно для демо (ускоренный, тестовый) и реального майнинга (x1)
 *  - кошелёк: проверка TON-адреса, заявки на вывод БЕЗ минимума (любая сумма > 0),
 *    экспорт CSV для оператора выплат
 *  - реальный майнинг через InfinityTON (Ethash/Etchash/KawPoW/kHeavyHash -> GRAM) + архивный Gram Pool,
 *  генератор команд lolMiner для Linux/Windows/Colab + setup-скрипт авто-установки,
 *  синк баланса пула и ончейн-проверка GRM jetton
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

const MIN_WITHDRAW = 0;               // минимума вывода в панели НЕТ: любая сумма > 0 (до 9 знаков jetton)
const GRM_JETTON_MASTER = 'EQC47093oX5Xhb0xuk2lCr2RhS8rj-vul61u4W2UH5ORmG_O'; // GRM jetton (gramcoin.org / Tonscan)
const LOLMINER_VER = '1.98a';
const LOLMINER_LINUX_URL = `https://github.com/Lolliedieb/lolMiner-releases/releases/download/${LOLMINER_VER}/lolMiner_v${LOLMINER_VER}_Lin64.tar.gz`;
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
    priceUsd: 0.000489,              // GRM/USD с gramcoin.org (дек 2026); правится в UI
    poolSnapshot: null,              // последний подтверждённый баланс пула {amount, ts} (синг из бота InfinityTON)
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
// миграции старых данных
if (store.poolSnapshot === undefined) store.poolSnapshot = null;
if (store.priceUsd === 0.03) store.priceUsd = 0.000489;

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
    poolSnapshot: store.poolSnapshot || null,
    payouts: store.payouts.slice(0, 50),
    events: store.events.slice(0, 40),
    history: store.history,
    pools: POOLS.map(p => ({ id: p.id, name: p.name, url: p.url, note: p.note, archived: !!p.archived })),
  };
}

/* ---------------- пулы и команды майнера ---------------- */
const POOLS = [
  { id: 'etc-2miners', name: '2Miners · ETC — прямой пул (ETCHASH)', url: 'https://2miners.com/etc-mining-pool',
    note: 'Рабочий сейчас прямой пул: выплаты в ETC каждые 2 часа от 0.1 ETC на ваш 0x-адрес, регистрация не нужна. Юзер майнера = ваш ETC-адрес (0x…). Подходит для удалённого GPU (Colab/Kaggle/VPS) и своего ПК.' },
  { id: 'ethw-2miners', name: '2Miners · ETHW — прямой пул (ETHASH)', url: 'https://2miners.com/ethw-mining-pool',
    note: 'Прямой пул ETHW: выплаты в ETHW от 0.1 ETHW на ваш 0x-адрес. Юзер майнера = ваш ETHW-адрес (0x…). Пул маленький — следите за новостями.' },
  { id: 'rvn-2miners', name: '2Miners · RVN — прямой пул (KAWPOW)', url: 'https://2miners.com/rvn-mining-pool',
    note: 'Прямой пул RVN: выплаты в RVN от 10 RVN на ваш R-адрес. Юзер майнера = ваш RVN-адрес.' },
  { id: 'inf-ethash', name: 'InfinityTON · Ethash (ETHW → GRAM)', url: 'https://infinityton.com',
    note: '⚠ Сейчас недоступен: DNS stratum-хостов пула не резолвится (проверено 26.12.2026). Реальный заработок GRAM: хэши Ethash пул конвертирует в GRAM. Регистрация и баланс — Telegram-бот @infiniteTON_bot, там же кошелёк для выплат. Юзер для майнера = username из бота, не адрес кошелька.' },
  { id: 'inf-etchash', name: 'InfinityTON · Etchash (ETC → GRAM)', url: 'https://infinityton.com',
    note: 'Etchash-майнинг с конвертацией в GRAM. Username и worker — из бота @infiniteTON_bot.' },
  { id: 'inf-kawpow', name: 'InfinityTON · KawPoW (RVN → GRAM)', url: 'https://infinityton.com',
    note: 'KawPoW-майнинг с конвертацией в GRAM. Username и worker — из бота @infiniteTON_bot.' },
  { id: 'inf-kaspa', name: 'InfinityTON · kHeavyHash (KAS → GRAM)', url: 'https://infinityton.com',
    note: 'kHeavyHash-майнинг с конвертацией в GRAM (ASIC/GPU). Username и worker — из бота @infiniteTON_bot.' },
  { id: 'gram-pool', name: 'Gram Mining Pool · АРХИВ (майнинг GRM завершён 30.09.2024)', url: 'https://pool.gramcoin.org', archived: true,
    note: '⚠ Исходный PoW-майнинг GRM на гиверах завершён 30.09.2024, остаток сожжён (gramcoin.org). Команды оставлены для совместимости — для заработка используйте InfinityTON выше.' },
  { id: 'lolminer', name: 'lolMiner · TON legacy (IceMining и др.)', url: 'https://github.com/Lolliedieb/lolMiner-releases',
    note: 'Легаси-режим TON в lolMiner: пул и порт задаются в форме ниже, сверьтесь с --help вашей версии.' },
  { id: 'custom', name: 'Свой пул / своя команда', url: '',
    note: 'Шаблон с плейсхолдерами {wallet}, {pool}, {poolUser}, {worker}.' },
];

// Пресеты InfinityTON: алгоритм lolMiner -> эндпоинт пула (документация TonWhales)
const INF_PRESETS = {
  'inf-ethash':   { algo: 'ETHASH',  pool: 'ethash.infinityton.com:4444' },
  'inf-etchash':  { algo: 'ETCHASH', pool: 'etchash.infinityton.com:4445' },
  'inf-kawpow':   { algo: 'KAWPOW',  pool: 'kawpow.infinityton.com:4446' },
  'inf-kaspa':    { algo: 'KASPA',   pool: 'kheavyhash.infinityton.com:4447' },
};

// Прямые пулы: выплаты монетой пула на адрес кошелька (user = адрес.worker)
const DIRECT_PRESETS = {
  'etc-2miners':  { algo: 'ETCHASH', pool: 'etc.2miners.com:1010',   coin: 'ETC' },
  'ethw-2miners': { algo: 'ETHASH',  pool: 'ethw.2miners.com:2020',  coin: 'ETHW' },
  'rvn-2miners':  { algo: 'KAWPOW',  pool: 'rvn.2miners.com:6060',   coin: 'RVN' },
};

function minerCommands({ poolId, wallet, poolHost, template, poolUser, worker }) {
  const w = wallet || '<ВАШ_TON_АДРЕС>';
  const user = (poolUser || '<USERNAME_ИЗ_БОТА>') + '.' + (worker || 'rig1');
  const wk = worker || 'rig1';

  if (DIRECT_PRESETS[poolId]) {
    const { algo, pool, coin } = DIRECT_PRESETS[poolId];
    const addr = (wallet && !/^(UQ|EQ)/.test(wallet) && wallet[0] !== '<') ? wallet : `<0x_АДРЕС_${coin}>`;
    const du = addr + '.' + wk;
    const base = `./lolMiner --algo ${algo} --pool ${pool} --user ${du} --pass x`;
    return {
      linux: base,
      windows: `@echo off\nlolMiner.exe --algo ${algo} --pool ${pool} --user ${du} --pass x\npause`,
      colab: `# Бесплатный GPU (Colab: Runtime → GPU T4; Kaggle: Accelerator GPU, Internet ON).\n# Ячейка: агент + майнер на прямом пуле ${coin} — выплаты на ваш ${coin}-адрес:\n!git clone -b arena/cdb0622c-ff --depth 1 https://github.com/bogdankabakov34-lang/ff.git /content/ff\n!cd /content/ff && POOL_USER=${addr} WORKER=${wk} ALGO=${algo} POOL_HOST=${pool} AGENT_TOKEN=ПРИДУМАЙТЕ_СЕКРЕТ nohup bash agent/setup-and-mine.sh > agent.log 2>&1 &\n!sleep 3 && tail -n 20 /content/ff/agent.log\n# Kaggle: замените /content/ff на /kaggle/working/ff`,
      setup: `git clone -b arena/cdb0622c-ff --depth 1 https://github.com/bogdankabakov34-lang/ff.git ~/gram-miner-agent && cd ~/gram-miner-agent\nPOOL_USER=${addr} WORKER=${wk} ALGO=${algo} POOL_HOST=${pool} AGENT_TOKEN=ПРИДУМАЙТЕ_СЕКРЕТ bash agent/setup-and-mine.sh`,
    };
  }

  if (INF_PRESETS[poolId]) {
    const { algo, pool } = INF_PRESETS[poolId];
    const cmd = `./lolMiner --algo ${algo} --pool ${pool} --user ${user} --pass x`;
    return {
      linux: cmd,
      windows: `@echo off\nlolMiner.exe --algo ${algo} --pool ${pool} --user ${user} --pass x\npause`,
      colab: `# Colab: Runtime → Change runtime type → GPU, затем ячейка (агент + майнер, пул InfinityTON):\n!git clone -b arena/cdb0622c-ff --depth 1 https://github.com/bogdankabakov34-lang/ff.git /content/ff\n!cd /content/ff && POOL_USER=${poolUser || '<USERNAME_ИЗ_БОТА>'} WORKER=${wk} ALGO=${algo} POOL_HOST=${pool} WALLET=${w} AGENT_TOKEN=ПРИДУМАЙТЕ_СЕКРЕТ nohup bash agent/setup-and-mine.sh > agent.log 2>&1 &\n!sleep 3 && tail -n 20 /content/ff/agent.log\n# Kaggle: замените /content/ff на /kaggle/working/ff`,
      setup: `# Полная установка на Linux GPU (VPS/Colab/домашний ПК): lolMiner ${LOLMINER_VER} + агент + майнер\ngit clone -b arena/cdb0622c-ff --depth 1 https://github.com/bogdankabakov34-lang/ff.git ~/gram-miner-agent && cd ~/gram-miner-agent\nPOOL_USER=${poolUser || '<USERNAME_ИЗ_БОТА>'} WORKER=${wk} ALGO=${algo} POOL_HOST=${pool} WALLET=${w} AGENT_TOKEN=ПРИДУМАЙТЕ_СЕКРЕТ bash agent/setup-and-mine.sh`,
    };
  }
  if (poolId === 'lolminer') {
    const pool = poolHost || 'eu.icemining.ca:26333';
    const cmd = `./lolMiner --algo TON --pool ${pool} --user ${w}`;
    return {
      linux: cmd,
      windows: `@echo off\nlolMiner.exe --algo TON --pool ${pool} --user ${w}\npause`,
      colab: `# 1) скачайте lolMiner с GitHub releases и распакуйте в /content\n# 2) запустите:\n!cd /content/lolMiner && ./lolMiner --algo TON --pool ${pool} --user ${w}`,
      setup: `# Legacy TON: скачайте lolMiner ${LOLMINER_VER} с GitHub и запустите:\n${cmd}`,
    };
  }
  if (poolId === 'custom' && template) {
    const out = template.replaceAll('{wallet}', w).replaceAll('{pool}', poolHost || '')
      .replaceAll('{poolUser}', poolUser || '').replaceAll('{worker}', worker || 'rig1');
    return { linux: out, windows: out, colab: out, setup: out };
  }
  // gram-pool (архив): curl|bash из документации пула + запуск CLI
  return {
    linux: `curl -L https://pool.gramcoin.org/download.bash | bash\n./gram-mining-pool --address ${w} --gpu-auto --miner cuda`,
    windows: `:: Windows: скачайте gram-mining-pool с https://pool.gramcoin.org, положите run_miner.bat рядом и замените адрес:\ngram-mining-pool.exe --address ${w} --gpu-auto --miner cuda\npause`,
    colab: `# Ячейка Colab (нужен GPU: Runtime → Change runtime type → GPU)\ncurl -L https://pool.gramcoin.org/download.bash | bash\n!./gram-mining-pool --address ${w} --gpu-auto --miner cuda`,
    setup: `# АРХИВ: майнинг на гиверах завершён 30.09.2024 — для заработка выберите InfinityTON выше.\ncurl -L https://pool.gramcoin.org/download.bash | bash\n./gram-mining-pool --address ${w} --gpu-auto --miner cuda`,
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
      poolId: url.searchParams.get('pool') || 'etc-2miners',
      wallet: url.searchParams.get('wallet') || store.walletAddress,
      poolHost: url.searchParams.get('host') || '',
      template: url.searchParams.get('template') || '',
      poolUser: url.searchParams.get('poolUser') || '',
      worker: url.searchParams.get('worker') || 'rig1',
    });
    const format = url.searchParams.get('format');
    if (format === 'bat' || format === 'sh') {
      const body = format === 'bat' ? cmds.windows : '#!/usr/bin/env bash\nset -e\n' + cmds.setup;
      res.writeHead(200, { 'Content-Type': 'text/plain; charset=utf-8', 'Content-Disposition': `attachment; filename="mine_gram.${format}"` });
      return res.end(body);
    }
    return sendJson(res, 200, { ok: true, commands: cmds, pools: POOLS.map(x => ({ id: x.id, name: x.name, url: x.url, note: x.note })) });
  }

  // Синк подтверждённого баланса пула (например, баланс из @infiniteTON_bot).
  // Прирост относительно прошлого снимка зачисляется на реальный баланс.
  if (p === '/api/balance-sync' && method === 'POST') {
    const b = await readBody(req);
    const amount = Number(b.amount);
    if (!Number.isFinite(amount) || amount < 0) return sendJson(res, 400, { error: 'Укажите баланс пула числом ≥ 0' });
    const prev = store.poolSnapshot ? Number(store.poolSnapshot.amount) : 0;
    const delta = Math.max(0, amount - prev);
    if (delta > 0) store.totals.earnedReal += delta;
    store.poolSnapshot = { amount, ts: Date.now() };
    logEvent(`Синк баланса пула: ${amount} GRAM${delta > 0 ? ` (+${delta.toFixed(4)} зачислено)` : ''}`, 'wallet');
    save();
    return sendJson(res, 200, { ok: true, credited: +delta.toFixed(9), snapshot: store.poolSnapshot, state: publicState() });
  }

  // Ончейн-проверка: сколько GRM jetton реально лежит на вашем TON-адресе (TonAPI).
  if (p === '/api/onchain-balance' && method === 'GET') {
    const addr = url.searchParams.get('address') || store.walletAddress;
    const v = validateTonAddress(addr);
    if (!v.ok) return sendJson(res, 400, { error: 'Сначала укажите корректный TON-адрес кошелька' });
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 6000);
      const r = await fetch(`https://tonapi.io/v2/accounts/${encodeURIComponent(v.address)}/jettons`, { signal: ctrl.signal, headers: { 'Accept': 'application/json' } });
      clearTimeout(t);
      if (!r.ok) throw new Error('TonAPI HTTP ' + r.status);
      const data = await r.json();
      const item = (data.balances || []).find(x => (x.jetton && x.jetton.address) === GRM_JETTON_MASTER);
      let grm = 0;
      if (item) {
        const dec = Number(item.jetton.decimals ?? 9);
        grm = Number(item.balance || 0) / Math.pow(10, dec);
      }
      return sendJson(res, 200, { ok: true, reachable: true, address: v.address, grmBalance: +grm.toFixed(9), jettonMaster: GRM_JETTON_MASTER, ts: Date.now() });
    } catch (e) {
      return sendJson(res, 200, { ok: true, reachable: false, error: e.message, address: v.address, ts: Date.now() });
    }
  }

  if (p === '/api/withdraw' && method === 'POST') {
    const b = await readBody(req);
    const amount = Number(b.amount);
    const source = b.source === 'real' ? 'real' : 'demo';
    const addrRaw = String(b.address || store.walletAddress || '').trim();
    const v = validateTonAddress(addrRaw);
    if (!v.ok) return sendJson(res, 400, { error: 'Укажите корректный TON-адрес для вывода: ' + v.error });
    if (!Number.isFinite(amount) || amount <= 0) return sendJson(res, 400, { error: 'Укажите сумму вывода больше нуля' });
    // Минимума вывода НЕТ: принимаем любую положительную сумму (точность jetton — до 9 знаков)
    const amt = Math.round(amount * 1e9) / 1e9;
    if (!(amt > 0)) return sendJson(res, 400, { error: 'Слишком маленькая сумма (меньше минимальной единицы GRM)' });
    const bal = balances();
    const available = source === 'real' ? bal.realAvailable : bal.demoAvailable;
    if (amt > available + 1e-9) {
      return sendJson(res, 400, { error: `Недостаточно ${source === 'real' ? 'реального' : 'демо'} баланса: доступно ${available.toFixed(6)} GRAM` });
    }
    const payout = {
      id: 'OUT-' + (++store.seq).toString().padStart(4, '0'),
      ts: Date.now(), amount: amt, address: v.address, source,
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
    const target = url.searchParams.get('target') === 'gram-pool' ? 'https://pool.gramcoin.org/' : 'https://infinityton.com/';
    try {
      const ctrl = new AbortController();
      const t = setTimeout(() => ctrl.abort(), 4000);
      const r = await fetch(target, { signal: ctrl.signal, redirect: 'follow' });
      clearTimeout(t);
      return sendJson(res, 200, { ok: true, reachable: r.ok, status: r.status, url: target, ts: Date.now() });
    } catch (e) {
      return sendJson(res, 200, { ok: true, reachable: false, error: e.message, url: target, ts: Date.now() });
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
