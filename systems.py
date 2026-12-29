#!/usr/bin/env python3
"""
Постоянные интерактивные системы EXPLOSIVE RUST Discord:
- Тикеты поддержки (Жалоба / Вопрос-Баг / Донат) с сохранением транскрипта в admin-logs
- Заявки на Креатора -> 📋・заявки-на-медиа (одобрение автоматически выдаёт роль Creator)
- Заявки на выплату -> 💰adm・заявка-на-выплату (Выплачено / Отклонить)
- Заявки на Модератора -> 🛡・заявки-на-модера (одобрение выдаёт роль Staff и обновляет состав)
- Панель управления ботом (⚙・панель-бота) и панель рестарта (🔄・рестарт)
- Автообновляемый список состава модерации (📋・состав-модерации)
"""

import asyncio
import io
import re
from datetime import datetime, timezone
from typing import Optional

import discord
from discord.ext import commands

from audit_logs import (
    COLOR_AMBER,
    COLOR_BLUE,
    COLOR_CRIMSON,
    COLOR_DARK,
    COLOR_GREEN,
    get_configured_channel,
    send_admin_log,
    send_staff_logger,
)
from database import (
    claim_ticket_record,
    close_ticket_record,
    create_application_record,
    create_ticket_record,
    get_application_record,
    get_int_state,
    get_ticket_record,
    get_user_open_ticket,
    set_application_status,
    set_state,
)
from ranks_data import RANKS


# === Проверки прав (High Staff / Staff / Creator) ===
def is_high_staff(member: discord.abc.User, admin_role_name: str = "Admin") -> bool:
    if not isinstance(member, discord.Member):
        return False
    if member.guild_permissions.administrator or member.id == member.guild.owner_id:
        return True
    allowed_ids = {get_int_state("role_owner", 0), get_int_state("role_high_staff", 0)}
    allowed_names = {"owner", "high staff", admin_role_name.lower()}
    return any(r.id in allowed_ids or r.name.lower() in allowed_names for r in member.roles)


def is_staff(member: discord.abc.User, admin_role_name: str = "Admin") -> bool:
    if is_high_staff(member, admin_role_name):
        return True
    if not isinstance(member, discord.Member):
        return False
    staff_id = get_int_state("role_staff", 0)
    return any(r.id == staff_id or r.name.lower() in {"staff", "moderator", "модератор"} for r in member.roles)


def _get_role(guild: discord.Guild, state_key: str, fallback_name: str) -> Optional[discord.Role]:
    rid = get_int_state(state_key, 0)
    if rid:
        role = guild.get_role(rid)
        if role:
            return role
    return discord.utils.find(lambda r: r.name.lower() == fallback_name.lower(), guild.roles)


# === Автообновляемый состав модерации (📋・состав-модерации) ===
def build_staff_roster_embed(guild: discord.Guild) -> discord.Embed:
    owner_role = _get_role(guild, "role_owner", "Owner")
    high_role = _get_role(guild, "role_high_staff", "High Staff")
    staff_role = _get_role(guild, "role_staff", "Staff")

    owners: list[discord.Member] = []
    high_staff: list[discord.Member] = []
    moderators: list[discord.Member] = []

    seen: set[int] = set()
    if guild.owner:
        owners.append(guild.owner)
        seen.add(guild.owner.id)

    for m in guild.members:
        if m.bot or m.id in seen:
            continue
        if owner_role and owner_role in m.roles:
            owners.append(m)
            seen.add(m.id)
        elif high_role and high_role in m.roles:
            high_staff.append(m)
            seen.add(m.id)
        elif staff_role and staff_role in m.roles:
            moderators.append(m)
            seen.add(m.id)

    def fmt_list(members: list[discord.Member]) -> str:
        if not members:
            return "*Пока пусто*"
        status_dot = {
            discord.Status.online: "🟢",
            discord.Status.idle: "🟡",
            discord.Status.dnd: "🔴",
            discord.Status.offline: "⚫",
        }
        has_presence = any(m.status != discord.Status.offline for m in members)
        return "\n".join(
            f"{(status_dot.get(m.status, '⚫') if has_presence else '•')} {m.mention} — `{m.display_name}`"
            for m in sorted(members, key=lambda x: x.display_name.lower())
        )

    embed = discord.Embed(
        title="EXPLOSIVE RUST · Состав модерации",
        description="Список обновляется автоматически при выдаче или снятии Staff-ролей.",
        color=COLOR_CRIMSON,
        timestamp=datetime.now(timezone.utc),
    )
    embed.add_field(name=f"Owner ({len(owners)})", value=fmt_list(owners), inline=False)
    embed.add_field(name=f"High Staff ({len(high_staff)})", value=fmt_list(high_staff), inline=False)
    embed.add_field(name=f"Staff / Модераторы ({len(moderators)})", value=fmt_list(moderators), inline=False)
    embed.set_footer(text=f"Всего в команде: {len(owners) + len(high_staff) + len(moderators)}")
    return embed


