#!/usr/bin/env python3
"""
EXPLOSIVE RUST — Официальный Discord-бот сервера.
Функции:
- Автосборка всего Discord-сервера одной командой /setup (категории, каналы, роли, права, панели)
- Полный аудит Discord (входы/выходы, удаления/правки сообщений, войсы, роли, кики/баны/муты -> 🛡・admin-logs)
- Логгер действий администрации в Rust и Discord (-> 📜・логгер-админов)
- Тикет-система (📩・поддержка) с автосохранением транскриптов
- Заявки Creator / Выплаты / Модератор с кнопками Одобрить (автовыдача ролей) / Отклонить
- Верификация игроков (/verify, !verify EXP-XXXXXX, кнопка) -> роль Verified, ✓ у ника, 4-местный /mymini и авто-турели /tl
- Живой статус сервера (/status + автообновление 30с), витрина 10 рангов, RCON-панель и панель рестарта
"""

import asyncio
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks
from dotenv import load_dotenv

from audit_logs import (
    COLOR_AMBER,
    COLOR_BLUE,
    COLOR_CRIMSON,
    COLOR_DARK,
    COLOR_GREEN,
    AuditLogsCog,
    get_configured_channel,
    send_admin_log,
    send_staff_logger,
)
from database import get_int_state, get_state, save_verified_user, set_state
from ranks_data import RANKS
from rcon_client import AsyncRustRcon
from server_builder import build_full_server, deploy_all_panels
from systems import (
    ApplicationDecisionView,
    BotControlPanelView,
    CreatorApplyPanelView,
    ModeratorApplyModal,
    PayoutApplyPanelView,
    RestartPanelView,
    SupportTicketPanelView,
    TicketControlView,
    is_high_staff,
    is_staff,
    update_staff_roster,
)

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

RCON_ENABLED = os.getenv("RCON_ENABLED", "1").strip() not in {"0", "false", "False", "no"}
RCON_HOST = os.getenv("RCON_HOST", "").strip()
RCON_PORT = int(os.getenv("RCON_PORT", "28016") or "28016")
RCON_PASSWORD = os.getenv("RCON_PASSWORD", "").strip()

SERVER_CONNECT = os.getenv("SERVER_CONNECT", "").strip()
STORE_URL = os.getenv("STORE_URL", "").strip()
AUTO_REFRESH_PANELS = os.getenv("AUTO_REFRESH_PANELS", "1").strip() not in {"0", "false", "False", "no"}


def has_public_connect(connect_str: str = "") -> bool:
    val = (connect_str or SERVER_CONNECT).strip().lower()
    return bool(val) and ("localhost" not in val) and ("127.0.0.1" not in val)


def has_public_store(store_str: str = "") -> bool:
    val = (store_str or STORE_URL).strip()
    return val.startswith(("http://", "https://")) and ("explosiverust.gamestores.app" not in val.lower())
VERIFY_ROLE_NAME = os.getenv("VERIFY_ROLE_NAME", "Verified").strip()
ADMIN_ROLE_NAME = os.getenv("ADMIN_ROLE_NAME", "Admin").strip()

ENABLE_PRESENCE_INTENT = os.getenv("ENABLE_PRESENCE_INTENT", "0").strip() in {"1", "true", "True", "yes"}
REPORTS_CHANNEL_ID = int(os.getenv("REPORTS_CHANNEL_ID", "0") or "0")
ADMIN_LOG_CHANNEL_ID = int(os.getenv("ADMIN_LOG_CHANNEL_ID", "0") or "0")
STATUS_CHANNEL_ID = int(os.getenv("STATUS_CHANNEL_ID", "0") or "0")
STATUS_MESSAGE_ID = int(os.getenv("STATUS_MESSAGE_ID", "0") or "0")

LOGO_PATH = (
    BASE_DIR / "assets" / "explosive_logo.png"
    if (BASE_DIR / "assets" / "explosive_logo.png").exists()
    else BASE_DIR.parent / "carbon" / "data" / "explosive_logo.png"
)

REPORT_LOG_RE = re.compile(
    r"\[REPORT\]\s+(?P<reporter>.+?)\s+\((?P<category>[^/]+)/(?P<reason>[^)]+)\)\s*->\s*(?P<target>[^:]+):\s*(?P<details>.*)"
)
RUST_ADMIN_LOG_RE = re.compile(
    r"(?i)(\bkicked\b|\bbanned\b|\bunbanned\b|\bgiving\s|\bgave\s|\bnoclip\b|\bvanish\b|explosive\.verify|c\.usergroup|c\.grant|server\.save|\brestarting\b|\[ExplosiveF1Items\]|\[AdminRadar\])"
)


