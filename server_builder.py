#!/usr/bin/env python3
"""
Автосборка Discord-сервера EXPLOSIVE RUST по шаблону (категории, каналы, роли,
права доступа, интерактивные панели, тикеты, заявки и все логгеры) одной командой /setup.
"""

import asyncio
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import discord
from discord.ext import commands

from audit_logs import COLOR_CRIMSON, COLOR_GREEN, send_admin_log
from database import get_int_state, set_state
from ranks_data import RANKS
from systems import (
    BotControlPanelView,
    CreatorApplyPanelView,
    PayoutApplyPanelView,
    RestartPanelView,
    SupportTicketPanelView,
    update_staff_roster,
)

log = logging.getLogger("explosive.builder")

RANK_ROLE_COLORS: dict[str, int] = {
    "nuke": 0xFF1744,
    "warhead": 0xFF4500,
    "napalm": 0xFF6B1A,
    "mortar": 0xF59E0B,
    "c4": 0xEAB308,
    "dynamite": 0x84CC16,
    "molotov": 0x22C55E,
    "grenade": 0x06B6D4,
    "firework": 0x3B82F6,
    "spark": 0xA855F7,
}


def _norm(name: str) -> str:
    return "".join(ch for ch in name.lower() if ch.isalnum() or ch in "-_")


async def _ensure_role(
    guild: discord.Guild,
    state_key: str,
    name: str,
    color_hex: int,
    *,
    hoist: bool = False,
    mentionable: bool = False,
    permissions: Optional[discord.Permissions] = None,
) -> discord.Role:
    saved_id = get_int_state(state_key, 0)
    role = guild.get_role(saved_id) if saved_id else None
    if role is None:
        role = discord.utils.find(lambda r: r.name.lower() == name.lower(), guild.roles)

    if role is None:
        kwargs = {
            "name": name,
            "colour": discord.Colour(color_hex),
            "hoist": hoist,
            "mentionable": mentionable,
            "reason": "EXPLOSIVE RUST /setup",
        }
        if permissions is not None:
            kwargs["permissions"] = permissions
        role = await guild.create_role(**kwargs)
        await asyncio.sleep(0.2)
    else:
        try:
            edit_kwargs = {"colour": discord.Colour(color_hex), "hoist": hoist}
            if permissions is not None and not role.managed:
                edit_kwargs["permissions"] = permissions
            await role.edit(**edit_kwargs, reason="EXPLOSIVE RUST /setup sync")
        except discord.HTTPException:
            pass

    set_state(state_key, role.id)
    return role


async def _ensure_category(
    guild: discord.Guild,
    state_key: str,
    name: str,
    overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite],
) -> discord.CategoryChannel:
    saved_id = get_int_state(state_key, 0)
    cat = guild.get_channel(saved_id) if saved_id else None
    if not isinstance(cat, discord.CategoryChannel):
        cat = discord.utils.find(
            lambda c: isinstance(c, discord.CategoryChannel) and c.name.lower() == name.lower(),
            guild.categories,
        )
    if cat is None:
        cat = await guild.create_category(name=name, overwrites=overwrites, reason="EXPLOSIVE RUST /setup")
        await asyncio.sleep(0.25)
    else:
        await cat.edit(name=name, overwrites=overwrites, reason="EXPLOSIVE RUST /setup sync")
    set_state(state_key, cat.id)
    return cat


