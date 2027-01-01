"""Partner channels and partner requests. main.py loads this."""
import re
import time

import discord
from discord import app_commands
from discord.ext import tasks

import protection
import wager
from community import (
    MEMBER_ROLE_ID, SERVER_ID, TICKETS, TicketPanel, also, client, keep_post, queue_role_list,
    reply, server, ticket_panel_embed, tree)

CATEGORY = "🤝・Partners"
APPLY = TICKETS["partner"][0]
FIRST_NAME, FIRST_ROLE = "universal", 1587512316461842596
PURPLE = 0x9B59B6
# @everyone: one a week. The very first one opens a window with a few more.
WEEK, DEBUT_SECONDS, DEBUT_PINGS = 7 * 24 * 3600, 2 * 3600, 3


def pings(role_id):
    return wager.db.setdefault("partner_pings", {}).setdefault(str(role_id), [])


def pings_left(role_id, now=None):
    used = wager.db.get("partner_pings", {}).get(str(role_id), [])
    now = now or time.time()
    if not used:
        return 1
    if now - used[0] < DEBUT_SECONDS:
        return max(0, DEBUT_PINGS - len(used))
    return 0 if now - used[-1] < WEEK else 1


def overwrites(guild, partner=None):
    """Members read only. The top role posts, plus one role in its own."""
    look = discord.PermissionOverwrite(
        view_channel=True, read_message_history=True, send_messages=False,
        send_messages_in_threads=False, create_public_threads=False,
        create_private_threads=False, add_reactions=False)
    post = discord.PermissionOverwrite(
        view_channel=True, read_message_history=True, send_messages=True,
        attach_files=True, embed_links=True, add_reactions=True)
    hidden = discord.PermissionOverwrite.from_pair(*look.pair())
    hidden.view_channel = False
    rules = {guild.default_role: hidden, guild.me: post}
    member, top = guild.get_role(MEMBER_ROLE_ID), protection.trusted_role(guild)
    if member:
        rules[member] = look
    if top:
        rules[top] = post
    if partner:  # their own blank canvas
        theirs = discord.PermissionOverwrite.from_pair(*post.pair())
        theirs.update(
            manage_messages=True, pin_messages=True, send_polls=True,
            create_public_threads=True, send_messages_in_threads=True,
            manage_threads=True, use_external_emojis=True,
            manage_channels=True,  # rename it, set the topic and so on
            use_external_stickers=True,
            mention_everyone=pings_left(partner.id) > 0)
        rules[partner] = theirs
    return rules


async def real(guild, key):
    """The saved channel, or None. (Never loads the whole channel list.)"""
    cid = wager.db.get(key)
    if not cid:
        return None
    try:
        return await guild.fetch_channel(cid)
    except discord.NotFound:
        return None


async def setup():
    guild = client.get_guild(SERVER_ID)
    category = await real(guild, "partner_category")
    if not category:
        category = await guild.create_category(
            CATEGORY, overwrites=overwrites(guild))
        wager.db["partner_category"] = category.id
        wager.save()
    extra = await real(guild, "partner_main")  # no longer used
    if extra:
        await extra.delete(reason="Only partner channels are wanted here")
    if wager.db.pop("partner_main", None):
        wager.save()
    if not await real(guild, "partner_apply"):
        channel = await guild.create_text_channel(
            APPLY, category=category, overwrites=overwrites(guild))
        wager.db["partner_apply"] = channel.id
        wager.save()
    role = guild.get_role(FIRST_ROLE)
    if role and not wager.db.get("partner_first"):
        await make_channel(guild, category, FIRST_NAME, role, "🌌")
        wager.db["partner_first"] = True
        wager.save()
    for cid, role_id in list(partner_list().items()):
        role = guild.get_role(role_id)
        try:
            channel = await guild.fetch_channel(int(cid))
        except discord.NotFound:
            partner_list().pop(cid)
            wager.save()
            continue
        if role and channel.overwrites.get(role) != overwrites(guild, role)[role]:
            await channel.edit(overwrites=overwrites(guild, role))
    apply = await real(guild, "partner_apply")
    await keep_post(apply, "ticket_panel_partner",
                    embed=ticket_panel_embed("partner"),
                    view=TicketPanel("partner"))


def allowed(user):
    top = protection.trusted_role(user.guild)
    return user.id in wager.OWNER_IDS or (top is not None and top in user.roles)


def partner_list():
    return wager.db.setdefault("partners", {})  # channel ID -> role ID


async def make_channel(guild, category, name, role, emoji="🤝"):
    slug = "-".join(name.lower().split())[:80] or "partner"
    channel = await guild.create_text_channel(
        f"{emoji}・{slug}", category=category, overwrites=overwrites(guild, role))
    partner_list()[str(channel.id)] = role.id
    wager.save()
    queue_role_list()  # show the new role under Partners
    return channel


group = app_commands.Group(
    name="partner", description="Partner channels",
    default_permissions=discord.Permissions(administrator=True))


