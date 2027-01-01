"""Start file: runs the bot, Mother of the Day, game night and bot logs."""
import asyncio
import hashlib
import os
import random
import re
import sys
import time
from collections import deque
from datetime import datetime, timedelta

import discord
from discord import app_commands
from discord.ext import tasks

import community
import partners
import poll
import protection
import vibecode
from games import NIGHT_GAMES
import wager
from community import (
    GateButton,
    CloseTicket, TICKETS, StillOpen, idle_tickets, ticket_message,
    setup_highlights, weekly_recap,
    setup_test_room, test_channel,
    setup_softban, make_aura_key, make_aura_vc, arrange_logs, notices, announce_update, make_personal_role, make_aura_role, sweep_locked_role, STICKY_MARK, homey_stickies, setup_layout_backup, target_of, tidy_once, TicketPanel, setup_tickets, setup_wager_info,
    UNLOGGED_OWNER,
    EXTRA_ROLE_ID, LOG_NAMES, MEMBER_ROLE_ID,
    MOTHER_DUTIES, MOTHER_NAMES, MOTHER_ROLE, Rules, SERVER_ID, TOKEN,
    VERIFY_CHANNEL_ID, VERIFY_ROLE_ID, Verify,
    admin_only, client, organize_commands, describe, ensure_rules_post, ensure_verify_post,
    install_server_logs, lock_staff_category, log_channels, reply, server,
    setup_logs, setup_server_log, setup_status, skip_channel, start_rooms, tree, update_role_list)


@client.event
async def on_ready():
    for step, name in ((setup_layout_backup, "save the current layout"),
                       (update_role_list, "update the role list"),
                       (ensure_verify_post, "post the verify button"),
                       (ensure_rules_post, "post the rules"),
                       (start_rooms, "start the pop-up rooms"),
                       (setup_logs, "set up the log channels"),
                       (setup_server_log, "set up the server log"),
                       (setup_status, "set up the status board"),
                       (setup_tickets, "set up the tickets"),
                       (partners.setup, "set up the partner channels"),
                       (setup_wager_info, "set up the wager guide"),
                       (wager.setup_games, "set up the wagers"),
                       (announce_update, "report what changed"),
                       (setup_highlights, "set up highlights"),
                       (setup_test_room, "set up the test room"),
                       (lock_staff_category, "make the log category admin only"),
                       (arrange_logs, "arrange the log channels"),
                       (tidy_once, "tidy up the channels"),
                       (sweep_locked_role, "check the locked role"),
                       (make_aura_vc, "make the aura farm voice channel"),
                       (make_aura_key, "make the aura farm key role"),
                       (setup_softban, "set up the softban role"),
                       (make_aura_role, "make the new admin role"),
                       (make_personal_role, "set up the personal role")):
        try:
            await step()
        except Exception as e:  # one broken step must not stop the others
            print(f"Couldn't {name}:", repr(e))
    if not flush_logs.is_running():
        flush_logs.start()


@client.event
async def setup_hook():
    wager.restore()
    mother_loop.start()
    reminders.start()
    for nid, n in wager.db.get("nights", {}).items():
        if not n["off"]:
            client.add_view(Night(nid))
    client.add_view(Verify())
    client.add_dynamic_items(GateButton)
    client.add_dynamic_items(poll.PollButton)
    if not poll.poll_loop.is_running():
        poll.poll_loop.start()
    for kind in TICKETS:
        client.add_view(TicketPanel(kind))
    client.add_view(CloseTicket())
    client.add_view(StillOpen())
    idle_tickets.start()
    weekly_recap.start()
    homey_stickies.start()
    client.add_view(Rules())
    synced = await tree.sync(guild=server)
    print("SYNCED:", ", ".join(c.name for c in synced), flush=True)


MOTHER_CHANNEL_ID = 1585177786887446579
MOTHER_HOUR = 18  # Eastern, 24-hour clock
MOTHER_DIR = "mother_images"
MOTHER_LINES = [
    "has put on the apron. Nobody leaves until they've had seconds. 🍲",
    "is now in charge. Put on a jacket. No, a warmer one. 🧥",
    "has been crowned. Expect to be asked why you never call. 📞",
    "is watching. Sit up straight and drink some water. 👀",
    "has taken over the kitchen. You look thin. All of you. 🥯"]