def is_admin_member(member: discord.abc.User) -> bool:
    return is_high_staff(member, ADMIN_ROLE_NAME)


# === Общая логика верификации ===
async def process_verify_code(
    user: discord.abc.User,
    guild: Optional[discord.Guild],
    raw_code: str,
) -> tuple[bool, str]:
    if not rcon.enabled:
        return False, "Сервер ещё **не открыт** — привязка аккаунта и выдача `/mymini` + `/tl` заработают сразу после открытия!"

    code = raw_code.strip().upper().replace("!VERIFY", "").replace("/VERIFY", "").strip()
    if not re.fullmatch(r"EXP-\d{6}", code):
        return False, "Неверный формат кода. Пример: `EXP-123456` (получите в игре командой `/verify` или в `/menu` -> `Награды`)."

    safe_tag = re.sub(r"[^A-Za-z0-9_.-]", "_", str(user))[:32]
    try:
        resp = await rcon.command(f'explosive.verifycode {code} "{safe_tag}"')
    except Exception as exc:
        return False, f"Не удалось связаться с игровым сервером: `{exc}`"

    if resp.startswith("[OK]"):
        save_verified_user(user.id, str(user), code)

        role_note = ""
        if guild and isinstance(user, discord.Member):
            role_id = get_int_state("role_verified", 0)
            role = guild.get_role(role_id) if role_id else None
            if role is None:
                role = discord.utils.get(guild.roles, name=VERIFY_ROLE_NAME)
            if role:
                try:
                    await user.add_roles(role, reason="EXPLOSIVE RUST верификация")
                    role_note = f"\nРоль **{role.name}** выдана."
                except discord.Forbidden:
                    role_note = "\n*(У бота нет прав выдать роль Verified — проверьте иерархию ролей.)*"

        await send_admin_log(
            bot,
            "Верификация игрока",
            f"{user.mention} (`{user.id}`) подтвердил код `{code}`\n`{resp}`",
            color=COLOR_GREEN,
        )
        return (
            True,
            f"Аккаунт успешно привязан! В игре открыты бесплатно: галочка `✓` у ника, **4-местный супер-коптер `/mymini`** "
            f"и **автозарядка турелей `/tl`** (M249 + 10 000 5.56, SAM Site, гантрапы).{role_note}",
        )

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
        label="Привязать аккаунт (/mymini + /tl)",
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
        if has_public_store(STORE_URL):
            self.add_item(discord.ui.Button(label="Купить на сайте", url=STORE_URL))


class ReportActionView(discord.ui.View):
    def __init__(self, target_name: str = ""):
        super().__init__(timeout=None)
        self.target_name = target_name

    def _resolve_target(self, interaction: discord.Interaction) -> str:
        if self.target_name:
            return self.target_name
        if interaction.message and interaction.message.embeds:
            for f in interaction.message.embeds[0].fields:
                if f.name.strip().lower() == "цель" and f.value:
                    return f.value.strip()
        return ""

    @discord.ui.button(label="Кикнуть", style=discord.ButtonStyle.secondary, custom_id="explosive:rep_kick")
    async def kick_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_staff(interaction.user, ADMIN_ROLE_NAME):
            await interaction.response.send_message("Только для Staff / администрации.", ephemeral=True)
            return
        target = self._resolve_target(interaction)
        if not target:
            await interaction.response.send_message("Не удалось определить цель репорта.", ephemeral=True)
            return
        try:
            resp = await rcon.command(f'kick "{target}" "Репорт в Discord"')
            await interaction.response.send_message(f"Выполнен кик `{target}`: `{resp or 'OK'}`", ephemeral=True)
            await send_staff_logger(
                bot,
                "Кик игрока по репорту",
                f"{interaction.user.mention} кикнул `{target}`",
                color=COLOR_CRIMSON,
            )
            await send_admin_log(
                bot,
                "Кик игрока по репорту",
                f"{interaction.user.mention} кикнул `{target}`",
                color=COLOR_CRIMSON,
            )
        except Exception as exc:
            await interaction.response.send_message(f"Ошибка RCON: `{exc}`", ephemeral=True)

    @discord.ui.button(label="Закрыть репорт", style=discord.ButtonStyle.success, custom_id="explosive:rep_close")
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_staff(interaction.user, ADMIN_ROLE_NAME):
            await interaction.response.send_message("Только для Staff / администрации.", ephemeral=True)
            return
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if interaction.message and interaction.message.embeds:
            emb = interaction.message.embeds[0]
            emb.color = COLOR_GREEN
            emb.set_footer(text=f"Рассмотрено: {interaction.user}")
            await interaction.response.edit_message(embed=emb, view=self)
            await send_staff_logger(
                bot,
                "Репорт закрыт",
                f"{interaction.user.mention} закрыл репорт на `{self._resolve_target(interaction) or '?'}`",
                color=COLOR_GREEN,
            )
        else:
            await interaction.response.send_message("Репорт закрыт.", ephemeral=True)