async def update_staff_roster(bot: commands.Bot, guild: discord.Guild) -> Optional[discord.Message]:
    ch = get_configured_channel(bot, "ch_staff_roster", 0)
    if not ch:
        return None
    embed = build_staff_roster_embed(guild)
    target: Optional[discord.Message] = None
    msg_id = get_int_state("msg_staff_roster", 0)
    if msg_id:
        try:
            target = await ch.fetch_message(msg_id)
        except Exception:
            target = None
    if target is None and guild.me:
        try:
            async for hist_msg in ch.history(limit=10):
                if hist_msg.author.id == guild.me.id and hist_msg.embeds:
                    target = hist_msg
                    break
        except Exception:
            target = None
    if target is not None:
        try:
            await target.edit(embed=embed)
            set_state("msg_staff_roster", target.id)
            return target
        except Exception:
            pass
    msg = await ch.send(embed=embed)
    set_state("msg_staff_roster", msg.id)
    return msg


# =============================================================================
# 1. ТИКЕТЫ ПОДДЕРЖКИ (📩・поддержка)
# =============================================================================
class TicketCreateModal(discord.ui.Modal):
    def __init__(self, category_label: str, category_slug: str):
        super().__init__(title=f"Тикет · {category_label}")
        self.category_label = category_label
        self.category_slug = category_slug
        self.subject_input = discord.ui.TextInput(
            label="Ник / SteamID или краткая тема",
            placeholder="Например: Player / 7656119XXXXXXXXXX или читер на сервере",
            min_length=2,
            max_length=100,
            required=True,
        )
        self.details_input = discord.ui.TextInput(
            label="Подробно опишите ситуацию",
            style=discord.TextStyle.paragraph,
            placeholder="Опишите проблему, укажите доказательства / скрины можно приложить в тикете.",
            min_length=5,
            max_length=1500,
            required=True,
        )
        self.add_item(self.subject_input)
        self.add_item(self.details_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        assert interaction.guild is not None
        await interaction.response.defer(ephemeral=True)

        existing = get_user_open_ticket(interaction.user.id)
        if existing:
            ex_ch = interaction.guild.get_channel(existing["channel_id"])
            if isinstance(ex_ch, discord.TextChannel):
                await interaction.followup.send(
                    f"У вас уже открыт тикет: {ex_ch.mention}. Сначала закройте его.",
                    ephemeral=True,
                )
                return
            close_ticket_record(existing["channel_id"])

        cat_id = get_int_state("cat_reports", 0)
        category = interaction.guild.get_channel(cat_id) if cat_id else None
        if not isinstance(category, discord.CategoryChannel):
            category = interaction.channel.category if isinstance(interaction.channel, discord.TextChannel) else None

        staff_role = _get_role(interaction.guild, "role_staff", "Staff")
        high_role = _get_role(interaction.guild, "role_high_staff", "High Staff")
        owner_role = _get_role(interaction.guild, "role_owner", "Owner")

        overwrites: dict[discord.abc.Snowflake, discord.PermissionOverwrite] = {
            interaction.guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True
            ),
            interaction.guild.me: discord.PermissionOverwrite(
                view_channel=True, send_messages=True, manage_channels=True, read_message_history=True, attach_files=True
            ),
        }
        for role in (staff_role, high_role, owner_role):
            if role:
                overwrites[role] = discord.PermissionOverwrite(
                    view_channel=True, send_messages=True, attach_files=True, read_message_history=True, manage_messages=True
                )

        safe_name = re.sub(r"[^a-z0-9а-яё-]", "", interaction.user.name.lower())[:14] or str(interaction.user.id)[-4:]
        ch_name = f"ticket-{self.category_slug}-{safe_name}"
        ticket_ch = await interaction.guild.create_text_channel(
            name=ch_name,
            category=category,
            overwrites=overwrites,
            topic=f"Тикет {self.category_label} | Автор: {interaction.user} ({interaction.user.id})",
            reason="Создан тикет поддержки EXPLOSIVE RUST",
        )
        create_ticket_record(ticket_ch.id, interaction.user.id, self.category_label, self.subject_input.value)

        embed = discord.Embed(
            title=f"Тикет · {self.category_label}",
            description=f"Открыт пользователем {interaction.user.mention}. Модерация скоро ответит.",
            color=COLOR_CRIMSON,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Тема / SteamID", value=self.subject_input.value, inline=False)
        embed.add_field(name="Описание", value=self.details_input.value, inline=False)
        embed.set_footer(text=f"ID автора: {interaction.user.id}")

        ping_parts = [interaction.user.mention]
        if staff_role:
            ping_parts.append(staff_role.mention)
        await ticket_ch.send(content=" ".join(ping_parts), embed=embed, view=TicketControlView())

        bot = interaction.client
        await send_admin_log(
            bot,
            "Открыт тикет поддержки",
            f"Канал: {ticket_ch.mention} · Категория: **{self.category_label}**",
            color=COLOR_GREEN,
            fields=[
                ("Автор", f"{interaction.user.mention} (`{interaction.user.id}`)", True),
                ("Тема", self.subject_input.value, True),
            ],
        )
        await interaction.followup.send(f"Тикет создан: {ticket_ch.mention}", ephemeral=True)


class TicketControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Взять тикет", style=discord.ButtonStyle.primary, custom_id="explosive:ticket_claim")
    async def claim_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_staff(interaction.user):
            await interaction.response.send_message("Только для Staff / High Staff.", ephemeral=True)
            return
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        claim_ticket_record(interaction.channel.id, interaction.user.id)
        await interaction.response.send_message(f"Тикет взял в работу {interaction.user.mention}.")
        await send_staff_logger(
            interaction.client,
            "Тикет взят в работу",
            f"{interaction.user.mention} взял тикет {interaction.channel.mention}",
            color=COLOR_BLUE,
        )

    @discord.ui.button(label="Закрыть и сохранить лог", style=discord.ButtonStyle.danger, custom_id="explosive:ticket_close")
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not isinstance(interaction.channel, discord.TextChannel):
            return
        rec = get_ticket_record(interaction.channel.id)
        is_owner_of_ticket = rec and rec["user_id"] == interaction.user.id
        if not (is_staff(interaction.user) or is_owner_of_ticket):
            await interaction.response.send_message("Закрыть тикет может только автор или Staff.", ephemeral=True)
            return

        await interaction.response.send_message("Сохраняю транскрипт и закрываю тикет через 5 секунд...")
        lines = [
            f"=== EXPLOSIVE RUST TICKET TRANSCRIPT: #{interaction.channel.name} ===",
            f"Закрыл: {interaction.user} ({interaction.user.id})",
            f"Дата UTC: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}",
            "=" * 64,
        ]
        async for msg in interaction.channel.history(limit=500, oldest_first=True):
            ts = msg.created_at.strftime("%Y-%m-%d %H:%M:%S")
            text = msg.content or ""
            if msg.attachments:
                text += " [Вложения: " + ", ".join(a.url for a in msg.attachments) + "]"
            lines.append(f"[{ts}] {msg.author} ({msg.author.id}): {text}")

        transcript_bytes = ("\n".join(lines)).encode("utf-8")
        filename = f"transcript-{interaction.channel.name}.txt"

        close_ticket_record(interaction.channel.id)
        bot = interaction.client
        author_mention = f"<@{rec['user_id']}>" if rec else "Неизвестно"
        fields = [
            ("Канал", f"`#{interaction.channel.name}`", True),
            ("Автор", author_mention, True),
            ("Закрыл", f"{interaction.user.mention} (`{interaction.user.id}`)", True),
        ]
        await send_admin_log(
            bot,
            "Тикет закрыт (транскрипт приложен)",
            "",
            color=COLOR_AMBER,
            fields=fields,
            file=discord.File(io.BytesIO(transcript_bytes), filename=filename),
        )
        await send_staff_logger(
            bot,
            "Тикет закрыт",
            f"Тикет `#{interaction.channel.name}` закрыл {interaction.user.mention}",
            color=COLOR_AMBER,
            file=discord.File(io.BytesIO(transcript_bytes), filename=filename),
        )

        if rec:
            try:
                user_obj = await bot.fetch_user(rec["user_id"])
                await user_obj.send(
                    f"Ваш тикет `#{interaction.channel.name}` на **EXPLOSIVE RUST** закрыт ({interaction.user.display_name})."
                )
            except Exception:
                pass

        await asyncio.sleep(5)
        try:
            await interaction.channel.delete(reason=f"Тикет закрыт пользователем {interaction.user}")
        except Exception:
            pass


class SupportTicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Жалоба на игрока", style=discord.ButtonStyle.danger, custom_id="explosive:sup_report")
    async def report_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketCreateModal("Жалоба на игрока", "report"))

    @discord.ui.button(label="Вопрос / Баг", style=discord.ButtonStyle.secondary, custom_id="explosive:sup_help")
    async def help_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketCreateModal("Вопрос / Баг", "help"))

    @discord.ui.button(label="Покупка / Донат", style=discord.ButtonStyle.success, custom_id="explosive:sup_donate")
    async def donate_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(TicketCreateModal("Покупка / Донат", "donate"))

    @discord.ui.button(label="Заявка в Staff", style=discord.ButtonStyle.primary, custom_id="explosive:sup_modapp")
    async def modapp_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(ModeratorApplyModal())


