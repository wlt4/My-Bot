"""Raid and nuke protection. main.py loads this; nothing else needs to."""
import asyncio
import re
import time
import unicodedata
from collections import deque
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import tasks

import wager
from community import (
    LOCKED_ROLE_HOLDER, SERVER_ID, also, can_take, client, notice,
    raid_removed, reply, server, target_of, tree)

# ---- raid and nuke protection ---------------------------------------------------
# Never acted on: the owner and anyone holding TRUSTED_ROLE_NAME.
# Every other role is watched. Change the numbers below to make it stricter.

TRUSTED_ROLE_ID = 1585171770036453456  # Head of state
TRUSTED_ROLE_NAME = "head of state"  # only used if that role is ever remade

# A raid is this many joins inside RAID_SECONDS. In a bigger server it takes
# a tenth of the member count instead, whichever is higher.
RAID_JOINS, RAID_SECONDS, RAID_MODE_SECONDS = 8, 60, 600
NEW_ACCOUNT_DAYS = 7  # in a raid: newer accounts are kicked, older timed out
SPAM_MESSAGES, SPAM_SECONDS = 10, 8
SAME_MESSAGES, SAME_SECONDS = 6, 20
MASS_MENTIONS, MENTION_SECONDS = 12, 10
EVERYONE_WEIGHT = 8  # one @everyone is fine, a second right after is not
TIMEOUTS = (timedelta(minutes=5), timedelta(hours=1))  # then a kick
STRIKE_MEMORY = 24 * 3600
INVITE = re.compile(r"(discord\.gg|discord(app)?\.com/invite)/\S+", re.IGNORECASE)
NUKE_SECONDS = 60
NUKE_LIMITS = {  # what counts: how many inside NUKE_SECONDS
    "channel_delete": ("deleting channels", 3),
    "role_delete": ("deleting roles", 3),
    "ban": ("banning or kicking", 3),
    "kick": ("banning or kicking", 3),
    "channel_create": ("creating channels", 5),
    "role_create": ("creating roles", 5),
    "channel_update": ("changing channels", 6),
    "overwrite_create": ("changing channel permissions", 8),
    "overwrite_update": ("changing channel permissions", 8),
    "overwrite_delete": ("changing channel permissions", 8),
    "role_update": ("changing roles", 6),
    "member_role_update": ("changing people's roles", 10),
    "member_update": ("changing people", 8),
    "guild_update": ("changing the server", 3),
    "webhook_create": ("creating webhooks", 3),
    "webhook_delete": ("deleting webhooks", 3),
    "emoji_delete": ("deleting emojis", 3),
    "sticker_delete": ("deleting stickers", 3),
    "message_bulk_delete": ("purging messages", 3),
    "member_prune": ("pruning members", 1),
}
# Mixing these still counts: this many of any of them is a nuke.
DESTRUCTIVE = {"channel_delete", "role_delete", "ban", "kick",
               "webhook_delete", "emoji_delete", "sticker_delete"}
DESTRUCTIVE_LIMIT = 5
# Only the trusted may hand these out.
DANGEROUS = discord.Permissions(
    administrator=True, manage_guild=True, manage_roles=True,
    manage_channels=True, manage_webhooks=True, ban_members=True,
    kick_members=True, moderate_members=True, mention_everyone=True)
DANGER_LIMIT = 3

# Vancity is a light moderator role. Going over any of these gets a kick.
MOD_ROLE_ID = 1585561567498477619
MOD_LIMITS = {  # what: (how many, inside how many seconds)
    "timing people out": (3, 600),
    "muting or deafening people": (5, 60),
    "changing nicknames": (5, 60),
    "deleting messages": (15, 60),
    "moving or disconnecting people": (6, 60),
    "pinging everyone": (2, 600),
}

recent_joins = deque()
new_invites = {}       # user ID -> invites posted on their first day
recent_messages = {}  # user ID -> (time, text, mentions, message)
recent_actions = {}   # (user ID, what) -> times
just_kicked = {}      # user ID -> time, so nobody is handled twice
just_punished = {}    # the same, for timeouts
raid_until = 0
history = {}           # user ID -> (time, action, target ID, old name)
flagged = {}           # user ID -> when they were caught nuking
gone_channels = {}     # ID -> the channel as it was
gone_roles = {}        # ID -> (role, member IDs, channel permissions)
remade = {}            # old ID -> new ID
mod_history = {}       # (user ID, what) -> (time, target ID, field, old value)
seen_counts = {}       # audit entry ID -> how many it covered last time