# === Embed-билдеры ===
def build_rank_embed(rank: dict) -> discord.Embed:
    embed = discord.Embed(
        title=f"EXPLOSIVE RUST · Привилегия {rank['name']}",
        description="\n".join(f"• {p}" for p in rank["perks"]),
        color=COLOR_CRIMSON,
    )
    buy_text = f"[Купить на сайте]({STORE_URL})" if has_public_store(STORE_URL) else "Будет на нашем сайте (скоро)"
    embed.add_field(name="Стоимость", value=f"**{rank['price']}**", inline=True)
    embed.add_field(name="Покупка", value=buy_text, inline=True)
    embed.set_footer(text="EXPLOSIVE RUST x10 000 000 · Покупка доната только на официальном сайте")
    return embed


def build_status_embed(info: Optional[dict]) -> discord.Embed:
    opened = has_public_connect(SERVER_CONNECT)
    if not info:
        if not opened:
            embed = discord.Embed(
                title="EXPLOSIVE RUST · Статус сервера",
                description="Сервер ещё **не открыт** — идёт финальная подготовка к запуску.\nСледите за анонсом открытия в новостях!",
                color=COLOR_CRIMSON,
                timestamp=datetime.now(timezone.utc),
            )
            embed.add_field(name="Статус", value="Скоро открытие", inline=True)
            embed.add_field(name="Формат", value="x10 000 000 · Battlefield / Raid · No Limit", inline=True)
            embed.add_field(name="Подключение", value="Сервер ещё не открыт (IP появится в день запуска)", inline=False)
            embed.set_footer(text="EXPLOSIVE RUST · Сервер ещё не открыт")
            return embed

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
    embed.add_field(name="Статус", value="Онлайн" if opened else "Закрытый тест", inline=True)
    embed.add_field(name="Игроки", value=f"**{players} / {max_players}** (вход: {joining}, очередь: {queued})", inline=True)
    embed.add_field(name="Производительность", value=f"`{fps} FPS` · `{entities:,}` энтити", inline=True)
    if opened:
        embed.add_field(name="Подключение в консоли F1", value=f"```{SERVER_CONNECT}```", inline=False)
    else:
        embed.add_field(name="Подключение", value="Сервер ещё не открыт (IP появится в день запуска)", inline=False)
    embed.set_footer(text="Обновляется автоматически каждые 30 сек · EXPLOSIVE RUST")
    return embed


# === Обработка входящих логов с игрового сервера (Репорты + Админ-логгер Rust) ===
async def handle_rcon_log(msg_type: str, message: str) -> None:
    m = REPORT_LOG_RE.search(message)
    if m:
        ch = get_configured_channel(bot, "ch_reports", REPORTS_CHANNEL_ID)
        if ch:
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
        return

    if RUST_ADMIN_LOG_RE.search(message):
        clean_line = message.strip()
        if len(clean_line) > 5 and not clean_line.startswith("[ExplosiveSkinSync]"):
            await send_staff_logger(
                bot,
                "Rust Server · Событие администрации",
                f"```text\n{clean_line[:1800]}\n```",
                color=COLOR_AMBER,
                footer=f"RCON Type: {msg_type}",
            )


# === Инициализация бота и RCON ===
rcon = AsyncRustRcon(RCON_HOST, RCON_PORT, RCON_PASSWORD, on_log_message=handle_rcon_log, enabled=RCON_ENABLED)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.presences = ENABLE_PRESENCE_INTENT


class ExplosiveBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents, help_command=None)
        self.rcon = rcon
        self.env_admin_log_channel_id = ADMIN_LOG_CHANNEL_ID
        self.is_building_server = False

    def build_status_embed(self, info: Optional[dict]) -> discord.Embed:
        return build_status_embed(info)

    async def refresh_staff_roster(self, guild: discord.Guild) -> None:
        await update_staff_roster(self, guild)

    async def setup_hook(self) -> None:
        # Регистрируем ВСЕ постоянные View (работают после перезапуска бота)
        self.add_view(VerifyPanelView())
        self.add_view(RankCatalogView())
        self.add_view(ReportActionView())
        self.add_view(SupportTicketPanelView())
        self.add_view(TicketControlView())
        self.add_view(CreatorApplyPanelView())
        self.add_view(PayoutApplyPanelView())
        self.add_view(ApplicationDecisionView())
        self.add_view(BotControlPanelView())
        self.add_view(RestartPanelView())

        await self.add_cog(AuditLogsCog(self))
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
    log.info(
        "Бот запущен как %s (ID: %s) | Серверов: %d | RCON: %s",
        bot.user,
        bot.user.id if bot.user else 0,
        len(bot.guilds),
        f"{RCON_HOST}:{RCON_PORT}" if rcon.enabled else "выкл (автономный режим)",
    )
    # Если GUILD_ID не задан в панели хостинга — мгновенно синкаем slash-команды для серверов бота
    if not GUILD_ID and not getattr(bot, "_guilds_synced", False):
        bot._guilds_synced = True
        for g in bot.guilds[:5]:
            try:
                bot.tree.copy_global_to(guild=g)
                synced = await bot.tree.sync(guild=g)
                log.info("Мгновенно синхронизировано %d slash-команд для сервера '%s' (%s)", len(synced), g.name, g.id)
            except Exception as exc:
                log.warning("Не удалось синхронизировать команды для %s: %s", g.id, exc)

    # После каждого обновления / перезапуска бота автоматически обновляем все панели на месте (без дублей)
    if AUTO_REFRESH_PANELS and not getattr(bot, "_panels_auto_refreshed", False):
        bot._panels_auto_refreshed = True
        primary_gid = get_int_state("primary_guild_id", GUILD_ID)
        target_guilds = [g for g in bot.guilds if not primary_gid or g.id == primary_gid] or list(bot.guilds[:3])
        for g in target_guilds:
            try:
                res = await deploy_all_panels(
                    bot,
                    g,
                    verify_view_factory=VerifyPanelView,
                    ranks_view_factory=RankCatalogView,
                    logo_path=LOGO_PATH,
                    server_connect=SERVER_CONNECT,
                    store_url=STORE_URL,
                )
                if res["count"] > 0:
                    log.info(
                        "Автообновление после старта: обновлено %d панелей на сервере '%s' (%s)",
                        res["count"],
                        g.name,
                        ", ".join(res["panels"]),
                    )
                    await send_admin_log(
                        bot,
                        "Бот перезапущен · Панели обновлены автоматически",
                        f"Синхронизировано панелей: **{res['count']}** ({', '.join(res['panels'])}).",
                        color=COLOR_GREEN,
                    )
            except Exception as exc:
                log.warning("Ошибка автообновления панелей на сервере %s: %s", g.id, exc)


@bot.event
async def on_guild_join(guild: discord.Guild) -> None:
    try:
        bot.tree.copy_global_to(guild=guild)
        synced = await bot.tree.sync(guild=guild)
        log.info("Бот добавлен на '%s' (%s), синхронизировано %d slash-команд.", guild.name, guild.id, len(synced))
    except Exception as exc:
        log.warning("Ошибка синка команд при входе на сервер %s: %s", guild.id, exc)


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
    elif not rcon.enabled or not has_public_connect(SERVER_CONNECT):
        await bot.change_presence(
            status=discord.Status.online,
            activity=discord.Activity(type=discord.ActivityType.watching, name="EXPLOSIVE RUST · Скоро открытие"),
        )
    else:
        await bot.change_presence(
            status=discord.Status.dnd,
            activity=discord.Activity(type=discord.ActivityType.watching, name="EXPLOSIVE RUST · Оффлайн"),
        )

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


# === Классические префикс-команды (!verify, !sync, !setup) ===
@bot.command(name="verify")
async def prefix_verify(ctx: commands.Context, code: str = "") -> None:
    ok, msg = await process_verify_code(ctx.author, ctx.guild, code)
    embed = discord.Embed(
        title="Верификация пройдена" if ok else "Ошибка верификации",
        description=msg,
        color=COLOR_GREEN if ok else COLOR_CRIMSON,
    )
    await ctx.reply(embed=embed)


