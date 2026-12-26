#!/usr/bin/env bash
# Полноценная установка майнинга на удалённом GPU одной командой (прямой пул или InfinityTON).
#
# Что делает: скачивает lolMiner (GitHub releases), проверяет GPU (nvidia-smi),
# запускает агента панели, который стартует майнер с нужным алгоритмом/пулом.
#
# Запуск на GPU-сервере (Colab/Kaggle/VPS/домашний ПК):
#   POOL_USER=<username_из_бота> WORKER=rig1 WALLET=<ваш_TON_адрес> \
#   bash agent/setup-and-mine.sh
#
# Необязательные переменные:
#   ALGO=ETHASH|ETCHASH|KAWPOW|KASPA   (по умолчанию ETHASH)
#   POOL_HOST=ethash.infinityton.com:4444 (по умолчанию зависит от ALGO)
#   Для прямых пулов: POOL_USER=<ваш 0x-адрес> ALGO=ETCHASH POOL_HOST=etc.2miners.com:1010
#   AGENT_TOKEN=...                    (токен агента; укажите тот же в панели)
#   LOLMINER_VER=1.98a
set -euo pipefail

ALGO="${ALGO:-ETHASH}"
WORKER="${WORKER:-rig1}"
LOLMINER_VER="${LOLMINER_VER:-1.98a}"
POOL_USER="${POOL_USER:?Задайте POOL_USER — username бота InfinityTON или 0x-адрес прямого пула}"
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"

case "$ALGO" in
  ETHASH)   POOL_HOST="${POOL_HOST:-ethash.infinityton.com:4444}" ;;
  ETCHASH)  POOL_HOST="${POOL_HOST:-etchash.infinityton.com:4445}" ;;
  KAWPOW)   POOL_HOST="${POOL_HOST:-kawpow.infinityton.com:4446}" ;;
  KASPA)    POOL_HOST="${POOL_HOST:-kheavyhash.infinityton.com:4447}" ;;
  *) echo "Неизвестный ALGO=$ALGO (доступны ETHASH ETCHASH KAWPOW KASPA)"; exit 1 ;;
esac

echo "[setup] GPU:"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>/dev/null \
  || echo "  ⚠ nvidia-smi не найден — майнер, скорее всего, не заработает без драйвера CUDA"

if [ ! -x ./lolMiner ]; then
  URL="https://github.com/Lolliedieb/lolMiner-releases/releases/download/${LOLMINER_VER}/lolMiner_v${LOLMINER_VER}_Lin64.tar.gz"
  echo "[setup] Скачиваю lolMiner ${LOLMINER_VER} с GitHub..."
  curl -L "$URL" -o /tmp/lolminer.tar.gz
  tar -xzf /tmp/lolminer.tar.gz -C /tmp
  cp "$(find /tmp -name lolMiner -type f | head -1)" ./lolMiner
  chmod +x ./lolMiner
fi

MINER_CMD="./lolMiner --algo ${ALGO} --pool ${POOL_HOST} --user ${POOL_USER}.${WORKER} --pass x"
echo "[setup] Команда майнера:"
echo "  $MINER_CMD"
echo "[setup] Запускаю агента панели на :8765 (майнер стартует из панели или автоматически ниже)"

ARGS=(--port "${AGENT_PORT:-8765}"
      --pool-user "$POOL_USER" --worker "$WORKER"
      --wallet "${WALLET:-}" --miner-cmd "$MINER_CMD")
[ -n "${AGENT_TOKEN:-}" ] && ARGS+=(--token "$AGENT_TOKEN")
[ -n "${BALANCE_URL:-}" ] && ARGS+=(--balance-url "$BALANCE_URL")
[ -n "${NOMINAL_MHS:-}" ] && ARGS+=(--nominal-mhs "$NOMINAL_MHS")

# Автозапуск майнера сразу (AUTO_START=1), иначе — кнопка «Старт» в панели.
if [ "${AUTO_START:-1}" = "1" ]; then
  ( sleep 2; curl -s -H "Authorization: Bearer ${AGENT_TOKEN:-}" -X POST http://127.0.0.1:"${AGENT_PORT:-8765}"/start >/dev/null 2>&1 || true ) &
fi

exec python3 agent/miner-agent.py "${ARGS[@]}"