async def crown_mother(channel, member, ping, test=False):
    embed = discord.Embed(
        title="👑 JEWISH MOTHER OF THE DAY 👑",
        description=f"✡️ ━━━━━ 🕎 ━━━━━ ✡️\n## {member.mention}\n"
                    f"{random.choice(MOTHER_LINES)}",
        color=0xD4AF37)
    embed.add_field(name="📜 Today's sacred duty",
                    value=random.choice(MOTHER_DUTIES), inline=False)
    embed.set_footer(text="Long may she kvetch • New mother tomorrow")
    embed.set_thumbnail(url=member.display_avatar.url)
    extra = {}
    pictures = os.listdir(MOTHER_DIR) if os.path.isdir(MOTHER_DIR) else []
    if pictures:
        name = random.choice(pictures)
        extra["file"] = discord.File(os.path.join(MOTHER_DIR, name), filename=name)
        embed.set_image(url=f"attachment://{name}")
    title = "🧪 TEST • " if test else ""
    await channel.send(
        f"{title}{ping} All rise for today's mother!", embed=embed,
        allowed_mentions=discord.AllowedMentions(roles=not test, users=True),
        **extra)


@tasks.loop(minutes=1)
async def mother_loop():
    now = datetime.now(wager.TZ)
    today = now.strftime("%Y-%m-%d")
    if now.hour != MOTHER_HOUR or wager.db.get("mother_day") == today:
        return
    await run_mother()


async def log_mother(entry):
    """One running embed in action-logs for every crowning."""
    history = wager.db.setdefault("mother_log", [])
    if not history or history[-1]["id"] != entry["id"]:
        history.append(entry)
    del history[:-8]
    wager.save()
    channel = log_channels.get("actions")
    if not channel:
        return

    def line(e):
        who_ran = ("Manual" if e["by"] == UNLOGGED_OWNER
                   else f"<@{e['by']}>" if e["by"] else "⏰ Automatic")
        picked = f"<@{e['mother']}>" if e["mother"] else "nobody"
        return f"<t:{e['time']}:f> • {picked} • {who_ran}"

    now = history[-1]
    embed = discord.Embed(title="👑 Mother of the Day Log", color=0xD4AF37)
    embed.add_field(name="Triggered by", value=(
        "Manual" if now["by"] == UNLOGGED_OWNER
        else f"<@{now['by']}> with /mother" if now["by"]
        else "⏰ Automatic (6pm)"))
    embed.add_field(name="Mother", value=(
        f"<@{now['mother']}>" if now["mother"] else "*choosing…*"))
    embed.add_field(name="Role name", value=now["role"] or "*pending*")
    embed.add_field(name="Status", value=now["status"], inline=False)
    if len(history) > 1:
        embed.add_field(name="Earlier", inline=False,
                        value="\n".join(map(line, reversed(history[:-1])))[:1024])
    quiet = discord.AllowedMentions.none()
    try:
        old = wager.db.get("mother_log_msg")
        if old:
            try:
                await channel.get_partial_message(old).edit(
                    embed=embed, allowed_mentions=quiet)
                return
            except discord.NotFound:
                pass
        wager.db["mother_log_msg"] = (await channel.send(
            embed=embed, allowed_mentions=quiet)).id
        wager.save()
    except discord.HTTPException as e:
        print("Couldn't update the mother log:", e)


async def run_mother(by=None, chosen=None):
    today = datetime.now(wager.TZ).strftime("%Y-%m-%d")
    guild = client.get_guild(SERVER_ID)
    base = guild.get_role(MEMBER_ROLE_ID)
    pool = [m for m in base.members if not m.bot] if base else []
    entry = {"id": discord.utils.time_snowflake(discord.utils.utcnow()),
             "time": int(discord.utils.utcnow().timestamp()), "by": by,
             "mother": None, "role": None, "status": "🟡 Starting"}
    if not pool and not chosen:
        entry["status"] = "🔴 Failed: nobody has the member role"
        await log_mother(entry)
        return False
    last = wager.db.get("mother_id")
    member = chosen or random.choice([m for m in pool if m.id != last] or pool)
    wager.db.update(mother_day=today, mother_id=member.id)
    wager.save()
    entry.update(mother=member.id, status="🟡 Mother chosen, updating role")
    await log_mother(entry)
    try:
        role = (guild.get_role(wager.db.get("mother_role", 0))
                or discord.utils.get(guild.roles, name=MOTHER_ROLE)
                or await guild.create_role(name=MOTHER_ROLE, hoist=True,
                                           colour=discord.Colour.gold()))
        wager.db["mother_role"] = role.id
        choices = [n for n in MOTHER_NAMES if n != role.name]
        await role.edit(name=random.choice(choices))
        wager.save()
        for old in role.members:
            await old.remove_roles(role)
        await member.add_roles(role)
        entry.update(role=f"<@&{role.id}>", status="🟡 Role given, announcing")
        await log_mother(entry)
    except discord.HTTPException as e:
        print("Couldn't update the mother role:", e)
        entry["status"] = "⚠️ Role update failed"
    try:
        channel = await client.fetch_channel(MOTHER_CHANNEL_ID)
        await crown_mother(channel, member, f"<@&{MEMBER_ROLE_ID}>")
        await update_role_list()
        entry["status"] = ("🟢 Announced" if entry["role"]
                           else "⚠️ Announced, but the role failed")
        await log_mother(entry)
        return True
    except discord.HTTPException as e:
        print("Couldn't announce the mother of the day:", e)
        entry["status"] = "🔴 Announcement failed"
        await log_mother(entry)
        return False


