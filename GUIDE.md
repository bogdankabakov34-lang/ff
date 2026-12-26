# Полный гайд: майнинг GRAM через InfinityTON на бесплатном GPU

> Коротко о схеме: вы майните на своей видеокарте (бесплатный GPU Colab/Kaggle или свой ПК) алгоритмом Ethash,
> пул **InfinityTON** конвертирует добычу в GRAM, выводите GRAM в свой TON-кошелёк. Исходный PoW-майнинг GRM
> на гиверах завершён 30.09.2024 — заработать сегодня можно только так. Доход не гарантируется: он зависит от
> курса конвертации пула, цены GRM и лимитов бесплатного GPU.

---
## ⚡ Самая короткая версия: одна программа на всё

Файл **`GRAM-Miner-OneClick.py`** (Windows — двойной клик по `run-gram-miner.bat`):
сама скачивает lolMiner 1.98a, определяет GPU, запускает майнер InfinityTON и открывает панель http://127.0.0.1:3000.
От вас — только публичный адрес кошелька (при первом запуске) и один раз username из бота пула (сохраняется).
⛔ Seed-фразу вводить нельзя и не нужно — программа её специально отклонит.

```bash
python3 GRAM-Miner-OneClick.py          # спросит адрес кошелька, всё остальное сделает сама
python3 GRAM-Miner-OneClick.py --wallet UQ... --pool-user USERNAME из бота --install-only   # только установка
```

Дальше — ручной путь (Colab/Kaggle/панель по отдельности), если хотите контролировать каждый шаг.

---

## 0. Что понадобится (все программы и ссылки)

| # | Что нужно | Ссылка | Зачем |
|---|---|---|---|
| 1 | Telegram | https://telegram.org | Аккаунт для бота пула |
| 2 | Бот InfinityTON | https://t.me/infiniteTON_bot | Регистрация, username пула, баланс и вывод |
| 3 | Сайт InfinityTON | https://infinityton.com | Информация о пуле |
| 4 | Документация пула (TonWhales) | https://tonwhales.com/docs/pool | Эндпоинты и алгоритмы |
| 5 | TON-кошелёк Tonkeeper | https://tonkeeper.com | Приём GRAM (рекомендуется) |
| 6 | TON-кошелёк MyTonWallet | https://mytonwallet.io | Альтернатива Tonkeeper |
| 7 | Telegram Wallet | https://t.me/wallet | Ещё один вариант кошелька |
| 8 | Бесплатный GPU: Google Colab | https://colab.research.google.com | GPU Tesla T4 бесплатно |
| 9 | Бесплатный GPU: Kaggle | https://www.kaggle.com/code | GPU P100 / T4×2 бесплатно |
| 10 | Майнер lolMiner 1.98a (Linux) | https://github.com/Lolliedieb/lolMiner-releases/releases/download/1.98a/lolMiner_v1.98a_Lin64.tar.gz | Собственно добыча |
| 11 | Майнер lolMiner 1.98a (Windows) | https://github.com/Lolliedieb/lolMiner-releases/releases/download/1.98a/lolMiner_v1.98a_Win64.zip | Только для своего ПК на Windows |
| 12 | Все релизы lolMiner | https://github.com/Lolliedieb/lolMiner-releases/releases | Если нужна другая версия/OS |
| 13 | Агент и setup-скрипт (этот репозиторий) | https://github.com/bogdankabakov34-lang/ff/tree/arena/cdb0622c-ff | `agent/setup-and-mine.sh` + `agent/miner-agent.py` |
| 14 | Python 3 | https://www.python.org/downloads/ | Агент работает на Python (в Colab/Kaggle уже есть) |
| 15 | Node.js | https://nodejs.org/download | Запуск панели у себя (в Colab/Kaggle не нужен) |
| 16 | Cloudflare Tunnel | https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 | Проброс агента из Colab наружу |
| 17 | ngrok (альтернатива туннелю) | https://ngrok.com/download | Сайт: https://ngrok.com · токен: https://dashboard.ngrok.com/get-started/your-authtoken |
| 18 | Драйвер NVIDIA (только свой ПК) | https://www.nvidia.com/Download/index.aspx | В Colab/Kaggle драйвер уже установлен |
| 19 | 7-Zip (только Windows) | https://www.7-zip.org/download.html | Распаковать lolMiner Win64.zip |
| 20 | Git (только свой ПК/VPS) | https://git-scm.com/download/win | Склонировать репозиторий (`git clone`) |
| 21 | Курс и статус GRM | https://gramcoin.org | Цена GRM, почему майнинг гиверов завершён |
| 22 | Проверка GRM на кошельке | https://tonscan.org/jetton/EQC47093oX5Xhb0xuk2lCr2RhS8rj-vul61u4W2UH5ORmG_O | Ончейн-проверка jetton GRM |
| 23 | Обменять GRM потом (необязательно) | https://grmdex.org | Своп GRM ↔ USDT без KYC |

Чаты поддержки пула: https://t.me/infiniteTON_chat (EN) · https://t.me/infiniteTON_chat_Rus (RU)