# =============================================================================
# 2. ЗАЯВКИ: КРЕАТОР / ВЫПЛАТА / МОДЕРАТОР
# =============================================================================
class RejectReasonModal(discord.ui.Modal, title="Причина отклонения"):
    reason_input = discord.ui.TextInput(
        label="Укажите причину",
        placeholder="Например: недостаточно просмотров / мало опыта",
        min_length=2,
        max_length=300,
        required=True,
    )

    def __init__(self, message: discord.Message):
        super().__init__()
        self.target_message = message

    async def on_submit(self, interaction: discord.Interaction) -> None:
        rec = get_application_record(self.target_message.id)
        set_application_status(self.target_message.id, "rejected", interaction.user.id)

        embed = self.target_message.embeds[0] if self.target_message.embeds else discord.Embed(title="Заявка")
        embed.color = COLOR_CRIMSON
        embed.add_field(
            name="Решение: Отклонено",
            value=f"{interaction.user.mention} · Причина: {self.reason_input.value}",
            inline=False,
        )
        view = ApplicationDecisionView(disabled=True)
        await self.target_message.edit(embed=embed, view=view)
        await interaction.response.send_message("Заявка отклонена.", ephemeral=True)

        if rec:
            try:
                user_obj = await interaction.client.fetch_user(rec["user_id"])
                await user_obj.send(
                    f"Ваша заявка (**{rec['app_type']}**) на **EXPLOSIVE RUST** отклонена.\nПричина: `{self.reason_input.value}`"
                )
            except Exception:
                pass
            await send_admin_log(
                interaction.client,
                f"Заявка отклонена ({rec['app_type']})",
                f"Кандидат: <@{rec['user_id']}> · Отклонил: {interaction.user.mention}\nПричина: {self.reason_input.value}",
                color=COLOR_CRIMSON,
            )


