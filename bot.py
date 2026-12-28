#!/usr/bin/env python3
"""
EXPLOSIVE RUST — Официальный Discord-бот сервера.
Функции:
- Верификация игроков (кнопка + модальное окно, /verify, !verify EXP-XXXXXX) -> выдаёт роль Verified и /mymini в игре
- Живой статус сервера (/status + автообновляемая панель /setup_status + Rich Presence онлайн-счётчик)
- Интерактивный каталог всех 10 привилегий SPARK -> NUKE (/ranks + /setup_ranks)
- Пересылка внутриигровых репортов [REPORT] из Rust в канал #репорты с кнопками модерации + /report из Discord
- Админ-панель: /players, /grant, /revoke, /rcon, /say, /wipe_announce
"""

import asyncio
import logging
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from ranks_data import RANKS
from rcon_client import AsyncRustRcon

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("explosive.bot")

# === Настройки из .env ===
DISCORD_TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID = int(os.getenv("GUILD_ID", "0") or "0")

RCON_HOST = os.getenv("RCON_HOST", "127.0.0.1").strip()
RCON_PORT = int(os.getenv("RCON_PORT", "28016") or "28016")
RCON_PASSWORD = os.getenv("RCON_PASSWORD", "").strip()

SERVER_CONNECT = os.getenv("SERVER_CONNECT", "client.connect localhost:28015").strip()
STORE_URL = os.getenv("STORE_URL", "https://explosiverust.gamestores.app").strip()
VERIFY_ROLE_NAME = os.getenv("VERIFY_ROLE_NAME", "Verified").strip()
ADMIN_ROLE_NAME = os.getenv("ADMIN_ROLE_NAME", "Admin").strip()

REPORTS_CHANNEL_ID = int(os.getenv("REPORTS_CHANNEL_ID", "0") or "0")
ADMIN_LOG_CHANNEL_ID = int(os.getenv("ADMIN_LOG_CHANNEL_ID", "0") or "0")
STATUS_CHANNEL_ID = int(os.getenv("STATUS_CHANNEL_ID", "0") or "0")
STATUS_MESSAGE_ID = int(os.getenv("STATUS_MESSAGE_ID", "0") or "0")

LOGO_PATH = (
    BASE_DIR / "assets" / "explosive_logo.png"
    if (BASE_DIR / "assets" / "explosive_logo.png").exists()
    else BASE_DIR.parent / "carbon" / "data" / "explosive_logo.png"
)
DB_PATH = BASE_DIR / "bot_data.db"

# Фирменная палитра Unslop Graphite + Crimson
COLOR_CRIMSON = discord.Color.from_rgb(229, 72, 77)   # #e5484d
COLOR_GREEN = discord.Color.from_rgb(76, 195, 138)    # #4cc38a
COLOR_DARK = discord.Color.from_rgb(25, 25, 27)       # #19191b

REPORT_LOG_RE = re.compile(
    r"\[REPORT\]\s+(?P<reporter>.+?)\s+\((?P<category>[^/]+)/(?P<reason>[^)]+)\)\s*->\s*(?P<target>[^:]+):\s*(?P<details>.*)"
)