@group.command(name="add", description="Make a new partner's role and channel")
@app_commands.describe(name="Name for the new role",
                       discord_id="ID of the person who gets it first")
async def add(interaction: discord.Interaction, name: str, discord_id: str):
    if not allowed(interaction.user):
        return await reply(interaction, "This command is private.")
    found = re.fullmatch(r"\s*(?:<@!?)?(\d{15,20})>?\s*", discord_id)
    if not found:
        return await reply(interaction, "That isn't a Discord ID.")
    user_id = int(found[1])
    await interaction.response.defer(ephemeral=True, thinking=True)
    guild = interaction.guild
    category = await real(guild, "partner_category")
    if not category:
        await setup()
        category = await real(guild, "partner_category")
    role = await guild.create_role(
        name=f"🤝・{name}"[:100], colour=discord.Colour(PURPLE),
        permissions=discord.Permissions.none())
    wager_role = discord.utils.get(guild.roles, name=wager.WAGER_ROLE)
    if wager_role:  # partner roles sit above the wager roles
        try:
            await role.edit(position=wager_role.position + 1)
        except discord.HTTPException as e:
            print("Couldn't move a partner role:", e)
    channel = await make_channel(guild, category, name, role)
    try:
        member = (guild.get_member(user_id)
                  or await guild.fetch_member(user_id))
        await member.add_roles(role, reason="New partner")
        note = f"{member.mention} has the role."
    except discord.NotFound:
        wager.db.setdefault("partner_waiting", {})[str(user_id)] = role.id
        wager.save()
        note = "They aren't here yet, so they get the role when they join."
    await interaction.followup.send(
        f"Made {channel.mention} and {role.mention}. {note}", ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none())


@group.command(name="remove", description="Delete a partner channel")
async def remove(interaction: discord.Interaction,
                 channel: discord.TextChannel, confirm: bool):
    if not allowed(interaction.user):
        return await reply(interaction, "This command is private.")
    if str(channel.id) not in partner_list() or not confirm:
        return await reply(interaction, "Nothing deleted. Pick a partner "
                                        "channel and set confirm to True.")
    await interaction.response.defer(ephemeral=True, thinking=True)
    await channel.delete(reason=f"Partner removed by {interaction.user}")
    partner_list().pop(str(channel.id), None)
    wager.save()
    await interaction.followup.send("Partner channel deleted.", ephemeral=True)


async def welcome_partner(member):
    """Someone added before they joined gets their role now."""
    if member.guild.id != SERVER_ID:
        return
    waiting = wager.db.get("partner_waiting", {})
    role = member.guild.get_role(waiting.get(str(member.id), 0))
    if role:
        await member.add_roles(role, reason="New partner")
        del waiting[str(member.id)]
        wager.save()


async def sync_ping(channel, role):
    """Discord itself blocks @everyone while their allowance is used up."""
    rule = overwrites(channel.guild, role)[role]
    if channel.overwrites.get(role) != rule:
        await channel.set_permissions(role, overwrite=rule)


async def partner_ping(message):
    if not message.guild or message.guild.id != SERVER_ID:
        return
    channel = message.channel
    if isinstance(channel, discord.Thread):
        channel = channel.parent
    role_id = channel and partner_list().get(str(channel.id))
    if (not role_id or not message.mention_everyone or message.author.bot
            or allowed(message.author)):
        return
    role = discord.utils.get(message.author.roles, id=role_id)
    if not role:
        return
    now = time.time()
    if not pings_left(role_id, now):
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        text = "That @everyone was over your limit, so I removed it."
    else:
        used = pings(role_id)
        used.append(now)
        del used[1:-DEBUT_PINGS]  # the first one and the latest few
        wager.save()
        left = pings_left(role_id, now)
        if left:
            text = (f"You used an @everyone. You have {left} more until "
                    f"<t:{int(used[0] + DEBUT_SECONDS)}:t>, then it's one a "
                    "week.")
        else:
            text = ("You used an @everyone. Your next one is available "
                    f"<t:{int(now + WEEK)}:F>.")
    await sync_ping(channel, role)
    try:
        await message.author.send(f"📣 **{message.guild.name}**: {text}")
    except discord.HTTPException:
        pass  # their DMs are closed


@tasks.loop(minutes=1)
async def refresh_pings():
    guild = client.get_guild(SERVER_ID)
    if not guild:
        return
    for cid, role_id in list(partner_list().items()):
        channel, role = guild.get_channel(int(cid)), guild.get_role(role_id)
        if channel and role:
            try:
                await sync_ping(channel, role)
            except discord.HTTPException as e:
                print("Couldn't update a partner's @everyone:", e)


async def start_refreshing():
    if not refresh_pings.is_running():
        refresh_pings.start()


def install():
    also("on_message", partner_ping)
    also("on_ready", start_refreshing)
    tree.add_command(group, guild=server)
    also("on_member_join", welcome_partner)