def protection_on():
    return wager.db.get("protect", True)


def trusted_role(guild):
    pinned = guild.get_role(remade.get(TRUSTED_ROLE_ID, TRUSTED_ROLE_ID))
    if pinned:
        return pinned
    for role in guild.roles:
        plain = unicodedata.normalize("NFKC", role.name).casefold()
        if TRUSTED_ROLE_NAME in " ".join(plain.split()):
            return role


async def exempt(guild, user_id):
    if user_id in (LOCKED_ROLE_HOLDER, client.user.id, guild.owner_id):
        return True
    role = trusted_role(guild)
    if not role:
        return False
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except discord.HTTPException:
        return False
    return role in member.roles


async def warn_owner(guild, text):
    notice(text)
    try:
        owner = (guild.get_member(LOCKED_ROLE_HOLDER)
                 or await guild.fetch_member(LOCKED_ROLE_HOLDER))
        await owner.send(text)
    except discord.HTTPException as e:
        print("Couldn't DM the owner about protection:", e)


async def tell(member, text):
    try:
        await member.send(f"🛡️ **{member.guild.name}**: {text}")
    except discord.HTTPException:
        pass  # their DMs are closed


async def tell_kicked(member):
    """DM first: once they are out, the bot usually can't reach them."""
    await tell(member, "you were removed by automatic raid protection. If this "
                       f"was a mistake, wait {RAID_MODE_SECONDS // 60} minutes, "
                       "then join again with an invite, or message whoever "
                       "invited you.")


async def time_out(member, length, why):
    """False if Discord won't allow it (admins and anyone above the bot)."""
    try:
        await member.timeout(length, reason=f"Protection: {why}")
        return True
    except discord.HTTPException as e:
        print(f"Couldn't time out {member}:", e)
        return False


async def delete_all(messages):
    for message in messages:
        try:
            await message.delete()
        except discord.HTTPException:
            pass