@bot.command(name="sync")
async def prefix_sync(ctx: commands.Context) -> None:
    if not ctx.guild or not is_admin_member(ctx.author):
        return
    bot.tree.copy_global_to(guild=ctx.guild)
    synced = await bot.tree.sync(guild=ctx.guild)
    await ctx.reply(f"Синхронизировано **{len(synced)}** slash-команд для этого сервера. Перезапустите меню `/` в Discord.")


@bot.command(name="setup")
async def prefix_setup(ctx: commands.Context, mode: str = "full") -> None:
    if not ctx.guild or not is_admin_member(ctx.author):
        return
    m = mode.strip().lower()
    if m == "panels":
        status_msg = await ctx.reply("Устанавливаю/обновляю все 11 панелей...")
        res = await deploy_all_panels(
            bot,
            ctx.guild,
            verify_view_factory=VerifyPanelView,
            ranks_view_factory=RankCatalogView,
            logo_path=LOGO_PATH,
            server_connect=SERVER_CONNECT,
            store_url=STORE_URL,
        )
        await status_msg.edit(content=f"Готово! Установлено/обновлено панелей: **{res['count']}** ({', '.join(res['panels'])}).")
        return

    perms = ctx.guild.me.guild_permissions
    if not (perms.administrator or (perms.manage_channels and perms.manage_roles)):
        await ctx.reply("Выдайте роли бота права **Администратор** и поднимите её выше остальных ролей!")
        return
    wipe = m in {"wipe", "clean", "clear", "true", "1"}
    status_msg = await ctx.reply("Собираю сервер и ставлю все 11 панелей...")
    result = await build_full_server(
        bot,
        ctx.guild,
        wipe_existing=wipe,
        create_rank_roles=True,
        keep_channel_id=ctx.channel.id,
        verify_view_factory=VerifyPanelView,
        ranks_view_factory=RankCatalogView,
        logo_path=LOGO_PATH,
        server_connect=SERVER_CONNECT,
        store_url=STORE_URL,
    )
    try:
        await status_msg.edit(
            content=(
                f"Готово! Категорий: **{result['categories']}**, каналов: **{result['channels']}**, ролей: **{result['roles']}**, панелей: **{result['panels']}**.\n"
                f"Панель бота: {result['panel_channel'].mention} | Логи: {result['admin_logs'].mention} и {result['staff_logger'].mention}"
            )
        )
    except Exception:
        pass
    deferred_ch = result.get("deferred_delete_channel")
    if deferred_ch:
        await asyncio.sleep(3)
        try:
            await deferred_ch.delete(reason="EXPLOSIVE RUST !setup wipe")
        except discord.HTTPException:
            pass


# === Проверки прав для slash-команд ===
def admin_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if is_admin_member(interaction.user):
            return True
        await interaction.response.send_message("Команда доступна только High Staff / администрации.", ephemeral=True)
        return False

    return app_commands.check(predicate)


def staff_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if is_staff(interaction.user, ADMIN_ROLE_NAME):
            return True
        await interaction.response.send_message("Команда доступна только Staff / администрации.", ephemeral=True)
        return False

    return app_commands.check(predicate)