async def _ensure_text_channel(
    guild: discord.Guild,
    state_key: str,
    name: str,
    category: discord.CategoryChannel,
    overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite],
    *,
    topic: str = "",
    slowmode: int = 0,
    is_news: bool = False,
) -> discord.TextChannel:
    saved_id = get_int_state(state_key, 0)
    ch = guild.get_channel(saved_id) if saved_id else None
    if not isinstance(ch, discord.TextChannel):
        target_norm = _norm(name)
        ch = discord.utils.find(
            lambda c: isinstance(c, discord.TextChannel) and _norm(c.name) == target_norm,
            guild.text_channels,
        )

    want_news = is_news and ("NEWS" in guild.features)
    if ch is None:
        try:
            ch = await guild.create_text_channel(
                name=name,
                category=category,
                overwrites=overwrites,
                topic=topic or None,
                slowmode_delay=slowmode,
                news=want_news,
                reason="EXPLOSIVE RUST /setup",
            )
        except discord.HTTPException:
            ch = await guild.create_text_channel(
                name=name,
                category=category,
                overwrites=overwrites,
                topic=topic or None,
                slowmode_delay=slowmode,
                reason="EXPLOSIVE RUST /setup",
            )
        await asyncio.sleep(0.25)
    else:
        try:
            await ch.edit(
                name=name,
                category=category,
                overwrites=overwrites,
                topic=topic or None,
                slowmode_delay=slowmode,
                reason="EXPLOSIVE RUST /setup sync",
            )
        except discord.HTTPException:
            pass

    set_state(state_key, ch.id)
    return ch


async def _ensure_voice_channel(
    guild: discord.Guild,
    state_key: str,
    name: str,
    category: discord.CategoryChannel,
    overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite],
    *,
    stage: bool = False,
) -> discord.abc.GuildChannel:
    saved_id = get_int_state(state_key, 0)
    ch = guild.get_channel(saved_id) if saved_id else None
    if not isinstance(ch, (discord.VoiceChannel, discord.StageChannel)):
        target_norm = _norm(name)
        ch = discord.utils.find(
            lambda c: isinstance(c, (discord.VoiceChannel, discord.StageChannel)) and _norm(c.name) == target_norm,
            guild.channels,
        )

    if ch is None:
        if stage and ("COMMUNITY" in guild.features):
            try:
                ch = await guild.create_stage_channel(
                    name=name,
                    category=category,
                    overwrites=overwrites,
                    reason="EXPLOSIVE RUST /setup",
                )
            except discord.HTTPException:
                ch = await guild.create_voice_channel(
                    name=name,
                    category=category,
                    overwrites=overwrites,
                    reason="EXPLOSIVE RUST /setup",
                )
        else:
            ch = await guild.create_voice_channel(
                name=name,
                category=category,
                overwrites=overwrites,
                reason="EXPLOSIVE RUST /setup",
            )
        await asyncio.sleep(0.25)
    else:
        try:
            await ch.edit(
                name=name,
                category=category,
                overwrites=overwrites,
                reason="EXPLOSIVE RUST /setup sync",
            )
        except discord.HTTPException:
            pass

    set_state(state_key, ch.id)
    return ch


def _has_public_store(store_url: str) -> bool:
    val = (store_url or "").strip()
    return val.startswith(("http://", "https://")) and ("explosiverust.gamestores.app" not in val.lower())


async def _ensure_panel_message(
    channel: discord.TextChannel,
    msg_state_key: str,
    embed: discord.Embed,
    *,
    view: Optional[discord.ui.View] = None,
    logo_path: Optional[Path] = None,
) -> discord.Message:
    target: Optional[discord.Message] = None
    saved_id = get_int_state(msg_state_key, 0)
    if saved_id:
        try:
            target = await channel.fetch_message(saved_id)
        except Exception:
            target = None

    # Если bot_data.db сбросилась при редеплое хостинга — ищем существующую панель бота в канале, чтобы не плодить дубли
    if target is None and channel.guild.me:
        try:
            async for hist_msg in channel.history(limit=12):
                if hist_msg.author.id == channel.guild.me.id and hist_msg.embeds:
                    target = hist_msg
                    break
        except Exception:
            target = None

    if target is not None:
        has_logo_att = any(a.filename == "ex_logo.png" for a in target.attachments)
        try:
            if logo_path and logo_path.exists():
                embed.set_thumbnail(url="attachment://ex_logo.png")
                if has_logo_att:
                    await target.edit(embed=embed, view=view)
                else:
                    await target.edit(
                        embed=embed,
                        view=view,
                        attachments=[discord.File(str(logo_path), filename="ex_logo.png")],
                    )
            else:
                await target.edit(embed=embed, view=view)
            set_state(msg_state_key, target.id)
            return target
        except Exception:
            pass

    files = []
    if logo_path and logo_path.exists():
        files.append(discord.File(str(logo_path), filename="ex_logo.png"))
        embed.set_thumbnail(url="attachment://ex_logo.png")

    msg = await channel.send(embed=embed, view=view, files=files)
    set_state(msg_state_key, msg.id)
    return msg


