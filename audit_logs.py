#!/usr/bin/env python3
"""Полная система аудита и логирования Discord + Staff для EXPLOSIVE RUST."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

import discord
from discord.ext import commands

from database import get_int_state

log = logging.getLogger("explosive.audit")

COLOR_CRIMSON = discord.Color.from_rgb(229, 72, 77)
COLOR_GREEN = discord.Color.from_rgb(76, 195, 138)
COLOR_AMBER = discord.Color.from_rgb(245, 158, 11)
COLOR_BLUE = discord.Color.from_rgb(59, 130, 246)
COLOR_DARK = discord.Color.from_rgb(25, 25, 27)


def get_configured_channel(
    bot: commands.Bot,
    state_key: str,
    env_fallback_id: int = 0,
) -> Optional[discord.TextChannel]:
    cid = get_int_state(state_key, env_fallback_id)
    if not cid:
        return None
    ch = bot.get_channel(cid)
    return ch if isinstance(ch, discord.TextChannel) else None


async def send_admin_log(
    bot: commands.Bot,
    title: str,
    description: str,
    *,
    color: discord.Color = COLOR_DARK,
    fields: Optional[list[tuple[str, str, bool]]] = None,
    file: Optional[discord.File] = None,
    footer: Optional[str] = None,
) -> None:
    env_fallback = getattr(bot, "env_admin_log_channel_id", 0)
    ch = get_configured_channel(bot, "ch_admin_logs", env_fallback)
    if not ch:
        return
    embed = discord.Embed(
        title=title,
        description=description[:4000] if description else None,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    if fields:
        for name, value, inline in fields:
            embed.add_field(name=name[:256], value=(value or "—")[:1024], inline=inline)
    if footer:
        embed.set_footer(text=footer[:2048])
    try:
        if file:
            await ch.send(embed=embed, file=file)
        else:
            await ch.send(embed=embed)
    except Exception as exc:
        log.warning("Не удалось отправить лог в admin-logs: %s", exc)


async def send_staff_logger(
    bot: commands.Bot,
    title: str,
    description: str,
    *,
    color: discord.Color = COLOR_AMBER,
    fields: Optional[list[tuple[str, str, bool]]] = None,
    file: Optional[discord.File] = None,
    footer: Optional[str] = None,
) -> None:
    ch = get_configured_channel(bot, "ch_staff_logger", 0)
    if not ch:
        ch = get_configured_channel(bot, "ch_admin_logs", getattr(bot, "env_admin_log_channel_id", 0))
    if not ch:
        return
    embed = discord.Embed(
        title=title,
        description=description[:4000] if description else None,
        color=color,
        timestamp=datetime.now(timezone.utc),
    )
    if fields:
        for name, value, inline in fields:
            embed.add_field(name=name[:256], value=(value or "—")[:1024], inline=inline)
    if footer:
        embed.set_footer(text=footer[:2048])
    try:
        if file:
            await ch.send(embed=embed, file=file)
        else:
            await ch.send(embed=embed)
    except Exception as exc:
        log.warning("Не удалось отправить лог в логгер-админов: %s", exc)


async def _find_audit_entry(
    guild: discord.Guild,
    action: discord.AuditLogAction,
    target_id: Optional[int] = None,
    max_age_sec: int = 8,
) -> Optional[discord.AuditLogEntry]:
    if not guild.me or not guild.me.guild_permissions.view_audit_log:
        return None
    try:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=max_age_sec)
        async for entry in guild.audit_logs(limit=6, action=action):
            if entry.created_at < cutoff:
                break
            if target_id is None or (entry.target and getattr(entry.target, "id", None) == target_id):
                return entry
    except Exception:
        return None
    return None


class AuditLogsCog(commands.Cog):
    """Автоматически фиксирует все события Discord в admin-logs и логгер-админов."""

    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _is_log_channel(self, channel_id: int) -> bool:
        return channel_id in {
            get_int_state("ch_admin_logs", getattr(self.bot, "env_admin_log_channel_id", 0)),
            get_int_state("ch_staff_logger", 0),
        }

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        age_days = (datetime.now(timezone.utc) - member.created_at).days
        warn = " *(новый аккаунт!)*" if age_days < 7 else ""
        await send_admin_log(
            self.bot,
            "Участник зашёл на сервер",
            f"{member.mention} (`{member}` · ID `{member.id}`)",
            color=COLOR_GREEN,
            fields=[
                ("Аккаунт создан", f"<t:{int(member.created_at.timestamp())}:R> ({age_days} дн.){warn}", True),
                ("Всего участников", str(member.guild.member_count or "?"), True),
            ],
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        await asyncio.sleep(0.8)
        kick_entry = await _find_audit_entry(member.guild, discord.AuditLogAction.kick, member.id)
        roles_str = ", ".join(r.mention for r in member.roles if not r.is_default()) or "Нет"

        if kick_entry:
            mod = kick_entry.user
            reason = kick_entry.reason or "Не указана"
            await send_admin_log(
                self.bot,
                "Участник кикнут",
                f"{member.mention} (`{member}` · ID `{member.id}`)",
                color=COLOR_CRIMSON,
                fields=[
                    ("Модератор", f"{mod.mention} (`{mod}`)" if mod else "Неизвестно", True),
                    ("Причина", reason, True),
                    ("Роли", roles_str, False),
                ],
            )
            await send_staff_logger(
                self.bot,
                "Discord Kick",
                f"**{mod}** кикнул `{member}` (`{member.id}`)",
                color=COLOR_CRIMSON,
                fields=[("Причина", reason, False)],
            )
            return

        await send_admin_log(
            self.bot,
            "Участник вышел с сервера",
            f"{member.mention} (`{member}` · ID `{member.id}`)",
            color=COLOR_AMBER,
            fields=[
                ("Роли", roles_str, False),
                ("Осталось участников", str(member.guild.member_count or "?"), True),
            ],
        )

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User) -> None:
        await asyncio.sleep(0.8)
        entry = await _find_audit_entry(guild, discord.AuditLogAction.ban, user.id)
        mod = entry.user if entry else None
        reason = (entry.reason if entry else None) or "Не указана"
        fields = [
            ("Пользователь", f"{user.mention} (`{user}` · ID `{user.id}`)", False),
            ("Модератор", f"{mod.mention} (`{mod}`)" if mod else "Неизвестно", True),
            ("Причина", reason, True),
        ]
        await send_admin_log(self.bot, "Бан участника", "", color=COLOR_CRIMSON, fields=fields)
        await send_staff_logger(self.bot, "Discord Ban", "", color=COLOR_CRIMSON, fields=fields)

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User) -> None:
        await asyncio.sleep(0.8)
        entry = await _find_audit_entry(guild, discord.AuditLogAction.unban, user.id)
        mod = entry.user if entry else None
        fields = [
            ("Пользователь", f"{user.mention} (`{user}` · ID `{user.id}`)", False),
            ("Модератор", f"{mod.mention} (`{mod}`)" if mod else "Неизвестно", True),
        ]
        await send_admin_log(self.bot, "Разбан участника", "", color=COLOR_GREEN, fields=fields)
        await send_staff_logger(self.bot, "Discord Unban", "", color=COLOR_GREEN, fields=fields)

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if not message.guild or message.author.bot:
            return
        if self._is_log_channel(message.channel.id):
            return
        content = message.content.strip() if message.content else "*(без текста)*"
        attachments = "\n".join(a.url for a in message.attachments)
        fields = [
            ("Автор", f"{message.author.mention} (`{message.author.id}`)", True),
            ("Канал", message.channel.mention, True),
            ("Текст", content[:1000], False),
        ]
        if attachments:
            fields.append(("Вложения", attachments[:1000], False))
        await send_admin_log(self.bot, "Сообщение удалено", "", color=COLOR_CRIMSON, fields=fields)

    @commands.Cog.listener()
    async def on_bulk_message_delete(self, messages: list[discord.Message]) -> None:
        if not messages:
            return
        sample = messages[0]
        if not sample.guild or self._is_log_channel(sample.channel.id):
            return
        await send_admin_log(
            self.bot,
            "Массовое удаление сообщений",
            f"В канале {sample.channel.mention} удалено **{len(messages)}** сообщений.",
            color=COLOR_CRIMSON,
        )

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if not after.guild or after.author.bot:
            return
        if self._is_log_channel(after.channel.id):
            return
        if (before.content or "") == (after.content or ""):
            return
        await send_admin_log(
            self.bot,
            "Сообщение изменено",
            f"[Перейти к сообщению]({after.jump_url})",
            color=COLOR_BLUE,
            fields=[
                ("Автор", f"{after.author.mention} (`{after.author.id}`)", True),
                ("Канал", after.channel.mention, True),
                ("Было", (before.content or "—")[:1000], False),
                ("Стало", (after.content or "—")[:1000], False),
            ],
        )

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ) -> None:
        if member.bot:
            return
        if before.channel == after.channel:
            return
        if before.channel is None and after.channel is not None:
            desc = f"{member.mention} зашёл в голосовой канал **{after.channel.name}**"
            color = COLOR_GREEN
        elif before.channel is not None and after.channel is None:
            desc = f"{member.mention} вышел из голосового канала **{before.channel.name}**"
            color = COLOR_AMBER
        else:
            desc = f"{member.mention} перешёл из **{before.channel.name}** → **{after.channel.name}**"
            color = COLOR_BLUE
        await send_admin_log(self.bot, "Голосовой канал", desc, color=color)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if after.bot:
            return

        # 1. Изменение ника
        if before.nick != after.nick:
            await send_admin_log(
                self.bot,
                "Изменён никнейм",
                f"{after.mention} (`{after.id}`)",
                color=COLOR_BLUE,
                fields=[
                    ("Было", before.nick or before.name, True),
                    ("Стало", after.nick or after.name, True),
                ],
            )

        # 2. Тайм-аут (мут)
        if before.timed_out_until != after.timed_out_until:
            entry = await _find_audit_entry(after.guild, discord.AuditLogAction.member_update, after.id)
            mod = entry.user if entry else None
            if after.timed_out_until:
                until_ts = int(after.timed_out_until.timestamp())
                fields = [
                    ("Участник", f"{after.mention} (`{after.id}`)", True),
                    ("До", f"<t:{until_ts}:F>", True),
                    ("Модератор", f"{mod.mention}" if mod else "Неизвестно", True),
                ]
                await send_admin_log(self.bot, "Выдан тайм-аут (мут)", "", color=COLOR_CRIMSON, fields=fields)
                await send_staff_logger(self.bot, "Discord Timeout", "", color=COLOR_CRIMSON, fields=fields)
            else:
                await send_admin_log(self.bot, "Снят тайм-аут", f"{after.mention} (`{after.id}`)", color=COLOR_GREEN)

        # 3. Изменение ролей
        added = [r for r in after.roles if r not in before.roles]
        removed = [r for r in before.roles if r not in after.roles]
        if added or removed:
            entry = await _find_audit_entry(after.guild, discord.AuditLogAction.member_role_update, after.id)
            mod = entry.user if entry else None
            fields = [
                ("Участник", f"{after.mention} (`{after.id}`)", True),
                ("Кем", f"{mod.mention}" if mod else "Система/Бот", True),
            ]
            if added:
                fields.append(("Выданы роли", ", ".join(r.mention for r in added), False))
            if removed:
                fields.append(("Сняты роли", ", ".join(r.mention for r in removed), False))
            await send_admin_log(self.bot, "Изменены роли участника", "", color=COLOR_BLUE, fields=fields)

            staff_role_ids = {
                get_int_state("role_owner", 0),
                get_int_state("role_high_staff", 0),
                get_int_state("role_staff", 0),
            }
            changed_ids = {r.id for r in added + removed}
            if staff_role_ids.intersection(changed_ids):
                await send_staff_logger(self.bot, "Изменение Staff-ролей", "", color=COLOR_AMBER, fields=fields)
                refresher = getattr(self.bot, "refresh_staff_roster", None)
                if refresher:
                    await refresher(after.guild)

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        if getattr(self.bot, "is_building_server", False):
            return
        entry = await _find_audit_entry(channel.guild, discord.AuditLogAction.channel_create, channel.id)
        mod = entry.user if entry else None
        await send_admin_log(
            self.bot,
            "Создан канал",
            f"**{channel.name}** (`{channel.id}`)",
            color=COLOR_GREEN,
            fields=[("Кем", f"{mod.mention}" if mod else "Система/Бот", True)],
        )

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        if getattr(self.bot, "is_building_server", False):
            return
        entry = await _find_audit_entry(channel.guild, discord.AuditLogAction.channel_delete, channel.id)
        mod = entry.user if entry else None
        await send_admin_log(
            self.bot,
            "Удалён канал",
            f"**{channel.name}** (`{channel.id}`)",
            color=COLOR_CRIMSON,
            fields=[("Кем", f"{mod.mention}" if mod else "Система/Бот", True)],
        )

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        if getattr(self.bot, "is_building_server", False):
            return
        await send_admin_log(self.bot, "Создана роль", f"{role.mention} (`{role.id}`)", color=COLOR_GREEN)

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        if getattr(self.bot, "is_building_server", False):
            return
        await send_admin_log(self.bot, "Удалена роль", f"**{role.name}** (`{role.id}`)", color=COLOR_CRIMSON)