@mother_loop.before_loop
async def before_mother():
    await client.wait_until_ready()


@tree.command(description="Add a picture for Mother of the Day", guild=server)
@admin_only
async def mother_image(interaction: discord.Interaction, image: discord.Attachment):
    ext = os.path.splitext(image.filename)[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".gif", ".webp") or image.size > 8_000_000:
        return await reply(interaction, "Use a PNG, JPG, GIF or WEBP under 8 MB.")
    await interaction.response.defer(ephemeral=True)
    os.makedirs(MOTHER_DIR, exist_ok=True)
    await image.save(os.path.join(MOTHER_DIR, f"{image.id}{ext}"))
    await interaction.followup.send("Picture added.", ephemeral=True)


@tree.command(description="Crown today's mother right now", guild=server)
@app_commands.default_permissions(administrator=True)
async def mother_now(interaction: discord.Interaction,
                     person: discord.Member = None):
    if interaction.user.id not in wager.OWNER_IDS:
        return await reply(interaction, "This command is private.")
    if person and person.bot:
        return await reply(interaction, "A bot can't be the mother.")
    await interaction.response.defer(ephemeral=True)
    done = await run_mother(by=interaction.user.id, chosen=person)
    await interaction.followup.send(
        f"Crowned. Check <#{MOTHER_CHANNEL_ID}>." if done else
        "Couldn't do it. Check the console.", ephemeral=True)


@tree.command(description="Preview Mother of the Day", guild=server)
@app_commands.default_permissions(administrator=True)
async def mother_test(interaction: discord.Interaction):
    if interaction.user.id not in wager.OWNER_IDS:
        return await reply(interaction, "This command is private.")
    await interaction.response.defer(ephemeral=True)
    try:
        room = await test_channel(interaction.guild)
        await crown_mother(room, interaction.user,
                           interaction.user.mention, test=True)
    except discord.HTTPException as e:
        return await interaction.followup.send(f"Couldn't post it: {e}", ephemeral=True)
    await interaction.followup.send(f"Test posted in {room.mention}.", ephemeral=True)