---

## 1. Создайте TON-кошелёк

1. Установите **Tonkeeper** (https://tonkeeper.com) или MyTonWallet (https://mytonwallet.io) — приложение на телефон/расширение в браузер.
2. Создайте новый кошелёк. **Seed-фразу запишите на бумагу и храните офлайн. Никогда и никому её не вводите** — ни в боты, ни в «майнинг» сайты. Для майнинга нужен только публичный адрес (`UQ…` / `EQ…`, 48 символов).
3. Активируйте свежий кошелёк: отправьте на него небольшую сумму TON (купить TON можно на любой бирже и вывести на этот адрес).
4. Скопируйте адрес кошелька — он понадобится на шагах 2 и 6. В панели этот же адрес сохраняется во вкладке «Кошелёк».

## 2. Регистрация в пуле InfinityTON

1. Откройте бота: https://t.me/infiniteTON_bot → `/start`.
2. На вопрос о железе выберите **«GPU rig (ETHW ethash)»** (для SHA-256 ASIC есть отдельный пункт — только для настоящих ASIC-майнеров).
3. Укажите по подсказкам бота: свой **TON-адрес** для выплат и придумайте **username** пула.
   ⚠️ Вывод пула идёт только на кошелёк, указанный при регистрации — укажите адрес из шага 1.
4. Запишите username — он вводится в майнер как `--user <username>.<worker>`, worker по умолчанию `rig1`.

## 3. Бесплатный GPU

> ⚠️ Бесплатные провайдеры могут запрещать майнинг в условиях использования: сессия может быть завершена принудительно. Подключение ниже — агент на вашем собственном аккаунте бесплатного GPU. Постоянного заработка на T4/P100 у прямых пулов сейчас нет (выплаты копеечные, пороги пулов выше того, что успевает накопать короткая сессия), а пул GRAM (InfinityTON) временно недоступен.

### Вариант A — Google Colab (проще всего)
1. https://colab.research.google.com → «New notebook».
2. Меню **Runtime → Change runtime type → GPU (T4)** → Save. Без этого шага видеокарты не будет!
3. В первой ячейке проверьте: `!nvidia-smi` — должна показаться Tesla T4.

### Вариант B — Kaggle
1. https://www.kaggle.com/code → New Notebook.
2. Справа в Settings: **Accelerator = GPU P100** (или T4×2) и **Internet = ON** (без интернета майнер не подключится к пулу).
3. Проверьте `!nvidia-smi`.

### Вариант C — свой ПК / VPS
- Установите драйвер NVIDIA (https://www.nvidia.com/Download/index.aspx), Python 3 (https://www.python.org/downloads/) и Git (https://git-scm.com/download/win).
- Дальше шаги 4–6 выполняются в терминале/PowerShell так же, как в Colab.

## 4. Установка и запуск майнинга

### В Colab / Kaggle выполните ячейки по порядку:

Ячейка 2 — скачать этот репозиторий (агент + setup-скрипт):
```bash
!git clone -b arena/cdb0622c-ff --depth 1 https://github.com/bogdankabakov34-lang/ff.git /content/ff
```
(в Kaggle путь тот же трюк: замените `/content/ff` на `/kaggle/working/ff`)

Ячейка 3 — запуск (скачает lolMiner 1.98a, запустит агент и майнер в фоне):
```bash
!cd /content/ff && POOL_USER=ВАШ_ETC_АДРЕС_0x... WORKER=rig1 WALLET=ВАШ_ETC_АДРЕС_0x... ALGO=ETCHASH POOL_HOST=etc.2miners.com:1010 AGENT_TOKEN=ПРИДУМАЙТЕ_СЕКРЕТ nohup bash agent/setup-and-mine.sh > agent.log 2>&1 &
```
Замените `ВАШ_ETC_АДРЕС_0x...` на адрес вашего ETC-кошелька (для прямых пулов адрес — это и есть логин майнера) и придумайте `AGENT_TOKEN` (секретный пароль агента — запишите его, он понадобится в шаге 6). Для режима GRAM через InfinityTON нужен `POOL_USER` из бота (шаг 2) без ALGO/POOL_HOST — но сейчас стратум этого пула недоступен (DNS не резолвится), поэтому по умолчанию стоит прямой ETC-пул.

Ячейка 4 — проверка, что всё завелось:
```bash
!tail -n 30 /content/ff/agent.log
!curl -s -H "Authorization: Bearer ПРИДУМАЙТЕ_СЕКРЕТ" http://127.0.0.1:8765/stats
```
В логе должны быть загрузка lolMiner, команда майнера и работающий агент. Если агент упал — смотрите последние строки лога (частые причины — в конце гайда).

### На своём ПК (Windows)
1. Скачайте lolMiner: https://github.com/Lolliedieb/lolMiner-releases/releases/download/1.98a/lolMiner_v1.98a_Win64.zip и распакуйте 7-Zip (https://www.7-zip.org/download.html).
2. Создайте файл `mine_gram.bat` рядом с `lolMiner.exe`:
   ```bat
   lolMiner.exe --algo ETCHASH --pool etc.2miners.com:1010 --user <ВАШ_ETC_АДРЕС>.rig1 --pass x
   pause
   ```
3. Запустите его. Для панели на Windows удобнее запускать всё в WSL (https://learn.microsoft.com/en-us/windows/wsl/install) тем же способом, что и в Colab.

## 5. Проброс агента туннелем (Colab/Kaggle живут за NAT)

В отдельной ячейке Colab выполните (агент из шага 4 уже работает в фоне):
```bash
!curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -o /usr/local/bin/cloudflared && chmod +x /usr/local/bin/cloudflared
!cloudflared tunnel --url http://localhost:8765
```
В выводе появится временный адрес вида `https://xxxx.trycloudflare.com` — это ваш Agent URL. Скопируйте его.

Альтернатива — ngrok: сайт https://ngrok.com/download, токен с https://dashboard.ngrok.com/get-started/your-authtoken, запуск `ngrok http 8765`.

## 6. Подключение к панели GRAM Miner Console

Панель этого репозитория (у себя на ПК):
```bash
git clone -b arena/cdb0622c-ff https://github.com/bogdankabakov34-lang/ff.git
cd ff && node server.js        # нужен Node.js: https://nodejs.org/download
# открыть http://localhost:3000
```

Во вкладке **«GPU-серверы»** нажмите «Добавить сервер»:
- Название: например `Мой Colab T4`
- Agent URL: адрес туннеля из шага 5 (`https://…`)
- Токен агента: тот же `AGENT_TOKEN` из шага 4

Затем «📡 Проверить агента» → должно написать OK → «▶ Старт майнинг». Хешрейт, температуру и шары вы увидите на карточке сервера.

## 7. Баланс и вывод GRAM

1. **Баланс пула (истина):** Telegram-бот https://t.me/infiniteTON_bot — там видно начисленный GRAM. Для прямого ETC-пула баланс смотрите по своему 0x-адресу на странице пула 2Miners.
2. **Синхронизация в панель:** вкладка «Кошелёк» → введите текущий баланс пула из бота → «Учесть баланс пула» — прирост зачислится на реальный баланс панели.
3. **Вывод:** деньги уходят из пула в боте (balance → withdraw) на кошелёк, указанный при регистрации. В панели заявка на вывод создаётся **без минимума** на любую сумму — для учёта/CSV.
4. **Проверка прихода:** кнопка «Проверить GRM на кошельке» в панели или https://tonscan.org/jetton/EQC47093oX5Xhb0xuk2lCr2RhS8rj-vul61u4W2UH5ORmG_O → вставьте адрес.
5. Обменять заработанное при желании: https://grmdex.org (GRM ↔ USDT без регистрации).

## Частые проблемы

| Симптом | Причина и лечение |
|---|---|
| `nvidia-smi: command not found` / нет GPU | В Colab не выбран GPU: Runtime → Change runtime type → GPU. В Kaggle: Settings → Accelerator |
| Агент не запускается, в `agent.log` ошибка | Скорее всего, не скачался репозиторий или нет интернета (Kaggle: Internet = ON). Перевыполните ячейки шага 4 |
| Панель: «Агент недоступен» | Туннель из шага 5 не запущен, URL устарел (cloudflared даёт новый адрес при каждом запуске — вставьте новый в панель) или не совпадает токен |
| Хешрейт 0, майнер не стартует | Смотрите лог агента (`/log` или `agent.log`): частая причина — не совпал алгоритм/пул с командой. Для прямого ETC-пула должно быть `--algo ETCHASH --pool etc.2miners.com:1010 --user <0x_адрес>.rig1`; стратум InfinityTON сейчас вообще не резолвится в DNS, поэтому GRAM-режим временно недоступен |
| В Colab всё остановилось через ~12 часов | Бесплатная сессия Colab завершена. Запустите шаги 4–5 заново в новой сессии (туннель даст новый URL) |
| Баланс в панели не растёт при «Старт» | Панель считает оценку по хешрейту; подтверждённый баланс — только из бота пула (шаг 7.2). Проверьте, что майнер реально даёт шары (лог майнера) |

## Безопасность и честные условия

- ⛔ Seed-фразу и ключи не вводите **никуда**. Бот пула, lolMiner и агент просят только публичный адрес и username.
- `AGENT_TOKEN` придумайте длинный и не публикуйте туннельный URL вместе с токеном в открытом доступе.
- Панель — однопользовательская и без пароля: не выставляйте её в публичный интернет.
- Майнинг на Colab/Kaggle может противоречить условиям провайдера и останавливаться по лимитам — используйте на свой риск; для постоянной работы надёжнее VPS/хостинг, где майнинг разрешён.
- GRM на PoW-гиверах больше не майнится с 30.09.2024 (https://gramcoin.org) — доход давала только конвертация пула InfinityTON (сейчас недоступен), и он может быть меньше ваших затрат (электричество на своём ПК, время сессий). Прямые пулы платят своей монетой (ETC/ETHW/RVN), а не GRAM.