class ApplicationDecisionView(discord.ui.View):
    def __init__(self, disabled: bool = False):
        super().__init__(timeout=None)
        if disabled:
            for item in self.children:
                if isinstance(item, discord.ui.Button):
                    item.disabled = True

    @discord.ui.button(label="Одобрить", style=discord.ButtonStyle.success, custom_id="explosive:app_approve")
    async def approve_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_high_staff(interaction.user):
            await interaction.response.send_message("Одобрять заявки может только High Staff / Owner.", ephemeral=True)
            return
        if not interaction.message or not interaction.guild:
            return
        rec = get_application_record(interaction.message.id)
        if not rec:
            await interaction.response.send_message("Запись заявки не найдена в базе.", ephemeral=True)
            return
        if rec["status"] != "pending":
            await interaction.response.send_message("Эта заявка уже рассмотрена.", ephemeral=True)
            return

        app_type = rec["app_type"]
        applicant = interaction.guild.get_member(rec["user_id"])
        role_note = ""

        if app_type == "creator" and applicant:
            role = _get_role(interaction.guild, "role_creator", "Creator")
            if role:
                try:
                    await applicant.add_roles(role, reason=f"Одобрена заявка Creator ({interaction.user})")
                    role_note = f" (выдана роль {role.mention})"
                except discord.Forbidden:
                    role_note = " *(нет прав выдать роль Creator)*"
        elif app_type == "mod" and applicant:
            role = _get_role(interaction.guild, "role_staff", "Staff")
            if role:
                try:
                    await applicant.add_roles(role, reason=f"Одобрена заявка Staff ({interaction.user})")
                    role_note = f" (выдана роль {role.mention})"
                    await update_staff_roster(interaction.client, interaction.guild)
                except discord.Forbidden:
                    role_note = " *(нет прав выдать роль Staff)*"
        elif app_type == "payout":
            role_note = " (выплата отмечена как выполненная)"

        set_application_status(interaction.message.id, "approved", interaction.user.id)
        embed = interaction.message.embeds[0]
        embed.color = COLOR_GREEN
        label = "Выплачено" if app_type == "payout" else "Одобрено"
        embed.add_field(name=f"Решение: {label}", value=f"{interaction.user.mention}{role_note}", inline=False)
        await interaction.message.edit(embed=embed, view=ApplicationDecisionView(disabled=True))
        await interaction.response.send_message(f"Готово: {label.lower()}{role_note}.", ephemeral=True)

        try:
            user_obj = applicant or await interaction.client.fetch_user(rec["user_id"])
            await user_obj.send(f"Ваша заявка (**{app_type}**) на **EXPLOSIVE RUST** одобрена ({label})!")
        except Exception:
            pass

        await send_admin_log(
            interaction.client,
            f"Заявка одобрена ({app_type})",
            f"Пользователь: <@{rec['user_id']}> · Одобрил: {interaction.user.mention}{role_note}",
            color=COLOR_GREEN,
        )
        if app_type == "mod":
            await send_staff_logger(
                interaction.client,
                "Новый модератор принят в Staff",
                f"<@{rec['user_id']}> принят в команду ({interaction.user.mention})",
                color=COLOR_GREEN,
            )

    @discord.ui.button(label="Отклонить", style=discord.ButtonStyle.danger, custom_id="explosive:app_reject")
    async def reject_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_high_staff(interaction.user):
            await interaction.response.send_message("Отклонять заявки может только High Staff / Owner.", ephemeral=True)
            return
        if not interaction.message:
            return
        rec = get_application_record(interaction.message.id)
        if rec and rec["status"] != "pending":
            await interaction.response.send_message("Эта заявка уже рассмотрена.", ephemeral=True)
            return
        await interaction.response.send_modal(RejectReasonModal(interaction.message))