class ImageBrowser(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)
        self.index = 0

    def page(self):
        files = sorted(os.listdir(MOTHER_DIR)) if os.path.isdir(MOTHER_DIR) else []
        if not files:
            return {"content": "No pictures left.", "embed": None,
                    "attachments": [], "view": None}
        self.index %= len(files)
        self.name = files[self.index]
        embed = discord.Embed(
            title=f"🖼️ Picture {self.index + 1} of {len(files)}", color=0xD4AF37)
        embed.set_image(url=f"attachment://{self.name}")
        picture = discord.File(os.path.join(MOTHER_DIR, self.name),
                               filename=self.name)
        return {"content": None, "embed": embed, "attachments": [picture],
                "view": self}

    async def show(self, interaction):
        await interaction.response.edit_message(**self.page())

    @discord.ui.button(label="Previous", emoji="◀️")
    async def previous(self, interaction, button):
        self.index -= 1
        await self.show(interaction)

    @discord.ui.button(label="Next", emoji="▶️")
    async def following(self, interaction, button):
        self.index += 1
        await self.show(interaction)

    @discord.ui.button(label="Remove", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def remove(self, interaction, button):
        path = os.path.join(MOTHER_DIR, self.name)
        if os.path.exists(path):
            os.remove(path)
        await self.show(interaction)


@tree.command(description="Browse and remove Mother of the Day pictures",
              guild=server)
@admin_only
async def mother_image_remove(interaction: discord.Interaction):
    browser = ImageBrowser()
    page = browser.page()
    if page["view"] is None:
        return await reply(interaction, "There are no pictures to remove.")
    await interaction.response.send_message(
        embed=page["embed"], files=page["attachments"], view=browser,
        ephemeral=True)


wager.setup(client, tree, server)


log_queues = {key: deque(maxlen=300) for key in LOG_NAMES}


error_lines = deque(maxlen=200)


LOG_STYLE = {"command": 0x5865F2, "button": 0x9B59B6, "form": 0x1ABC9C,
             "post": 0x0038B8, "change": 0xE67E22, "error": 0xE74C3C}


def new_ref():
    number = wager.db.get("log_ref", 0) + 1
    wager.db["log_ref"] = number
    return f"LOG-{number:05d}"


def log(kind, style, title, fields=None, text=None):
    embed = discord.Embed(title=title[:250], color=LOG_STYLE[style],
                          description=text[:3500] if text else None,
                          timestamp=discord.utils.utcnow())
    for name, value in (fields or {}).items():
        if value:
            embed.add_field(name=name, value=str(value)[:500])
    embed.set_footer(text=new_ref())
    log_queues[kind].append(embed)


class Tee:
    """Copy console output into the error log."""

    def __init__(self, stream):
        self.stream = stream
        self.partial = ""

    def write(self, text):
        self.stream.write(text)
        # print() writes in pieces, so wait for whole lines
        *lines, self.partial = (self.partial + text).split("\n")
        for line in lines:
            line = re.sub(r"\x1b\[[0-9;]*m", "", line)  # strip color codes
            if (line.strip() and "rate limited" not in line
                    and not re.search(r"\sINFO\s", line)
                    and not line.startswith("SYNCED")):
                error_lines.append(line.replace(TOKEN, "***")[:300])
        return len(text)

    def __getattr__(self, name):
        return getattr(self.stream, name)


sys.stdout, sys.stderr = Tee(sys.stdout), Tee(sys.stderr)


@tasks.loop(seconds=5)
async def flush_logs():
    if error_lines:  # one embed per burst, so tracebacks stay together
        block = []
        while error_lines and sum(map(len, block)) + len(error_lines[0]) < 1400:
            block.append(error_lines.popleft().replace("```", "ʼʼʼ"))
        log("errors", "error", "⚠️ Error or warning",
            text="```\n" + "\n".join(block) + "\n```")
    while notices:
        log("actions", "post", "ℹ️ Bot update", text=notices.popleft())
    sent_any = False
    for key, queue in log_queues.items():
        channel = log_channels.get(key)
        if not channel or not queue:
            continue
        embeds, size = [], 0
        while queue and len(embeds) < 10 and size + len(queue[0]) < 5800:
            size += len(queue[0])
            embeds.append(queue.popleft())
        try:
            await channel.send(embeds=embeds,
                               allowed_mentions=discord.AllowedMentions.none())
            sent_any = True
        except discord.HTTPException:
            log_channels.pop(key, None)  # deleted or blocked until restart
    if sent_any:
        wager.save()  # keep reference numbers across restarts


def who(user):
    return f"{user.mention}\n`{user.id}`"


def spoken(message):
    """Everything a message says: its text, embeds and files."""
    parts = [message.content] if message.content else []
    for e in message.embeds:
        if e.title:
            parts.append(f"**{e.title}**")
        if e.description:
            parts.append(e.description)
        parts += [f"**{f.name}:** {f.value}" for f in e.fields]
    parts += [f"📎 {a.filename}" for a in message.attachments]
    return "\n".join(parts)[:3000] or "*no text*"


async def bot_answer(interaction):
    """What the bot sent back, including replies only that person can see."""
    for _ in range(60):
        if interaction.response.is_done():
            break
        await asyncio.sleep(0.25)
    else:
        return None, None
    if interaction.response.type == discord.InteractionResponseType.modal:
        return "**Bot opened a form for them to fill in.**", None
    try:
        for _ in range(20):
            await asyncio.sleep(1)
            message = await interaction.original_response()
            if not message.flags.loading:
                break
    except discord.HTTPException:
        return None, None
    edited = (interaction.response.type
              == discord.InteractionResponseType.message_update)
    private = message.flags.ephemeral
    heading = ("**The message now says:**" if edited else
               "**Bot replied (only they could see it):**" if private else
               "**Bot replied:**")
    return (f"{heading}\n{spoken(message)}",
            None if private else f"[Jump to reply]({message.jump_url})")


@client.event
async def on_app_command_completion(interaction, command):
    name = command.qualified_name
    picked = dict(iter(interaction.namespace))
    if (name == "wager" or (name == "test" and picked.get("what") == "wager")
            or (name == "mother" and (picked.get("person")
                                      or picked.get("action") == "now"))):
        return  # covered by the wager's own log entry
    perms = (command.root_parent or command).default_permissions
    if (interaction.user.id == UNLOGGED_OWNER
            and perms and perms.administrator):
        return
    options = "\n".join(
        f"**{k}:** {getattr(v, 'mention', None) or getattr(v, 'name', None) or v}"
        for k, v in interaction.namespace)
    said, link = await bot_answer(interaction)
    log("commands", "command", f"⌨️ /{name}",
        {"User": who(interaction.user),
         "Channel": f"<#{interaction.channel_id}>", "Options": options,
         "Reply": link}, said)


@client.event
async def on_interaction(interaction):
    if (interaction.channel_id == VERIFY_CHANNEL_ID
            and (interaction.data or {}).get("custom_id") != "rules:ack"):
        return  # covered by the member's arrival log
    if (interaction.data or {}).get("custom_id", "").startswith("ticket:"):
        return  # tickets have their own log card
    embeds = getattr(interaction.message, "embeds", None)
    if embeds and "Wager #" in (embeds[0].title or ""):
        return
    where = f"<#{interaction.channel_id}>"
    jump = (f"[Jump to message]({interaction.message.jump_url})"
            if interaction.message else None)
    if interaction.type == discord.InteractionType.component:
        what = interaction.data.get("custom_id", "")
        label = None
        for row in getattr(interaction.message, "components", []):
            for item in getattr(row, "children", []):
                if getattr(item, "custom_id", None) == what:
                    label = (getattr(item, "label", None)
                             or getattr(item, "placeholder", None))
        said, link = await bot_answer(interaction)
        log("commands", "button", f"🔘 {label or 'Button or menu'}",
            {"User": who(interaction.user), "Channel": where,
             "Picked": ", ".join(interaction.data.get("values", [])),
             "Message": jump, "Reply": link}, said)
    elif interaction.type == discord.InteractionType.modal_submit:
        typed = "\n".join(
            f"• {c['value']}" for row in interaction.data.get("components", [])
            for c in row.get("components", [row.get("component", {})])
            if c.get("value"))
        said, link = await bot_answer(interaction)
        log("commands", "form", "📝 Form submitted",
            {"User": who(interaction.user), "Channel": where,
             "They typed": typed, "Message": jump, "Reply": link}, said)


@client.event
async def on_audit_log_entry_create(entry):
    if entry.guild.id != SERVER_ID or entry.user_id != client.user.id:
        return
    names = [getattr(x, "name", None) or "" for x in (entry.before, entry.after,
                                                      target_of(entry))]
    if (entry.action == discord.AuditLogAction.member_move
            or any(" • Team " in str(n) for n in names)):
        return  # wager voice activity
    mother = wager.db.get("mother_role")
    if (getattr(target_of(entry), "id", None) == mother
            and entry.action in (discord.AuditLogAction.role_create,
                                 discord.AuditLogAction.role_update)):
        return  # covered by the mother log
    if entry.action == discord.AuditLogAction.member_role_update:
        changed = {r.id for side in (entry.before, entry.after)
                   for r in getattr(side, "roles", [])}
        if changed <= {VERIFY_ROLE_ID, MEMBER_ROLE_ID, EXTRA_ROLE_ID, mother}:
            return  # covered by the arrival or mother log
    target = target_of(entry)
    lines = []
    name = (getattr(target, "mention", None) or getattr(target, "name", None)
            or (f"`{target.id}`" if target else None))
    if name:
        lines.append(f"**Target:** {name}")
    after, before = dict(iter(entry.after)), dict(iter(entry.before))
    for key in list({**before, **after})[:8]:
        old, new = before.get(key), after.get(key)
        if key == "roles":
            for label, roles in (("Added roles", new), ("Removed roles", old)):
                if roles:
                    lines.append(f"**{label}:** {describe(roles)}")
        else:
            lines.append(f"**{key.replace('_', ' ')}:** "
                         f"{describe(old)[:150]} → {describe(new)[:150]}")
    if entry.reason:
        lines.append(f"**Reason:** {entry.reason}")
    log("actions", "change",
        f"🛠️ {entry.action.name.replace('_', ' ').title()}",
        text="\n".join(lines))


def routine(message):
    """Posts that are logged elsewhere or refresh by themselves."""
    return (not message.guild or message.author.id != client.user.id
            or skip_channel(message.channel.id)
            or message.channel.id in (wager.STICKY_ID, wager.BOARD_ID)
            or any("Wager #" in (e.title or "") or e.title == "📜 Recent Results"
                   or e.footer.text == STICKY_MARK
                   for e in message.embeds))


def newly_said(message):
    """The message's text, or None if it was already logged like this."""
    text = spoken(message)
    seen = wager.db.setdefault("said", {})
    mark = hashlib.md5(text.encode()).hexdigest()
    if seen.get(str(message.id)) == mark:
        return None
    seen[str(message.id)] = mark
    while len(seen) > 200:
        del seen[next(iter(seen))]
    wager.save()
    return text


def log_said(title, style, message):
    text = newly_said(message)
    if text:
        log("posts", style, title,
            {"Channel": f"<#{message.channel.id}>",
             "Message": f"[Jump to message]({message.jump_url})"},
            f"**It says:**\n{text}")


@client.event
async def on_raw_message_edit(payload):
    if payload.guild_id == SERVER_ID and not routine(payload.message):
        log_said("✏️ Bot edited a message", "change", payload.message)


earlier_on_message = getattr(client, "on_message", None)


@client.event
async def on_message(message):
    if not routine(message):
        log_said("💬 Bot posted a message", "post", message)
    await ticket_message(message)
    if earlier_on_message:
        await earlier_on_message(message)


DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
        "Saturday", "Sunday"]


