# EXPLOSIVE RUST — Discord-бот

Официальный Discord-бот для Rust-сервера **EXPLOSIVE RUST (`x10 000 000 · Battlefield / Raid · No Limit`)** с прямой интеграцией через WebRCON.

## Возможности
- **Верификация игроков (`/verify`, `!verify EXP-XXXXXX`, кнопка в `#верификация`)** — привязывает Discord ↔ Steam, выдаёт роль `Verified`, зелёную галочку `✓` у ника в игре и бесплатный 4-местный супер-коптер `/mymini`.
- **Живой статус сервера (`/status`, `/setup_status`)** — автообновляемая каждые 30 секунд карточка онлайна, FPS, энтити и IP-подключения + Rich Presence бота.
- **Интерактивный каталог привилегий (`/ranks`, `/setup_ranks`)** — витрина всех 10 рангов `SPARK → NUKE` с выпадающим списком.
- **Система репортов (`/report` + приём `[REPORT]` из игры)** — мгновенная пересылка жалоб в `#репорты` с кнопками `Кикнуть` и `Закрыть репорт`.
- **Админ-панель** — `/players`, `/grant`, `/revoke`, `/say`, `/rcon`, `/wipe_announce` + аудит в `#админ-логи`.

## Быстрый запуск

### 1. Клонирование и зависимости
```bash
git clone https://github.com/haseiv/explosive-rust-bot.git
cd explosive-rust-bot
pip install -r requirements.txt
cp .env.example .env
```

### 2. Настройка Discord-приложения
1. Откройте https://discord.com/developers/applications → **New Application** → **Bot**:
   - Нажмите **Reset Token** и вставьте токен в `.env` (`DISCORD_TOKEN=...`).
   - Включите оба тумблера в **Privileged Gateway Intents**:
     - `SERVER MEMBERS INTENT`
     - `MESSAGE CONTENT INTENT`
2. Вкладка **OAuth2 → URL Generator**:
   - Scopes: `bot`, `applications.commands`
   - Permissions: `Manage Roles`, `Send Messages`, `Embed Links`, `Attach Files`, `Read Message History`
   - Пригласите бота на сервер и поднимите роль бота **выше** роли `Verified`.

### 3. Заполнение `.env`
Укажите в `.env`:
- `DISCORD_TOKEN` — токен бота
- `GUILD_ID` — ID вашего Discord-сервера (для мгновенного появления slash-команд)
- `RCON_HOST`, `RCON_PORT`, `RCON_PASSWORD` — данные WebRCON вашего Rust-сервера
- `SERVER_CONNECT` — строка подключения (`client.connect IP:PORT`)
- `REPORTS_CHANNEL_ID`, `ADMIN_LOG_CHANNEL_ID` — ID каналов для репортов и админ-логов

### 4. Запуск
- **Windows:** запустите `start_bot_windows.bat` или `python bot.py`
- **Ubuntu 24.04 VPS (systemd):**
  ```bash
  sudo cp explosive-discord-bot.service /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl enable --now explosive-discord-bot
  ```

## Первичная настройка каналов (в Discord)
- В `#верификация` выполните `/setup_verify` — постоянная панель привязки аккаунта.
- В `#привилегии` выполните `/setup_ranks` — интерактивная витрина 10 привилегий.
- В `#статус` выполните `/setup_status` — автообновляемый мониторинг сервера.