class CreatorApplyModal(discord.ui.Modal, title="Заявка на статус Creator"):
    channel_url = discord.ui.TextInput(
        label="Ссылка на YouTube / TikTok / Twitch",
        placeholder="https://youtube.com/@...",
        max_length=200,
        required=True,
    )
    stats = discord.ui.TextInput(
        label="Подписчики и средние просмотры",
        placeholder="Например: 5 000 подписчиков, ~3 000 просмотров",
        max_length=120,
        required=True,
    )
    steam_id = discord.ui.TextInput(
        label="Ваш ник в Rust и SteamID64",
        placeholder="Player / 7656119XXXXXXXXXX",
        max_length=100,
        required=True,
    )
    plan = discord.ui.TextInput(
        label="Какой контент планируете снимать?",
        style=discord.TextStyle.paragraph,
        placeholder="Рейды, PvP-нарезки, стримы, шортсы...",
        max_length=800,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        ch = get_configured_channel(interaction.client, "ch_media_apps", 0)
        if not ch:
            await interaction.response.send_message(
                "Канал `заявки-на-медиа` не настроен. Админ должен выполнить `/setup`.", ephemeral=True
            )
            return
        embed = discord.Embed(
            title="Новая заявка на Creator / Медиа",
            color=COLOR_AMBER,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Кандидат", value=f"{interaction.user.mention} (`{interaction.user.id}`)", inline=True)
        embed.add_field(name="Steam / Ник", value=self.steam_id.value, inline=True)
        embed.add_field(name="Канал", value=self.channel_url.value, inline=False)
        embed.add_field(name="Аудитория", value=self.stats.value, inline=False)
        embed.add_field(name="Формат контента", value=self.plan.value, inline=False)
        msg = await ch.send(embed=embed, view=ApplicationDecisionView())
        create_application_record(
            msg.id,
            "creator",
            interaction.user.id,
            {"url": self.channel_url.value, "stats": self.stats.value, "steam": self.steam_id.value},
        )
        await interaction.response.send_message("Заявка на Creator отправлена администрации!", ephemeral=True)


class CreatorApplyPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Подать заявку на Креатора", style=discord.ButtonStyle.danger, custom_id="explosive:apply_creator")
    async def apply_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(CreatorApplyModal())


class PayoutApplyModal(discord.ui.Modal, title="Заявка на выплату Creator"):
    video_url = discord.ui.TextInput(
        label="Ссылка на ролик / стрим",
        placeholder="https://...",
        max_length=250,
        required=True,
    )
    views = discord.ui.TextInput(
        label="Просмотры и запрашиваемая сумма",
        placeholder="Например: 12 000 просмотров / 2 500 ₽",
        max_length=120,
        required=True,
    )
    requisites = discord.ui.TextInput(
        label="Способ оплаты и реквизиты",
        placeholder="СБП / Карта / USDT TRC-20 / баланс магазина",
        max_length=200,
        required=True,
    )
    comment = discord.ui.TextInput(
        label="Комментарий (необязательно)",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=400,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        ch = get_configured_channel(interaction.client, "ch_payout_adm", 0)
        if not ch:
            await interaction.response.send_message(
                "Канал `adm・заявка-на-выплату` не настроен. Выполните `/setup`.", ephemeral=True
            )
            return
        embed = discord.Embed(
            title="Заявка на выплату (Creator)",
            color=COLOR_AMBER,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Креатор", value=f"{interaction.user.mention} (`{interaction.user.id}`)", inline=True)
        embed.add_field(name="Просмотры / Сумма", value=self.views.value, inline=True)
        embed.add_field(name="Контент", value=self.video_url.value, inline=False)
        embed.add_field(name="Реквизиты", value=f"||{self.requisites.value}||", inline=False)
        if self.comment.value:
            embed.add_field(name="Комментарий", value=self.comment.value, inline=False)
        msg = await ch.send(embed=embed, view=ApplicationDecisionView())
        create_application_record(
            msg.id,
            "payout",
            interaction.user.id,
            {"url": self.video_url.value, "views": self.views.value},
        )
        await interaction.response.send_message("Заявка на выплату передана High Staff!", ephemeral=True)


class PayoutApplyPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Подать заявку на выплату", style=discord.ButtonStyle.success, custom_id="explosive:apply_payout")
    async def payout_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.send_modal(PayoutApplyModal())


class ModeratorApplyModal(discord.ui.Modal, title="Заявка в Staff (Модератор)"):
    age_nick = discord.ui.TextInput(
        label="Возраст, ник и SteamID64",
        placeholder="18 лет / Player / 7656119XXXXXXXXXX",
        max_length=120,
        required=True,
    )
    hours_online = discord.ui.TextInput(
        label="Часы в Rust и суточный онлайн",
        placeholder="3 500 часов, онлайн 4-6ч/день",
        max_length=120,
        required=True,
    )
    experience = discord.ui.TextInput(
        label="Опыт модерации / проверок на читы",
        style=discord.TextStyle.paragraph,
        placeholder="Опишите, где модерировали и какие инструменты проверок знаете.",
        max_length=800,
        required=True,
    )
    about = discord.ui.TextInput(
        label="Почему хотите в команду EXPLOSIVE RUST?",
        style=discord.TextStyle.paragraph,
        max_length=600,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        ch = get_configured_channel(interaction.client, "ch_mod_apps", 0)
        if not ch:
            await interaction.response.send_message(
                "Канал `заявки-на-модера` не настроен. Выполните `/setup`.", ephemeral=True
            )
            return
        embed = discord.Embed(
            title="Новая заявка в Staff (Модератор)",
            color=COLOR_BLUE,
            timestamp=datetime.now(timezone.utc),
        )
        embed.add_field(name="Кандидат", value=f"{interaction.user.mention} (`{interaction.user.id}`)", inline=True)
        embed.add_field(name="Возраст / Steam", value=self.age_nick.value, inline=True)
        embed.add_field(name="Часы / Онлайн", value=self.hours_online.value, inline=False)
        embed.add_field(name="Опыт проверок", value=self.experience.value, inline=False)
        embed.add_field(name="О себе", value=self.about.value, inline=False)
        msg = await ch.send(embed=embed, view=ApplicationDecisionView())
        create_application_record(
            msg.id,
            "mod",
            interaction.user.id,
            {"age_nick": self.age_nick.value, "hours": self.hours_online.value},
        )
        await interaction.response.send_message("Заявка в Staff отправлена на рассмотрение!", ephemeral=True)


# =============================================================================
# 3. HIGH STAFF ПАНЕЛИ (⚙・панель-бота & 🔄・рестарт)
# =============================================================================
class PanelSayModal(discord.ui.Modal, title="Объявление в игровой чат Rust"):
    msg_input = discord.ui.TextInput(
        label="Текст объявления",
        style=discord.TextStyle.paragraph,
        placeholder="Вайп через 30 минут...",
        max_length=400,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        clean = self.msg_input.value.replace('"', "'")
        try:
            await interaction.client.rcon.command(f'say <color=#e5484d>[EXPLOSIVE RUST]</color> {clean}')
            await send_staff_logger(
                interaction.client,
                "Объявление в игру (Панель)",
                f"{interaction.user.mention}: `{clean}`",
                color=COLOR_BLUE,
            )
            await interaction.followup.send(f"Отправлено в чат сервера: `{clean}`", ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


class PanelGrantModal(discord.ui.Modal, title="Выдать ранг / верификацию"):
    steamid_input = discord.ui.TextInput(
        label="SteamID64 игрока (17 цифр)",
        placeholder="7656119XXXXXXXXXX",
        min_length=17,
        max_length=17,
        required=True,
    )
    group_input = discord.ui.TextInput(
        label="Группа (verified / spark..nuke)",
        placeholder="nuke",
        min_length=2,
        max_length=20,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        sid = self.steamid_input.value.strip()
        grp = self.group_input.value.strip().lower()
        valid_groups = {r["id"] for r in RANKS} | {"verified"}
        if not sid.isdigit() or grp not in valid_groups:
            await interaction.followup.send(
                f"Неверные данные. Доступные группы: `{', '.join(sorted(valid_groups))}`.", ephemeral=True
            )
            return
        cmd = f"explosive.verify {sid} DiscordPanel" if grp == "verified" else f"c.usergroup add {sid} {grp}"
        try:
            resp = await interaction.client.rcon.command(cmd)
            await send_staff_logger(
                interaction.client,
                "Выдача ранга (Панель)",
                f"{interaction.user.mention} выдал `{grp}` игроку `{sid}`",
                color=COLOR_GREEN,
            )
            await interaction.followup.send(f"Выдано `{grp}` игроку `{sid}`:\n```{resp or 'OK'}```", ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


class PanelRconModal(discord.ui.Modal, title="Выполнить RCON-команду"):
    cmd_input = discord.ui.TextInput(
        label="Команда Rust / Carbon",
        placeholder="server.save / c.plugins / inventory.give ...",
        max_length=300,
        required=True,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True)
        cmd = self.cmd_input.value.strip()
        try:
            resp = await interaction.client.rcon.command(cmd)
            await send_admin_log(
                interaction.client,
                "RCON-команда (Панель)",
                f"{interaction.user.mention}: `{cmd}`",
                color=COLOR_AMBER,
            )
            await send_staff_logger(
                interaction.client,
                "RCON-команда",
                f"{interaction.user.mention}: `{cmd}`",
                color=COLOR_AMBER,
            )
            await interaction.followup.send(f"```text\n{(resp or '(пустой ответ)')[:1800]}\n```", ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)


class BotControlPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Статус сервера", style=discord.ButtonStyle.secondary, row=0, custom_id="explosive:panel_status")
    async def status_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_high_staff(interaction.user):
            await interaction.response.send_message("Только для High Staff.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        info = await interaction.client.rcon.get_server_info()
        embed = interaction.client.build_status_embed(info)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @discord.ui.button(label="Игроки онлайн", style=discord.ButtonStyle.secondary, row=0, custom_id="explosive:panel_players")
    async def players_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_high_staff(interaction.user):
            await interaction.response.send_message("Только для High Staff.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        players = await interaction.client.rcon.get_players()
        if not players:
            await interaction.followup.send("Игроков онлайн нет (или сервер оффлайн).", ephemeral=True)
            return
        lines = [
            f"• **{p.get('DisplayName', '?')}** (`{p.get('SteamID', '')}`) — `{p.get('Ping', 0)}ms`"
            for p in players[:30]
        ]
        embed = discord.Embed(title=f"Онлайн ({len(players)})", description="\n".join(lines), color=COLOR_CRIMSON)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @discord.ui.button(label="Чат (/say)", style=discord.ButtonStyle.primary, row=0, custom_id="explosive:panel_say")
    async def say_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_high_staff(interaction.user):
            await interaction.response.send_message("Только для High Staff.", ephemeral=True)
            return
        await interaction.response.send_modal(PanelSayModal())

    @discord.ui.button(label="Выдать ранг", style=discord.ButtonStyle.success, row=1, custom_id="explosive:panel_grant")
    async def grant_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_high_staff(interaction.user):
            await interaction.response.send_message("Только для High Staff.", ephemeral=True)
            return
        await interaction.response.send_modal(PanelGrantModal())

    @discord.ui.button(label="RCON", style=discord.ButtonStyle.danger, row=1, custom_id="explosive:panel_rcon")
    async def rcon_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_high_staff(interaction.user):
            await interaction.response.send_message("Только для High Staff.", ephemeral=True)
            return
        await interaction.response.send_modal(PanelRconModal())

    @discord.ui.button(label="Обновить состав Staff", style=discord.ButtonStyle.secondary, row=1, custom_id="explosive:panel_roster")
    async def roster_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if not is_high_staff(interaction.user) or not interaction.guild:
            await interaction.response.send_message("Только для High Staff.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        await update_staff_roster(interaction.client, interaction.guild)
        await interaction.followup.send("Список `состав-модерации` обновлён.", ephemeral=True)


class RestartPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _run_rcon(self, interaction: discord.Interaction, label: str, cmd: str) -> None:
        if not is_high_staff(interaction.user):
            await interaction.response.send_message("Только для High Staff.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        try:
            resp = await interaction.client.rcon.command(cmd)
            await send_admin_log(
                interaction.client,
                f"Управление сервером: {label}",
                f"{interaction.user.mention} выполнил `{cmd}`",
                color=COLOR_AMBER,
            )
            await send_staff_logger(
                interaction.client,
                f"Сервер: {label}",
                f"{interaction.user.mention} выполнил `{cmd}`",
                color=COLOR_AMBER,
            )
            await interaction.followup.send(f"Выполнено **{label}**:\n```text\n{(resp or 'OK')[:1500]}\n```", ephemeral=True)
        except Exception as exc:
            await interaction.followup.send(f"Ошибка RCON: `{exc}`", ephemeral=True)

    @discord.ui.button(label="Сохранить мир", style=discord.ButtonStyle.success, custom_id="explosive:rst_save")
    async def save_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._run_rcon(interaction, "Сохранение мира", "server.save")

    @discord.ui.button(label="Рестарт 60с", style=discord.ButtonStyle.danger, custom_id="explosive:rst_60")
    async def rst60_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._run_rcon(interaction, "Рестарт через 60с", 'restart 60 "Плановый рестарт EXPLOSIVE RUST"')

    @discord.ui.button(label="Рестарт 5 мин", style=discord.ButtonStyle.primary, custom_id="explosive:rst_300")
    async def rst300_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._run_rcon(interaction, "Рестарт через 5 минут", 'restart 300 "Плановый рестарт EXPLOSIVE RUST"')

    @discord.ui.button(label="Отменить рестарт", style=discord.ButtonStyle.secondary, custom_id="explosive:rst_cancel")
    async def cancel_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._run_rcon(interaction, "Отмена рестарта", "restart -1")

    @discord.ui.button(label="Список плагинов", style=discord.ButtonStyle.secondary, custom_id="explosive:rst_plugins")
    async def plugins_btn(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self._run_rcon(interaction, "Проверка плагинов", "c.plugins")