def event_time(day, text, now):
    m = re.fullmatch(r"\s*(\d{1,2})(?::(\d{2}))?\s*([ap]\.?m\.?)?\s*", text.lower())
    if not m:
        return None
    hour, minute, half = int(m[1]), int(m[2] or 0), m[3]
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half[0] == "p" else 0)
    elif not m[2]:
        return None  # "8" alone is unclear
    if hour > 23 or minute > 59:
        return None
    when = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if day == "Tomorrow":
        when += timedelta(days=1)
    elif day in DAYS:
        when += timedelta(days=(DAYS.index(day) - now.weekday()) % 7)
        if when <= now:
            when += timedelta(days=7)
    return when if when > now else None


NIGHT_CHANNEL, NIGHT_ROLE = 1585177786887446579, 1585877259313614928
ANNOUNCE_AT, START_HOUR = (0, 30), 20  # Eastern, 24-hour clock
OPENERS = [
    "Your Jewish mother says go play with your friends. She also packed snacks.",
    "The council of elders has spoken: nobody games alone tonight.",
    "Oy, you've been working all day. Sit. Play. Eat something.",
    "Where there are two gamers, there are three opinions on what to play.",
    "Would it kill you to join for one match? One!"]
LINES = {
    "going": ["is in! Mazel tov. 🎉",
              "is coming, and bringing enough soup for everyone. 🍲",
              "has arrived. Their mother is so proud. 👵",
              "is locked in and already kvetching about lag. 📶",
              "swears it's just one game. Oy. 🕐"],
    "maybe": ["needs to ask their mother. 📞",
              "is weighing it like a rabbinical debate. 📜",
              "might come, if it's not too much trouble. 😮‍💨",
              "will answer your question with another question. 🤷"],
    "no": ["can't make it. Not even a call? 💔",
           "has other plans. We'll just sit here in the dark. 🕯️",
           "is skipping. Their seat at the table stays warm. 🪑",
           "chose sleep. Put on a warm blanket, at least. 🛌"]}