async def _find_text_channel(
    guild: discord.Guild,
    state_key: str,
    fallback_name: str,
) -> Optional[discord.TextChannel]:
    saved_id = get_int_state(state_key, 0)
    ch = guild.get_channel(saved_id) if saved_id else None
    if not isinstance(ch, discord.TextChannel):
        target_norm = _norm(fallback_name)
        ch = discord.utils.find(
            lambda c: isinstance(c, discord.TextChannel) and _norm(c.name) == target_norm,
            guild.text_channels,
        )
        if ch:
            set_state(state_key, ch.id)
    return ch


def _has_public_connect(server_connect: str) -> bool:
    val = (server_connect or "").strip().lower()
    return bool(val) and ("localhost" not in val) and ("127.0.0.1" not in val)


async def deploy_all_panels(
    bot: commands.Bot,
    guild: discord.Guild,
    *,
    verify_view_factory,
    ranks_view_factory,
    logo_path: Optional[Path] = None,
    server_connect: str = "",
    store_url: str = "",
) -> dict:
    """Устанавливает или обновляет ВСЕ 11 панелей и инфо-карточек одной операцией."""
    ch_rules = await _find_text_channel(guild, "ch_rules", "📜・правила")
    ch_news = await _find_text_channel(guild, "ch_news", "📢・новости")
    ch_verify = await _find_text_channel(guild, "ch_verify", "✅・верификация")
    ch_ranks = await _find_text_channel(guild, "ch_ranks", "💎・привилегии")
    ch_status = await _find_text_channel(guild, "ch_status", "🟢・статус")
    ch_support = await _find_text_channel(guild, "ch_support", "📩・поддержка")
    ch_reports = await _find_text_channel(guild, "ch_reports", "🚨・репорты-игры")
    ch_become_creator = await _find_text_channel(guild, "ch_become_creator", "🎥・стать-креатором")
    ch_payout_req = await _find_text_channel(guild, "ch_payout_req", "💰・заявка-на-выплату")
    ch_bot_panel = await _find_text_channel(guild, "ch_bot_panel", "⚙・панель-бота")
    ch_admin_logs = await _find_text_channel(guild, "ch_admin_logs", "🛡・admin-logs")
    ch_restart = await _find_text_channel(guild, "ch_restart", "🔄・рестарт")
    ch_staff_logger = await _find_text_channel(guild, "ch_staff_logger", "📜・логгер-админов")
    ch_staff_roster = await _find_text_channel(guild, "ch_staff_roster", "📋・состав-модерации")

    updated: list[str] = []

    if ch_rules:
        sup_ref = ch_support.mention if ch_support else "`поддержка`"
        ver_ref = ch_verify.mention if ch_verify else "`верификация`"
        rules_embed = discord.Embed(
            title="EXPLOSIVE RUST · Правила сервера и Discord",
            description=(
                "**1. Игровой сервер (x10 000 000 · No Limit)**\n"
                "• **1.1** Запрещены любые читы, макросы, софт и эксплойты багов карты/текстур — перманентный бан.\n"
                "• **1.2** Игра с читером в команде или помощь читеру — бан всей тимы.\n"
                "• **1.3** Лимита на размер клана нет (**No Limit**), рейды и PvP 24/7.\n"
                "• **1.4** Запрещена реклама сторонних проектов, продажа вещей за реал и спам в чате.\n\n"
                "**2. Discord-сервер**\n"
                "• **2.1** Уважайте участников и администрацию, без докса, угроз и NSFW.\n"
                f"• **2.2** Для жалоб, багов и вопросов по донату открывайте тикет в {sup_ref}.\n"
                f"• **2.3** Привяжите аккаунт в {ver_ref}, чтобы бесплатно получить галочку `✓`, 4-местный `/mymini` и автозарядку турелей `/tl`."
            ),
            color=COLOR_CRIMSON,
        )
        rules_embed.set_footer(text="Незнание правил не освобождает от ответственности · EXPLOSIVE RUST")
        await _ensure_panel_message(ch_rules, "msg_rules", rules_embed, logo_path=logo_path)
        updated.append("Правила")

    opened = _has_public_connect(server_connect)
    store_ready = _has_public_store(store_url)

    if ch_news:
        connect_line = (
            f"**Подключение в консоли F1:**\n```{server_connect}```\n"
            if opened
            else "**Статус:** Сервер ещё **не открыт** — скоро запуск! IP подключения появится здесь в день открытия.\n\n"
        )
        store_line = (
            f"• Донат и привилегии на сайте → [Перейти на сайт]({store_url}) ({ch_ranks.mention if ch_ranks else '`привилегии`'})\n"
            if store_ready
            else f"• Привилегии `SPARK → NUKE` → {ch_ranks.mention if ch_ranks else '`привилегии`'} *(покупка доната будет на нашем сайте)*\n"
        )
        news_embed = discord.Embed(
            title="EXPLOSIVE RUST · x10 000 000 BATTLEFIELD",
            description=(
                "Добро пожаловать на официальный Discord-сервер **EXPLOSIVE RUST**!\n\n"
                f"{connect_line}"
                f"• Бесплатно за верификацию: 4-местный `/mymini`, авто-турели `/tl` и `✓` → {ch_verify.mention if ch_verify else '`верификация`'}\n"
                f"{store_line}"
                f"• Статус сервера → {ch_status.mention if ch_status else '`статус`'}\n"
                f"• Поддержка, жалобы и заявки в Staff → {ch_support.mention if ch_support else '`поддержка`'}\n"
                f"• Партнёрка для ютуберов/тиктокеров → {ch_become_creator.mention if ch_become_creator else '`стать-креатором`'}"
            ),
            color=COLOR_CRIMSON,
        )
        await _ensure_panel_message(ch_news, "msg_news_welcome", news_embed, logo_path=logo_path)
        updated.append("Новости")

    if ch_verify and verify_view_factory:
        step1 = (
            f"1. Зайдите на сервер: `{server_connect}`\n"
            if opened
            else "1. **Сервер ещё не открыт** — привязка станет доступна сразу после открытия сервера\n"
        )
        verify_embed = discord.Embed(
            title="Верификация аккаунта · Бесплатно /mymini + /tl + ✓",
            description=(
                "Привяжите игровой аккаунт Rust к Discord, чтобы **БЕСПЛАТНО** получить:\n"
                "• **4-местный супер-коптер `/mymini`** (бесконечное топливо, быстрый разгон)\n"
                "• **Автозарядку турелей `/tl`** (M249 + 10 000 5.56, 8 пресетов, SAM Site, гантрапы)\n"
                "• **Зелёную галочку `✓`** возле ника в чате\n\n"
                "**Как привязать:**\n"
                f"{step1}"
                "2. Введите `/verify` или откройте `/menu` → `Награды` и скопируйте код `EXP-XXXXXX`\n"
                "3. Нажмите кнопку ниже и вставьте код (или напишите `!verify EXP-XXXXXX`)"
            ),
            color=COLOR_CRIMSON,
        )
        await _ensure_panel_message(
            ch_verify, "msg_verify_panel", verify_embed, view=verify_view_factory(), logo_path=logo_path
        )
        updated.append("Верификация")

    if ch_ranks and ranks_view_factory:
        donate_header = (
            f"Покупка всех привилегий — **только на нашем сайте:** [Открыть сайт]({store_url})\n"
            if store_ready
            else "**Покупка доната будет доступна на нашем сайте** (ссылка появится к открытию сервера; покупка через ЛС не проводится).\n"
        )
        ranks_embed = discord.Embed(
            title="EXPLOSIVE RUST · Привилегии сервера (SPARK → NUKE)",
            description=(
                f"{donate_header}"
                "Выберите ранг в выпадающем списке ниже, чтобы посмотреть все команды, лимиты, рюкзаки, киты и транспорт."
            ),
            color=COLOR_CRIMSON,
        )
        for idx, r in enumerate(RANKS, start=1):
            ranks_embed.add_field(name=f"{idx:02d}. {r['name']} — {r['price']}", value=r["summary"], inline=True)
        ranks_embed.set_footer(text="Официальный донат — только на сайте EXPLOSIVE RUST")
        await _ensure_panel_message(
            ch_ranks, "msg_ranks_panel", ranks_embed, view=ranks_view_factory(), logo_path=logo_path
        )
        updated.append("Привилегии")

    if ch_status:
        info = await bot.rcon.get_server_info()
        status_embed = bot.build_status_embed(info)
        status_msg = await _ensure_panel_message(ch_status, "status_message_id", status_embed)
        set_state("status_channel_id", ch_status.id)
        set_state("status_message_id", status_msg.id)
        updated.append("Статус")

    if ch_support:
        support_embed = discord.Embed(
            title="Поддержка · Жалобы · Заявки в Staff",
            description=(
                "Выберите нужную кнопку ниже — бот создаст **приватный тикет**, который видят только вы и модерация:\n\n"
                "• **Жалоба на игрока** — читы, багоюз, нарушения правил\n"
                "• **Вопрос / Баг** — технические проблемы на сервере\n"
                "• **Покупка / Донат** — вопросы по покупкам на сайте (сам донат оформляется только на сайте)\n"
                "• **Заявка в Staff** — анкета на должность модератора"
            ),
            color=COLOR_CRIMSON,
        )
        support_embed.set_footer(text="Все закрытые тикеты автоматически сохраняются с транскриптом")
        await _ensure_panel_message(
            ch_support, "msg_support_panel", support_embed, view=SupportTicketPanelView(), logo_path=logo_path
        )
        updated.append("Тикеты / Поддержка")

    if ch_become_creator:
        creator_embed = discord.Embed(
            title="Стать Creator (YouTube / TikTok / Twitch)",
            description=(
                "Снимаете ролики, шортсы или стримы по Rust? Получите роль **Creator**, бесплатную привилегию на сервере и выплаты за просмотры!\n\n"
                "Нажмите кнопку ниже и заполните короткую анкету — заявка сразу попадёт к High Staff."
            ),
            color=COLOR_CRIMSON,
        )
        await _ensure_panel_message(
            ch_become_creator, "msg_creator_panel", creator_embed, view=CreatorApplyPanelView(), logo_path=logo_path
        )
        updated.append("Стать Creator")

    if ch_payout_req:
        payout_embed = discord.Embed(
            title="Заявка на выплату · Creator Program",
            description=(
                "Опубликовали ролик или провели стрим по **EXPLOSIVE RUST**?\n"
                "Нажмите кнопку ниже, укажите ссылку, просмотры и реквизиты — High Staff проверит и отметит выплату."
            ),
            color=COLOR_GREEN,
        )
        await _ensure_panel_message(ch_payout_req, "msg_payout_panel", payout_embed, view=PayoutApplyPanelView())
        updated.append("Выплаты Creator")

    if ch_bot_panel:
        logs_line = " · ".join(
            ch.mention for ch in (ch_admin_logs, ch_staff_logger, ch_reports) if ch is not None
        ) or "не настроены"
        panel_embed = discord.Embed(
            title="Панель управления EXPLOSIVE RUST Bot",
            description=(
                "Быстрое управление игровым сервером и Discord прямо из этого канала (доступно только **High Staff / Owner**):\n"
                "• Просмотр статуса и списка игроков онлайн\n"
                "• Отправка объявлений `/say`, выдача рангов `/grant`, произвольный RCON\n"
                "• Обновление списка `состав-модерации`\n\n"
                f"**Активные лог-каналы:** {logs_line}"
            ),
            color=COLOR_CRIMSON,
        )
        await _ensure_panel_message(ch_bot_panel, "msg_bot_panel", panel_embed, view=BotControlPanelView())
        updated.append("Панель бота")

    if ch_restart:
        restart_embed = discord.Embed(
            title="Управление рестартом Rust-сервера",
            description=(
                "Используйте кнопки ниже для безопасного сохранения мира и перезапуска сервера через WebRCON.\n"
                "Каждое нажатие автоматически фиксируется в `admin-logs` и `логгер-админов`."
            ),
            color=COLOR_CRIMSON,
        )
        await _ensure_panel_message(ch_restart, "msg_restart_panel", restart_embed, view=RestartPanelView())
        updated.append("Панель рестарта")

    if ch_staff_roster:
        await update_staff_roster(bot, guild)
        updated.append("Состав модерации")

    return {"count": len(updated), "panels": updated}