# === ЕДИНАЯ КОМАНДА /setup (собирает сервер И ставит все 11 панелей за 1 клик) ===
@bot.tree.command(
    name="setup",
    description="[Админ] Одна команда: собрать весь сервер и установить/обновить ВСЕ 11 панелей и логи",
)
@app_commands.describe(
    mode="Что сделать (по умолчанию: собрать сервер + все панели)",
    create_rank_roles="Создать Discord-роли для 10 донат-рангов SPARK..NUKE? (по умолчанию Да)",
)
@app_commands.choices(
    mode=[
        app_commands.Choice(name="Собрать сервер + все 11 панелей (не удаляя старое)", value="full"),
        app_commands.Choice(name="С нуля: очистить старые каналы + собрать сервер и все панели", value="wipe"),
        app_commands.Choice(name="Только установить / обновить все 11 панелей", value="panels"),
    ]
)
@admin_only()
async def slash_setup(
    interaction: discord.Interaction,
    mode: Optional[app_commands.Choice[str]] = None,
    create_rank_roles: bool = True,
) -> None:
    if not interaction.guild:
        await interaction.response.send_message("Команда работает только на сервере.", ephemeral=True)
        return

    chosen = mode.value if mode else "full"
    await interaction.response.defer(ephemeral=True)

    if chosen == "panels":
        res = await deploy_all_panels(
            bot,
            interaction.guild,
            verify_view_factory=VerifyPanelView,
            ranks_view_factory=RankCatalogView,
            logo_path=LOGO_PATH,
            server_connect=SERVER_CONNECT,
            store_url=STORE_URL,
        )
        embed = discord.Embed(
            title=f"Все панели обновлены ({res['count']})",
            description="\n".join(f"• {name}" for name in res["panels"]) or "Каналы не найдены — сначала выполните `/setup`.",
            color=COLOR_GREEN if res["count"] else COLOR_CRIMSON,
        )
        await interaction.followup.send(embed=embed, ephemeral=True)
        return

    perms = interaction.guild.me.guild_permissions
    if not (perms.administrator or (perms.manage_channels and perms.manage_roles)):
        await interaction.followup.send(
            "У бота не хватает прав! Выдайте роли бота права **Администратор** (и поднимите её выше остальных ролей).",
            ephemeral=True,
        )
        return

    wipe_existing = chosen == "wipe"
    result = await build_full_server(
        bot,
        interaction.guild,
        wipe_existing=wipe_existing,
        create_rank_roles=create_rank_roles,
        keep_channel_id=interaction.channel_id,
        verify_view_factory=VerifyPanelView,
        ranks_view_factory=RankCatalogView,
        logo_path=LOGO_PATH,
        server_connect=SERVER_CONNECT,
        store_url=STORE_URL,
    )

    embed = discord.Embed(
        title="EXPLOSIVE RUST · Сервер и все панели готовы!",
        description=(
            f"• Категорий: **{result['categories']}**\n"
            f"• Каналов (текст + войс): **{result['channels']}**\n"
            f"• Ролей: **{result['roles']}**\n"
            f"• Панелей установлено: **{result['panels']}** (правила, новости, верификация, привилегии, статус, тикеты, creator, выплаты, панель бота, рестарт, состав Staff)\n"
            + (f"• Старых каналов удалено: **{result['deleted']}**\n" if wipe_existing else "")
            + "\n**Логи и управление уже активны:**\n"
            f"• Панель бота → {result['panel_channel'].mention}\n"
            f"• Аудит Discord → {result['admin_logs'].mention}\n"
            f"• Логгер админов → {result['staff_logger'].mention}"
        ),
        color=COLOR_GREEN,
    )
    await interaction.followup.send(embed=embed, ephemeral=True)

    deferred_ch = result.get("deferred_delete_channel")
    if deferred_ch:
        await asyncio.sleep(3)
        try:
            await deferred_ch.delete(reason="EXPLOSIVE RUST /setup wipe")
        except discord.HTTPException:
            pass


# === Пользовательские slash-команды ===
@bot.tree.command(name="verify", description="Привязать Rust и бесплатно получить /mymini, авто-турели /tl и ✓")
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
    donate_note = (
        f"Покупка привилегий — **только на нашем сайте:** [Открыть сайт]({STORE_URL})\n"
        if has_public_store(STORE_URL)
        else "**Покупка доната будет доступна на нашем сайте** (ссылка появится к открытию).\n"
    )
    embed = discord.Embed(
        title="EXPLOSIVE RUST · Привилегии (SPARK → NUKE)",
        description=f"{donate_note}Выберите нужный ранг в меню ниже, чтобы увидеть полный список команд и бонусов.",
        color=COLOR_CRIMSON,
    )
    for idx, r in enumerate(RANKS, start=1):
        embed.add_field(name=f"{idx:02d}. {r['name']} — {r['price']}", value=r["summary"], inline=False)
    await interaction.response.send_message(embed=embed, view=RankCatalogView(), ephemeral=True)


@bot.tree.command(name="apply_mod", description="Подать заявку на должность модератора (Staff)")
async def slash_apply_mod(interaction: discord.Interaction) -> None:
    await interaction.response.send_modal(ModeratorApplyModal())


@bot.tree.command(name="report", description="Отправить жалобу на игрока или баг администрации")
@app_commands.describe(target="Ник или SteamID нарушителя", reason="Причина", details="Подробности")
async def slash_report(interaction: discord.Interaction, target: str, reason: str, details: str) -> None:
    ch = get_configured_channel(bot, "ch_reports", REPORTS_CHANNEL_ID)
    if not ch:
        await interaction.response.send_message(
            "Канал репортов не настроен. Выполните `/setup` или укажите `REPORTS_CHANNEL_ID` в `.env`.",
            ephemeral=True,
        )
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