BAR = "✡️ ━━━━━━━ 🕎 ━━━━━━━ ✡️"


def night_card(nid):
    n = wager.db["nights"][nid]
    title = ("✡️ THE GREAT GATHERING OF GAMERS ✡️" if n.get("nightly")
             else f"✡️ GAME NIGHT • {n['game']} ✡️")
    if n.get("test"):
        title = "🧪 TEST • " + title
    how = ("**1.** Pick a game from the menu (that counts you in)\n"
           "**2.** Or tap **I'm in**, **Maybe** or **Can't**"
           if n.get("nightly") else "Tap **I'm in**, **Maybe** or **Can't**")
    body = "**Cancelled. We'll just sit here in the dark.**" if n["off"] else (
        f"{BAR}\n"
        + (f"### {n['opener']}\n" if n.get("opener") else "")
        + f"📅 **<t:{n['time']}:F>**\n⏳ Starts <t:{n['time']}:R>\n\n"
        f"{how}\n{BAR}")
    e = discord.Embed(title=title, description=body,
                      color=0x747F8D if n["off"] else 0x0038B8)
    if client.user:
        guild = client.get_channel(n["channel"])
        icon = getattr(getattr(guild, "guild", None), "icon", None)
        if icon:
            e.set_thumbnail(url=icon.url)
    for key, label in (("going", "✅ At the table"), ("maybe", "🤔 Still debating"),
                       ("no", "❌ Not tonight")):
        text = ""
        for u in n[key]:
            row = f"<@{u}> {n.get('lines', {}).get(str(u), '')}\n"
            if len(text) + len(row) > 1000:
                text += "…"
                break
            text += row
        e.add_field(name=f"{label} ({len(n[key])})",
                    value=text or "*An empty chair. So sad.*", inline=False)
    tally = {}
    for game in n.get("votes", {}).values():
        tally[game] = tally.get(game, 0) + 1
    if tally:
        e.add_field(name="🗳️ The council has voted", inline=False, value="\n".join(
            f"**{g}** {'▰' * min(c, 15)} {c}" for g, c in
            sorted(tally.items(), key=lambda x: -x[1])[:10]))
    e.set_footer(text="🕊️ All are welcome • Going and Maybe get a reminder")
    return e


