# EXPLOSIVE RUST — Discord-бот (Автосборка сервера + Логи + Тикеты + WebRCON)

Официальный Discord-бот для Rust-сервера **EXPLOSIVE RUST (`x10 000 000 · Battlefield / Raid · No Limit`)**.

## Возможности
- **Автосборка всего Discord-сервера (`/setup_server`)** — за 10 секунд создаёт все категории, текстовые и голосовые каналы, роли (`Owner`, `High Staff`, `Staff`, `Creator`, 10 донат-рангов `SPARK..NUKE`, `Verified`), права доступа и автоматически публикует все интерактивные панели.
- **Полный аудит Discord (`🛡・admin-logs`)** — вход/выход участников, удаление и редактирование сообщений, переходы по войсам, смена ников/ролей, муты/кики/баны, создание/удаление каналов и ролей, транскрипты закрытых тикетов.
- **Логгер администрации (`📜・логгер-админов`)** — все действия Staff/High Staff в Discord (кики, баны, тайм-ауты, тикеты, `/grant`, `/revoke`, `/rcon`, рестарты) + события администрирования из Rust WebRCON.
- **Тикет-система (`📩・поддержка`)** — жалобы на игроков, вопросы/баги, донат-вопросы с приватными каналами, кнопками `Взять тикет` / `Закрыть` и автосохранением `.txt` транскрипта.
- **Система Creator & Staff** — подача заявок в `🎥・стать-креатором`, выплаты в `💰・заявка-на-выплату`, анкеты модераторов (`/apply_mod` или кнопка в `поддержка`) с кнопками `Одобрить` (автовыдача ролей `Creator`/`Staff` и обновление `📋・состав-модерации`) / `Отклонить` с причиной.
- **Панель управления (`⚙・панель-бота`) и рестарт (`🔄・рестарт`)** — кнопки статуса, списка игроков, `/say`, `/grant`, RCON, `server.save`, `restart 60/300`, отмена рестарта.
- **Верификация (`/verify`, `!verify EXP-XXXXXX`, кнопка)** — привязка Discord ↔ Steam, роль `Verified`, галочка `✓` в игре и бесплатный 4-местный `/mymini`.
- **Живой статус (`🟢・статус`)** — автообновление онлайна, FPS и энтити каждые 30 секунд + Rich Presence.

## Быстрый запуск на Bothost (и любом Python-хостинге)

1. В панели **Bothost** подключите GitHub-репозиторий:
   `https://github.com/haseiv/explosive-rust-bot` (ветка `main`).
2. **Главный файл запуска:** `bot.py` (или `main.py` — работают оба).
3. В **Environment Variables** (или создав файл `.env` в файловом менеджере) добавьте:
   - `DISCORD_TOKEN` — токен бота из Discord Developer Portal
   - `GUILD_ID` — ID вашего Discord-сервера *(необязательно: бот сам синхронизирует slash-команды при старте!)*
   - `RCON_HOST`, `RCON_PORT`, `RCON_PASSWORD` — укажете, когда Rust-сервер будет на публичном VPS *(пока не заданы, бот работает в чистом автономном режиме без ошибок в консоли)*
   - `SERVER_CONNECT` — `client.connect IP:PORT`
4. Нажмите **Deploy / Start** и на своём Discord-сервере выполните:
   - `/setup_server wipe_existing:True create_rank_roles:True` *(или `!setup_server wipe`)* — соберёт сервер с нуля.
   - `/setup_server wipe_existing:False` *(или `!setup_server`)* — дособерёт поверх текущих каналов.
   - Если slash-команды не сразу показались — напишите `!sync`.

## Быстрый запуск локально / на VPS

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
   - Включите тумблеры в **Privileged Gateway Intents**:
     - `SERVER MEMBERS INTENT` (обязательно)
     - `MESSAGE CONTENT INTENT` (обязательно)
     - `PRESENCE INTENT` (по желанию — если включили, поставьте `ENABLE_PRESENCE_INTENT=1` в `.env` для онлайн-точек в `состав-модерации`)
2. Вкладка **OAuth2 → URL Generator**:
   - Scopes: `bot`, `applications.commands`
   - Permissions: **`Administrator`** (необходимо для `/setup_server`, создания ролей/каналов и просмотра Audit Log)
   - Пригласите бота на сервер и поднимите роль бота в самый верх списка ролей.

### 3. Заполнение `.env`
Укажите в `.env`:
- `DISCORD_TOKEN` — токен бота
- `GUILD_ID` — ID вашего Discord-сервера (для мгновенного появления slash-команд)
- `RCON_HOST`, `RCON_PORT`, `RCON_PASSWORD` — данные WebRCON вашего Rust-сервера
- `SERVER_CONNECT` — строка подключения (`client.connect IP:PORT`)

*(ID каналов в `.env` заполнять **не нужно** — команда `/setup_server` создаст их сама и сохранит в `bot_data.db`!)*

### 4. Запуск и автосборка сервера
1. Запустите бота (`python bot.py` или `start_bot_windows.bat` / `systemd`).
2. На своём Discord-сервере введите:
   ```
   /setup_server wipe_existing:True create_rank_roles:True
   ```
   - `wipe_existing:True` — очистит стандартные пустые каналы и соберёт структуру с нуля.
   - `wipe_existing:False` — аккуратно добавит недостающие категории/каналы и обновит права, не трогая существующие.
3. Готово — все панели, тикеты, заявки, состав модерации и оба лог-канала (`admin-logs` и `логгер-админов`) заработают мгновенно!

## Структура проекта
- `bot.py` — точка входа, slash-команды, верификация, статус и WebRCON-хуки
- `server_builder.py` — движок автосборки сервера `/setup_server`
- `audit_logs.py` — полный Discord Audit Logger (`admin-logs` + `логгер-админов`)
- `systems.py` — постоянные кнопки/модалки тикетов, заявок Creator/Выплаты/Staff, панель бота, рестарт, авто-ростер
- `database.py` — SQLite-хранилище (`bot_data.db`)
- `rcon_client.py` — асинхронный WebRCON-клиент
- `ranks_data.py` — каталог всех 10 привилегий `SPARK → NUKE`