async def punish(member, why, messages):
    """Delete, then time out for longer each time. The third time is a kick."""
    guild, now = member.guild, time.time()
    await delete_all(messages)
    if now - just_punished.get(member.id, 0) < 10:
        return
    just_punished[member.id] = now
    strikes = wager.db.setdefault("strikes", {})
    recent = [t for t in strikes.get(str(member.id), [])
              if now - t < STRIKE_MEMORY] + [now]
    strikes[str(member.id)] = recent
    wager.save()
    if len(recent) > len(TIMEOUTS):
        return await remove_threat(guild, member.id, why, dm=True)
    length = TIMEOUTS[len(recent) - 1]
    minutes = int(length.total_seconds() // 60)
    if not await time_out(member, length, why):
        return await warn_owner(
            guild, f"⚠️ Deleted messages from {member.mention} for {why}, but "
                   "Discord won't let me time them out.")
    notice(f"Timed out {member.mention} ({member}) for {minutes} minutes: {why}. "
           f"Strike {len(recent)} of {len(TIMEOUTS) + 1}.")
    await tell(member, f"you were timed out for {minutes} minutes for {why}. "
                       "Doing it again means a longer timeout, then a kick.")


async def pause_invites(guild, until):
    try:
        await guild.edit(invites_disabled_until=until)
        return True
    except discord.HTTPException as e:
        print("Couldn't change the invite pause:", e)
        return False


async def remove_threat(guild, user_id, why, dm=False, ban=False):
    """Kick or ban. If Discord won't allow it, take away every role the bot can."""
    if time.time() - just_kicked.get(user_id, 0) < 60:
        return
    just_kicked[user_id] = time.time()
    if ban:
        try:  # works even if they already left
            await guild.ban(discord.Object(user_id), delete_message_seconds=0,
                            reason=f"Protection: {why}")
            return await warn_owner(
                guild, f"🛡️ Banned <@{user_id}> for {why}. Unban them in "
                       "Server Settings if it was a mistake.")
        except discord.HTTPException as e:
            print(f"Couldn't ban {user_id}:", e)
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except discord.NotFound:
        return await warn_owner(guild, f"🛡️ <@{user_id}> was caught {why}, "
                                       "but had already left.")
    if dm and member.top_role < guild.me.top_role:
        await tell_kicked(member)
    try:
        await member.kick(reason=f"Protection: {why}")
        return await warn_owner(
            guild, f"🛡️ Kicked {member.mention} ({member}) for {why}.")
    except discord.HTTPException as e:
        print(f"Couldn't kick {member}:", e)
    roles = [r for r in member.roles if can_take(guild, r)]
    try:
        if roles:
            await member.remove_roles(*roles, reason=f"Protection: {why}")
    except discord.HTTPException as e:
        print(f"Couldn't strip {member}:", e)
    await warn_owner(guild, f"🚨 {member.mention} ({member}) was caught {why} "
                            "and **I couldn't kick them**. Check now.")


async def handle_raider(guild, user_id):
    try:
        member = guild.get_member(user_id) or await guild.fetch_member(user_id)
    except discord.HTTPException:
        return
    history = recent_messages.pop(user_id, [])
    await delete_all([h[3] for h in history])
    age = discord.utils.utcnow() - member.created_at
    if age < timedelta(days=NEW_ACCOUNT_DAYS):
        raid_removed.add(user_id)
        return await remove_threat(guild, user_id, "joining in a raid", dm=True)
    # an older account could be a friend, so they only have to wait
    length = timedelta(seconds=RAID_MODE_SECONDS)
    if await time_out(member, length, "joined during a raid"):
        notice(f"Timed out {member.mention} ({member}): joined during a raid.")
        await tell(member, "lots of people joined at once, so new arrivals are "
                           f"paused for {RAID_MODE_SECONDS // 60} minutes.")


async def protect_join(member):
    global raid_until
    guild = member.guild
    if (guild.id != SERVER_ID or member.bot or not protection_on()
            or await exempt(guild, member.id)):
        return
    now = time.time()
    recent_joins.append((now, member.id))
    while recent_joins and now - recent_joins[0][0] > RAID_SECONDS:
        recent_joins.popleft()
    if now < raid_until:
        return await handle_raider(guild, member.id)
    if len(recent_joins) >= max(RAID_JOINS, (guild.member_count or 0) // 10):
        raid_until = now + RAID_MODE_SECONDS
        raiders = [user_id for _, user_id in recent_joins]
        paused = await pause_invites(
            guild, discord.utils.utcnow() + timedelta(seconds=RAID_MODE_SECONDS))
        await warn_owner(
            guild, f"🚨 Raid detected. For {RAID_MODE_SECONDS // 60} minutes new "
                   "accounts are kicked and older ones timed out. "
                   + ("Invites are paused." if paused else
                      "**I couldn't pause invites.**"))
        for user_id in raiders:
            await handle_raider(guild, user_id)


async def protect_message(message):
    guild = message.guild
    if (not guild or guild.id != SERVER_ID or not protection_on()
            or message.author.bot or await exempt(guild, message.author.id)):
        return
    theirs = wager.db.get("partners", {}).get(str(
        getattr(message.channel, "parent_id", None)
        if isinstance(message.channel, discord.Thread) else message.channel.id))
    runs_it = any(r.id == theirs for r in getattr(message.author, "roles", []))
    # a partner's @everyone in their own channel has its own limit (partners.py)
    everyone = message.mention_everyone and not runs_it
    if everyone and moderator(guild, message.author.id):
        await mod_action(guild, message.author.id, "pinging everyone")
    now = time.time()
    history = recent_messages.setdefault(message.author.id, deque(maxlen=40))
    mentions = len(message.raw_mentions) + len(message.raw_role_mentions)
    mentions += EVERYONE_WEIGHT if everyone else 0
    history.append((now, message.content.strip().lower(), mentions, message))

    def within(seconds):
        return [h for h in history if now - h[0] <= seconds]

    joined = getattr(message.author, "joined_at", None)
    why = None
    links = sum(1 for _ in INVITE.finditer(message.content))
    if (joined and links and not runs_it
            and discord.utils.utcnow() - joined < timedelta(days=1)):
        total = new_invites.get(message.author.id, 0) + links
        new_invites[message.author.id] = total
        if total > 1:  # one invite is fine
            history.pop()
            return await punish(message.author, "posting more than one server "
                                "invite right after joining", [message])
    if len(within(SPAM_SECONDS)) >= SPAM_MESSAGES:
        why = "spamming messages"
    elif (message.content.strip() and SAME_MESSAGES <= sum(
            h[1] == message.content.strip().lower()
            for h in within(SAME_SECONDS))):
        why = "repeating the same message"
    elif sum(h[2] for h in within(MENTION_SECONDS)) >= MASS_MENTIONS:
        why = "mass pinging"
    if not why:
        return
    spam = [h[3] for h in within(SAME_SECONDS)]
    history.clear()
    await punish(message.author, why, spam)


async def keep_channel(channel):
    if channel.guild.id == SERVER_ID:
        gone_channels[channel.id] = channel


async def keep_role(role):
    guild = role.guild
    if guild.id != SERVER_ID:
        return
    members = [m.id for m in role.members]
    rules = [(c.id, c.overwrites_for(role)) for c in guild.channels]
    gone_roles[role.id] = (role, members,
                           [r for r in rules if not r[1].is_empty()])


def remember_new_id(old, new):
    """Point everything the bot saved at the replacement."""
    remade[old] = new

    def swap(thing):
        if isinstance(thing, dict):
            for key in list(thing):
                thing[key] = swap(thing[key])
                if key == str(old):
                    thing[str(new)] = thing.pop(key)
        elif isinstance(thing, list):
            thing[:] = [swap(x) for x in thing]
        elif thing == old:
            return new
        return thing

    swap(wager.db)
    wager.save()


async def remake_role(guild, old_id):
    if old_id not in gone_roles:
        return
    role, members, rules = gone_roles.pop(old_id)
    if role.managed:
        return
    new = await guild.create_role(
        name=role.name, permissions=role.permissions, colour=role.colour,
        hoist=role.hoist, mentionable=role.mentionable,
        reason="Protection: restoring")
    remember_new_id(old_id, new.id)
    try:
        top = guild.me.top_role.position
        await new.edit(position=max(1, min(role.position, top - 1)))
    except discord.HTTPException as e:
        print("Couldn't move a restored role:", e)
    for channel_id, rule in rules:
        channel = guild.get_channel(remade.get(channel_id, channel_id))
        if channel:
            try:
                await channel.set_permissions(new, overwrite=rule)
            except discord.HTTPException as e:
                print("Couldn't restore permissions:", e)
    for user_id in members:
        member = guild.get_member(user_id)
        if member:
            try:
                await member.add_roles(new, reason="Protection: restoring")
            except discord.HTTPException as e:
                print("Couldn't give a restored role back:", e)


async def remake_channel(guild, old_id):
    old = gone_channels.pop(old_id, None)
    if not old:
        return
    keep = []
    for rule in old._overwrites:
        if rule.is_role():
            rule.id = remade.get(rule.id, rule.id)
            if not guild.get_role(rule.id):
                continue
        keep.append(rule)
    old._overwrites = keep
    parent = remade.get(old.category_id, old.category_id)
    old.category_id = parent if parent and guild.get_channel(parent) else None
    new = await old.clone(reason="Protection: restoring")
    remember_new_id(old_id, new.id)
    try:
        await new.edit(position=old.position)
    except discord.HTTPException as e:
        print("Couldn't move a restored channel:", e)
    if isinstance(old, discord.CategoryChannel):
        # channels that were inside it are loose now
        for channel in list(guild.channels):
            if channel.category_id == old_id:
                await channel.edit(category=new)


async def undo(guild, actions):
    """Put back what a nuker did. Deleted messages can't come back."""
    def order(item):
        _, action, target, _ = item
        if action == "role_delete":
            return 0
        category = isinstance(gone_channels.get(target),
                              discord.CategoryChannel)
        return 1 if category else 2

    failed = 0
    for _, action, target, name in sorted(actions, key=order):
        try:
            if action == "role_delete":
                await remake_role(guild, target)
            elif action == "channel_delete":
                await remake_channel(guild, target)
            elif action == "channel_create" and guild.get_channel(target):
                await guild.get_channel(target).delete(reason="Protection")
            elif action == "role_create" and guild.get_role(target):
                await guild.get_role(target).delete(reason="Protection")
            elif action == "webhook_create":
                await (await client.fetch_webhook(target)).delete()
            elif action == "ban":
                await guild.unban(discord.Object(target), reason="Protection")
            elif action == "channel_update" and name:
                await guild.get_channel(target).edit(name=name)
            elif action == "role_update" and name:
                await guild.get_role(target).edit(name=name)
            elif action == "guild_update" and name:
                await guild.edit(name=name)
        except (discord.HTTPException, AttributeError) as e:
            failed += 1
            print(f"Couldn't undo {action}:", e)
    if failed:
        await warn_owner(guild, f"⚠️ {failed} thing(s) couldn't be restored. "
                                "Check channels and roles.")


async def block_power_grab(entry):
    """Reverse dangerous permissions handed out by anyone untrusted."""
    guild, action = entry.guild, entry.action.name
    target = getattr(target_of(entry), "id", None)
    try:
        if action == "role_update":
            before = getattr(entry.before, "permissions", None)
            after = getattr(entry.after, "permissions", None)
            role = guild.get_role(target)
            if (not role or before is None or after is None
                    or not after.value & ~before.value & DANGEROUS.value):
                return False
            await role.edit(permissions=before, reason="Protection")
            what = f"adding powers to the role {role.name}"
        elif action == "member_role_update":
            trusted = trusted_role(guild)
            bad = []
            for item in getattr(entry.after, "roles", []):
                role = guild.get_role(item.id)
                if (role and can_take(guild, role) and (
                        role == trusted
                        or role.permissions.value & DANGEROUS.value)):
                    bad.append(role)
            if not bad:
                return False
            member = (guild.get_member(target)
                      or await guild.fetch_member(target))
            await member.remove_roles(*bad, reason="Protection")
            what = f"giving a staff power role to {member}"
        else:
            return False
    except discord.HTTPException as e:
        print("Couldn't block a permission change:", e)
        await warn_owner(guild, f"🚨 <@{entry.user_id}> handed out dangerous "
                                "permissions and I couldn't undo it.")
        return True
    await warn_owner(guild, f"🛡️ Undid <@{entry.user_id}> {what}.")
    return True


def moderator(guild, user_id):
    member = guild.get_member(user_id)
    return bool(member and member.get_role(MOD_ROLE_ID))


async def undo_moderation(guild, done):
    for _, target, field, old in done:
        if field is None:
            continue
        try:
            member = guild.get_member(target) or await guild.fetch_member(target)
            await member.edit(**{field: old}, reason="Protection: undoing abuse")
        except discord.HTTPException as e:
            print("Couldn't undo a moderator action:", e)


async def mod_action(guild, user_id, what, target=None, field=None, old=None,
                     amount=1):
    """Count what a moderator does and kick them if it's too much."""
    limit, seconds = MOD_LIMITS[what]
    now = time.time()
    done = mod_history.setdefault((user_id, what), deque(maxlen=200))
    done.extend([(now, target, field, old)] * min(amount, 50))
    while done and now - done[0][0] > seconds:
        done.popleft()
    if len(done) < limit:
        return
    recent = list(done)
    done.clear()
    member = guild.get_member(user_id)
    if member:
        await tell(member, f"you were kicked for {what} too much with the "
                           "moderator role.")
    await remove_threat(guild, user_id, f"abusing the moderator role by {what}")
    await undo_moderation(guild, recent)


async def mod_audit(entry):
    """Timeouts, mutes and nicknames done by a moderator."""
    guild, target = entry.guild, getattr(target_of(entry), "id", None)
    if target == entry.user_id:
        return
    for field, what in (("timed_out_until", "timing people out"),
                        ("mute", "muting or deafening people"),
                        ("deaf", "muting or deafening people"),
                        ("nick", "changing nicknames")):
        if not hasattr(entry.after, field):
            continue
        new, old = getattr(entry.after, field), getattr(entry.before, field, None)
        if field != "nick" and not new:
            continue  # lifting a timeout or unmuting is fine
        if field in ("mute", "deaf"):
            old = False
        await mod_action(guild, entry.user_id, what, target, field, old)


@tasks.loop(seconds=15)
async def watch_moderators():
    """Deletes and voice moves are bundled in the audit log, so read totals."""
    guild = client.get_guild(SERVER_ID)
    if not guild:
        return
    first = not seen_counts
    seen_counts.setdefault(0, 0)
    for action, what in (
            (discord.AuditLogAction.message_delete, "deleting messages"),
            (discord.AuditLogAction.member_move,
             "moving or disconnecting people"),
            (discord.AuditLogAction.member_disconnect,
             "moving or disconnecting people")):
        try:
            entries = [e async for e in guild.audit_logs(limit=15,
                                                         action=action)]
        except discord.HTTPException as e:
            print("Couldn't read the audit log:", e)
            continue
        for entry in entries:
            total = getattr(entry.extra, "count", 1)
            added = total - seen_counts.get(entry.id, 0)
            seen_counts[entry.id] = total
            if (first or added <= 0 or not protection_on()
                    or not moderator(guild, entry.user_id)
                    or await exempt(guild, entry.user_id)):
                continue
            await mod_action(guild, entry.user_id, what, amount=added)


async def start_watching():
    if not watch_moderators.is_running():
        watch_moderators.start()


def count(user_id, what):
    now = time.time()
    times = recent_actions.setdefault((user_id, what), deque())
    times.append(now)
    while now - times[0] > NUKE_SECONDS:
        times.popleft()
    return len(times)


async def protect_audit(entry):
    guild = entry.guild
    if guild.id != SERVER_ID or not protection_on() or not entry.user_id:
        return
    action = entry.action.name
    target = getattr(target_of(entry), "id", None)
    # only LOCKED_ROLE_HOLDER may add bots, so this comes before the trusted check
    if action == "bot_add":
        if (entry.user_id != LOCKED_ROLE_HOLDER and target
                and target != client.user.id):
            await remove_threat(guild, target, "being a bot added by "
                                               f"<@{entry.user_id}>")
        return
    if (await exempt(guild, entry.user_id)):
        return
    if action == "member_update" and moderator(guild, entry.user_id):
        return await mod_audit(entry)  # their own, stricter limits
    if str(target) in wager.db.get("partners", {}):
        if action == "channel_update":  # partners may edit their own channel
            return
        if action == "channel_delete":  # but it always comes back
            await asyncio.sleep(2)
            await warn_owner(guild, f"🛡️ <@{entry.user_id}> deleted a partner "
                                    "channel. I'm putting it back.")
            return await undo(guild, [(0, action, target, None)])
    user, grabbed = entry.user_id, await block_power_grab(entry)
    rule = NUKE_LIMITS.get(action)
    if not rule or (action == "member_update" and target == user):
        return
    now = time.time()
    name = getattr(entry.before, "name", None)
    item = (now, action, target, name if isinstance(name, str) else None)
    if now - flagged.get(user, 0) < 300:  # still arriving after they were caught
        await asyncio.sleep(2)
        return await undo(guild, [item])
    done = history.setdefault(user, deque(maxlen=100))
    done.append(item)
    what, limit = rule
    why = what if count(user, what) >= limit else None
    if action in DESTRUCTIVE and count(user, "destroy") >= DESTRUCTIVE_LIMIT:
        why = why or "destroying parts of the server"
    if grabbed and count(user, "grab") >= DANGER_LIMIT:
        why = why or "handing out dangerous permissions"
    if not why:
        return
    flagged[user] = now
    recent = [a for a in done if now - a[0] <= NUKE_SECONDS]
    done.clear()
    await remove_threat(guild, user, why, ban=True)
    await asyncio.sleep(2)  # let the delete events arrive first
    await undo(guild, recent)


@app_commands.command(name="protect",
                      description="Turn raid and nuke protection on or off")
@app_commands.default_permissions(administrator=True)
@app_commands.choices(state=[app_commands.Choice(name=n, value=n)
                             for n in ("on", "off")])
async def protect(interaction: discord.Interaction,
                         state: app_commands.Choice[str]):
    global raid_until
    if interaction.user.id != LOCKED_ROLE_HOLDER:
        return await reply(interaction, "This command is private.")
    wager.db["protect"] = state.value == "on"
    wager.save()
    raid_until = 0
    recent_joins.clear()
    wager.db["strikes"] = {}
    wager.save()
    await interaction.response.defer(ephemeral=True)
    await pause_invites(interaction.guild, None)
    await interaction.followup.send(f"Raid and nuke protection is **{state.value}**. Invites are "
        "open and strikes are cleared.", ephemeral=True)


async def report_trusted():
    guild = client.get_guild(SERVER_ID)
    role = guild and trusted_role(guild)
    if role:
        notice(f"Protection trusts anyone with the role {role.name}.",
               once="trusted role")
    elif guild:
        await warn_owner(guild, "⚠️ Protection found no Head of State role, "
                                "so only you are trusted. Send the role's "
                                "exact name to fix this.")


def install():
    """Call after organize_commands(), which makes the /owner group."""
    tree.get_command("owner", guild=server).add_command(protect)
    also("on_member_join", protect_join)
    also("on_message", protect_message)
    also("on_audit_log_entry_create", protect_audit)
    also("on_guild_channel_delete", keep_channel)
    also("on_guild_role_delete", keep_role)
    also("on_ready", report_trusted)
    also("on_ready", start_watching)