class Night(discord.ui.View):
    def __init__(self, nid):
        super().__init__(timeout=None)
        self.nid = nid
        for key, label, style, emoji in (
                ("going", "I'm in", discord.ButtonStyle.success, "🎉"),
                ("maybe", "Maybe", discord.ButtonStyle.primary, "🤔"),
                ("no", "Can't", discord.ButtonStyle.secondary, "🛌"),
                ("off", "Cancel event", discord.ButtonStyle.danger, "✖️")):
            b = discord.ui.Button(label=label, style=style, row=0, emoji=emoji,
                                  custom_id=f"n{nid}:{key}")
            b.callback = self.handler(key)
            self.add_item(b)
        if wager.db["nights"][nid].get("nightly"):
            # a menu holds 25 games at most, so there are two
            for row, (part, key) in enumerate(
                    ((NIGHT_GAMES[:25], "game"), (NIGHT_GAMES[25:50], "game2")), 1):
                menu = discord.ui.Select(
                    placeholder=f"🎮 Nu? What do you want to play? ({row} of 2)",
                    row=row, custom_id=f"n{nid}:{key}",
                    options=[discord.SelectOption(label=g) for g in part])
                menu.callback = self.handler("vote")
                self.add_item(menu)

    def handler(self, key):
        async def press(i):
            n = wager.db["nights"][self.nid]
            if n.get("test") and i.user.id not in wager.OWNER_IDS:
                return await i.response.send_message(
                    "This is a test post.", ephemeral=True)
            if key == "off":
                if not (i.user.id == n["host"] or wager.is_admin(i.user)):
                    return await i.response.send_message(
                        "Only the host or an admin can cancel.", ephemeral=True)
                n["off"] = True
            else:
                status = key
                if key == "vote":
                    n.setdefault("votes", {})[str(i.user.id)] = i.data["values"][0]
                    status = "going"
                if i.user.id not in n[status]:
                    for k in ("going", "maybe", "no"):
                        if i.user.id in n[k]:
                            n[k].remove(i.user.id)
                    n[status].append(i.user.id)
                    n.setdefault("lines", {})[str(i.user.id)] = random.choice(
                        LINES[status])
                if status == "no":
                    n.get("votes", {}).pop(str(i.user.id), None)
            wager.save()
            await i.response.edit_message(
                embed=night_card(self.nid), view=None if n["off"] else self)
        return press


async def post_night(channel, ping, test=False):
    start = datetime.now(wager.TZ).replace(
        hour=START_HOUR, minute=0, second=0, microsecond=0)
    if test and start <= datetime.now(wager.TZ):
        start += timedelta(days=1)
    nid = str(time.time_ns())
    wager.db.setdefault("nights", {})[nid] = dict(
        game="Tonight's", time=int(start.timestamp()), host=client.user.id,
        channel=channel.id, going=[], maybe=[], no=[], off=False,
        reminded=False, nightly=True, test=test, opener=random.choice(OPENERS))
    wager.save()
    await channel.send(
        f"✡️ {ping} **Nu? Who's playing tonight?** 🕎",
        embed=night_card(nid), view=Night(nid),
        allowed_mentions=discord.AllowedMentions(everyone=not test, users=True))