async def build_full_server(
    bot: commands.Bot,
    guild: discord.Guild,
    *,
    wipe_existing: bool = False,
    create_rank_roles: bool = True,
    keep_channel_id: Optional[int] = None,
    verify_view_factory=None,
    ranks_view_factory=None,
    logo_path: Optional[Path] = None,
    server_connect: str = "",
    store_url: str = "",
) -> dict:
    """Создаёт/обновляет роли, все категории и каналы, права доступа и интерактивные панели."""
    bot.is_building_server = True
    pre_existing_channels = list(guild.channels)
    created_ids: set[int] = set()

    try:
        # 1. Роли (сверху вниз)
        owner_role = await _ensure_role(
            guild,
            "role_owner",
            "Owner",
            0xFF1744,
            hoist=True,
            permissions=discord.Permissions(administrator=True),
        )
        high_role = await _ensure_role(
            guild,
            "role_high_staff",
            "High Staff",
            0xE5484D,
            hoist=True,
            permissions=discord.Permissions(
                manage_guild=True,
                manage_roles=True,
                manage_channels=True,
                kick_members=True,
                ban_members=True,
                moderate_members=True,
                manage_messages=True,
                view_audit_log=True,
                move_members=True,
                mute_members=True,
                deafen_members=True,
            ),
        )
        staff_role = await _ensure_role(
            guild,
            "role_staff",
            "Staff",
            0xF59E0B,
            hoist=True,
            permissions=discord.Permissions(
                kick_members=True,
                moderate_members=True,
                manage_messages=True,
                move_members=True,
                mute_members=True,
            ),
        )
        creator_role = await _ensure_role(guild, "role_creator", "Creator", 0xA855F7, hoist=True)

        rank_roles_count = 0
        if create_rank_roles:
            for rank in reversed(RANKS):
                rid = rank["id"]
                await _ensure_role(
                    guild,
                    f"role_rank_{rid}",
                    rank["name"],
                    RANK_ROLE_COLORS.get(rid, 0xE5484D),
                    hoist=(rid in {"nuke", "warhead", "napalm"}),
                )
                rank_roles_count += 1

        verified_role = await _ensure_role(guild, "role_verified", "Verified", 0x4CC38A)

        everyone = guild.default_role
        me = guild.me

        def ow_base_bot() -> dict[discord.abc.Snowflake, discord.PermissionOverwrite]:
            return {
                me: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    manage_channels=True,
                    manage_messages=True,
                    embed_links=True,
                    attach_files=True,
                    read_message_history=True,
                ),
                owner_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_messages=True),
                high_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_messages=True),
            }

        # Пресеты прав
        ow_public_readonly = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=True, send_messages=False, add_reactions=True, read_message_history=True),
        }
        ow_public_chat = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True
            ),
            staff_role: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_messages=True),
        }
        ow_public_voice = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, stream=True),
            staff_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, move_members=True, mute_members=True),
        }
        ow_creator_payout = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=False),
            creator_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True),
        }
        ow_high_staff_only = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=False),
        }
        ow_high_staff_readonly = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=False),
            high_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True),
        }
        ow_high_staff_voice = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=False),
            owner_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, move_members=True),
            high_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, move_members=True),
        }
        ow_staff_all = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=False),
            staff_role: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, attach_files=True, read_message_history=True
            ),
        }
        ow_staff_readonly = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=False),
            staff_role: discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True),
        }
        ow_staff_voice = {
            **ow_base_bot(),
            everyone: discord.PermissionOverwrite(view_channel=False),
            owner_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, move_members=True),
            high_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True, move_members=True),
            staff_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True),
        }

        # КАТЕГОРИЯ 1: Информация & Обновления
        cat_info = await _ensure_category(guild, "cat_info", "Информация & Обновления", ow_public_readonly)
        created_ids.add(cat_info.id)

        ch_rules = await _ensure_text_channel(guild, "ch_rules", "📜・правила", cat_info, ow_public_readonly)
        ch_news = await _ensure_text_channel(guild, "ch_news", "📢・новости", cat_info, ow_public_readonly, is_news=True)
        ch_changelog = await _ensure_text_channel(guild, "ch_changelog", "🛠・change-log", cat_info, ow_public_readonly)
        ch_verify = await _ensure_text_channel(guild, "ch_verify", "✅・верификация", cat_info, ow_public_readonly)
        ch_ranks = await _ensure_text_channel(guild, "ch_ranks", "💎・привилегии", cat_info, ow_public_readonly)
        ch_status = await _ensure_text_channel(guild, "ch_status", "🟢・статус", cat_info, ow_public_readonly)
        created_ids.update([ch_rules.id, ch_news.id, ch_changelog.id, ch_verify.id, ch_ranks.id, ch_status.id])

        # КАТЕГОРИЯ 2: Каналы
        cat_channels = await _ensure_category(guild, "cat_channels", "Каналы", ow_public_chat)
        created_ids.add(cat_channels.id)

        ch_chat = await _ensure_text_channel(guild, "ch_chat", "💬・chat", cat_channels, ow_public_chat)
        ch_lfg_mate = await _ensure_text_channel(
            guild, "ch_lfg_mate", "🔍・поиск-тиммейта", cat_channels, ow_public_chat, slowmode=30
        )
        ch_lfg_clan = await _ensure_text_channel(
            guild, "ch_lfg_clan", "🏰・поиск-клана", cat_channels, ow_public_chat, slowmode=60
        )
        vc_1 = await _ensure_voice_channel(guild, "vc_1", "🎧・voice 1", cat_channels, ow_public_voice)
        vc_2 = await _ensure_voice_channel(guild, "vc_2", "🎧・voice 2", cat_channels, ow_public_voice)
        vc_3 = await _ensure_voice_channel(guild, "vc_3", "🎧・voice 3", cat_channels, ow_public_voice)
        created_ids.update([ch_chat.id, ch_lfg_mate.id, ch_lfg_clan.id, vc_1.id, vc_2.id, vc_3.id])

        # КАТЕГОРИЯ 3: REPORTS
        cat_reports = await _ensure_category(guild, "cat_reports", "REPORTS", ow_public_readonly)
        created_ids.add(cat_reports.id)

        ch_support = await _ensure_text_channel(guild, "ch_support", "📩・поддержка", cat_reports, ow_public_readonly)
        ch_reports = await _ensure_text_channel(
            guild,
            "ch_reports",
            "🚨・репорты-игры",
            cat_reports,
            ow_staff_all,
            topic="Живой поток внутриигровых жалоб [REPORT] из Rust и /report из Discord",
        )
        created_ids.update([ch_support.id, ch_reports.id])

        # КАТЕГОРИЯ 4: Creator
        cat_creator = await _ensure_category(guild, "cat_creator", "Creator", ow_public_readonly)
        created_ids.add(cat_creator.id)

        ch_become_creator = await _ensure_text_channel(
            guild, "ch_become_creator", "🎥・стать-креатором", cat_creator, ow_public_readonly
        )
        ch_payout_req = await _ensure_text_channel(
            guild, "ch_payout_req", "💰・заявка-на-выплату", cat_creator, ow_creator_payout
        )
        ch_payout_adm = await _ensure_text_channel(
            guild, "ch_payout_adm", "💰adm・заявка-на-выплату", cat_creator, ow_high_staff_only
        )
        ch_media_apps = await _ensure_text_channel(
            guild, "ch_media_apps", "📋・заявки-на-медиа", cat_creator, ow_high_staff_only
        )
        created_ids.update([ch_become_creator.id, ch_payout_req.id, ch_payout_adm.id, ch_media_apps.id])

        # КАТЕГОРИЯ 5: High Staff
        cat_high = await _ensure_category(guild, "cat_high_staff", "High Staff", ow_high_staff_only)
        created_ids.add(cat_high.id)

        ch_flood = await _ensure_text_channel(guild, "ch_flood", "🌊・flood", cat_high, ow_high_staff_only)
        ch_bot_panel = await _ensure_text_channel(guild, "ch_bot_panel", "⚙・панель-бота", cat_high, ow_high_staff_readonly)
        ch_admin_logs = await _ensure_text_channel(guild, "ch_admin_logs", "🛡・admin-logs", cat_high, ow_high_staff_readonly)
        ch_restart = await _ensure_text_channel(guild, "ch_restart", "🔄・рестарт", cat_high, ow_high_staff_readonly)
        vc_adm_1 = await _ensure_voice_channel(guild, "vc_adm_1", "🎧・админский 1", cat_high, ow_high_staff_voice)
        vc_adm_2 = await _ensure_voice_channel(guild, "vc_adm_2", "🎧・админский 2", cat_high, ow_high_staff_voice)
        created_ids.update([ch_flood.id, ch_bot_panel.id, ch_admin_logs.id, ch_restart.id, vc_adm_1.id, vc_adm_2.id])

        # КАТЕГОРИЯ 6: Staff
        cat_staff = await _ensure_category(guild, "cat_staff", "Staff", ow_staff_all)
        created_ids.add(cat_staff.id)

        ch_mod_apps = await _ensure_text_channel(guild, "ch_mod_apps", "🛡・заявки-на-модера", cat_staff, ow_staff_readonly)
        ch_staff_news = await _ensure_text_channel(guild, "ch_staff_news", "📢・staff-новости", cat_staff, ow_staff_readonly)
        ch_staff_chat = await _ensure_text_channel(guild, "ch_staff_chat", "💬・staff-чат", cat_staff, ow_staff_all)
        ch_staff_roster = await _ensure_text_channel(
            guild, "ch_staff_roster", "📋・состав-модерации", cat_staff, ow_staff_readonly
        )
        ch_staff_logger = await _ensure_text_channel(
            guild, "ch_staff_logger", "📜・логгер-админов", cat_staff, ow_staff_readonly
        )
        vc_staff_meet = await _ensure_voice_channel(
            guild, "vc_staff_meeting", "🎙・Staff Собрание", cat_staff, ow_staff_voice, stage=True
        )
        created_ids.update(
            [ch_mod_apps.id, ch_staff_news.id, ch_staff_chat.id, ch_staff_roster.id, ch_staff_logger.id, vc_staff_meet.id]
        )

        # Автопубликация ВСЕХ 11 панелей
        panels_info = await deploy_all_panels(
            bot,
            guild,
            verify_view_factory=verify_view_factory,
            ranks_view_factory=ranks_view_factory,
            logo_path=logo_path,
            server_connect=server_connect,
            store_url=store_url,
        )

        # Удаление старых каналов (если запрошен wipe_existing=True)
        deleted_count = 0
        deferred_delete_channel: Optional[discord.abc.GuildChannel] = None
        if wipe_existing:
            for old_ch in pre_existing_channels:
                if old_ch.id in created_ids:
                    continue
                if keep_channel_id and old_ch.id == keep_channel_id:
                    deferred_delete_channel = old_ch
                    continue
                try:
                    await old_ch.delete(reason="EXPLOSIVE RUST /setup wipe")
                    deleted_count += 1
                    await asyncio.sleep(0.2)
                except discord.HTTPException:
                    pass

        set_state("primary_guild_id", guild.id)

        await send_admin_log(
            bot,
            "Сервер собран и все панели установлены",
            f"Сервер **{guild.name}** настроен командой `/setup`. Установлено панелей: **{panels_info['count']}**.",
            color=COLOR_GREEN,
            footer=f"UTC {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}",
        )
        return {
            "categories": 6,
            "channels": len(created_ids) - 6,
            "roles": 5 + rank_roles_count,
            "panels": panels_info["count"],
            "deleted": deleted_count,
            "panel_channel": ch_bot_panel,
            "admin_logs": ch_admin_logs,
            "staff_logger": ch_staff_logger,
            "deferred_delete_channel": deferred_delete_channel,
        }
    finally:
        bot.is_building_server = False