# === База данных SQLite (связки Discord <-> Steam + сохранённый ID панели статуса) ===
def init_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS verified_users (
            discord_id INTEGER PRIMARY KEY,
            discord_tag TEXT NOT NULL,
            code TEXT NOT NULL,
            verified_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS bot_state (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


db = init_db()


def get_state(key: str, default: str = "") -> str:
    row = db.execute("SELECT value FROM bot_state WHERE key = ?", (key,)).fetchone()
    return row[0] if row else default


def set_state(key: str, value: str) -> None:
    db.execute("INSERT OR REPLACE INTO bot_state(key, value) VALUES (?, ?)", (key, value))
    db.commit()


def is_admin_member(member: discord.abc.User) -> bool:
    if isinstance(member, discord.Member):
        if member.guild_permissions.administrator:
            return True
        return any(r.name.lower() == ADMIN_ROLE_NAME.lower() for r in member.roles)
    return False


# === Общая логика верификации ===
async def process_verify_code(
    user: discord.abc.User,
    guild: Optional[discord.Guild],
    raw_code: str,
) -> tuple[bool, str]:
    code = raw_code.strip().upper().replace("!VERIFY", "").replace("/VERIFY", "").strip()
    if not re.fullmatch(r"EXP-\d{6}", code):
        return False, "Неверный формат кода. Пример: `EXP-123456` (получите в игре командой `/verify` или в `/menu` -> `Награды`)."

    safe_tag = re.sub(r"[^A-Za-z0-9_.-]", "_", str(user))[:32]
    try:
        resp = await rcon.command(f'explosive.verifycode {code} "{safe_tag}"')
    except Exception as exc:
        return False, f"Не удалось связаться с игровым сервером: `{exc}`"

    if resp.startswith("[OK]"):
        db.execute(
            "INSERT OR REPLACE INTO verified_users(discord_id, discord_tag, code, verified_at) VALUES (?, ?, ?, ?)",
            (user.id, str(user), code, datetime.now(timezone.utc).isoformat()),
        )
        db.commit()

        role_note = ""
        if guild and isinstance(user, discord.Member):
            role = discord.utils.get(guild.roles, name=VERIFY_ROLE_NAME)
            if role:
                try:
                    await user.add_roles(role, reason="EXPLOSIVE RUST верификация")
                    role_note = f"\nРоль **{role.name}** выдана."
                except discord.Forbidden:
                    role_note = "\n*(У бота нет прав выдать роль Verified — проверьте иерархию ролей.)*"

        await log_admin_event(f"**Верификация:** {user.mention} (`{user.id}`) подтвердил код `{code}` -> `{resp}`")
        return True, f"Аккаунт успешно привязан! В игре открыта галочка `✓` у ника и бесплатный **4-местный супер-коптер `/mymini`** (бесконечное топливо, быстрый разгон, смена мест на `X`).{role_note}"

    return False, resp or "Код не найден или устарел. Откройте `/verify` в игре и попробуйте снова."


# === Интерактивные модальные окна и кнопки ===
class VerifyCodeModal(discord.ui.Modal, title="Привязка EXPLOSIVE RUST"):
    code_input = discord.ui.TextInput(
        label="Код из игры (/verify или /menu -> Награды)",
        placeholder="EXP-123456",
        min_length=8,
        max_length=16,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        ok, message = await process_verify_code(interaction.user, interaction.guild, self.code_input.value)
        embed = discord.Embed(
            title="Верификация пройдена" if ok else "Ошибка верификации",
            description=message,
            color=COLOR_GREEN if ok else COLOR_CRIMSON,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


class VerifyPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Привязать аккаунт (/mymini)",
        style=discord.ButtonStyle.danger,
        custom_id="explosive:verify_button",
    )
    async def verify_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(VerifyCodeModal())


class RankSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(
                label=f"{idx + 1}. {r['name']} — {r['price']}",
                description=r["summary"][:95],
                value=r["id"],
            )
            for idx, r in enumerate(RANKS)
        ]
        super().__init__(
            placeholder="Выберите привилегию (SPARK -> NUKE)...",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="explosive:rank_select",
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        selected = next((r for r in RANKS if r["id"] == self.values[0]), RANKS[0])
        embed = build_rank_embed(selected)
        await interaction.response.send_message(embed=embed, ephemeral=True)


class RankCatalogView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(RankSelect())
        if STORE_URL.startswith("http"):
            self.add_item(discord.ui.Button(label="Открыть магазин", url=STORE_URL))


class ReportActionView(discord.ui.View):
    def __init__(self, target_name: str):
        super().__init__(timeout=None)
        self.target_name = target_name

    @discord.ui.button(label="Кикнуть", style=discord.ButtonStyle.secondary, custom_id="explosive:rep_kick")
    async def kick_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_admin_member(interaction.user):
            await interaction.response.send_message("Только для администрации.", ephemeral=True)
            return
        try:
            resp = await rcon.command(f'kick "{self.target_name}" "Репорт в Discord"')
            await interaction.response.send_message(f"Выполнен кик `{self.target_name}`: `{resp or 'OK'}`", ephemeral=True)
            await log_admin_event(f"{interaction.user.mention} кикнул `{self.target_name}` по репорту.")
        except Exception as exc:
            await interaction.response.send_message(f"Ошибка RCON: `{exc}`", ephemeral=True)

    @discord.ui.button(label="Закрыть репорт", style=discord.ButtonStyle.success, custom_id="explosive:rep_close")
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_admin_member(interaction.user):
            await interaction.response.send_message("Только для администрации.", ephemeral=True)
            return
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if interaction.message and interaction.message.embeds:
            emb = interaction.message.embeds[0]
            emb.color = COLOR_GREEN
            emb.set_footer(text=f"Рассмотрено: {interaction.user}")
            await interaction.response.edit_message(embed=emb, view=self)
        else:
            await interaction.response.send_message("Репорт закрыт.", ephemeral=True)


# === Embed-билдеры ===
def build_rank_embed(rank: dict) -> discord.Embed:
    embed = discord.Embed(
        title=f"EXPLOSIVE RUST · Привилегия {rank['name']}",
        description="\n".join(f"• {p}" for p in rank["perks"]),
        color=COLOR_CRIMSON,
    )
    embed.add_field(name="Стоимость", value=f"**{rank['price']}**", inline=True)
    embed.add_field(name="Покупка", value=f"[Перейти в магазин]({STORE_URL})", inline=True)
    embed.set_footer(text="EXPLOSIVE RUST x10 000 000 · Все ранги накопительные")
    return embed


def build_status_embed(info: Optional[dict]) -> discord.Embed:
    if not info:
        embed = discord.Embed(
            title="EXPLOSIVE RUST · Статус сервера",
            description="Сервер сейчас **оффлайн** или перезагружается.",
            color=COLOR_DARK,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Подключение (F1)", value=f"```{SERVER_CONNECT}```", inline=False)
        return embed

    players = info.get("Players", 0)
    max_players = info.get("MaxPlayers", 0)
    queued = info.get("Queued", 0)
    joining = info.get("Joining", 0)
    fps = info.get("Framerate", 0)
    entities = info.get("EntityCount", 0)
    hostname = info.get("Hostname", "EXPLOSIVE RUST x10 000 000")

    embed = discord.Embed(
        title=hostname,
        description="Режим **x10 000 000 · Battlefield / Raid · No Limit** · Вечный день · Лут x10 000 · 4-местный Супер-коптер",
        color=COLOR_CRIMSON,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Статус", value="Онлайн", inline=True)
    embed.add_field(name="Игроки", value=f"**{players} / {max_players}** (вход: {joining}, очередь: {queued})", inline=True)
    embed.add_field(name="Производительность", value=f"`{fps} FPS` · `{entities:,}` энтити", inline=True)
    embed.add_field(name="Подключение в консоли F1", value=f"```{SERVER_CONNECT}```", inline=False)
    embed.set_footer(text="Обновляется автоматически каждые 30 сек · EXPLOSIVE RUST")
    return embed


# === Обработка входящих логов с игрового сервера (Репорты -> Discord) ===
async def handle_rcon_log(msg_type: str, message: str) -> None:
    m = REPORT_LOG_RE.search(message)
    if not m or REPORTS_CHANNEL_ID == 0:
        return
    ch = bot.get_channel(REPORTS_CHANNEL_ID)
    if not isinstance(ch, discord.TextChannel):
        return

    embed = discord.Embed(
        title=f"Новый репорт из игры · {m.group('category').strip()}",
        color=COLOR_CRIMSON,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Отправитель", value=m.group("reporter").strip(), inline=True)
    embed.add_field(name="Цель", value=m.group("target").strip(), inline=True)
    embed.add_field(name="Причина", value=m.group("reason").strip(), inline=True)
    embed.add_field(name="Описание", value=m.group("details").strip() or "Без описания", inline=False)
    await ch.send(embed=embed, view=ReportActionView(m.group("target").strip()))


async def log_admin_event(text: str) -> None:
    if ADMIN_LOG_CHANNEL_ID == 0:
        return
    ch = bot.get_channel(ADMIN_LOG_CHANNEL_ID)
    if isinstance(ch, discord.TextChannel):
        embed = discord.Embed(description=text, color=COLOR_DARK, timestamp=datetime.now(timezone.utc))
        await ch.send(embed=embed)


# === Инициализация бота и RCON ===
rcon = AsyncRustRcon(RCON_HOST, RCON_PORT, RCON_PASSWORD, on_log_message=handle_rcon_log)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True


class ExplosiveBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents, help_command=None)

    async def setup_hook(self) -> None:
        self.add_view(VerifyPanelView())
        self.add_view(RankCatalogView())
        await rcon.start()

        if GUILD_ID:
            guild_obj = discord.Object(id=GUILD_ID)
            self.tree.copy_global_to(guild=guild_obj)
            synced = await self.tree.sync(guild=guild_obj)
            log.info("Синхронизировано %d slash-команд для сервера %s", len(synced), GUILD_ID)
        else:
            synced = await self.tree.sync()
            log.info("Синхронизировано %d глобальных slash-команд", len(synced))

        if not status_loop.is_running():
            status_loop.start()

    async def close(self) -> None:
        status_loop.cancel()
        await rcon.stop()
        await super().close()


bot = ExplosiveBot()


@bot.event
async def on_ready() -> None:
    log.info("Бот запущен как %s (ID: %s) | RCON %s:%s", bot.user, bot.user.id if bot.user else 0, RCON_HOST, RCON_PORT)


# === Фоновый цикл обновления статуса и онлайн-панели ===
@tasks.loop(seconds=30)
async def status_loop() -> None:
    info = await rcon.get_server_info()
    if info:
        players = info.get("Players", 0)
        max_p = info.get("MaxPlayers", 0)
        activity = discord.Activity(
            type=discord.ActivityType.watching,
            name=f"EXPLOSIVE x10M · {players}/{max_p}",
        )
        await bot.change_presence(status=discord.Status.online, activity=activity)
    else:
        await bot.change_presence(
            status=discord.Status.dnd,
            activity=discord.Activity(type=discord.ActivityType.watching, name="EXPLOSIVE RUST · Оффлайн"),
        )

    # Обновляем закреплённое сообщение со статусом, если настроено (/setup_status или .env)
    ch_id = int(get_state("status_channel_id", str(STATUS_CHANNEL_ID)) or "0")
    msg_id = int(get_state("status_message_id", str(STATUS_MESSAGE_ID)) or "0")
    if ch_id and msg_id:
        ch = bot.get_channel(ch_id)
        if isinstance(ch, discord.TextChannel):
            try:
                msg = await ch.fetch_message(msg_id)
                await msg.edit(embed=build_status_embed(info))
            except Exception:
                pass


@status_loop.before_loop
async def before_status_loop() -> None:
    await bot.wait_until_ready()


# === Классическая команда !verify (для совместимости с текстом в /menu и /verify) ===
@bot.command(name="verify")
async def prefix_verify(ctx: commands.Context, code: str = "") -> None:
    ok, msg = await process_verify_code(ctx.author, ctx.guild, code)
    embed = discord.Embed(
        title="Верификация пройдена" if ok else "Ошибка верификации",
        description=msg,
        color=COLOR_GREEN if ok else COLOR_CRIMSON,
    )
    await ctx.reply(embed=embed)


# === Slash-команды для всех игроков ===
@bot.tree.command(name="verify", description="Привязать аккаунт Rust и получить бесплатный 4-местный /mymini")
@app_commands.describe(code="Код из игры (например EXP-123456)")
async def slash_verify(interaction: discord.Interaction, code: str) -> None:
    await interaction.response.defer(ephemeral=True)
    ok, msg = await process_verify_code(interaction.user, interaction.guild, code)
    embed = discord.Embed(
        title="Верификация пройдена" if ok else "Ошибка верификации",
        description=msg,
        color=COLOR_GREEN if ok else COLOR_CRIMSON,
    )
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="status", description="Показать текущий онлайн и IP сервера EXPLOSIVE RUST")
async def slash_status(interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    info = await rcon.get_server_info()
    await interaction.followup.send(embed=build_status_embed(info))


@bot.tree.command(name="ranks", description="Посмотреть все 10 привилегий EXPLOSIVE RUST (SPARK -> NUKE)")
async def slash_ranks(interaction: discord.Interaction) -> None:
    embed = discord.Embed(
        title="EXPLOSIVE RUST · Привилегии (SPARK → NUKE)",
        description="Выберите нужный ранг в меню ниже, чтобы увидеть полный список команд и бонусов.",
        color=COLOR_CRIMSON,
    )
    for idx, r in enumerate(RANKS, start=1):
        embed.add_field(name=f"{idx:02d}. {r['name']} — {r['price']}", value=r["summary"], inline=False)
    await interaction.response.send_message(embed=embed, view=RankCatalogView(), ephemeral=True)


@bot.tree.command(name="report", description="Отправить жалобу на игрока или баг администрации")
@app_commands.describe(target="Ник или SteamID нарушителя", reason="Причина", details="Подробности")
async def slash_report(interaction: discord.Interaction, target: str, reason: str, details: str) -> None:
    ch = bot.get_channel(REPORTS_CHANNEL_ID) if REPORTS_CHANNEL_ID else None
    if not isinstance(ch, discord.TextChannel):
        await interaction.response.send_message("Канал репортов не настроен (`REPORTS_CHANNEL_ID` в `.env`).", ephemeral=True)
        return
    embed = discord.Embed(
        title="Новый репорт из Discord",
        color=COLOR_CRIMSON,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Отправитель", value=f"{interaction.user.mention} (`{interaction.user.id}`)", inline=True)
    embed.add_field(name="Цель", value=target, inline=True)
    embed.add_field(name="Причина", value=reason, inline=True)
    embed.add_field(name="Описание", value=details, inline=False)
    await ch.send(embed=embed, view=ReportActionView(target))
    await interaction.response.send_message("Репорт отправлен администрации.", ephemeral=True)


# === Админ-команды (управление панелями, игроками, рангами и RCON) ===
def admin_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if is_admin_member(interaction.user):
            return True
        await interaction.response.send_message("Команда доступна только администрации.", ephemeral=True)
        return False
    return app_commands.check(predicate)


@bot.tree.command(name="setup_verify", description="[Админ] Отправить постоянную панель верификации с кнопкой")
@admin_only()
async def slash_setup_verify(interaction: discord.Interaction) -> None:
    embed = discord.Embed(
        title="Верификация аккаунта · Бесплатный /mymini",
        description=(
            "Привяжите игровой аккаунт Rust к Discord, чтобы получить галочку `✓` возле ника в чате и бесплатный **4-местный супер-коптер `/mymini`** "
            "(быстрый разгон, бесконечное топливо, 2 дополнительных кресла, смена мест на `X`).\n\n"
            "**Как привязать:**\n"
            "1. Зайдите на сервер: `" + SERVER_CONNECT + "`\n"
            "2. Введите `/verify` или откройте `/menu` → `Награды` и скопируйте код `EXP-XXXXXX`\n"
            "3. Нажмите кнопку ниже и вставьте код (или напишите `!verify EXP-XXXXXX`)"
        ),
        color=COLOR_CRIMSON,
    )
    files = []
    if LOGO_PATH.exists():
        files.append(discord.File(str(LOGO_PATH), filename="ex_logo.png"))
        embed.set_thumbnail(url="attachment://ex_logo.png")
    await interaction.channel.send(embed=embed, view=VerifyPanelView(), files=files)
    await interaction.response.send_message("Панель верификации опубликована.", ephemeral=True)


@bot.tree.command(name="setup_ranks", description="[Админ] Опубликовать интерактивную витрину 10 привилегий")
@admin_only()
async def slash_setup_ranks(interaction: discord.Interaction) -> None:
    embed = discord.Embed(
        title="EXPLOSIVE RUST · Привилегии сервера",
        description="Выберите ранг в выпадающем списке ниже — откроются все команды, лимиты, рюкзаки, авиаудары и транспорт.",
        color=COLOR_CRIMSON,
    )
    for idx, r in enumerate(RANKS, start=1):
        embed.add_field(name=f"{idx:02d}. {r['name']} — {r['price']}", value=r["summary"], inline=True)
    files = []
    if LOGO_PATH.exists():
        files.append(discord.File(str(LOGO_PATH), filename="ex_logo.png"))
        embed.set_thumbnail(url="attachment://ex_logo.png")
    await interaction.channel.send(embed=embed, view=RankCatalogView(), files=files)
    await interaction.response.send_message("Витрина привилегий опубликована.", ephemeral=True)


@bot.tree.command(name="setup_status", description="[Админ] Опубликовать автообновляемую панель статуса сервера")
@admin_only()
async def slash_setup_status(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    info = await rcon.get_server_info()
    msg = await interaction.channel.send(embed=build_status_embed(info))
    set_state("status_channel_id", str(interaction.channel.id))
    set_state("status_message_id", str(msg.id))
    await interaction.followup.send("Автообновляемая панель статуса установлена в этом канале.", ephemeral=True)


@bot.tree.command(name="players", description="[Админ] Список игроков онлайн на сервере")
@admin_only()
async def slash_players(interaction: discord.Interaction) -> None:
    await interaction.response.defer(ephemeral=True)
    players = await rcon.get_players()
    if not players:
        await interaction.followup.send("На сервере сейчас нет игроков (или сервер оффлайн).", ephemeral=True)
        return
    lines = [
        f"• **{p.get('DisplayName', '?')}** (`{p.get('SteamID', '')}`) — пинг `{p.get('Ping', 0)}ms`, онлайн `{int(p.get('ConnectedSeconds', 0)) // 60}м`"
        for p in players[:30]
    ]
    embed = discord.Embed(
        title=f"Игроки онлайн ({len(players)})",
        description="\n".join(lines),
        color=COLOR_CRIMSON,
    )
    await interaction.followup.send(embed=embed, ephemeral=True)


@bot.tree.command(name="grant", description="[Админ] Выдать игроку привилегию или верификацию")
@app_commands.describe(steamid="SteamID64 игрока", group="Группа прав")
@app_commands.choices(
    group=[app_commands.Choice(name=r["name"], value=r["id"]) for r in RANKS]
    + [app_commands.Choice(name="VERIFIED (/mymini)", value="verified")]
)
@admin_only()
async def slash_grant(interaction: discord.Interaction, steamid: str, group: app_commands.Choice[str]) -> None:
    await interaction.response.defer(ephemeral=True)
    sid = steamid.strip()
    if not sid.isdigit() or len(sid) != 17:
        await interaction.followup.send("Укажите корректный 17-значный SteamID64.", ephemeral=True)
        return
    cmd = f"explosive.verify {sid} DiscordAdmin" if group.value == "verified" else f"c.usergroup add {sid} {group.value}"
    try:
        resp = await rcon.command(cmd)
        await log_admin_event(f"{interaction.user.mention} выдал `{group.name}` игроку `{sid}`.")
        await interaction.followup.send(f"Выдано **`{group.name}`** игроку `{sid}`:\n```{resp or 'OK'}```", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


@bot.tree.command(name="revoke", description="[Админ] Снять привилегию или верификацию с игрока")
@app_commands.describe(steamid="SteamID64 игрока", group="Группа прав")
@app_commands.choices(
    group=[app_commands.Choice(name=r["name"], value=r["id"]) for r in RANKS]
    + [app_commands.Choice(name="VERIFIED (/mymini)", value="verified")]
)
@admin_only()
async def slash_revoke(interaction: discord.Interaction, steamid: str, group: app_commands.Choice[str]) -> None:
    await interaction.response.defer(ephemeral=True)
    sid = steamid.strip()
    cmd = f"explosive.unverify {sid}" if group.value == "verified" else f"c.usergroup remove {sid} {group.value}"
    try:
        resp = await rcon.command(cmd)
        await log_admin_event(f"{interaction.user.mention} снял `{group.name}` с игрока `{sid}`.")
        await interaction.followup.send(f"Снято **`{group.name}`** с `{sid}`:\n```{resp or 'OK'}```", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


@bot.tree.command(name="say", description="[Админ] Отправить объявление в игровой чат Rust")
@app_commands.describe(message="Текст объявления")
@admin_only()
async def slash_say(interaction: discord.Interaction, message: str) -> None:
    await interaction.response.defer(ephemeral=True)
    clean = message.replace('"', "'")
    try:
        await rcon.command(f'say <color=#e5484d>[EXPLOSIVE RUST]</color> {clean}')
        await interaction.followup.send(f"Отправлено в чат сервера: `{clean}`", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


@bot.tree.command(name="rcon", description="[Админ] Выполнить произвольную RCON-команду на сервере")
@app_commands.describe(command="Команда консоли Rust / Carbon")
@admin_only()
async def slash_rcon(interaction: discord.Interaction, command: str) -> None:
    await interaction.response.defer(ephemeral=True)
    try:
        resp = await rcon.command(command)
        await log_admin_event(f"{interaction.user.mention} RCON: `{command}`")
        text = (resp or "(пустой ответ)")[:1800]
        await interaction.followup.send(f"```text\n{text}\n```", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


@bot.tree.command(name="wipe_announce", description="[Админ] Опубликовать оформленный анонс вайпа в этом канале")
@app_commands.describe(title="Заголовок анонса", notes="Что нового / детали вайпа")
@admin_only()
async def slash_wipe_announce(interaction: discord.Interaction, title: str, notes: str) -> None:
    embed = discord.Embed(
        title=f"EXPLOSIVE RUST · {title}",
        description=f"{notes}\n\n**Подключение (F1):**\n```{SERVER_CONNECT}```",
        color=COLOR_CRIMSON,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Формат", value="x10 000 000 · Battlefield · No Limit · Лут x10 000", inline=True)
    embed.add_field(name="Магазин", value=STORE_URL, inline=True)
    files = []
    if LOGO_PATH.exists():
        files.append(discord.File(str(LOGO_PATH), filename="ex_logo.png"))
        embed.set_thumbnail(url="attachment://ex_logo.png")
    await interaction.channel.send(content="@everyone", embed=embed, files=files)
    await interaction.response.send_message("Анонс вайпа опубликован.", ephemeral=True)


if __name__ == "__main__":
    if not DISCORD_TOKEN:
        log.error("Заполните DISCORD_TOKEN в файле %s!", BASE_DIR / ".env")
        raise SystemExit(1)
    bot.run(DISCORD_TOKEN)