async def nightly():
    now = datetime.now(wager.TZ)
    today = now.strftime("%Y-%m-%d")
    late = (now.hour * 60 + now.minute) - (ANNOUNCE_AT[0] * 60 + ANNOUNCE_AT[1])
    if not 0 <= late < 60 or wager.db.get("announced") == today:
        return
    try:
        ch = await client.fetch_channel(NIGHT_CHANNEL)
        await post_night(ch, "@everyone")
        wager.db["announced"] = today
        wager.save()
    except discord.HTTPException as e:
        print("Couldn't post game night:", e)


@tasks.loop(minutes=1)
async def reminders():
    await nightly()
    for n in wager.db.get("nights", {}).values():
        if n["off"] or n["reminded"] or time.time() < n["time"] - 900:
            continue
        n["reminded"] = True
        wager.save()
        people = (n["going"] + n["maybe"])[:80]
        if not people or time.time() > n["time"] + 3600:
            continue
        try:
            ch = await client.fetch_channel(n["channel"])
            await ch.send(f"⏰ **{n['game']}** game night starts <t:{n['time']}:R>! "
                          + " ".join(f"<@{u}>" for u in people))
        except discord.HTTPException as e:
            print("Couldn't send a game night reminder:", e)


@reminders.before_loop
async def before_reminders():
    await client.wait_until_ready()


async def night_suggestions(interaction, current):
    """Suggestions only: any other name can still be typed."""
    return [app_commands.Choice(name=g, value=g) for g in NIGHT_GAMES
            if current.lower() in g.lower()][:25]


@tree.command(description="Plan a game night", guild=server)
@app_commands.describe(game="Game or activity, e.g. Rocket League or movie night",
             time_et="Eastern time, e.g. 8pm or 8:30 pm")
@app_commands.choices(day=[app_commands.Choice(name=d, value=d)
                 for d in ["Today", "Tomorrow"] + DAYS])
@admin_only
@app_commands.autocomplete(game=night_suggestions)
async def gamenight(i: discord.Interaction, game: app_commands.Range[str, 1, 80],
                    day: app_commands.Choice[str], time_et: str):
    when = event_time(day.value, time_et, datetime.now(wager.TZ))
    if not when:
        return await reply(i, "Use a future time like 8pm or 8:30 pm.")
    nid = str(i.id)
    wager.db.setdefault("nights", {})[nid] = dict(
        game=game, time=int(when.timestamp()), host=i.user.id,
        channel=i.channel_id, going=[i.user.id], maybe=[], no=[],
        off=False, reminded=False)
    wager.save()
    await i.response.send_message(
        "✡️ @everyone **Nu? Who's playing tonight?** 🕎",
        embed=night_card(nid), view=Night(nid),
        allowed_mentions=discord.AllowedMentions(everyone=True))


@tree.command(description="Preview the nightly post", guild=server)
@app_commands.default_permissions(administrator=True)
async def gamenight_test(i: discord.Interaction):
    if i.user.id not in wager.OWNER_IDS:
        return await reply(i, "This command is private.")
    await i.response.defer(ephemeral=True)
    try:
        room = await test_channel(i.guild)
        await post_night(room, i.user.mention, test=True)
    except discord.HTTPException as e:
        return await i.followup.send(f"Couldn't post it: {e}")
    await i.followup.send(f"Test posted in {room.mention}.")


def keep_running(loop):
    async def revive(error):
        print(f"The {loop.coro.__name__} job hit an error and will retry "
              f"in a minute: {error!r}")
        asyncio.get_running_loop().call_later(
            60, lambda: loop.is_running() or loop.start())

    loop.error(revive)


for job in (mother_loop, reminders, flush_logs, idle_tickets, weekly_recap,
            homey_stickies, community.status_loop, community.flush_activity,
            wager.board_loop, wager.ping_loop, poll.poll_loop,
            vibecode.fast_loop, vibecode.slow_loop):
    keep_running(job)

organize_commands()
install_server_logs()  # last, so it adds to the handlers above
protection.install()
partners.install()
poll.install()
vibecode.install()

try:
    client.run(TOKEN)
except discord.PrivilegedIntentsRequired:
    attempt = int(os.environ.get("INTENT_TRY", "0")) + 1
    if attempt > 3:
        raise
    print("Turn on Message Content Intent and Presence Intent in the Developer "
          "Portal. Retrying without one of them.")
    os.environ["INTENT_TRY"] = str(attempt)
    sys.stdout.flush()
    os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])