# === Тикет-команды для Staff ===
@bot.tree.command(name="ticket_add", description="[Staff] Добавить участника в текущий тикет")
@app_commands.describe(member="Участник для добавления")
@staff_only()
async def slash_ticket_add(interaction: discord.Interaction, member: discord.Member) -> None:
    if not isinstance(interaction.channel, discord.TextChannel) or not interaction.channel.name.startswith("ticket-"):
        await interaction.response.send_message("Команду можно использовать только внутри тикета.", ephemeral=True)
        return
    await interaction.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
    await interaction.response.send_message(f"{member.mention} добавлен в тикет.")


@bot.tree.command(name="ticket_remove", description="[Staff] Убрать участника из текущего тикета")
@app_commands.describe(member="Участник для удаления")
@staff_only()
async def slash_ticket_remove(interaction: discord.Interaction, member: discord.Member) -> None:
    if not isinstance(interaction.channel, discord.TextChannel) or not interaction.channel.name.startswith("ticket-"):
        await interaction.response.send_message("Команду можно использовать только внутри тикета.", ephemeral=True)
        return
    await interaction.channel.set_permissions(member, overwrite=None)
    await interaction.response.send_message(f"{member.mention} убран из тикета.")


# === Админ-команды (change-log, игроки, ранги, RCON, анонс вайпа) ===


@bot.tree.command(name="changelog", description="[Админ] Опубликовать обновление в 🛠・change-log")
@app_commands.describe(title="Заголовок/версия (например v2.4)", changes="Список изменений (через ; или с новой строки)")
@admin_only()
async def slash_changelog(interaction: discord.Interaction, title: str, changes: str) -> None:
    ch = get_configured_channel(bot, "ch_changelog", 0) or interaction.channel
    lines = [line.strip() for line in re.split(r"[;\n]+", changes) if line.strip()]
    formatted = "\n".join(f"• {line}" for line in lines)
    embed = discord.Embed(
        title=f"EXPLOSIVE RUST · Change-Log — {title}",
        description=formatted,
        color=COLOR_CRIMSON,
        timestamp=datetime.now(timezone.utc),
    )
    embed.set_footer(text=f"Опубликовал: {interaction.user.display_name}")
    await ch.send(embed=embed)
    await interaction.response.send_message(f"Change-log опубликован в {ch.mention}.", ephemeral=True)


@bot.tree.command(name="players", description="[Staff] Список игроков онлайн на сервере")
@staff_only()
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
@app_commands.describe(
    steamid="SteamID64 игрока",
    group="Группа прав",
    member="Discord-участник (необязательно — выдаст и роль на сервере)",
)
@app_commands.choices(
    group=[app_commands.Choice(name=r["name"], value=r["id"]) for r in RANKS]
    + [app_commands.Choice(name="VERIFIED (/mymini + /tl)", value="verified")]
)
@admin_only()
async def slash_grant(
    interaction: discord.Interaction,
    steamid: str,
    group: app_commands.Choice[str],
    member: Optional[discord.Member] = None,
) -> None:
    await interaction.response.defer(ephemeral=True)
    sid = steamid.strip()
    if not sid.isdigit() or len(sid) != 17:
        await interaction.followup.send("Укажите корректный 17-значный SteamID64.", ephemeral=True)
        return
    cmd = f"explosive.verify {sid} DiscordAdmin" if group.value == "verified" else f"c.usergroup add {sid} {group.value}"
    try:
        resp = await rcon.command(cmd)
        role_note = ""
        if member and interaction.guild:
            key = "role_verified" if group.value == "verified" else f"role_rank_{group.value}"
            rid = get_int_state(key, 0)
            role = interaction.guild.get_role(rid) if rid else discord.utils.find(
                lambda r: r.name.lower() == group.name.lower(), interaction.guild.roles
            )
            if role:
                try:
                    await member.add_roles(role, reason=f"/grant by {interaction.user}")
                    role_note = f"\nDiscord-роль {role.mention} выдана {member.mention}."
                except discord.Forbidden:
                    role_note = "\n*(Не удалось выдать Discord-роль — проверьте иерархию ролей.)*"

        await send_admin_log(
            bot, "Выдача привилегии (/grant)", f"{interaction.user.mention} выдал `{group.name}` игроку `{sid}`.{role_note}", color=COLOR_GREEN
        )
        await send_staff_logger(
            bot, "Выдача привилегии (/grant)", f"{interaction.user.mention} → `{group.name}` (`{sid}`)", color=COLOR_GREEN
        )
        await interaction.followup.send(f"Выдано **`{group.name}`** игроку `{sid}`:{role_note}\n```{resp or 'OK'}```", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


@bot.tree.command(name="revoke", description="[Админ] Снять привилегию или верификацию с игрока")
@app_commands.describe(steamid="SteamID64 игрока", group="Группа прав", member="Discord-участник (необязательно)")
@app_commands.choices(
    group=[app_commands.Choice(name=r["name"], value=r["id"]) for r in RANKS]
    + [app_commands.Choice(name="VERIFIED (/mymini + /tl)", value="verified")]
)
@admin_only()
async def slash_revoke(
    interaction: discord.Interaction,
    steamid: str,
    group: app_commands.Choice[str],
    member: Optional[discord.Member] = None,
) -> None:
    await interaction.response.defer(ephemeral=True)
    sid = steamid.strip()
    cmd = f"explosive.unverify {sid}" if group.value == "verified" else f"c.usergroup remove {sid} {group.value}"
    try:
        resp = await rcon.command(cmd)
        if member and interaction.guild:
            key = "role_verified" if group.value == "verified" else f"role_rank_{group.value}"
            rid = get_int_state(key, 0)
            role = interaction.guild.get_role(rid) if rid else None
            if role and role in member.roles:
                try:
                    await member.remove_roles(role, reason=f"/revoke by {interaction.user}")
                except discord.Forbidden:
                    pass
        await send_admin_log(
            bot, "Снятие привилегии (/revoke)", f"{interaction.user.mention} снял `{group.name}` с `{sid}`.", color=COLOR_AMBER
        )
        await send_staff_logger(
            bot, "Снятие привилегии (/revoke)", f"{interaction.user.mention} снял `{group.name}` с `{sid}`.", color=COLOR_AMBER
        )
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
        await send_staff_logger(bot, "Объявление (/say)", f"{interaction.user.mention}: `{clean}`", color=COLOR_BLUE)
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
        await send_admin_log(bot, "RCON-команда", f"{interaction.user.mention}: `{command}`", color=COLOR_AMBER)
        await send_staff_logger(bot, "RCON-команда", f"{interaction.user.mention}: `{command}`", color=COLOR_AMBER)
        text = (resp or "(пустой ответ)")[:1800]
        await interaction.followup.send(f"```text\n{text}\n```", ephemeral=True)
    except Exception as exc:
        await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


@bot.tree.command(name="wipe_announce", description="[Админ] Опубликовать оформленный анонс вайпа в новости")
@app_commands.describe(title="Заголовок анонса", notes="Что нового / детали вайпа")
@admin_only()
async def slash_wipe_announce(interaction: discord.Interaction, title: str, notes: str) -> None:
    ch = get_configured_channel(bot, "ch_news", 0) or interaction.channel
    connect_block = (
        f"\n\n**Подключение (F1):**\n```{SERVER_CONNECT}```"
        if has_public_connect(SERVER_CONNECT)
        else "\n\n**Подключение:** Сервер ещё не открыт — IP появится в день запуска."
    )
    embed = discord.Embed(
        title=f"EXPLOSIVE RUST · {title}",
        description=f"{notes}{connect_block}",
        color=COLOR_CRIMSON,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name="Формат", value="x10 000 000 · Battlefield · No Limit · Лут x10 000", inline=True)
    embed.add_field(
        name="Донат / Сайт",
        value=f"[Открыть сайт]({STORE_URL})" if has_public_store(STORE_URL) else "На официальном сайте (скоро)",
        inline=True,
    )
    files = []
    if LOGO_PATH.exists():
        files.append(discord.File(str(LOGO_PATH), filename="ex_logo.png"))
        embed.set_thumbnail(url="attachment://ex_logo.png")
    await ch.send(content="@everyone", embed=embed, files=files)
    await interaction.response.send_message(f"Анонс вайпа опубликован в {ch.mention}.", ephemeral=True)


def main() -> None:
    if not DISCORD_TOKEN:
        log.error(
            "Не задан DISCORD_TOKEN! Укажите его в переменных окружения Bothost (Environment Variables) "
            "или в файле %s.",
            BASE_DIR / ".env",
        )
        raise SystemExit(1)
    try:
        bot.run(DISCORD_TOKEN)
    except discord.errors.PrivilegedIntentsRequired:
        log.error(
            "В Discord Developer Portal -> Bot включите тумблеры SERVER MEMBERS INTENT и MESSAGE CONTENT INTENT "
            "(и нажмите Save Changes), затем перезапустите бота."
        )
        raise SystemExit(1)


if __name__ == "__main__":
    main()
