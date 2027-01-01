"""Server features: role list, verification, rules, welcome and goodbye,
pop-up rooms, command list and server logs."""
import asyncio
import json
import os
import random
import re
import sys
import time
from collections import deque
from datetime import datetime

import io
import discord
from discord import app_commands
from discord.ext import tasks

import wager
from changes import NOTES

TOKEN = os.environ["DISCORD_TOKEN"]  # set on the host, never typed here
SERVER_ID = 1585171516297969746  # your server's ID
DATA_FILE = "roles.json"


def read_json(path):
    """Read the file, or its backup if the file is damaged."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        if not os.path.exists(path + ".bak"):
            raise
        print(f"Couldn't read {path}, so the backup was loaded.")
        with open(path + ".bak", encoding="utf-8") as f:
            return json.load(f)


def load():
    if os.path.exists(DATA_FILE) or os.path.exists(DATA_FILE + ".bak"):
        return read_json(DATA_FILE)
    categories = {
        "👑 The Knesset": [],
        "🛡️ The Sanhedrin": [],
        "🫓 The Mishpacha": [],
        "💎 Jerusalem of Gold": [],
        "🐐 The Scapegoats": [],
    }
    return {"categories": categories, "channel": None, "message": None}


def save():
    # write a new file, keep the old one as a backup, then swap
    with open(DATA_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    if os.path.exists(DATA_FILE):
        os.replace(DATA_FILE, DATA_FILE + ".bak")
    os.replace(DATA_FILE + ".tmp", DATA_FILE)


data = load()


server = discord.Object(id=SERVER_ID)


WELCOME_CHANNEL_ID = 1585866288646070335
CHECK_OUT_ID = 1585906464977981530


intents = discord.Intents.default()


intents.members = True


# reading message text is needed for the server logs
# Two switches in the Developer Portal. INTENT_TRY steps through the combinations
# so the bot still starts if one is off (see the end of main.py).
INTENT_TRY = int(os.environ.get("INTENT_TRY", "0"))
intents.presences = INTENT_TRY in (0, 2)  # what people are playing
intents.message_content = INTENT_TRY in (0, 1)
client = discord.Client(intents=intents, max_messages=5000)


tree = app_commands.CommandTree(client)


LINE = "✦━━━━━━━━━━━━━━━━━━✦"
ISRAEL_BLUE = 0x0038B8


def build_embed():
    embed = discord.Embed(
        title="✡️  THE SCROLL OF ROLES  ✡️",
        description=f"{LINE}\n*🕊️ Shalom! Behold the ranks of our people 🕊️*\n{LINE}",
        color=ISRAEL_BLUE,
        timestamp=discord.utils.utcnow(),
    )
    holder, role_id = wager.db.get("mother_id"), wager.db.get("mother_role")
    if holder and role_id:
        day = wager.db.get("mother_day", "")
        duty = MOTHER_DUTIES[sum(map(ord, day)) % len(MOTHER_DUTIES)]
        crown = (f"<@&{role_id}>\n👑 <@{holder}>\n"
                 f"*Today's sacred duty: {duty}*")
    else:
        crown = "*The apron hangs empty. Everyone is eating cereal for dinner.*"
    embed.add_field(name="━ 🍲 Her Royal Kvetchness ━", value=f">>> {crown}",
                    inline=False)
    skipped = 0
    for name, ids in data["categories"].items():
        for start in range(0, max(len(ids), 1), 38):
            part = ids[start:start + 38]
            roles = "\n".join(f"✦<@&{i}>" for i in part) or "*Awaiting its first role…*"
            title = f"━ {name} ━" if not start else f"━ {name} (cont.) ━"
            if len(embed.fields) >= 25 or len(embed) + len(title) + len(roles) > 5700:
                skipped += len(part)
                continue
            embed.add_field(name=title, value=f">>> {roles}", inline=False)
    if skipped:
        embed.description += f"\n*{skipped} more roles didn't fit.*"
    total = sum(len(ids) for ids in data["categories"].values())
    embed.set_footer(text=f"🫒 {total} roles listed • Last updated")
    guild = client.get_guild(SERVER_ID)
    if guild and guild.icon:
        embed.set_thumbnail(url=guild.icon.url)
    if data.get("banner") and os.path.exists(data["banner"]):
        embed.set_image(url=f"attachment://{data['banner']}")
    return embed


def banner_files():
    name = data.get("banner")
    if name and os.path.exists(name):
        return [discord.File(name, filename=name)]
    return []


async def refresh():
    if not data["message"]:
        return
    try:
        channel = (client.get_channel(data["channel"])
                   or await client.fetch_channel(data["channel"]))
        await channel.get_partial_message(data["message"]).edit(embed=build_embed(), attachments=banner_files())
    except discord.NotFound:
        data["message"] = None
        save()
    except discord.Forbidden:
        print("Can't access the list's channel. Check the bot's permissions.")


async def category_choices(interaction: discord.Interaction, current: str):
    return [
        app_commands.Choice(name=c, value=c)
        for c in data["categories"]
        if current.lower() in c.lower()
    ][:25]


def admin_only(command):
    command = app_commands.checks.has_permissions(administrator=True)(command)
    return app_commands.default_permissions(administrator=True)(command)


async def reply(interaction, text):
    await interaction.response.send_message(text, ephemeral=True)


ROLE_CHANNEL_ID = 1585267341036486746
UNSORTED = "📦 Unsorted"
PARTNERS = "🤝 The Partners"
NEVER_LISTED = {1587831268966400172}  # left off even though it has admin
BEFORE_VANITY = {1585598577491578991: "Homies", 1585565628440256575: "Scapegoats",
                 1585566023124263012: "Scapegoats",
                 1585561186856996896: "Scapegoats"}
KNESSET_IDS = (1585171770036453456, 1585859182110973982)  # these two only
TICKET_SUPPORT_ID = 1586951547999359077  # never listed


role_lock = asyncio.Lock()


HIDE_WORDS = re.compile(
    r"pronoun|\b(he|she|they|it|any)\s*/\s*(him|her|them|its|they|any)\b|verif|"
    r"\b(cs ?2|cs:?go|counter.?strike|siege|r6|rainbow six|pubg|bodycam|cod|"
    r"warzone|mw4|call of duty|roblox|apex|rocket league|fortnite|valorant|"
    r"minecraft|rust|gta|overwatch)\b", re.IGNORECASE)


HIDE_NAMES = {"wager", "wager blacklist", "member", "rob run", "dbd", "14-17",
              "18+", "new role", "."}


HIDE_PATTERNS = re.compile(
    r"wager|blacklist|^members?$|\bmuted?\b|\bpings?\b|notif|"  # access and pings
    r"^\s*\d{1,2}\s*(-\s*\d{1,2}|\+)\s*$|"                    # ages
    r"^new role|^[\s.\-_,'`|~\u200b\u2800\u3164]*$|"                                        # placeholders
    r"\b(dbd|dead by daylight|rob run|valheim|palworld|tarkov|destiny|"
    r"league of legends|marvel rivals|the finals|delta force|battlefield|"
    r"helldivers|phasmophobia|lethal company)\b", re.IGNORECASE)


def mother_role_ids():
    return {wager.db.get("mother_role")}


def behind_the_scenes(role):
    """Roles that must not show on the list, above all the softban copy."""
    if role.id == wager.db.get("softban_role") or role.name == AURA_KEY_NAME:
        return True
    real = role.guild.get_role(MEMBER_ROLE_ID)
    return bool(real and role.name == f"{real.name}."[:100])


def staff_word(role):
    p = role.permissions
    if role.id in KNESSET_IDS:
        return "Knesset"
    if any((p.administrator, p.kick_members, p.ban_members, p.manage_messages, p.manage_roles,
            p.manage_channels, p.moderate_members)):
        return "Sanhedrin"


def listable(role):
    """Never bot roles. Every other admin or partner role shows."""
    if (role.is_default() or role.managed or role.id == BOT_ROLE_ID
            or role.id in NEVER_LISTED
            or role.id == TICKET_SUPPORT_ID
            or (role.members and all(m.bot for m in role.members))):
        return False
    if role.id in KNESSET_IDS:
        return True
    if (role.permissions.administrator
            or role.id in wager.db.get("partners", {}).values()):
        return True
    if behind_the_scenes(role):
        return False
    if (role.id == VERIFY_ROLE_ID or role.id in mother_role_ids()
            or role.name == MOTHER_ROLE or role.name in MOTHER_NAMES
            or role.name.strip().lower() in HIDE_NAMES
            or HIDE_WORDS.search(role.name)
            or HIDE_PATTERNS.search(role.name)):
        return False
    return True


def sync_roles(guild):
    categories = data["categories"]
    hidden = set(data.setdefault("hidden", []))
    valid = {r.id: r for r in guild.roles if listable(r)}
    for name in categories:
        categories[name] = [i for i in categories[name] if i in valid]
    # the Knesset is exactly KNESSET_IDS; other admin roles are Sanhedrin
    top = next((n for n in categories if "Knesset" in n), None)
    staff = next((n for n in categories if "Sanhedrin" in n), None)
    if top and staff:
        for role_id, role in valid.items():
            if role_id in KNESSET_IDS:
                home = top
            elif role.permissions.administrator or role_id in categories[top]:
                home = staff
            else:
                continue
            if role_id not in categories[home]:
                for ids in categories.values():
                    if role_id in ids:
                        ids.remove(role_id)
                categories[home].append(role_id)
    # partner roles get a category of their own, under the staff ones
    partners = {i for i in wager.db.get("partners", {}).values()
                if i in valid and not valid[i].permissions.administrator}
    for ids in categories.values():
        ids[:] = [i for i in ids if i not in partners]
    categories.pop(PARTNERS, None)
    if partners:
        order = list(categories.items())
        staff = [n for n, (name, _) in enumerate(order)
                 if "Knesset" in name or "Sanhedrin" in name]
        order.insert(max(staff, default=-1) + 1, (PARTNERS, list(partners)))
        categories.clear()
        categories.update(order)
    # undo the short-lived Vanity section, putting each role back where it was
    for role_id in categories.pop("✨ Vanity", []):
        home = next((n for n in categories
                     if BEFORE_VANITY.get(role_id, UNSORTED) in n), UNSORTED)
        categories.setdefault(home, []).append(role_id)
    # the personal role belongs in Jerusalem of Gold
    mine = wager.db.get("personal_role")
    gold = next((n for n in categories if "Jerusalem of Gold" in n), None)
    if gold and mine in valid and mine not in categories[gold]:
        for ids in categories.values():
            if mine in ids:
                ids.remove(mine)
        categories[gold].append(mine)
    # auto sort: staff roles leave Unsorted, and every category goes by rank
    for role_id in list(categories.get(UNSORTED, [])):
        word = staff_word(valid[role_id])
        name = next((n for n in categories if word and word in n), None)
        if name:
            categories[UNSORTED].remove(role_id)
            categories[name].append(role_id)
    placed = {i for ids in categories.values() for i in ids}
    for role_id, role in valid.items():
        if role_id not in placed and role_id not in hidden:
            word = staff_word(role)
            name = next((n for n in categories if word and word in n), UNSORTED)
            categories.setdefault(name, []).append(role_id)
    for ids in categories.values():
        ids.sort(key=lambda i: valid[i].position, reverse=True)
    if not categories.get(UNSORTED, True):
        del categories[UNSORTED]


async def update_role_list():
    """Sync the roles and keep one list message in the role channel."""
    guild = client.get_guild(SERVER_ID)
    async with role_lock:
        sync_roles(guild)
        save()
        try:
            await update_guide()
        except discord.HTTPException as e:
            print("Couldn't update the command list:", e)
        try:
            await update_all_commands()
        except discord.HTTPException as e:
            print("Couldn't update the all-commands list:", e)
        try:
            channel = await client.fetch_channel(ROLE_CHANNEL_ID)
            if data["message"] and data["channel"] == ROLE_CHANNEL_ID:
                try:
                    await channel.get_partial_message(data["message"]).edit(
                        embed=build_embed(), attachments=banner_files())
                    return
                except discord.NotFound:
                    pass
            message = await channel.send(embed=build_embed(), files=banner_files())
            data["channel"], data["message"] = channel.id, message.id
            save()
        except discord.HTTPException as e:
            print("Couldn't update the role list:", e)


list_wanted = False
list_task = None
LIST_QUIET = 3   # seconds; one role change can set off dozens of events


async def refresh_after_burst():
    global list_wanted
    while list_wanted:
        await asyncio.sleep(LIST_QUIET)
        list_wanted = False
        await update_role_list()


def queue_role_list():
    """One update for a whole burst, so Discord doesn't rate limit us."""
    global list_wanted, list_task
    list_wanted = True
    if list_task is None or list_task.done():
        list_task = asyncio.create_task(refresh_after_burst())


@client.event
async def on_guild_role_create(role):
    if role.guild.id == SERVER_ID:
        queue_role_list()


@client.event
async def on_guild_role_delete(role):
    if role.guild.id == SERVER_ID:
        queue_role_list()


@client.event
async def on_guild_role_update(before, after):
    if after.guild.id != SERVER_ID:
        return
    if (before.position != after.position or before.managed != after.managed
            or before.permissions != after.permissions
            or before.name != after.name):
        queue_role_list()


class RolePicker(discord.ui.View):
    def __init__(self, category, adding):
        super().__init__(timeout=180)
        self.category, self.adding = category, adding
        self.select = discord.ui.RoleSelect(
            placeholder="Pick up to 25 roles", max_values=25)
        self.select.callback = self.chosen
        self.add_item(self.select)

    async def chosen(self, interaction: discord.Interaction):
        categories = data["categories"]
        name = self.category
        roles = self.select.values
        hidden = set(data.setdefault("hidden", []))
        if self.adding:
            if name not in categories and len(categories) >= 25:
                return await reply(interaction, "Limit of 25 categories reached.")
            picked = [r.id for r in roles if listable(r)]
            for other in categories:
                categories[other] = [i for i in categories[other] if i not in picked]
            categories.setdefault(name, []).extend(picked)
            hidden -= set(picked)
            text = f"Moved {len(picked)} role(s) to {name}. Bot roles are skipped."
        else:
            if name not in categories:
                return await reply(interaction, "No category by that name.")
            picked = [r.id for r in roles if r.id in categories[name]]
            categories[name] = [i for i in categories[name] if i not in picked]
            hidden |= set(picked)
            text = f"Hid {len(picked)} role(s) from the list."
        data["hidden"] = list(hidden)
        save()
        await interaction.response.edit_message(content=text, view=None)
        await refresh()


@tree.command(name="role_add", description="Add roles to a category", guild=server)
@app_commands.autocomplete(category=category_choices)
@admin_only
async def addrole(interaction: discord.Interaction,
                  category: app_commands.Range[str, 1, 100]):
    await interaction.response.send_message(
        f"Roles to add to {category}:",
        view=RolePicker(category, True), ephemeral=True)


@tree.command(name="role_remove", description="Remove roles from a category", guild=server)
@app_commands.autocomplete(category=category_choices)
@admin_only
async def removerole(interaction: discord.Interaction, category: str):
    if category not in data["categories"]:
        return await reply(interaction, "No category by that name.")
    await interaction.response.send_message(
        f"Roles to remove from {category}:",
        view=RolePicker(category, False), ephemeral=True)


@tree.command(name="role_addcategory", description="Create an empty category", guild=server)
@admin_only
async def addcategory(interaction: discord.Interaction,
                      category: app_commands.Range[str, 1, 100]):
    categories = data["categories"]
    if category in categories:
        return await reply(interaction, "That category already exists.")
    if len(categories) >= 25:
        return await reply(interaction, "Limit of 25 categories reached.")
    categories[category] = []
    if len(build_embed()) > 6000:
        del categories[category]
        return await reply(interaction, "The embed is full.")
    save()
    await reply(interaction, f"Created {category}.")
    await refresh()


@tree.command(name="role_removecategory", description="Delete a category", guild=server)
@app_commands.autocomplete(category=category_choices)
@admin_only
async def removecategory(interaction: discord.Interaction, category: str):
    if data["categories"].pop(category, None) is None:
        return await reply(interaction, "No category by that name.")
    save()
    await reply(interaction, f"Deleted {category}.")
    await refresh()


@tree.command(name="role_renamecategory", description="Rename a category in place", guild=server)
@app_commands.autocomplete(category=category_choices)
@admin_only
async def renamecategory(interaction: discord.Interaction, category: str,
                         new_name: app_commands.Range[str, 1, 100]):
    old = data["categories"]
    if category not in old:
        return await reply(interaction, "No category by that name.")
    if new_name in old:
        return await reply(interaction, "That name is already used.")
    data["categories"] = {
        (new_name if name == category else name): ids
        for name, ids in old.items()
    }
    if len(build_embed()) > 6000:
        data["categories"] = old
        return await reply(interaction, "The embed is full.")
    save()
    await reply(interaction, f"Renamed to {new_name}.")
    await refresh()


@tree.command(name="role_movecategory", description="Move a category to a position", guild=server)
@app_commands.autocomplete(category=category_choices)
@admin_only
async def movecategory(interaction: discord.Interaction, category: str,
                       position: app_commands.Range[int, 1, 25]):
    items = list(data["categories"].items())
    names = [name for name, _ in items]
    if category not in names:
        return await reply(interaction, "No category by that name.")
    item = items.pop(names.index(category))
    items.insert(position - 1, item)
    data["categories"] = dict(items)
    save()
    await reply(interaction, f"Moved {category}.")
    await refresh()


@tree.command(name="role_banner", description="Set the big image on the role list", guild=server)
@admin_only
async def setbanner(interaction: discord.Interaction, image: discord.Attachment):
    types = {"image/png": "png", "image/jpeg": "jpg",
             "image/gif": "gif", "image/webp": "webp"}
    kind = (image.content_type or "").split(";")[0]
    if kind not in types or image.size > 8_000_000:
        return await reply(interaction, "Use a PNG, JPG, GIF or WEBP under 8 MB.")
    await interaction.response.defer(ephemeral=True, thinking=True)
    name = f"banner.{types[kind]}"
    await image.save(name)
    data["banner"] = name
    save()
    await refresh()
    await interaction.followup.send("Banner saved.", ephemeral=True)


@tree.command(name="role_removebanner", description="Remove the banner image", guild=server)
@admin_only
async def removebanner(interaction: discord.Interaction):
    data["banner"] = None
    save()
    await reply(interaction, "Banner removed.")
    await refresh()


@tree.error
async def on_error(interaction: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        return await reply(interaction, "Only administrators can do that.")
    print("A command failed:", repr(getattr(error, "original", error)))
    text = "Something went wrong with that. Please tell an admin."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await reply(interaction, text)
    except discord.HTTPException:
        pass


# ---- the private test room ----------------------------------------------------

TEST_ROOM = "🧪・test-room"
test_room_lock = asyncio.Lock()


async def test_channel(guild):
    """Where every /test command posts. Hidden from everyone but the owner
    (Discord always lets admins see every channel)."""
    async with test_room_lock:
        channel = (guild.get_channel(wager.db.get("test_room", 0))
                   or discord.utils.get(guild.text_channels, name=TEST_ROOM))
        if not channel:
            me = (guild.get_member(UNLOGGED_OWNER)
                  or discord.Object(UNLOGGED_OWNER, type=discord.Member))
            channel = await guild.create_text_channel(TEST_ROOM, overwrites={
                guild.default_role: discord.PermissionOverwrite(view_channel=False),
                me: discord.PermissionOverwrite(view_channel=True,
                                                send_messages=True),
                guild.me: discord.PermissionOverwrite(
                    view_channel=True, send_messages=True,
                    read_message_history=True)})
        wager.db["test_room"] = channel.id
        wager.save()
        return channel


wager.test_room = test_channel


async def setup_test_room():
    await test_channel(client.get_guild(SERVER_ID))


@tree.command(description="Test the welcome message", guild=server)
@admin_only
async def welcome_test(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    room = await test_channel(interaction.guild)
    sent = await send_welcome(interaction.user, room)
    await interaction.followup.send(
        f"Test sent. Check {room.mention}." if sent else
        "Couldn't send it. Check the bot's permissions in the test room.",
        ephemeral=True)


raid_removed = set()  # filled by protection.py: no goodbyes for raiders


@client.event
async def on_member_join(member):
    if member.guild.id != SERVER_ID or member.id in raid_removed:
        return
    if member.bot:
        await give_bot_role(member)
        return
    if wager.db.get("gate", {}).get(str(member.id), {}).pop("pending", None):
        wager.save()  # they left while waiting; start over
    role = member.guild.get_role(VERIFY_ROLE_ID)
    try:
        await member.add_roles(role, reason="Awaiting verification")
        await log_member(member, "📥 Joined and got the verify role", new=True)
    except (discord.HTTPException, AttributeError) as e:
        print("Couldn't give the verify role:", e)
        await log_member(member, "⚠️ Joined, verify role failed", new=True)


async def give_bot_role(member):
    role = member.guild.get_role(BOT_ROLE_ID)
    if not role:
        return
    try:
        await member.add_roles(role, reason="Bots are listed together")
    except discord.HTTPException as e:
        # An unapproved bot may already have been kicked.
        print("Couldn't give the bot role:", e)


async def send_welcome(member, channel=None):
    channel = channel or (member.guild.get_channel(WELCOME_CHANNEL_ID)
                          if WELCOME_CHANNEL_ID else member.guild.system_channel)
    if not channel:
        print("Welcome channel not found.")
        return False
    info = wager.db.get("info_channel", CHECK_OUT_ID)
    tickets = wager.db.get("support_channels", {})
    lines = [f"Shalom, {member.mention}! Sit, sit. Have you eaten?",
             "", f"⚔️ **Want to wager?** Start in <#{info}>"]
    if tickets.get("general"):
        lines.append(f"🎫 **Need help?** Open a ticket in <#{tickets['general']}>")
    embed = discord.Embed(title="✡️  Welcome to the Family  ✡️",
                          description="\n".join(lines), color=0x0038B8)
    embed.set_thumbnail(url=member.display_avatar.url)
    if member.guild.icon:
        embed.set_author(name=member.guild.name, icon_url=member.guild.icon.url)
    files = banner_files()
    if files:
        embed.set_image(url=f"attachment://{data['banner']}")
    try:
        await channel.send(f"✡️ **Welcome** {member.mention}! 🕊️",
                           embed=embed, files=files)
        return True
    except discord.HTTPException as e:
        print("Couldn't send the welcome message:", e)
        return False


VERIFY_ROLE_ID = 1585876584659947620
MEMBER_ROLE_ID = 1585877259313614928
VERIFY_CHANNEL_ID = 1585874404120858624
EXTRA_ROLE_ID = 1585896473793663090


# The gate: agree to the rules, pick the right emoji, and accounts newer than a
# week wait for Head of State or an owner to let them in.
PUZZLE = {"bagel": "🥯", "apple": "🍎", "dog": "🐶", "car": "🚗",
          "moon": "🌙", "key": "🔑", "fish": "🐟", "star": "⭐",
          "hat": "🎩", "tree": "🌳", "cake": "🎂", "ball": "⚽"}
MAX_WRONG, LOCKOUT_SECONDS, NEW_ACCOUNT_DAYS = 3, 600, 7
APPROVALS = "🛂・approvals"


def gate_record(user_id):
    return wager.db.setdefault("gate", {}).setdefault(
        str(user_id), {"wrong": 0, "strikes": 0, "until": 0})


def needs_verifying(member):
    return any(r.id == VERIFY_ROLE_ID for r in member.roles)


def gate_problem(member):
    """Why this person can't try right now, if they can't."""
    record = gate_record(member.id)
    if not needs_verifying(member):
        return "You don't need to verify."
    if record.get("pending"):
        return "You've passed. An admin still has to approve your new account."
    if record["until"] > time.time():
        return f"Too many wrong answers. Try again <t:{int(record['until'])}:R>."


async def let_in(member):
    """Swap the verify role for the member roles and say hello."""
    guild = member.guild
    try:
        await member.add_roles(guild.get_role(MEMBER_ROLE_ID),
                               guild.get_role(EXTRA_ROLE_ID))
        await member.remove_roles(guild.get_role(VERIFY_ROLE_ID))
    except (discord.HTTPException, AttributeError) as e:
        print("Verification failed:", e)
        await log_member(member, "⚠️ Passed, but roles failed")
        return False
    wager.db.setdefault("gate", {}).pop(str(member.id), None)
    wager.save()
    await log_member(member, f"✅ Verified, got <@&{MEMBER_ROLE_ID}> and "
                     f"<@&{EXTRA_ROLE_ID}>", status="verified")
    if wager.db["arrivals"][str(member.id)].get("test"):
        await log_member(member, "🧪 Test only, no welcome message sent")
    elif await send_welcome(member):
        await log_member(member, f"👋 Welcomed in <#{WELCOME_CHANNEL_ID}>")
    return True


async def approvals_channel(guild):
    cid = wager.db.get("approvals")
    if cid:
        try:
            return await guild.fetch_channel(cid)
        except discord.NotFound:
            pass
    channel = await guild.create_text_channel(
        APPROVALS, category=guild.get_channel(CAT_ADMIN),
        overwrites=admin_only_overwrites(guild))
    wager.db["approvals"] = channel.id
    wager.save()
    return channel


class GateButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"gate:(?P<act>ok|no):(?P<uid>[0-9]+)"):
    """Approve or kick a new account. Still works after a restart."""

    def __init__(self, act, uid):
        self.act, self.uid = act, uid
        super().__init__(discord.ui.Button(
            label="Approve" if act == "ok" else "Kick",
            style=(discord.ButtonStyle.success if act == "ok"
                   else discord.ButtonStyle.danger),
            custom_id=f"gate:{act}:{uid}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        return cls(match["act"], int(match["uid"]))

    async def callback(self, interaction: discord.Interaction):
        user, guild = interaction.user, interaction.guild
        if not (user.id in wager.OWNER_IDS or user.id == guild.owner_id
                or any(r.id == TOP_ROLE_ID for r in user.roles)):
            return await reply(interaction, "Only Head of State can do this.")
        await interaction.response.defer()
        try:
            member = (guild.get_member(self.uid)
                      or await guild.fetch_member(self.uid))
        except discord.NotFound:
            member = None
        if not member:
            result = "They already left."
        elif not needs_verifying(member):
            result = "Already handled."
        elif self.act == "ok":
            result = (f"✅ Approved by {user.mention}." if await let_in(member)
                      else "⚠️ I couldn't change their roles.")
            if result.startswith("⚠️"):
                return await interaction.followup.send(result, ephemeral=True)
        else:
            try:
                await member.kick(reason=f"Not approved by {user}")
                result = f"👢 Kicked by {user.mention}."
            except discord.HTTPException:
                return await interaction.followup.send(
                    "I couldn't kick them.", ephemeral=True)
        wager.db.setdefault("gate", {}).pop(str(self.uid), None)
        wager.save()
        await interaction.message.edit(
            content=f"<@{self.uid}>: {result}", view=None,
            allowed_mentions=discord.AllowedMentions.none())


async def ask_approval(member):
    try:
        channel = await approvals_channel(member.guild)
        view = discord.ui.View(timeout=None)
        view.add_item(GateButton("ok", member.id))
        view.add_item(GateButton("no", member.id))
        born = int(member.created_at.timestamp())
        await channel.send(
            f"<@&{TOP_ROLE_ID}> {member.mention} (`{member.id}`) passed the "
            f"gate, but their account was made <t:{born}:R>. Let them in?",
            view=view,
            allowed_mentions=discord.AllowedMentions(
                roles=[discord.Object(TOP_ROLE_ID)], users=False,
                everyone=False))
    except discord.HTTPException as e:
        print("Couldn't ask for approval:", e)
        return False
    gate_record(member.id)["pending"] = True
    wager.save()
    await log_member(member, "🛂 New account, waiting for approval")
    return True


async def passed(interaction):
    member = interaction.user
    record = wager.db.get("arrivals", {}).get(str(member.id), {})
    age = discord.utils.utcnow() - member.created_at
    if age.days < NEW_ACCOUNT_DAYS and not record.get("test"):
        text = ("You passed. Your account is new, so an admin has to approve "
                "you. Sit tight."
                if await ask_approval(member)
                else "Something went wrong. Please tell an admin.")
    else:
        text = ("Verified. Welcome in!" if await let_in(member)
                else "I couldn't update your roles. Please tell an admin.")
    await interaction.edit_original_response(content=text, embed=None,
                                             view=None)


async def failed(interaction):
    member = interaction.user
    record = gate_record(member.id)
    record["wrong"] += 1
    await log_member(member, "❌ Answered wrong")
    if record["wrong"] < MAX_WRONG:
        text = (f"Not that one. {MAX_WRONG - record['wrong']} left. Press "
                "Verify to try again.")
    else:
        record["wrong"] = 0
        record["strikes"] += 1
        record["until"] = time.time() + LOCKOUT_SECONDS
        text = (f"Too many wrong answers. Try again "
                f"<t:{int(record['until'])}:R>.")
        test = wager.db["arrivals"][str(member.id)].get("test")
        if record["strikes"] > 1 and not test:
            try:
                await member.kick(reason="Failed verification repeatedly")
                wager.db["gate"].pop(str(member.id), None)
                text = "Too many wrong answers. You were removed."
                await log_member(member, "👢 Kicked for failing twice over",
                                 status="gone")
            except discord.HTTPException as e:
                print("Couldn't kick after failed verification:", e)
    wager.save()
    await interaction.edit_original_response(content=text, embed=None,
                                             view=None)


class Puzzle(discord.ui.View):
    def __init__(self, owner_id):
        super().__init__(timeout=300)
        self.owner_id, self.done = owner_id, False
        names = random.sample(list(PUZZLE), 6)
        self.target = random.choice(names)
        for name in names:
            button = discord.ui.Button(emoji=PUZZLE[name],
                                       style=discord.ButtonStyle.secondary)
            button.callback = self.pick(name)
            self.add_item(button)

    def pick(self, name):
        async def chosen(interaction):
            if self.done or interaction.user.id != self.owner_id:
                return await interaction.response.defer()
            self.done = True
            problem = gate_problem(interaction.user)
            if problem:
                return await interaction.response.edit_message(
                    content=problem, view=None)
            await interaction.response.defer()
            await (passed if name == self.target else failed)(interaction)
        return chosen


class AgreeRules(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=600)

    @discord.ui.button(label="I've read the rules and agree", emoji="✅",
                       style=discord.ButtonStyle.success)
    async def agree(self, interaction: discord.Interaction,
                    button: discord.ui.Button):
        problem = gate_problem(interaction.user)
        if problem:
            return await interaction.response.edit_message(
                content=problem, embed=None, view=None)
        puzzle = Puzzle(interaction.user.id)
        await interaction.response.edit_message(
            content=f"Press the **{puzzle.target}**.", embed=None, view=puzzle)


def gate_rules():
    return discord.Embed(
        title="📜 Read the rules first", color=ISRAEL_BLUE,
        description="\n\n".join(f"**{n}. {title}**\n{text}" for n, (title, text)
                                in enumerate(RULES, 1)))


class Verify(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Verify", emoji="✡️", custom_id="verify:go",
                       style=discord.ButtonStyle.success)
    async def go(self, interaction: discord.Interaction, button: discord.ui.Button):
        problem = gate_problem(interaction.user)
        if problem:
            return await reply(interaction, problem)
        await interaction.response.send_message(
            embed=gate_rules(), view=AgreeRules(), ephemeral=True)
        record = wager.db.get("arrivals", {}).get(str(interaction.user.id), {})
        await log_member(interaction.user, "🖱️ Pressed Verify",
                         new=record.get("status") != "waiting")


async def mute_verify_channel(channel):
    """People verifying only press the button. They never need to type."""
    for role in (channel.guild.default_role,
                 channel.guild.get_role(VERIFY_ROLE_ID)):
        if not role:
            continue
        rule = channel.overwrites_for(role)
        wanted = discord.PermissionOverwrite.from_pair(*rule.pair())
        wanted.update(send_messages=False, send_messages_in_threads=False,
                      create_public_threads=False, create_private_threads=False,
                      add_reactions=False)
        if wanted == rule:
            continue
        try:
            await channel.set_permissions(role, overwrite=wanted)
        except discord.HTTPException as e:
            print("Couldn't stop typing in the verify channel:", e)


async def ensure_verify_post():
    """Keep exactly one verification message in the verify channel."""
    try:
        channel = await client.fetch_channel(VERIFY_CHANNEL_ID)
        await mute_verify_channel(channel)
        embed = discord.Embed(
            title="✡️ The Gate ✡️",
            description="Before you come in, your Jewish mother needs to know "
                        "you're real.\nPress **Verify**, agree to the rules and "
                        "pick the right emoji.",
            color=0x0038B8)
        old = wager.db.get("verify_msg")
        if old:
            try:
                await channel.get_partial_message(old).edit(
                    embed=embed, view=Verify())
                return
            except discord.NotFound:
                pass
        wager.db["verify_msg"] = (await channel.send(
            embed=embed, view=Verify())).id
        wager.save()
    except discord.HTTPException as e:
        print("Couldn't post the verification message:", e)


@tree.command(description="Put yourself through verification", guild=server)
@admin_only
async def verify_test(interaction: discord.Interaction):
    member, guild = interaction.user, interaction.guild
    await interaction.response.defer(ephemeral=True)
    try:
        await member.add_roles(guild.get_role(VERIFY_ROLE_ID))
        await member.remove_roles(guild.get_role(MEMBER_ROLE_ID),
                                  guild.get_role(EXTRA_ROLE_ID))
    except (discord.HTTPException, AttributeError) as e:
        print("Verify test failed:", e)
        return await interaction.followup.send(
            "I couldn't change your roles. Check my role is above them.",
            ephemeral=True)
    await log_member(member, "🧪 Started with /test verify", new=True, test=True)
    room = await test_channel(guild)
    await room.send("🧪 Press Verify to try it.", view=Verify())
    await interaction.followup.send(
        f"Ready. Press Verify in {room.mention}.", ephemeral=True)


@tree.command(description="Give current members the member and wager roles",
              guild=server)
@admin_only
async def verify_existing(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    member_role = interaction.guild.get_role(MEMBER_ROLE_ID)
    wager_role = discord.utils.get(interaction.guild.roles, name=wager.WAGER_ROLE)
    added = {"member": 0, "wager": 0}
    failed = 0
    for member in interaction.guild.members:
        if member.bot or any(r.id == VERIFY_ROLE_ID for r in member.roles):
            continue  # bots, and people who haven't verified yet
        wanted = [("member", member_role)]
        if not wager.has(member, wager.BLACKLIST_ROLE):
            wanted.append(("wager", wager_role))
        for key, role in wanted:
            if not role or role in member.roles:
                continue
            try:
                await member.add_roles(role)
                added[key] += 1
            except discord.HTTPException:
                failed += 1
    note = "" if wager_role else f" There's no role named {wager.WAGER_ROLE}."
    await interaction.followup.send(
        f"Gave the member role to {added['member']} and the wager role to "
        f"{added['wager']}. Failed: {failed}.{note}", ephemeral=True)


@client.event
async def on_raw_message_delete(payload):
    if payload.message_id == wager.db.get("status_msg"):
        global status_shown
        status_shown = None
        await update_status()
    if payload.message_id == data["message"]:
        await update_role_list()
    if payload.message_id == wager.db.get("verify_msg"):
        await ensure_verify_post()
    if payload.message_id == wager.db.get("rules_msg"):
        await ensure_rules_post()
    if payload.message_id == wager.db.get("command_msg"):
        await update_guide()
    if payload.message_id == wager.db.get("all_commands_msg"):
        await update_all_commands()
    if payload.message_id == wager.db.get("info_msg"):
        await setup_wager_info()
    if payload.message_id in [wager.db.get(f"ticket_panel_{k}") for k in TICKETS]:
        await setup_tickets()


@client.event
async def on_raw_bulk_message_delete(payload):
    if data["message"] in payload.message_ids:
        await update_role_list()
    if wager.db.get("verify_msg") in payload.message_ids:
        await ensure_verify_post()
    if wager.db.get("rules_msg") in payload.message_ids:
        await ensure_rules_post()


GOODBYE_CHANNEL_ID = 1585873146752278578
GOODBYES = {
    "left": ("🚪 Someone Left the Table", 0xD4AF37, [
        "**{name}** slipped out without saying goodbye. Not even a call?",
        "**{name}** left. Their mother made extra soup for nothing.",
        "**{name}** has wandered off. We give it forty years.",
        "**{name}** left early. More brisket for the rest of us."]),
    "kicked": ("👢 Escorted From the Table", 0xE67E22, [
        "**{name}** was shown the door. The bubbe has spoken.",
        "**{name}** got the boot. Take some leftovers on the way out.",
        "**{name}** was removed from dinner for conduct unbecoming a guest.",
        "**{name}** has been sent to their room. Which is outside."]),
    "banned": ("🔨 The Council Has Ruled", 0xE74C3C, [
        "**{name}** is banned. Their chair has been donated.",
        "**{name}** met the ban hammer. Oy vey.",
        "**{name}** is banished. Even their mother agreed.",
        "**{name}** has been struck from the Scroll of Roles. Permanently."]),
}


async def how_they_left(guild, user_id):
    await asyncio.sleep(2)  # give the audit log time to update
    actions = {discord.AuditLogAction.kick: "kicked",
               discord.AuditLogAction.ban: "banned"}
    try:
        async for entry in guild.audit_logs(limit=10):
            age = (discord.utils.utcnow() - entry.created_at).total_seconds()
            target = target_of(entry)
            if (entry.action in actions and target
                    and target.id == user_id and age < 30):
                return actions[entry.action]
    except discord.Forbidden:
        print("Give the bot View Audit Log to tell kicks and bans apart.")
    return "left"


async def send_goodbye(user, how, channel=None):
    title, color, lines = GOODBYES[how]
    embed = discord.Embed(
        title=title, color=color,
        description=random.choice(lines).format(
            name=discord.utils.escape_markdown(user.display_name)))
    embed.set_thumbnail(url=user.display_avatar.url)
    embed.timestamp = discord.utils.utcnow()
    try:
        channel = channel or await client.fetch_channel(GOODBYE_CHANNEL_ID)
        await channel.send(embed=embed)
        return True
    except discord.HTTPException as e:
        print("Couldn't send the goodbye message:", e)
        return False


@client.event
async def on_raw_member_remove(payload):
    if payload.guild_id != SERVER_ID or payload.user.bot:
        return
    if payload.user.id in raid_removed:
        return raid_removed.discard(payload.user.id)
    guild = client.get_guild(SERVER_ID)
    how = await how_they_left(guild, payload.user.id)
    await send_goodbye(payload.user, how)
    if str(payload.user.id) in wager.db.get("arrivals", {}):
        word = {"left": "🚪 Left", "kicked": "👢 Kicked", "banned": "🔨 Banned"}[how]
        await log_member(payload.user, word, status="gone")


@tree.command(description="Preview a goodbye message", guild=server)
@app_commands.default_permissions(administrator=True)
@app_commands.choices(how=[app_commands.Choice(name=n, value=n)
                           for n in GOODBYES])
async def goodbye_test(interaction: discord.Interaction,
                       how: app_commands.Choice[str]):
    if interaction.user.id not in wager.OWNER_IDS:
        return await reply(interaction, "This command is private.")
    await interaction.response.defer(ephemeral=True)
    room = await test_channel(interaction.guild)
    sent = await send_goodbye(interaction.user, how.value, room)
    await interaction.followup.send(
        f"Posted in {room.mention}." if sent else "Couldn't post it.",
        ephemeral=True)


RULES_CHANNEL_ID = 1585268923438469242
RULES = [
    ("Be Respectful", "Treat others with kindness, courtesy and respect. Harassment, hate speech, discrimination or any form of offensive behavior will not be tolerated."),
    ("No Spamming", "Avoid excessive posting of repetitive or irrelevant content. This includes flooding chat or sending unsolicited private messages to members."),
    ("Keep Discussions Appropriate", "Keep discussions and media within the server's designated channels and content guidelines."),
    ("No Personal Attacks or Bullying", "Do not engage in personal attacks, cyberbullying or targeted harassment towards other members. This is not to say disagreements are not accepted."),
    ("Respect Privacy", "Do not share personal information about others without their consent. Respect the privacy of all members and avoid sharing sensitive or confidential information in public channels."),
    ("Use Channels as Intended", "Post content in the appropriate channels and avoid off-topic discussions."),
    ("Follow Discord's Terms of Service", "Abide by the Discord Community Guidelines and Terms of Service. Any violations may result in disciplinary action or removal from the server."),
]


def rules_embed():
    bar = "✡️ ━━━━━━━ 🕎 ━━━━━━━ ✡️"
    embed = discord.Embed(
        title="📜 SERVER RULES 📜",
        description=(f"{bar}\n**⚠️ ACKNOWLEDGE THESE RULES. FAILURE TO DO "
                     "SO WILL RESULT IN A BAN. ⚠️**\n"
                     f"*Your Jewish mother is only going to say this once.*\n{bar}"),
        color=0x0038B8)
    icons = ["🕊️", "📵", "🧭", "🤝", "🔒", "🗂️", "⚖️"]
    for number, ((title, text), icon) in enumerate(zip(RULES, icons), 1):
        embed.add_field(name=f"{icon} Rule No. {number} • {title}",
                        value=f"> {text}", inline=False)
    embed.add_field(
        name="🚨 See something?",
        value="Tell an admin privately. Admins decide what action fits, "
              "from a warning up to a ban.", inline=False)
    embed.add_field(
        name="✅ Agree?",
        value="Press **I Acknowledge** below. Shalom, and enjoy your stay!",
        inline=False)
    return embed


class Rules(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="I Acknowledge", emoji="✡️", custom_id="rules:ack",
                       style=discord.ButtonStyle.success)
    async def ack(self, interaction: discord.Interaction, button: discord.ui.Button):
        await reply(interaction, "Acknowledged. Your mother is very proud.")


async def ensure_rules_post():
    try:
        channel = await client.fetch_channel(RULES_CHANNEL_ID)
        old = wager.db.get("rules_msg")
        if old:
            try:
                await channel.get_partial_message(old).edit(
                    embed=rules_embed(), view=Rules())
                return
            except discord.NotFound:
                pass
        wager.db["rules_msg"] = (await channel.send(
            embed=rules_embed(), view=Rules())).id
        wager.save()
    except discord.HTTPException as e:
        print("Couldn't post the rules:", e)


MOTHER_ROLE = "Jewish Mother of the Day"
BOT_ROLE_ID = 1587505096529416299
TOP_ROLE_ID = 1585171770036453456  # Head of state
MOTHER_NAMES = [
    "Bubbe Ruth 🍲", "Mama Golda 🥯", "Auntie Shoshana 🧣", "Bubbe Brisket 🥩",
    "Mother Miriam 📞", "Yenta Supreme 👀", "Mama Matzo 🫓", "Bubbe Blintz 🥞",
    "Mrs. Goldbloom 💅", "The Soup Commander 🥣"]


MOTHER_DUTIES = [
    "Ask three people if they've eaten.",
    "Guilt-trip someone for leaving the voice chat early.",
    "Tell the group about your friend's child, the doctor.",
    "Remind everyone to go to bed, then stay up later than all of them.",
    "Offer soup to whoever loses the next match."]


TEMP_CATEGORY = "🕎・Pop-Up Rooms"
TEMP_LOBBY = "➕・Create a Room"


temp_lock = asyncio.Lock()


def temp_data():
    return wager.db.setdefault("temp", {"category": 0, "lobby": 0, "rooms": {}})


def room_overwrites(guild):
    """Members can see and join. No editing, permissions or invites."""
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=False, connect=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, connect=True, manage_channels=True,
            move_members=True)}
    member_role = guild.get_role(MEMBER_ROLE_ID)
    if member_role:
        rules = dict(view_channel=True, connect=True, manage_channels=False,
                     move_members=False, create_instant_invite=False,
                     set_voice_channel_status=False)
        # Discord rejects settings for permissions the bot doesn't hold
        mine = guild.me.guild_permissions
        overwrites[member_role] = discord.PermissionOverwrite(
            **{name: value for name, value in rules.items()
               if mine.administrator or getattr(mine, name)})
    return overwrites


async def ensure_lobby(guild):
    """Create the category and lobby if missing, and keep them locked down."""
    data_ = temp_data()
    overwrites = room_overwrites(guild)
    category = guild.get_channel(data_["category"])
    if category:
        await category.edit(overwrites=overwrites)
    else:
        category = await guild.create_category(TEMP_CATEGORY, overwrites=overwrites)
        data_["category"] = category.id
        wager.save()
    lobby = guild.get_channel(data_["lobby"])
    if lobby:
        await lobby.edit(overwrites=overwrites)
    else:
        lobby = await guild.create_voice_channel(
            TEMP_LOBBY, category=category, overwrites=overwrites)
        data_["lobby"] = lobby.id
        wager.save()
    for room_id in data_["rooms"]:
        room = guild.get_channel(int(room_id))
        if room:
            await room.edit(overwrites=overwrites)


async def clean_rooms(guild):
    rooms = temp_data()["rooms"]
    for room_id in list(rooms):
        room = guild.get_channel(int(room_id))
        if room and room.members:
            continue
        try:
            if room:
                await room.delete()
            del rooms[room_id]
        except discord.HTTPException as e:
            print("Couldn't delete a room:", e)
    wager.save()


async def start_rooms():
    guild = client.get_guild(SERVER_ID)
    try:
        mine = guild.me.guild_permissions
        missing = [name.replace("_", " ").title() for name in
                   ("view_channel", "connect", "manage_channels",
                    "manage_roles", "move_members")
                   if not (mine.administrator or getattr(mine, name))]
        if missing:
            print("Couldn't set up pop-up rooms. The bot's role needs:",
                  ", ".join(missing))
            return
        async with temp_lock:
            await ensure_lobby(guild)
            await clean_rooms(guild)
    except discord.HTTPException as e:
        print("Couldn't set up pop-up rooms:", e)


@client.event
async def on_voice_state_update(member, before, after):
    if member.guild.id != SERVER_ID or before.channel == after.channel:
        return
    guild = member.guild
    async with temp_lock:
        data_ = temp_data()
        if after.channel and after.channel.id == data_["lobby"] and not member.bot:
            try:
                mine = next((guild.get_channel(int(c)) for c, owner in
                             data_["rooms"].items() if owner == member.id), None)
                if not mine:
                    category = after.channel.category
                    mine = await guild.create_voice_channel(
                        f"🎮・{member.display_name}'s Room"[:100],
                        category=category, overwrites=room_overwrites(guild))
                    data_["rooms"][str(mine.id)] = member.id
                    wager.save()
                await member.move_to(mine)
            except discord.HTTPException as e:
                print("Couldn't make a room:", e)
        if before.channel and str(before.channel.id) in data_["rooms"]:
            await clean_rooms(guild)


member_lock = asyncio.Lock()


async def log_member(member, event, status=None, new=False, test=False):
    """One embed per arrival in action-logs, updated as things happen."""
    async with member_lock:
        records = wager.db.setdefault("arrivals", {})
        key = str(member.id)
        if new or key not in records:
            records[key] = {"msg": 0, "events": [], "status": "waiting",
                            "test": test}
        record = records[key]
        record["status"] = status or record["status"]
        stamp = int(discord.utils.utcnow().timestamp())
        record["events"] = (record["events"] + [f"<t:{stamp}:T> {event}"])[-12:]
        wager.save()
        channel = log_channels.get("actions")
        if not channel:
            return
        title, color = {
            "waiting": ("🟡 New arrival • waiting to verify", 0xD4AF37),
            "verified": ("🟢 New arrival • verified", 0x2ECC71),
            "gone": ("🔴 New arrival • no longer here", 0xE74C3C)}[record["status"]]
        if record.get("test"):
            title = title.replace("New arrival", "🧪 TEST verification")
        embed = discord.Embed(title=title, color=color)
        embed.add_field(name="User", value=f"{member.mention}\n`{member.id}`")
        embed.add_field(name="Account created",
                        value=f"<t:{int(member.created_at.timestamp())}:R>")
        embed.add_field(name="🧾 Timeline", inline=False,
                        value="\n".join(record["events"])[-1024:])
        embed.set_thumbnail(url=member.display_avatar.url)
        quiet = discord.AllowedMentions.none()
        try:
            if record["msg"]:
                try:
                    await channel.get_partial_message(record["msg"]).edit(
                        embed=embed, allowed_mentions=quiet)
                    return
                except discord.NotFound:
                    pass
            record["msg"] = (await channel.send(
                embed=embed, allowed_mentions=quiet)).id
            wager.save()
        except discord.HTTPException as e:
            print("Couldn't update the member log:", e)


LOG_CATEGORY = "📋・Bot Logs"
LOG_NAMES = {"commands": "⌨️・command-logs", "posts": "💬・message-logs",
             "actions": "⚙️・action-logs", "errors": "🚨・error-logs"}


log_channels = {}


def admin_only_overwrites(guild):
    """Hidden from everyone. Admins and the owner can always see every channel."""
    return {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True)}


async def lock_staff_category():
    guild = client.get_guild(SERVER_ID)
    category = guild.get_channel(GUIDE_CATEGORY_ID)
    if not category:
        return
    await category.edit(name=LOG_CATEGORY,
                        overwrites=admin_only_overwrites(guild))
    for channel in category.channels:
        await channel.edit(sync_permissions=True)
    old = guild.get_channel(wager.db.get("log_category", 0))
    if old and old.id != category.id and not old.channels:
        await old.delete()  # leftover from before the logs moved


async def setup_logs():
    guild = client.get_guild(SERVER_ID)
    category = guild.get_channel(GUIDE_CATEGORY_ID)
    if not category:
        print("Couldn't find the category for the guide and logs.")
        return
    overwrites = admin_only_overwrites(guild)
    ids = wager.db.setdefault("log_ids", {})
    old = guild.get_channel(wager.db.get("log_category", 0))
    for key, name in LOG_NAMES.items():
        channel = (guild.get_channel(ids.get(key, 0))
                   or (old and discord.utils.get(old.text_channels, name=name))
                   or discord.utils.get(category.text_channels, name=name))
        if not channel:
            channel = await guild.create_text_channel(
                name, category=category, overwrites=overwrites)
        else:
            await channel.edit(overwrites=overwrites)
            if channel.category_id != category.id:
                await channel.move(end=True, category=category)
        ids[key] = channel.id
        log_channels[key] = channel
    # wager logs move too, keeping whoever could already see them
    wlog = guild.get_channel(wager.db.get("wager_log", 0))
    if not wlog:
        wagers = guild.get_channel(wager.CATEGORY_ID)
        wlog = wagers and discord.utils.get(wagers.text_channels, name=wager.LOG_CH)
    if wlog:
        wager.db["wager_log"] = wlog.id
        if wlog.category_id != category.id:
            await wlog.move(end=True, category=category, sync_permissions=False)
    wager.save()


GUIDE_CATEGORY_ID = 1585600262800933006
GUIDE_NAME = "📖・command-list"
ALL_COMMANDS_NAME = "📋・all-commands"
# ---- highlights: the quote book and the weekly recap ------------------------

HIGHLIGHTS = "📸・family-album"
QUOTE_EMOJI, REMOVE_EMOJI = "📌", "❌"
RECAP_HOUR = 18  # Sundays, Eastern
quote_lock = asyncio.Lock()


async def highlights_channel(guild):
    channel = (guild.get_channel(wager.db.get("highlights", 0))
               or discord.utils.get(guild.text_channels, name=HIGHLIGHTS))
    if not channel:
        channel = await guild.create_text_channel(
            HIGHLIGHTS, overwrites=read_only_overwrites(guild, None),
            topic=f"React {QUOTE_EMOJI} to any message to save it here. "
                  "A weekly recap lands on Sundays.")
    wager.db["highlights"] = channel.id
    wager.save()
    return channel


async def quote_reaction(payload):
    emoji = str(payload.emoji)
    if payload.guild_id != SERVER_ID or emoji not in (QUOTE_EMOJI, REMOVE_EMOJI):
        return
    guild = client.get_guild(SERVER_ID)
    member = payload.member or guild.get_member(payload.user_id)
    if not member or member.bot:
        return
    async with quote_lock:  # two pins at once still save one quote
        quotes = wager.db.setdefault("quotes", [])
        if emoji == REMOVE_EMOJI:
            if payload.channel_id != wager.db.get("highlights"):
                return
            for q in quotes:
                if q["post"] == payload.message_id and (
                        member.id == q["author"]
                        or member.guild_permissions.administrator):
                    out = await highlights_channel(guild)
                    await out.get_partial_message(q["post"]).delete()
                    quotes.remove(q)
                    wager.save()
                    return
            return
        source = guild.get_channel_or_thread(payload.channel_id)
        viewers = guild.get_role(MEMBER_ROLE_ID) or guild.default_role
        # nothing from staff channels or tickets ends up where everyone reads
        if (not source or skip_channel(source.id)
                or source.id == wager.db.get("highlights")
                or not source.permissions_for(viewers).view_channel
                or any(q["message"] == payload.message_id for q in quotes)):
            return
        message = await source.fetch_message(payload.message_id)
        if message.author.id == client.user.id:
            return  # not this bot's own cards
        media = next((a for a in message.attachments
                      if (a.content_type or "").startswith(("image/", "video/"))
                      and a.size <= guild.filesize_limit), None)
        # GIF links and other bots' cards keep their picture inside an embed
        linked = next((e.image.url or e.thumbnail.url for e in message.embeds
                       if e.image.url or e.thumbnail.url), None)
        words = message.clean_content
        if not words and message.author.bot:
            words = next((e.description for e in message.embeds
                          if e.description), "")
        if not (words or media or linked):
            return
        # a bot's answer to a command belongs to whoever ran the command
        ran = message.interaction_metadata
        author = ran.user if ran and message.author.bot else message.author
        embed = discord.Embed(
            description=f"{words[:1500]}\n\n— {author.mention} · "
                        f"[jump]({message.jump_url})",
            color=0xD4AF37, timestamp=message.created_at)
        embed.set_footer(text=f"Saved by {member.display_name} · the person "
                              f"quoted can react {REMOVE_EMOJI} to remove it")
        extra = {}
        if media:
            kind, ext = media.content_type.split(";")[0].split("/")
            name = f"quote.{ext}" if kind == "image" else media.filename
            extra["file"] = await media.to_file(filename=name)
            if kind == "image":
                embed.set_image(url=f"attachment://{name}")
        elif linked:
            embed.set_image(url=linked)
        out = await highlights_channel(guild)
        post = await out.send(embed=embed,
                              allowed_mentions=discord.AllowedMentions.none(),
                              **extra)
        quotes.append({"message": message.id, "post": post.id,
                       "author": author.id, "time": int(time.time())})
        wager.save()


async def random_quote(guild, quotes):
    """A saved quote's card, forgetting any whose post was deleted by hand."""
    out = await highlights_channel(guild)
    pool = list(quotes)
    random.shuffle(pool)
    for q in pool[:5]:
        try:
            return (await out.fetch_message(q["post"])).embeds[0]
        except (discord.NotFound, IndexError):
            wager.db["quotes"].remove(q)
            wager.save()


@tree.command(description="Bring back a random saved quote", guild=server)
async def quote(interaction: discord.Interaction):
    await interaction.response.defer()
    embed = await random_quote(interaction.guild, wager.db.get("quotes", []))
    if not embed:
        return await interaction.followup.send(
            f"No quotes yet. React {QUOTE_EMOJI} to any message to save one.")
    await interaction.followup.send(
        embed=embed, allowed_mentions=discord.AllowedMentions.none())


def recap_snapshot():
    wager.db["recap"] = {
        "since": int(time.time()),
        "total": dict(voice["total"]), "pairs": dict(voice["pairs"]),
        "posted": wager.db.get("recap", {}).get("posted")}
    wager.save()


async def recap_embed(guild):
    """What happened since the last recap, or None if it was a quiet week."""
    start = wager.db["recap"]
    role = guild.get_role(STATUS_ROLE_ID)

    def names(key):
        members = [guild.get_member(int(u)) for u in key.split("-")]
        if all(m and (not role or m.top_role >= role) for m in members):
            return " + ".join(m.mention for m in members)

    def gained(table, count):
        rows = [(names(k), v - start[table].get(k, 0))
                for k, v in voice[table].items()]
        rows = sorted((r for r in rows if r[0] and r[1] >= 60),
                      key=lambda r: -r[1])[:count]
        return "\n".join(f"{medal} {who} • **{length(v)}**"
                         for medal, (who, v) in zip("🥇🥈🥉", rows))

    embed = discord.Embed(
        title="📅 This Week with the Family", color=ISRAEL_BLUE,
        description=f"Since <t:{start['since']}:D>")
    for title, text in (("🎙️ Most time in voice", gained("total", 3)),
                        ("👥 Best duo", gained("pairs", 1))):
        if text:
            embed.add_field(name=title, value=text, inline=False)
    done = [w for w in wager.db["wagers"].values()
            if w["status"] == "finished" and not w.get("test")
            and w.get("end", 0) >= start["since"]]
    if done:
        won = {}
        for w in done:
            for u, d in w.get("delta", {}).items():
                won[u] = won.get(u, 0) + d
        best = max(won, key=won.get, default=None)
        text = f"**{len(done)}** played"
        if best and won[best] > 0:
            text += f"\nBiggest earner: <@{best}> (**+{won[best]:,}** shekels)"
        embed.add_field(name="⚔️ Wagers", value=text, inline=False)
    quotes = [q for q in wager.db.get("quotes", []) if q["time"] >= start["since"]]
    picked = await random_quote(guild, quotes) if quotes else None
    if picked:
        embed.add_field(name=f"📌 Quote of the week ({len(quotes)} saved)",
                        value=picked.description[:1024] or "*A picture*",
                        inline=False)
    return embed if embed.fields else None


@tasks.loop(minutes=10)
async def weekly_recap():
    now = datetime.now(wager.TZ)
    today = now.strftime("%Y-%m-%d")
    if (now.weekday() != 6 or now.hour < RECAP_HOUR
            or "recap" not in wager.db or wager.db["recap"]["posted"] == today):
        return
    guild = client.get_guild(SERVER_ID)
    try:
        embed = await recap_embed(guild)
        if embed:
            await (await highlights_channel(guild)).send(
                embed=embed, allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException as e:
        return print("Couldn't post the weekly recap:", e)
    wager.db["recap"]["posted"] = today
    recap_snapshot()


@weekly_recap.before_loop
async def before_weekly_recap():
    await client.wait_until_ready()


async def setup_highlights():
    await highlights_channel(client.get_guild(SERVER_ID))
    if "recap" not in wager.db:
        recap_snapshot()  # the first recap counts from today


@tree.command(description="Preview this week's recap",
              guild=server)
@admin_only
async def recap_test(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    if "recap" not in wager.db:
        recap_snapshot()
    embed = await recap_embed(interaction.guild)
    if not embed:
        return await interaction.followup.send(
            "Nothing to report yet this week.", ephemeral=True)
    room = await test_channel(interaction.guild)
    await room.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
    await interaction.followup.send(f"Posted in {room.mention}.", ephemeral=True)


# ---- a text report of the server's layout -----------------------------------

def bot_uses():
    """Channel ID -> what the bot does there."""
    db = wager.db
    uses = {}

    def add(cid, what):
        if cid:
            uses.setdefault(int(cid), []).append(what)

    add(WELCOME_CHANNEL_ID, "welcome messages")
    add(GOODBYE_CHANNEL_ID, "goodbye messages")
    add(VERIFY_CHANNEL_ID, "verify button")
    add(RULES_CHANNEL_ID, "rules post")
    add(ROLE_CHANNEL_ID, "role list")
    add(wager.STICKY_ID, "How to Wager sticky + open wagers")
    add(wager.BOARD_ID, "wager leaderboard")
    add(wager.PING_CHANNEL, "wager announcements")
    add(wager.CATEGORY_ID, "wager channels and team voice rooms")
    add(wager.db.get("wager_home"), "wager posts")
    add(wager.db.get("active_channel"), "active wagers list")
    add(STATUS_CATEGORY_ID, "status board is created here")
    add(GUIDE_CATEGORY_ID, "staff logs (forced admin-only)")
    for key, what in (("status_channel", "who's-doing-what board"),
                      ("info_channel", "newcomer wager guide"),
                      ("highlights", "quote book + weekly recap"),
                      ("test_room", "/test output"),
                      ("transcripts", "ticket logs"),
                      ("server_log", "server log"),
                      ("wager_log", "wager log"),
                      ("guide_channel", "command list"),
                      ("ticket_category", "open tickets")):
        add(db.get(key), what)
    for name, cid in db.get("log_ids", {}).items():
        add(cid, f"bot log: {name}")
    for kind, cid in db.get("support_channels", {}).items():
        add(cid, f"{kind} ticket button")
    for cid, ticket in db.get("tickets", {}).items():
        add(cid, f"open {ticket['kind']} ticket")
    rooms = db.get("temp", {})
    add(rooms.get("category"), "pop-up rooms")
    add(rooms.get("lobby"), "join to create a pop-up room")
    for cid in rooms.get("rooms", {}):
        add(cid, "temporary pop-up room")
    return uses


def layout_text(guild):
    uses = bot_uses()
    member = guild.get_role(MEMBER_ROLE_ID)
    verify = guild.get_role(VERIFY_ROLE_ID)

    def access(channel):
        seen = [f"{label}={'yes' if channel.permissions_for(role).view_channel else 'no'}"
                for label, role in (("everyone", guild.default_role),
                                    ("member", member), ("unverified", verify))
                if role]
        for target, rule in channel.overwrites.items():
            if target in (guild.default_role, member, verify, guild.me):
                continue
            view = rule.pair()
            if view[0].view_channel:
                seen.append(f"+{target.name}")
            elif view[1].view_channel:
                seen.append(f"-{target.name}")
        return " ".join(seen)

    def line(channel, indent="  "):
        parts = [f"{indent}[{channel.type.name}] {channel.name} ({channel.id})",
                 f"see: {access(channel)}"]
        if uses.get(channel.id):
            parts.append("bot: " + "; ".join(uses[channel.id]))
        if getattr(channel, "topic", None):
            parts.append("topic: " + " ".join(channel.topic.split())[:100])
        last = getattr(channel, "last_message_id", None)
        if channel.type.name != "category":
            parts.append("last message: " + (
                f"{discord.utils.snowflake_time(last):%Y-%m-%d}" if last
                else "none"))
        return " | ".join(parts)

    out = [f"SERVER LAYOUT: {guild.name} ({guild.id})",
           "Channel types the bot's library doesn't know are not listed."]
    for category, channels in guild.by_category():
        out.append("")
        out.append(line(category, "") if category else "(no category)")
        out.extend(line(ch) for ch in channels)
    return "\n".join(out)


@tree.command(description="Get a text file of the server's layout", guild=server)
@app_commands.default_permissions(administrator=True)
async def server_layout(interaction: discord.Interaction):
    if interaction.user.id not in wager.OWNER_IDS:
        return await reply(interaction, "This command is private.")
    text = layout_text(interaction.guild)
    await interaction.response.send_message(
        "Send this file to whoever is organizing the server.", ephemeral=True,
        file=discord.File(io.BytesIO(text.encode("utf-8")),
                          filename="server-layout.txt"))


# ---- one-time server tidy-up, with an undo ------------------------------------

CAT_START, CAT_NEWS = 1585865843009654794, 1585171518185545738
CAT_SQUARE, CAT_POPUP = 1585486574735331530, 1586078002784239647
CAT_WAGERS, CAT_TICKETS = 1585848458013708309, 1586950808241443027
CAT_KNESSET, CAT_RABBI = 1585172968978383029, 1585605640833736826
CAT_WAITING, CAT_PRIEST = 1585171518185545739, 1585864011726196888
CAT_AWAITING, CAT_LOGS = 1585938353243693056, 1585600262800933006
CAT_ADMIN = 1585863504034926784

# every channel and category in one style: emoji・name
RENAMES = {
    1585865843009654794: '✡️・Start Here',
    1585171518185545738: '📺・Keshet 12 News',
    1585486574735331530: '🕍・Tel Aviv Town Square',
    1586078002784239647: '🕎・Pop-Up Rooms',
    1585848458013708309: '💸・Wager Wars',
    1586950808241443027: '🎫・Help Desk',
    1585172968978383029: '💂・The Knesset',
    1585605640833736826: '🏘️・Rabbi Residencies',
    1585600262800933006: '📋・Bot Logs',
    1585863504034926784: '🛡️・Staff Room',
    1585874404120858624: '✅・the-gate',
    1585866288646070335: '🛬・shabot-shalom',
    1585268923438469242: '📜・the-commandments',
    1585267341036486746: '🎭・scroll-of-roles',
    1585873146752278578: '🛫・deportations',
    1585177786887446579: '📣・announcements',
    1585623860286595143: '🤡・hall-of-clowns',
    1586613077321842750: '📡・whos-doing-what',
    1585171518185545742: '🏛️・Nation Wide Meeting Room',
    1585600995289731168: '📺・Keshet 12 Live Broadcast',
    1586950809311125504: '🛠️・general-support',
    1586950812146597980: '⚔️・wager-support',
    1585621983876620421: '💬・the-great-shaboz',
    1585874892555948122: '💡・suggestions-to-mother',
    1587101308010234018: '📸・family-album',
    1585486763835793529: '👨\u200d🎨・Tel Aviv Town Square',
    1586078003736346825: '➕・Create a Room',
    1586950816672124958: '📖・new-to-wagers',
    1585906464977981530: '📌・how-to-wager',
    1585906578366664745: '🎲・Join For Wager',
    1585848380565753886: '📊・wager-leaderboard',
    1585859271067828357: '💸・r6-wagers',
    1585859479558160536: '💸・csgo-wagers',
    1585860874567159929: '💸・mw4-wagers',
    1585868230247850005: '🎙️・Wager War Press Box',
    1585173272994123816: '👑・Prime Minister of State',
    1585172400323170354: '🚽・9jews Porcelein Fart Throne',
    1585176003695874069: "🦇・Bevyi's Brothel",
    1585177198669733919: '🍃・Schrimits Smoke Shop',
    1585267623401357434: '✡️・Office of the High Priest',
    1585176361188724766: '👩\u200d💼・Executive Waiting Room',
    1585449736121487380: '🦇・Len Farsons Fent House',
    1585552554459144243: '🏚️・Mini Managers Mini Residence',
    1586087043094679690: '📖・command-list',
    1586076859983073291: '⌨️・command-logs',
    1586076861086306354: '⚙️・action-logs',
    1586076862348529845: '🚨・error-logs',
    1585907817578242182: '🧾・wager-logs',
    1586598266211143713: '🗂️・server-logs',
    1586951545499684977: '📁・ticket-logs',
    1585866059599052940: '🛡️・high-council',
    1585863536452575272: '🧪・test',
    1587101309474050149: '🧪・test-room',
}
# left over once their rooms have moved out
EMPTIED = (CAT_WAITING, CAT_PRIEST, CAT_AWAITING)
# (channel, new home, put it at the top?)  Listed in the order they should read.
MOVES = [
    (1585874404120858624, CAT_START, False),  # verify
    (1585866288646070335, CAT_START, False),  # welcome
    (1585268923438469242, CAT_START, False),  # law
    (1585267341036486746, CAT_START, False),  # rolez
    (1585873146752278578, CAT_START, False),  # deportations
    (1587101308010234018, CAT_SQUARE, False),  # highlights
    (1585906464977981530, CAT_WAGERS, True),  # begin-a-wager
    (1586950816672124958, CAT_WAGERS, True),  # new-to-wagers (ends up first)
    (1585906578366664745, CAT_WAGERS, False),  # Join For Wager
    (1585267623401357434, CAT_KNESSET, False),  # Office of the High Priest
    (1585176361188724766, CAT_KNESSET, False),  # executive waiting room
    (1585866059599052940, CAT_ADMIN, False),  # admin
    (1587101309474050149, CAT_ADMIN, False),  # test room
]
CATEGORY_ORDER = [CAT_START, CAT_NEWS, CAT_SQUARE, CAT_POPUP, CAT_WAGERS,
                  CAT_TICKETS, CAT_KNESSET, CAT_RABBI, CAT_WAITING, CAT_PRIEST,
                  CAT_AWAITING, CAT_LOGS, CAT_ADMIN]


# offices that unverified people could see
OFFICES = (1585449736121487380, 1585552554459144243)


notices = deque(maxlen=50)


def notice(text, once=None):
    """News about the bot itself: console and action log, not the error log."""
    print(text, file=sys.__stdout__, flush=True)
    if once:  # something that is true at every start: only say it when new
        said = wager.db.setdefault("said", {})
        if said.get(once) == text:
            return
        said[once] = text
        wager.save()
    notices.append(text)


async def announce_update():
    """Say only what's new since the last time this was announced."""
    said = wager.db.get("said", {})
    last_top = said.get("changes_top")
    if last_top is None:
        new_notes = NOTES  # never announced before: show the whole history once
    elif last_top in NOTES:
        new_notes = NOTES[:NOTES.index(last_top)]  # everything added since then
    else:
        new_notes = NOTES[:1]  # that note is gone (list got edited): just the newest
    if not NOTES or not new_notes:
        return  # nothing new to say
    notice("What changed:\n" + "\n".join(f"• {line}" for line in new_notes))
    wager.db.setdefault("said", {})["changes_top"] = NOTES[0]
    wager.save()


def current_id(cid):
    """A category that was deleted and brought back has a new ID."""
    return wager.db.get("layout_ids", {}).get(str(cid), cid)


def save_layout(guild):
    """Remember the layout as it is now. Only the first save is ever kept."""
    if "layout_original" in wager.db:
        return

    def perms(channel):
        return [{"target": t.id, "allow": o.pair()[0].value,
                 "deny": o.pair()[1].value}
                for t, o in channel.overwrites.items()]

    wager.db["layout_original"] = [
        dict({"id": x.id, "name": x.name, "position": x.position,
              "parent": x.category_id},
             **({"perms": perms(x)} if x.id in OFFICES + EMPTIED else {}))
        for x in guild.channels]
    wager.save()


async def setup_layout_backup():
    save_layout(client.get_guild(SERVER_ID))


async def hide_from_unverified(guild, channel):
    """Members see it, people who haven't verified don't."""
    wanted = [(guild.me, True),  # first, so the bot can't lock itself out
              (guild.get_role(MEMBER_ROLE_ID), True),
              (guild.default_role, False),
              (guild.get_role(VERIFY_ROLE_ID), False)]
    if not all(target for target, _ in wanted):
        raise RuntimeError("a role is missing")
    for target, seen in wanted:
        rule = channel.overwrites_for(target)
        rule.update(view_channel=seen)
        await channel.set_permissions(target, overwrite=rule)


async def rename_all(guild):
    save_layout(guild)
    failed = []
    for cid, name in RENAMES.items():
        channel = guild.get_channel(current_id(cid))
        if channel and channel.name != name:
            try:
                await channel.edit(name=name)
            except discord.HTTPException as e:
                print(f"Couldn't rename {channel.name}:", e)
                failed.append(channel.name)
    return failed


async def tidy_apply(guild):
    """Returns the names of anything that couldn't be changed."""
    save_layout(guild)
    failed = []

    async def attempt(channel, action):
        try:
            await action
        except discord.HTTPException as e:
            print(f"Couldn't tidy {channel.name}:", e)
            failed.append(channel.name)

    failed += await rename_all(guild)
    moved = set()
    for cid, home, top in MOVES:
        channel, category = guild.get_channel(cid), guild.get_channel(home)
        if not channel or not category:
            failed.append(f"a channel that no longer exists ({cid})")
            continue
        where = {"beginning": True} if top else {"end": True}
        before = len(failed)
        await attempt(channel, channel.move(
            category=category, sync_permissions=False, **where))
        if len(failed) == before:
            moved.add(cid)
    for cid in OFFICES:
        channel = guild.get_channel(cid)
        if not channel:
            continue
        try:
            await hide_from_unverified(guild, channel)
        except (discord.HTTPException, RuntimeError) as e:
            print(f"Couldn't hide {channel.name}:", e)
            failed.append(channel.name)
    order = [{"id": current_id(cid), "position": n}
             for n, cid in enumerate(CATEGORY_ORDER)
             if guild.get_channel(current_id(cid))]
    try:
        await client.http.bulk_channel_update(guild.id, order)
    except discord.HTTPException as e:
        print("Couldn't reorder the categories:", e)
        failed.append("category order")
    for cid in EMPTIED:
        category = guild.get_channel(current_id(cid))
        if not category:
            continue
        # the cached list lags behind, so ignore what was just moved out
        if any(x.category_id == category.id and x.id not in moved
               for x in guild.channels):
            failed.append(f"{category.name} (not empty, moved to the bottom)")
            await attempt(category, category.edit(position=len(guild.categories)))
            continue
        for entry in wager.db["layout_original"]:
            if entry["id"] == category.id and "perms" not in entry:
                entry["perms"] = [
                    {"target": t.id, "allow": o.pair()[0].value,
                     "deny": o.pair()[1].value}
                    for t, o in category.overwrites.items()]
                wager.save()
        try:
            await category.delete(reason="Server tidy-up")
        except discord.HTTPException as e:
            print(f"Couldn't delete {category.name}:", e)
            failed.append(f"{category.name} (moved to the bottom)")
            await attempt(category, category.edit(position=len(guild.categories)))
    return failed


# how the server was before anything was moved: (category, channels in order)
ORIGINAL = [
    (None, [1585866059599052940, 1587101308010234018, 1587101309474050149]),
    (1585865843009654794, [1585866288646070335, 1585873146752278578, 1585874404120858624, 1585268923438469242]),
    (1585171518185545738, [1585177786887446579, 1585267341036486746, 1585623860286595143, 1586613077321842750, 1585171518185545742, 1585600995289731168]),
    (1586950808241443027, [1586950809311125504, 1586950812146597980]),
    (1585486574735331530, [1585621983876620421, 1585874892555948122, 1585486763835793529]),
    (1586078002784239647, [1586078003736346825]),
    (1585938353243693056, [1586950816672124958, 1585906464977981530, 1585906578366664745]),
    (1585848458013708309, [1585848380565753886, 1585859271067828357, 1585859479558160536, 1585860874567159929, 1585868230247850005]),
    (1585172968978383029, [1585173272994123816, 1585172400323170354, 1585176003695874069, 1585177198669733919]),
    (1585864011726196888, [1585267623401357434]),
    (1585605640833736826, [1585449736121487380, 1585552554459144243]),
    (1585171518185545739, [1585176361188724766]),
    (1585600262800933006, [1586087043094679690, 1586076859983073291, 1586076861086306354, 1586076862348529845, 1585907817578242182, 1586598266211143713, 1586951545499684977]),
    (1585863504034926784, [1585863536452575272]),
]
ORIGINAL_NAMES = {
    1585866059599052940: 'admin',
    1587101308010234018: '📌・highlights',
    1587101309474050149: '🧪・test-room',
    1585865843009654794: '🎄| Merry Christmas',
    1585866288646070335: '🛬・shabot-shalom',
    1585873146752278578: '🛫・deportations',
    1585874404120858624: '✅・verify',
    1585268923438469242: '⚠️・law',
    1585171518185545738: 'Keshet-12-news📺',
    1585177786887446579: 'anouncements📣',
    1585267341036486746: 'rolez',
    1585623860286595143: 'hall-of-clowns🤡',
    1586613077321842750: '📡・whos-doing-what',
    1585171518185545742: 'Nation wide meeting room',
    1585600995289731168: 'Keshet-12-live-broad-cast📺',
    1586950808241443027: '🎫 Tickets',
    1586950809311125504: '🛠️・general-support',
    1586950812146597980: '⚔️・wager-support',
    1585486574735331530: 'Tel Aviv Town square',
    1585621983876620421: '💬•the-great-shaboz',
    1585874892555948122: '📜suggestion-board📜',
    1585486763835793529: 'Tel Aviv town square👨\u200d🎨',
    1586078002784239647: '🕎 Pop-Up Rooms',
    1586078003736346825: '➕ Create a Room',
    1585938353243693056: 'Awaiting Wager',
    1586950816672124958: '📖・new-to-wagers',
    1585906464977981530: 'begin-a-wager',
    1585906578366664745: 'Join For Wager',
    1585848458013708309: '💸• Wager wars',
    1585848380565753886: '📊•fps-wager-leader-board',
    1585859271067828357: '💸•r6-wagers',
    1585859479558160536: '💸•csgo-wager',
    1585860874567159929: '💸•mw-4-wagers',
    1585868230247850005: 'Wager war Press Box',
    1585172968978383029: 'The Knesset💂',
    1585173272994123816: '👑• Prime minister of state',
    1585172400323170354: '🚽• 9jews-Porcelein-Fart-Throne',
    1585176003695874069: "🦇 • Bevyi's Brothel",
    1585177198669733919: '🍃• Schrimits-Smoke-Shop',
    1585864011726196888: 'High Priest of the Great Sanhedrin ✡️',
    1585267623401357434: '✡️• Office of the High Priest',
    1585605640833736826: 'Rabbi residencies 🏘️',
    1585449736121487380: '🦇• Len-Farsons-Fent-House',
    1585552554459144243: '🏚️• Mini-Managers-Mini-Residence',
    1585171518185545739: 'Waiting rooms 🏢',
    1585176361188724766: '👩\u200d💼• executive-waiting-room',
    1585600262800933006: '📋 Bot Logs',
    1586087043094679690: '📖・command-list',
    1586076859983073291: 'command-logs',
    1586076861086306354: 'action-logs',
    1586076862348529845: 'error-logs',
    1585907817578242182: 'wager-logs',
    1586598266211143713: 'server-logs',
    1586951545499684977: '📁ticket-logs',
    1585863504034926784: 'Admin',
    1585863536452575272: 'test',
}
# who could see them: (everyone, members, unverified)
ORIGINAL_SEEN = {
    1585171518185545739: (False, True, False),
    1585864011726196888: (False, True, False),
    1585938353243693056: (True, True, True),
}


async def tidy_once():
    """Apply the new layout a single time, on the first start with this file."""
    async with tidy_lock:
        guild = client.get_guild(SERVER_ID)
        if not wager.db.get("tidied"):
            failed = await tidy_apply(guild)
        elif not wager.db.get("renamed"):
            failed = await rename_all(guild)
        else:
            return
        wager.db["tidied"] = wager.db["renamed"] = True
        wager.save()
        if failed:
            print("Tidy-up finished, except:", ", ".join(failed))
        else:
            notice("Tidy-up finished.")


async def tidy_revert(guild):
    """Put everything back the way it was. Returns what couldn't be done."""
    failed = []
    saved = {x["id"]: x for x in wager.db.get("layout_original", [])}

    async def attempt(label, action):
        try:
            await action
        except discord.HTTPException as e:
            print(f"Couldn't revert {label}:", e)
            failed.append(label)

    def overwrites_from(cid):
        out = {}
        for p in saved.get(cid, {}).get("perms", []):
            target = guild.get_role(p["target"]) or guild.get_member(p["target"])
            if target:
                out[target] = discord.PermissionOverwrite.from_pair(
                    discord.Permissions(p["allow"]),
                    discord.Permissions(p["deny"]))
        return out

    def rebuilt(cid):
        """Permissions for a category that has to be made again."""
        if "perms" in saved.get(cid, {}):
            return overwrites_from(cid)
        roles = (guild.default_role, guild.get_role(MEMBER_ROLE_ID),
                 guild.get_role(VERIFY_ROLE_ID))
        return {role: discord.PermissionOverwrite(view_channel=seen)
                for role, seen in zip(roles, ORIGINAL_SEEN[cid]) if role}

    homes = {}  # original category ID -> the category as it exists now
    for cid, _ in ORIGINAL:
        if cid is None:
            continue
        category = guild.get_channel(current_id(cid))
        if not category and cid in EMPTIED:
            try:
                category = await guild.create_category(
                    ORIGINAL_NAMES[cid], overwrites=rebuilt(cid))
                wager.db.setdefault("layout_ids", {})[str(cid)] = category.id
                wager.save()
            except discord.HTTPException as e:
                print("Couldn't bring a category back:", e)
                failed.append(ORIGINAL_NAMES[cid])
        if category:
            homes[cid] = category

    order = [{"id": homes[cid].id, "position": n}
             for n, cid in enumerate(c for c, _ in ORIGINAL if c in homes)]
    position = 0
    for cid, children in ORIGINAL:
        home = homes.get(cid)
        if cid is not None and not home:
            continue
        for child in children:
            channel = guild.get_channel(child)
            if not channel:
                continue
            if channel.category_id != (home.id if home else None):
                await attempt(channel.name, channel.edit(
                    category=home, sync_permissions=False))
            order.append({"id": child, "position": position})
            position += 1
    for cid, name in ORIGINAL_NAMES.items():
        channel = homes.get(cid) or guild.get_channel(cid)
        if channel and channel.name != name:
            await attempt(channel.name, channel.edit(name=name))
    await attempt("the order", client.http.bulk_channel_update(guild.id, order))
    for cid in OFFICES:
        channel = guild.get_channel(cid)
        if not channel:
            continue
        if "perms" in saved.get(cid, {}):
            await attempt(channel.name,
                          channel.edit(overwrites=overwrites_from(cid)))
            continue
        for target in (guild.default_role, guild.get_role(MEMBER_ROLE_ID),
                       guild.get_role(VERIFY_ROLE_ID), guild.me):
            if target:
                rule = channel.overwrites_for(target)
                rule.update(view_channel=None)
                await attempt(channel.name, channel.set_permissions(
                    target, overwrite=None if rule.is_empty() else rule))
    return failed


@tree.command(description="Put the channels back how they were before the tidy-up",
              guild=server)
@app_commands.default_permissions(administrator=True)
async def server_revert(interaction: discord.Interaction, confirm: bool):
    if interaction.user.id not in wager.OWNER_IDS:
        return await reply(interaction, "This command is private.")
    if not confirm:
        return await reply(interaction, "Nothing changed. Set confirm to True.")
    await interaction.response.defer(ephemeral=True, thinking=True)
    async with tidy_lock:
        wager.db["tidied"] = wager.db["renamed"] = True  # don't redo it
        wager.save()
        failed = await tidy_revert(interaction.guild)
    await interaction.followup.send(
        ("Put back how it was." if not failed else
         "Put back, except: " + ", ".join(failed))[:1900], ephemeral=True)


# ---- homey sticky notes --------------------------------------------------------

STICKY_MARK = "A note from the kitchen 🍲"
STICKY_QUIET = 10 * 60  # only move to the bottom once the chat has settled
STICKIES = {  # channel: (title, lines that take turns, one a day)
    1585621983876620421: ("🛋️ Come in, sit down", [
        "Good to see you. Have you eaten today?",
        "Drink some water. For me.",
        "Whoever needs to hear it: you did fine today.",
        "Say hi to whoever hasn't been around lately. They'd like that.",
        "There's always room for one more in the squad.",
        "Stretch your back. You're sitting like a question mark.",
        "Proud of you. No reason. Just am.",
        "Go to bed at a decent hour tonight. Or at least think about it.",
    ]),
    1585874892555948122: ("💡 Tell your mother", [
        "Got an idea? Drop it here. No idea is too silly, mostly.",
        "What would make this place more fun? I'm listening.",
        "Something bugging you? Say it here, sweetheart.",
    ]),
    1585623860286595143: ("🤡 With love", [
        "Post the funniest blunders here. We laugh *with* each other.",
        "Everyone ends up here eventually. That's family.",
        "Fail of the night goes here. No hard feelings allowed.",
    ]),
}


def sticky_embed(cid):
    title, lines = STICKIES[cid]
    day = datetime.now(wager.TZ).toordinal()
    embed = discord.Embed(title=title, description=lines[day % len(lines)],
                          color=0xD4AF37)
    embed.set_footer(text=STICKY_MARK)
    return embed


async def place_sticky(channel):
    """Put the note back at the bottom if people have talked since."""
    saved = wager.db.setdefault("homey", {})
    old = saved.get(str(channel.id))
    last = channel.last_message_id
    if old and last == old:
        return
    if (old and last and (discord.utils.utcnow()
            - discord.utils.snowflake_time(last)).total_seconds() < STICKY_QUIET):
        return
    new = await channel.send(embed=sticky_embed(channel.id), silent=True)
    saved[str(channel.id)] = new.id
    wager.save()
    if old:
        try:
            await channel.get_partial_message(old).delete()
        except discord.NotFound:
            pass


@tasks.loop(minutes=1)
async def homey_stickies():
    guild = client.get_guild(SERVER_ID)
    for cid in STICKIES:
        channel = guild.get_channel(cid)
        if not channel:
            continue
        try:
            await place_sticky(channel)
        except discord.HTTPException as e:
            print(f"Couldn't post the note in {channel.name}:", e)


@homey_stickies.before_loop
async def before_homey_stickies():
    await client.wait_until_ready()


# ---- a role only one person may hold --------------------------------------------

LOCKED_ROLE_ID = 1585859182110973982
LOCKED_ROLE_HOLDER = 453889233397219329
SELF_TRIES_BEFORE_WARNING = 3
FALLBACK_CHAT = 1585621983876620421  # used when someone's DMs are closed
OWNER_NOTICE_CHAT = 1585866059599052940  # staff channel, if the owner's are


removing = set()
blocked = set()  # already reported, so it isn't repeated


def why_stuck(role):
    """In plain words, why the bot can't take this role off someone."""
    me = role.guild.me
    if not (me.guild_permissions.manage_roles
            or me.guild_permissions.administrator):
        return (f"my role {me.top_role.name} doesn't have Manage Roles. Turn "
                "on Administrator for it.")
    if role >= me.top_role:
        return (f"{role.name} is above my highest role ({me.top_role.name}). "
                f"Drag {me.top_role.name} above {role.name} in Server "
                "Settings, Roles.")
    return "Discord refused it."


def locked_roles():
    """Role ID -> the set of people who may hold it."""
    roles = {LOCKED_ROLE_ID: {LOCKED_ROLE_HOLDER}}
    if wager.db.get("aura_role"):
        roles[wager.db["aura_role"]] = AURA_USERS
    if wager.db.get("personal_role"):
        roles[wager.db["personal_role"]] = {PERSONAL_USER}
    return roles


async def tell_owner(member, role):
    counts = wager.db.setdefault("locked_removed", {})
    key = f"{member.id}:{role.id}"
    counts[key] = count = counts.get(key, 0) + 1
    wager.save()
    if count < SELF_TRIES_BEFORE_WARNING:
        return
    text = (f"⚠️ I removed **{role.name}** from {member.mention} "
            f"({member}). That's {count} times now.")
    guild = member.guild
    try:
        owner = (guild.get_member(LOCKED_ROLE_HOLDER)
                 or await guild.fetch_member(LOCKED_ROLE_HOLDER))
        try:
            await owner.send(text)
        except discord.Forbidden:  # DMs closed
            chat = guild.get_channel(OWNER_NOTICE_CHAT)
            if chat:
                await chat.send(f"{owner.mention} {text}")
    except discord.HTTPException as e:
        print("Couldn't tell the owner about a locked role:", e)


async def strip_locked_role(member):
    if member.guild.id != SERVER_ID:
        return
    for role_id, holders in locked_roles().items():
        role = member.get_role(role_id)
        key = (member.id, role_id)
        if not role or member.id in holders or key in removing:
            continue
        removing.add(key)
        try:
            await member.remove_roles(role, reason="Only one person may hold this")
        except discord.HTTPException as e:
            if key not in blocked:
                blocked.add(key)
                print(f"Couldn't remove {role.name} from {member}: "
                      f"{why_stuck(role)} ({e})")
            continue
        finally:
            removing.discard(key)
        blocked.discard(key)
        await tell_owner(member, role)


async def guard_on_update(before, after):
    await strip_locked_role(after)


async def guard_on_audit(entry):
    """Count the times someone gives the role to themselves."""
    if (entry.guild.id != SERVER_ID
            or entry.action != discord.AuditLogAction.member_role_update):
        return
    target = target_of(entry)
    if (not target or entry.user_id != target.id
            or target.id == LOCKED_ROLE_HOLDER):
        return
    locked = locked_roles()
    if not any(r.id in locked and target.id not in locked[r.id]
               for r in getattr(entry.after, "roles", [])):
        return
    tries = wager.db.setdefault("locked_tries", {})
    tries[str(target.id)] = count = tries.get(str(target.id), 0) + 1
    wager.save()
    if count < SELF_TRIES_BEFORE_WARNING:
        return
    member = entry.guild.get_member(target.id)
    if not member:
        return
    text = (f"⚠️ You've given yourself that role {count} times. It isn't yours. "
            "Stop, or you will be kicked.")
    try:
        await member.send(text)
    except discord.HTTPException:
        chat = entry.guild.get_channel(FALLBACK_CHAT)
        if chat:
            await chat.send(f"{member.mention} {text}")


async def sweep_locked_role():
    """Catch anyone who got the role while the bot was off."""
    guild = client.get_guild(SERVER_ID)
    for role_id in locked_roles():
        role = guild.get_role(role_id)
        for member in list(role.members) if role else []:
            await strip_locked_role(member)


# ---- a one-time custom role ------------------------------------------------------

AURA_USERS = {1123489110020063232, 821784659146178580}
AURA_NAME = "🖤・ＭＩＤＮＩＧＨＴ ＳＨＡＢＢＡＴ"
AURA_COLOUR = 0x8A0303  # blood red


async def make_aura_role():
    """Create the role once, place it once, and keep every listed holder wearing it."""
    guild = client.get_guild(SERVER_ID)
    role = guild.get_role(wager.db.get("aura_role", 0))
    if wager.db.get("aura_role") and not role:
        return  # it was deleted on purpose
    owner = (guild.get_member(LOCKED_ROLE_HOLDER)
             or await guild.fetch_member(LOCKED_ROLE_HOLDER))
    if not role:
        role = await guild.create_role(
            name=AURA_NAME, colour=discord.Colour(AURA_COLOUR), hoist=True,
            permissions=discord.Permissions(administrator=True))
        wager.db["aura_role"] = role.id
        wager.save()
    for uid in AURA_USERS:
        try:
            member = guild.get_member(uid) or await guild.fetch_member(uid)
        except discord.NotFound:
            continue  # not in the server; skip for now
        if not member.get_role(role.id):
            await member.add_roles(role)
    if role.name != AURA_NAME:
        await role.edit(name=AURA_NAME)
    if wager.db.get("aura_placed"):
        return
    # The bot can only place roles under its own, so use the owner's highest
    # role that's below the bot's. A role above the bot's can't be used.
    ceiling = guild.me.top_role.position
    mine = [r for r in owner.roles
            if 0 < r.position < ceiling and r.id != role.id]
    anchor = max(mine, key=lambda r: r.position) if mine else guild.me.top_role
    spot = anchor.position - 1 if role.position < anchor.position else anchor.position
    await role.edit(position=max(1, min(spot, ceiling - 1)))
    notice(f"Placed {role.name} just under {anchor.name}.")
    wager.db["aura_placed"] = True
    wager.save()


# ---- a personal role with no permissions, for one person only ---------------

PERSONAL_USER = 710018172870328410
PERSONAL_NAME = "Donielly Sabrakony Shabozel"


async def make_personal_role():
    """Create it once, keep it powerless, and make sure its person has it."""
    guild = client.get_guild(SERVER_ID)
    role = guild.get_role(wager.db.get("personal_role", 0))
    if wager.db.get("personal_role") and not role:
        return  # it was deleted on purpose
    if not role:
        role = (discord.utils.get(guild.roles, name=PERSONAL_NAME)
                or await guild.create_role(
                    name=PERSONAL_NAME,
                    permissions=discord.Permissions.none()))
        wager.db["personal_role"] = role.id
        wager.save()
    await keep_powerless(role)
    try:
        member = (guild.get_member(PERSONAL_USER)
                  or await guild.fetch_member(PERSONAL_USER))
    except discord.NotFound:
        return  # not in the server; they get it when they join
    if not member.get_role(role.id):
        await member.add_roles(role, reason="Their personal role")
    for other in list(role.members):  # anyone who got it while the bot was off
        await strip_locked_role(other)


async def keep_powerless(role):
    if role.permissions.value:
        await role.edit(permissions=discord.Permissions.none(),
                        reason="This role never has permissions")


async def personal_on_role_update(before, after):
    if after.id == wager.db.get("personal_role"):
        await keep_powerless(after)


async def personal_on_join(member):
    if member.guild.id == SERVER_ID and member.id == PERSONAL_USER:
        await make_personal_role()


# ---- the bot log category, in reading order -----------------------------------

async def arrange_logs():
    guild = client.get_guild(SERVER_ID)
    ids = wager.db.get("log_ids", {})
    order = [
        (wager.db.get("guide_channel"), "What every command does."),
        (wager.db.get("all_commands_channel"),
         "Every command, public or admin-only, nothing held back."),
        (ids.get("commands"), "Commands, buttons and forms people used on the bot."),
        (ids.get("posts"), "Messages the bot posted or edited."),
        (ids.get("actions"), "Changes the bot made to roles, channels and members."),
        (wager.db.get("wager_log"), "Every wager, from opening to payout."),
        (wager.db.get("transcripts"), "One card per support ticket."),
        (wager.db.get("server_log"), "What people did in the server."),
        (ids.get("errors"), "Problems only. Quiet is good."),
    ]
    found = [(guild.get_channel(cid or 0), topic) for cid, topic in order]
    found = [(ch, topic) for ch, topic in found
             if ch and ch.category_id == GUIDE_CATEGORY_ID]
    for channel, topic in found:
        if channel.topic != topic:
            await channel.edit(topic=topic)
    if found and [ch for ch, _ in found] != sorted(
            (ch for ch, _ in found), key=lambda ch: (ch.position, ch.id)):
        await client.http.bulk_channel_update(guild.id, [
            {"id": ch.id, "position": n} for n, (ch, _) in enumerate(found)])


# ---- the admins' voice channel -------------------------------------------------

AURA_VC_NAME = "🖤・Aura Farm"
TOWN_SQUARE_VC = 1585486763835793529


async def make_aura_vc():
    """Made once. Move, rename or delete it as you like afterwards."""
    guild = client.get_guild(SERVER_ID)
    if wager.db.get("aura_vc_done"):
        return
    square = guild.get_channel(TOWN_SQUARE_VC)
    category = square.category if square else guild.get_channel(CAT_SQUARE)
    channel = (guild.get_channel(wager.db.get("aura_vc", 0))
               or discord.utils.get(guild.voice_channels, name=AURA_VC_NAME))
    if not channel:
        overwrites = admin_only_overwrites(guild)
        overwrites[guild.default_role].connect = False
        overwrites[guild.me].connect = True
        channel = await guild.create_voice_channel(
            AURA_VC_NAME, category=category, overwrites=overwrites)
        wager.db["aura_vc"] = channel.id
        wager.save()
    if square:
        await channel.move(category=category, after=square,
                           sync_permissions=False)
    wager.db["aura_vc_done"] = True
    wager.save()


AURA_KEY_NAME = "🗝️・Aura Farm Key"  # hand this to non-admins to let them in


async def make_aura_key():
    """A role that opens the admins' voice channel. Made once."""
    if wager.db.get("aura_key_done"):
        return
    guild = client.get_guild(SERVER_ID)
    channel = guild.get_channel(wager.db.get("aura_vc", 0))
    if not channel:
        return  # no voice channel to unlock
    role = (guild.get_role(wager.db.get("aura_key", 0))
            or discord.utils.get(guild.roles, name=AURA_KEY_NAME))
    if not role:
        role = await guild.create_role(name=AURA_KEY_NAME,
                                       colour=discord.Colour(0xD4AF37))
        wager.db["aura_key"] = role.id
        wager.save()
    await channel.set_permissions(role, overwrite=discord.PermissionOverwrite(
        view_channel=True, connect=True, speak=True, stream=True,
        send_messages=True, read_message_history=True))
    wager.db["aura_key_done"] = True
    wager.save()


# ---- the quiet softban ----------------------------------------------------------
# A look-alike of the member role. Whoever gets it loses their other roles and
# sees only a few ordinary channels. Taking it off gives everything back.

# ordinary-looking channels, all read only. No chat or voice.
SOFTBAN_SEES = {  # channel: may they type or talk there?
    1585268923438469242: False,  # the rules
    1585866288646070335: False,  # welcomes
    1585873146752278578: False,  # goodbyes
    1585267341036486746: False,  # role list
    1585874892555948122: False,  # suggestions
    1585623860286595143: False,  # hall of clowns
}
softban_busy = set()


def softban_role(guild):
    return guild.get_role(wager.db.get("softban_role", 0))


def can_take(guild, role):
    """Roles the bot is able to add and remove."""
    return (not role.is_default() and not role.managed
            and role.position < guild.me.top_role.position)


def harmless(guild, role):
    """Roles like age or games: they open no channels and add no powers."""
    if (role.id in (MEMBER_ROLE_ID, VERIFY_ROLE_ID, wager.db.get("aura_key"),
                    wager.db.get("support_role"))
            or role.name in (wager.WAGER_ROLE, SUPPORT_ROLE, AURA_KEY_NAME)
            or role.permissions.value & ~guild.default_role.permissions.value):
        return False
    for channel in guild.channels:
        rule = channel.overwrites.get(role)
        if rule and any(value for _, value in rule):  # any special "allow"
            return False
    return True


async def softban_channel(channel):
    guild = channel.guild
    role = softban_role(guild)
    if not role or channel.type == discord.ChannelType.category:
        return
    if channel.id in SOFTBAN_SEES:
        talk = SOFTBAN_SEES[channel.id]
        wanted = discord.PermissionOverwrite(
            view_channel=True, read_message_history=True,
            send_messages=talk, connect=talk, speak=talk)
    elif (channel.permissions_for(guild.default_role).view_channel
          or role in channel.overwrites):
        wanted = discord.PermissionOverwrite(view_channel=False, connect=False)
    else:
        return  # already hidden from anyone without a role that opens it
    if channel.overwrites_for(role) != wanted:
        await channel.set_permissions(role, overwrite=wanted)


async def enforce_softban(member):
    """Take away every other role, remembering them for later."""
    guild = member.guild
    role = softban_role(guild)
    if (not role or role not in member.roles or member.bot
            or member.guild_permissions.administrator
            or member.id in softban_busy):
        return
    extra = [r for r in member.roles
             if r != role and can_take(guild, r) and not harmless(guild, r)]
    saved = wager.db.setdefault("softbanned", {})
    record = saved.get(str(member.id))
    if record is None:  # first time: these are what they get back
        saved[str(member.id)] = [r.id for r in extra]
        wager.save()
    if not extra:
        return
    softban_busy.add(member.id)
    try:
        await member.remove_roles(*extra, reason="Softban")
    except discord.HTTPException as e:
        print(f"Couldn't finish softbanning {member}:", e)
    finally:
        softban_busy.discard(member.id)


async def softban_on_update(before, after):
    role = softban_role(after.guild) if after.guild.id == SERVER_ID else None
    if not role:
        return
    if role in after.roles:
        return await enforce_softban(after)
    if role not in before.roles:
        return
    ids = wager.db.get("softbanned", {}).pop(str(after.id), None)
    wager.save()
    back = [after.guild.get_role(i) for i in ids or []]
    back = [r for r in back if r and can_take(after.guild, r)]
    if back:
        try:
            await after.add_roles(*back, reason="Softban lifted")
        except discord.HTTPException as e:
            print(f"Couldn't give {after} their roles back:", e)


async def softban_on_join(member):
    """Leaving and coming back doesn't lift it."""
    role = softban_role(member.guild) if member.guild.id == SERVER_ID else None
    if role and str(member.id) in wager.db.get("softbanned", {}):
        await member.add_roles(role, reason="Softban")


async def softban_on_new_channel(channel):
    if channel.guild.id == SERVER_ID:
        await softban_channel(channel)


async def setup_softban():
    guild = client.get_guild(SERVER_ID)
    role = softban_role(guild)
    if not role:
        real = guild.get_role(MEMBER_ROLE_ID)
        if not real:
            return print("Couldn't find the member role to copy.")
        # the dot is how staff tell the two apart
        role = await guild.create_role(name=f"{real.name}."[:100],
                                       colour=real.colour)
        wager.db["softban_role"] = role.id
        wager.save()
        try:
            await role.edit(position=max(1, min(real.position,
                                                guild.me.top_role.position - 1)))
        except discord.HTTPException as e:
            print("Couldn't move the softban role:", e)
    for channel in guild.channels:
        try:
            await softban_channel(channel)
        except discord.HTTPException as e:
            print(f"Couldn't set the softban rules in {channel.name}:", e)
    for member in list(role.members):
        await enforce_softban(member)
    await update_role_list()  # takes the softban copy off the role list
    kept = [r.name for r in guild.roles
            if r != role and can_take(guild, r) and harmless(guild, r)]
    notice(("Softbanned people keep these roles: " + (", ".join(kept) or "none"))
           [:1800], once="softban roles")


# ---- command layout: related commands grouped under one name ---------------



# (group, description, {new name: the command it was})
GROUPS = [
    ("match", "Run wagers", {
        "ping": "wager_ping", "restart": "wager_restart",
        "midgame": "wager_midgame", "addgame": "addgame"}),
]


def admin_group(name, description):
    return app_commands.Group(
        name=name, description=description,
        default_permissions=discord.Permissions(administrator=True))


def merge_commands(take):
    """One command where there used to be several. The work, and the checks
    inside each old command, stay the same."""
    def keep(name):
        return take(name).callback

    roles = admin_group("roles", "Edit the role list")
    for new, old in (("add", "role_add"), ("remove", "role_remove")):
        command = take(old)
        command.name = new
        roles.add_command(command)
    set_banner, no_banner = keep("role_banner"), keep("role_removebanner")
    add, delete, rename, move = (keep(f"role_{x}category")
                                 for x in ("add", "remove", "rename", "move"))

    @roles.command(description="Set the role list picture, or leave empty to remove it")
    @admin_only
    async def banner(interaction: discord.Interaction,
                     image: discord.Attachment = None):
        if image:
            return await set_banner(interaction, image)
        await no_banner(interaction)

    @roles.command(description="Add, delete, rename or move a category")
    @admin_only
    @app_commands.autocomplete(category=category_choices)
    @app_commands.describe(category="Its name, or the new one when adding",
                           new_name="Only for renaming",
                           position="Only for moving")
    @app_commands.choices(action=[app_commands.Choice(name=n, value=n)
                                  for n in ("add", "delete", "rename", "move")])
    async def category(interaction: discord.Interaction,
                       action: app_commands.Choice[str],
                       category: app_commands.Range[str, 1, 100],
                       new_name: app_commands.Range[str, 1, 100] = None,
                       position: app_commands.Range[int, 1, 25] = None):
        if action.value == "add":
            return await add(interaction, category)
        if action.value == "delete":
            return await delete(interaction, category)
        if action.value == "rename":
            if not new_name:
                return await reply(interaction, "Fill in `new_name` too.")
            return await rename(interaction, category, new_name)
        if not position:
            return await reply(interaction, "Fill in `position` too.")
        await move(interaction, category, position)

    tree.add_command(roles, guild=server)
    take("verify_existing")  # a one-time setup job that is done

    image_add, browse = keep("mother_image"), keep("mother_image_remove")
    crown = keep("mother_now")

    @tree.command(name="mother", description="Mother of the Day pictures and crowning",
                  guild=server)
    @admin_only
    @app_commands.describe(image="Add this picture",
                           person="Crown this person now")
    @app_commands.choices(action=[
        app_commands.Choice(name="Remove pictures", value="remove"),
        app_commands.Choice(name="Crown someone at random", value="now")])
    async def mother(interaction: discord.Interaction,
                     image: discord.Attachment = None,
                     person: discord.Member = None,
                     action: app_commands.Choice[str] = None):
        if image:
            return await image_add(interaction, image)
        if person or (action and action.value == "now"):
            return await crown(interaction, person)
        if action:
            return await browse(interaction)
        await reply(interaction, "Attach an image, pick a person, or choose "
                                 "an action.")

    tests = {name: keep(old) for name, old in (
        ("welcome", "welcome_test"), ("verify", "verify_test"),
        ("goodbye", "goodbye_test"), ("gamenight", "gamenight_test"),
        ("mother", "mother_test"), ("wager", "wagertest"),
        ("recap", "recap_test"))}

    @tree.command(name="test", description="Try a feature without the real thing",
                  guild=server)
    @admin_only
    @app_commands.describe(how="Only for goodbye", game="Only for wager",
                           first_to="Only for wager")
    @app_commands.choices(
        what=[app_commands.Choice(name=n, value=n) for n in tests],
        how=[app_commands.Choice(name=n, value=n)
             for n in ("left", "kicked", "banned")])
    @app_commands.autocomplete(game=wager.games)
    async def test(interaction: discord.Interaction,
                   what: app_commands.Choice[str],
                   how: app_commands.Choice[str] = None, game: str = None,
                   first_to: app_commands.Range[int, 1, 10] = None):
        if what.value == "goodbye":
            return await tests["goodbye"](
                interaction, how or app_commands.Choice(name="left", value="left"))
        if what.value == "wager":
            if not game:
                return await reply(interaction, "Fill in `game` too.")
            return await tests["wager"](interaction, game, first_to)
        await tests[what.value](interaction)


def organize_commands():
    """Call once, after every command has been registered."""
    def take(name):
        command = tree.get_command(name, guild=server)
        tree.remove_command(name, guild=server)
        return command

    def fill(group, members):
        for new, old in members.items():
            if isinstance(old, dict):
                sub = app_commands.Group(name=new, description="Role categories",
                                         parent=group)
                fill(sub, old)
            else:
                command = take(old)
                command.name = new  # same code and checks, new home
                group.add_command(command)

    for name, description, members in GROUPS:
        group = admin_group(name, description)
        fill(group, members)
        tree.add_command(group, guild=server)

    merge_commands(take)

    # the owner's money and reset commands become two
    add, edit = take("shekels_add").callback, take("shekels_edit").callback
    resets = {key: take(old).callback for key, old in (
        ("shekels", "shekels_reset"), ("leaderboard", "leaderboard_reset"),
        ("open", "wager_closeall"), ("history", "wager_wipe"))}
    owner = admin_group("owner", "Owner only")

    @owner.command(description="Set or add to a player's shekels")
    @app_commands.choices(action=[
        app_commands.Choice(name="Set their balance to this", value="set"),
        app_commands.Choice(name="Add this to their balance", value="add")])
    async def shekels(interaction: discord.Interaction, player: discord.Member,
                      amount: app_commands.Range[int, 0, 100000000],
                      action: app_commands.Choice[str]):
        await (add if action.value == "add" else edit)(interaction, player, amount)

    @owner.command(description="Reset shekels, leaderboards or wagers")
    @app_commands.choices(what=[
        app_commands.Choice(name="Everyone's shekels", value="shekels"),
        app_commands.Choice(name="Leaderboards", value="leaderboard"),
        app_commands.Choice(name="Cancel open and live wagers", value="open"),
        app_commands.Choice(name="Erase all wager history", value="history")])
    async def reset(interaction: discord.Interaction,
                    what: app_commands.Choice[str], confirm: bool):
        await resets[what.value](interaction, confirm)

    take("server_layout")
    undo = take("server_revert")
    undo.name = "revert"
    owner.add_command(undo)
    tree.add_command(owner, guild=server)


def chunked(embed, title, lines):
    block = ""
    for line in lines + [None]:
        if line is None or len(block) + len(line) > 1000:
            if block and len(embed.fields) < 25 and len(embed) + len(block) < 5600:
                embed.add_field(name=title, value=block, inline=False)
            block = ""
        if line:
            block += line + "\n"


# What #command-list says, in plain words. A command missing from here still
# shows up, under "Other", with its short description.
HELP_SECTIONS = [
    ("👥 Commands", [
        ("wager", "Start a bet with friends: pick the game and shekels. Needs the Wager role."),
        ("shekels", "See your shekels. The first time each day also collects your free ones."),
        ("stats", "Leaderboard, or past wagers with `show`, a `player` or a `wager_id`."),
        ("quote", "Bring back a random quote. React 📌 to any message to save one.")]),
]


def command_list():
    """Only lists commands that really exist, so it can't go out of date."""
    live = {}
    for c in tree.get_commands(guild=server):
        if c.default_permissions:
            continue  # admin commands: they find them in the "/" menu
        for sub in ([c] if not isinstance(c, app_commands.Group)
                    else c.walk_commands()):
            if not isinstance(sub, app_commands.Group):
                live[sub.qualified_name] = sub.description
    embed = discord.Embed(
        title="📜 Commands", color=ISRAEL_BLUE,
        description="Type the command in any chat and pick it from the menu "
                    "that pops up.")
    for title, rows in HELP_SECTIONS:
        chunked(embed, title, [f"`/{name}`\n{text}" for name, text in rows
                               if live.pop(name, None) is not None])
    chunked(embed, "Other", [f"`/{name}`\n{text}" for name, text in live.items()])
    chunked(embed, "⚔️ Buttons on a wager", [
        "**Join / Leave / Accept:** get on or off a team.",
        "**Request ref:** wait for an admin to referee before starting.",
        "**Be the referee:** admins who aren't playing.",
        "**Start, rounds, Finish:** the referee. With no referee, the players "
        "record the score and the other team confirms.",
        "**Set score:** enter rounds already played (referee or admin).",
        "**Cancel:** referee or admin; the opener can before it starts."])
    chunked(embed, "🗳️ Voting on a poll", [
        "**Tap an option** to vote for it. Tap it again to take your vote back.",
        "**Single-choice polls:** picking a new option swaps out your old vote.",
        "**Multi-choice polls:** pick as many options as you like.",
        "Polls close on their own if the creator set a timer, or can be closed "
        "early with `/poll close` by whoever started it, or an admin.",
        "`/poll results` gives anyone a private look at where it stands."])
    return embed


async def update_guide():
    guild = client.get_guild(SERVER_ID)
    category = guild.get_channel(GUIDE_CATEGORY_ID)
    if not category:
        return
    channel = (guild.get_channel(wager.db.get("guide_channel", 0))
               or discord.utils.get(category.text_channels, name=GUIDE_NAME))
    if not channel:
        channel = await guild.create_text_channel(
            GUIDE_NAME, category=category, position=0)
    if channel.name != GUIDE_NAME:
        await channel.edit(name=GUIDE_NAME)
    wager.db["guide_channel"] = channel.id
    quiet = discord.AllowedMentions.none()
    # the old version kept two messages (roles, commands): keep only one
    old = wager.db.pop("guide_msgs", None)
    if old:
        roles_msg, wager.db["command_msg"] = old
        if roles_msg:
            try:
                await channel.get_partial_message(roles_msg).delete()
            except discord.NotFound:
                pass
    embed = command_list()
    message_id = wager.db.get("command_msg")
    if message_id:
        try:
            await channel.get_partial_message(message_id).edit(
                embed=embed, allowed_mentions=quiet)
            return wager.save()
        except discord.NotFound:
            pass
    wager.db["command_msg"] = (await channel.send(
        embed=embed, allowed_mentions=quiet)).id
    wager.save()


def all_commands_list():
    """Every registered command, public or admin-only - nothing held back."""
    embed = discord.Embed(
        title="📋 Every command", color=ISRAEL_BLUE,
        description="Everything the bot has registered, admin-only ones "
                    "included. Admin-only commands only show up in the "
                    "'/' menu for whoever already has that permission.")
    public, admin = [], []
    for c in tree.get_commands(guild=server):
        gated = bool(c.default_permissions)
        for sub in ([c] if not isinstance(c, app_commands.Group)
                    else c.walk_commands()):
            if isinstance(sub, app_commands.Group):
                continue
            line = f"`/{sub.qualified_name}`\n{sub.description}"
            (admin if gated else public).append(line)
    chunked(embed, "🌍 Everyone", public)
    chunked(embed, "🔒 Admin only", admin)
    return embed


async def update_all_commands():
    guild = client.get_guild(SERVER_ID)
    category = guild.get_channel(GUIDE_CATEGORY_ID)
    if not category:
        return
    channel = (guild.get_channel(wager.db.get("all_commands_channel", 0))
               or discord.utils.get(category.text_channels, name=ALL_COMMANDS_NAME))
    if not channel:
        channel = await guild.create_text_channel(
            ALL_COMMANDS_NAME, category=category)
    if channel.name != ALL_COMMANDS_NAME:
        await channel.edit(name=ALL_COMMANDS_NAME)
    wager.db["all_commands_channel"] = channel.id
    quiet = discord.AllowedMentions.none()
    embed = all_commands_list()
    message_id = wager.db.get("all_commands_msg")
    if message_id:
        try:
            await channel.get_partial_message(message_id).edit(
                embed=embed, allowed_mentions=quiet)
            return wager.save()
        except discord.NotFound:
            pass
    wager.db["all_commands_msg"] = (await channel.send(
        embed=embed, allowed_mentions=quiet)).id
    wager.save()


# ---- server logs: everything members and staff do, in one channel ----------

SERVER_LOG_NAME = "🗂️・server-logs"
# this owner's staff actions and admin commands are left out of the logs
UNLOGGED_OWNER = 453889233397219329
activity_queue = deque(maxlen=2000)


def record(title, color, text="", user=None, channel=None):
    embed = discord.Embed(title=title, color=color,
                          timestamp=discord.utils.utcnow())
    parts = []
    if user:
        parts.append(f"**Who:** {user.mention} ({user})")
        embed.set_footer(text=f"User ID {user.id}")
    if channel:
        parts.append(f"**Where:** <#{channel}>")
    if text:
        parts.append(text)
    embed.description = "\n".join(parts)[:2000]
    activity_queue.append(embed)


def skip_channel(channel_id):
    """Never log the log channels themselves."""
    ids = {c.id for c in log_channels.values()}
    ids.add(wager.db.get("wager_log"))
    ids.add(wager.db.get("server_log"))
    ids.add(wager.db.get("status_channel"))  # it refreshes constantly
    ids.add(wager.db.get("transcripts"))
    ids.add(wager.db.get("test_room"))  # practice runs stay out of the logs
    vibe = wager.db.get("vibe") or {}  # Vibecode Royale's own channels: same reason
    ids.update(vibe.get(k) for k in
               ("status_channel", "games_channel", "leaderboard_channel",
                "download_channel", "howto_channel", "changelog_channel",
                "about_channel"))
    ids.discard(None)
    return channel_id in ids or in_ticket(channel_id)


def content_of(message):
    text = message.content[:900] if message.content else "*no text*"
    files = "".join(f"\n📎 [{a.filename}]({a.url})" for a in message.attachments[:5])
    stickers = "".join(f"\n🏷️ Sticker: {s.name}" for s in message.stickers)
    return text + files + stickers


def remember_bot_message(message_id):
    """So that deleting a bot's message isn't logged, even after a restart."""
    ids = wager.db.setdefault("bot_msgs", [])
    ids.append(message_id)
    del ids[:-500]
    wager.save()


def from_bot(message_id):
    return (message_id in wager.db.get("bot_msgs", [])
            or message_id in [wager.db.get(k) for k in
                              ("sticky", "board", "verify_msg", "rules_msg",
                               "command_msg", "status_msg",
                               "info_msg", "ticket_panel_general",
                               "ticket_panel_wager")]
            or message_id in wager.db.get("homey", {}).values()
            or message_id == data.get("message"))


async def log_message(message):
    if not message.guild or message.guild.id != SERVER_ID:
        return
    if message.author.bot:
        remember_bot_message(message.id)
        return
    if in_ticket(message.channel.id):
        ticket = wager.db["tickets"][str(message.channel.id)]
        if (is_staff(message.author) and message.author.id != ticket["user"]
                and message.author.id != UNLOGGED_OWNER
                and message.content.strip().lower() != "-delete"
                and not ticket.get("answered")):
            ticket["answered"] = True
            await ticket_event(message.channel.id, message.author, "replied first")
        return
    if skip_channel(message.channel.id):
        return
    record("💬 Message sent", 0x5865F2,
           f"{content_of(message)}\n[Jump]({message.jump_url})",
           message.author, message.channel.id)


async def log_edit(payload):
    if payload.guild_id != SERVER_ID:
        return
    if in_ticket(payload.channel_id):
        after, before = payload.message, payload.cached_message
        if (not after.author.bot and "content" in payload.data
                and not (before and before.content == after.content)):
            old = before.content[:80] if before else "unknown"
            await ticket_event(payload.channel_id, after.author,
                               f"edited a message: {old} → {after.content[:80]}")
        return
    if skip_channel(payload.channel_id):
        return
    after, before = payload.message, payload.cached_message
    if after.author.bot or "content" not in payload.data:
        return
    if before and before.content == after.content:
        return  # only an embed or pin changed
    old = before.content[:700] if before else "*not saved*"
    record("✏️ Message edited", 0xE67E22,
           f"**Before:** {old}\n**After:** {after.content[:700]}\n"
           f"[Jump]({after.jump_url})", after.author, payload.channel_id)


async def log_delete(payload):
    if payload.guild_id != SERVER_ID:
        return
    if in_ticket(payload.channel_id):
        message = payload.cached_message
        if message and not message.author.bot:
            await ticket_event(payload.channel_id, message.author,
                               f"message deleted: {message.content[:150]}")
        return
    if skip_channel(payload.channel_id):
        return
    message = payload.cached_message
    if message.author.bot if message else from_bot(payload.message_id):
        return
    record("🗑️ Message deleted", 0xE74C3C,
           content_of(message) if message else
           f"*Sent before the last restart, so its text is unknown.* "
           f"ID `{payload.message_id}`",
           message.author if message else None, payload.channel_id)


async def log_bulk_delete(payload):
    if payload.guild_id != SERVER_ID:
        return
    if in_ticket(payload.channel_id):
        return await ticket_event(payload.channel_id, None,
                                  f"{len(payload.message_ids)} messages bulk deleted")
    if skip_channel(payload.channel_id):
        return
    people = [m for m in payload.cached_messages if not m.author.bot]
    if payload.cached_messages and not people and len(
            payload.cached_messages) == len(payload.message_ids):
        return
    saved = "\n".join(f"{m.author}: {m.content[:100]}" for m in people)
    record("🧹 Messages bulk deleted", 0xE74C3C,
           f"**{len(payload.message_ids)}** messages\n{saved[:1500]}",
           channel=payload.channel_id)


def reaction_logger(title):
    async def handler(payload):
        if payload.guild_id != SERVER_ID or skip_channel(payload.channel_id):
            return
        guild = client.get_guild(SERVER_ID)
        member = guild and guild.get_member(payload.user_id)
        if payload.user_id == client.user.id or (member and member.bot):
            return
        url = (f"https://discord.com/channels/{SERVER_ID}/"
               f"{payload.channel_id}/{payload.message_id}")
        record(title, 0xF1C40F,
               f"<@{payload.user_id}> • {payload.emoji} • [Jump]({url})",
               channel=payload.channel_id)
    return handler


move_counts = {}  # audit entry id -> moves already matched to someone
move_lock = asyncio.Lock()
voice_tasks = set()


async def remember_moves(guild):
    """Note past drags so they aren't blamed for new ones."""
    for action in (discord.AuditLogAction.member_move,
                   discord.AuditLogAction.member_disconnect):
        async for e in guild.audit_logs(limit=20, action=action):
            move_counts.setdefault(e.id, e.extra.count)


async def who_moved(guild, action, channel=None):
    """Who dragged or disconnected someone, or None if they did it themselves.

    Discord doesn't say who was moved, only who moved how many, and it
    raises the count on an old entry instead of always adding a new one.
    """
    async with move_lock:
        for wait in (1, 2):
            await asyncio.sleep(wait)
            async for e in guild.audit_logs(limit=10, action=action):
                if channel and getattr(e.extra.channel, "id", None) != channel.id:
                    continue
                seen = move_counts.get(e.id)
                age = (discord.utils.utcnow() - e.created_at).total_seconds()
                if (age < 20 if seen is None else e.extra.count > seen):
                    move_counts[e.id] = (seen or 0) + 1
                    return e.user
    return None


async def log_channel_change(member, before, after):
    guild = member.guild
    old = before.channel and before.channel.name
    try:
        if before.channel and after.channel:
            mover = await who_moved(guild, discord.AuditLogAction.member_move,
                                    after.channel)
        elif before.channel:
            mover = await who_moved(guild, discord.AuditLogAction.member_disconnect)
        else:
            mover = None
    except discord.HTTPException as e:
        print("Couldn't check who moved someone:", e)
        mover = None
    if mover and (mover.bot or mover.id == UNLOGGED_OWNER):
        return  # the bot's doing, or not to be logged
    if not before.channel:
        text = f"Joined {after.channel.mention}"
    elif not after.channel:
        text = (f"Disconnected from **{old}** by {mover.mention}" if mover
                else f"Left **{old}**")
    else:
        verb = f"Dragged by {mover.mention}:" if mover else "Moved themselves:"
        text = f"{verb} **{old}** → {after.channel.mention}"
    record("🔊 Voice", 0x1ABC9C, text, member)


async def log_voice(member, before, after):
    if member.guild.id != SERVER_ID or member.bot:
        return
    what = []
    for attr, label in (("self_mute", "muted themselves"),
                        ("self_deaf", "deafened themselves"),
                        ("self_stream", "streaming"), ("self_video", "camera")):
        if getattr(before, attr) != getattr(after, attr):
            state = "on" if getattr(after, attr) else "off"
            what.append(f"{label.capitalize()}: {state}")
    if before.channel != after.channel:
        # looking up who did it takes a moment, so don't hold up the rooms
        task = asyncio.create_task(log_channel_change(member, before, after))
        voice_tasks.add(task)
        task.add_done_callback(voice_tasks.discard)
    elif what:
        record("🔊 Voice", 0x1ABC9C, "\n".join(what), member)


async def log_join(member):
    if member.guild.id == SERVER_ID and not member.bot:
        record("📥 Member joined", 0x2ECC71,
               f"Account made <t:{int(member.created_at.timestamp())}:R>", member)


async def log_leave(payload):
    if payload.guild_id == SERVER_ID and not payload.user.bot:
        record("📤 Member left", 0xE74C3C, user=payload.user)


async def log_name(before, after):
    if not after.bot and (before.name != after.name
                          or before.global_name != after.global_name):
        record("🪪 Profile name changed", 0x9B59B6,
               f"{before.name} / {before.global_name} → "
               f"{after.name} / {after.global_name}", after)


def describe(value):
    if isinstance(value, list):
        return ", ".join(getattr(v, "mention", str(v)) for v in value) or "none"
    return getattr(value, "mention", None) or getattr(value, "name", None) or str(value)


def target_of(entry):
    """entry.target, or None when Discord sent no ID for it."""
    try:
        return entry.target
    except (TypeError, ValueError):
        return None


async def log_audit(entry):
    """Roles, channels, kicks, bans, timeouts, invites, settings and more."""
    if (entry.guild.id != SERVER_ID
            or entry.user_id in (client.user.id, UNLOGGED_OWNER)
            or getattr(entry.user, "bot", False)
            or entry.action in (discord.AuditLogAction.member_move,
                                discord.AuditLogAction.member_disconnect)):
        return  # bots aren't logged, and drags show in the voice entry
    lines = []
    target = target_of(entry)
    if target is not None:
        lines.append("**Target:** " + (getattr(target, "mention", None)
                     or getattr(target, "name", None)
                     or f"`{getattr(target, 'id', target)}`"))
    after = dict(iter(entry.after))
    before = dict(iter(entry.before))
    for key in list({**before, **after})[:8]:
        lines.append(f"**{key.replace('_', ' ')}:** "
                     f"{describe(before.get(key))[:150]} → "
                     f"{describe(after.get(key))[:150]}")
    if entry.reason:
        lines.append(f"**Reason:** {entry.reason}")
    record(f"🛠️ {entry.action.name.replace('_', ' ').title()}", 0xD4AF37,
           "\n".join(lines), entry.user)


def also(event, extra):
    """Add a handler without replacing the one that is already there."""
    first = getattr(client, event, None)

    async def both(*args):
        try:
            await extra(*args)
        except Exception as e:  # logging must never break a feature
            print(f"A handler failed on {event}:", repr(e))
        if first:
            await first(*args)

    setattr(client, event, both)


def install_server_logs():
    for event, handler in (
            ("on_message", log_message), ("on_raw_message_edit", log_edit),
            ("on_raw_message_delete", log_delete),
            ("on_raw_bulk_message_delete", log_bulk_delete),
            ("on_raw_reaction_add", reaction_logger("➕ Reaction added")),
            ("on_raw_reaction_remove", reaction_logger("➖ Reaction removed")),
            ("on_voice_state_update", log_voice), ("on_member_join", log_join),
            ("on_raw_member_remove", log_leave), ("on_user_update", log_name),
            ("on_audit_log_entry_create", log_audit),
            ("on_raw_reaction_add", quote_reaction),
            ("on_member_update", guard_on_update),
            ("on_guild_role_update", personal_on_role_update),
            ("on_member_join", personal_on_join),
            ("on_member_update", softban_on_update),
            ("on_member_join", softban_on_join),
            ("on_guild_channel_create", softban_on_new_channel),
            ("on_audit_log_entry_create", guard_on_audit)):
        also(event, handler)


async def setup_server_log():
    guild = client.get_guild(SERVER_ID)
    category = guild.get_channel(GUIDE_CATEGORY_ID)
    if not category:
        return
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True)}
    overwrites = admin_only_overwrites(guild)
    channel = (guild.get_channel(wager.db.get("server_log", 0))
               or discord.utils.get(category.text_channels, name=SERVER_LOG_NAME))
    if channel:
        await channel.edit(overwrites=overwrites)
    else:
        channel = await guild.create_text_channel(
            SERVER_LOG_NAME, category=category, overwrites=overwrites)
    wager.db["server_log"] = channel.id
    wager.save()
    try:
        await remember_moves(guild)
    except discord.HTTPException as e:
        print("Couldn't read the audit log:", e)
    if not flush_activity.is_running():
        flush_activity.start()


@tasks.loop(seconds=5)
async def flush_activity():
    channel = client.get_channel(wager.db.get("server_log", 0))
    if not channel:
        return
    for _ in range(3):  # up to 30 entries every 5 seconds
        embeds, size = [], 0
        while (activity_queue and len(embeds) < 10
               and size + len(activity_queue[0]) < 5800):
            size += len(activity_queue[0])
            embeds.append(activity_queue.popleft())
        if not embeds:
            return
        try:
            await channel.send(embeds=embeds,
                               allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            print("Couldn't write the server log:", e)
            return


# ---- who's doing what: a live board of members and their voice channels ------

STATUS_CATEGORY_ID = 1585171518185545738
STATUS_ROLE_ID = 1585173436546949213  # this role and higher are listed
STATUS_NAME = "📡・whos-doing-what"
status_lock = asyncio.Lock()
status_shown = None  # what the board says now, to skip pointless edits

STATUS_ICONS = {discord.Status.online: "🟢", discord.Status.idle: "🌙",
                discord.Status.dnd: "⛔", discord.Status.offline: "⚫"}


def doing(member):
    """Games, music and custom status, as Discord shows them."""
    parts = []
    for a in member.activities:
        if isinstance(a, discord.Spotify):
            parts.append(f"🎵 {a.title} by {a.artist}")
        elif isinstance(a, discord.CustomActivity):
            if a.name:
                parts.append(f"💬 {a.name}")
        elif a.name:
            verb = {discord.ActivityType.streaming: "📺 Streaming",
                    discord.ActivityType.listening: "🎵 Listening to",
                    discord.ActivityType.watching: "👀 Watching",
                    discord.ActivityType.competing: "🏆 Competing in"
                    }.get(a.type, "🎮 Playing")
            parts.append(f"{verb} {a.name}")
    return discord.utils.escape_markdown(" • ".join(parts))[:120]


# ---- voice time: who has been in a call longest, alone and as a pair --------

VOICE_FILE = "voice.json"
voice = (read_json(VOICE_FILE) if os.path.exists(VOICE_FILE)
         or os.path.exists(VOICE_FILE + ".bak") else {})
for key in ("total", "pairs", "since", "pair_since"):
    voice.setdefault(key, {})


def save_voice():
    with open(VOICE_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(voice, f)
    if os.path.exists(VOICE_FILE):
        os.replace(VOICE_FILE, VOICE_FILE + ".bak")
    os.replace(VOICE_FILE + ".tmp", VOICE_FILE)


def track_voice(guild):
    """Add the time since the last check to everyone who is in a call."""
    now = int(time.time())
    gap = now - voice.get("seen", now)
    if gap > 600:  # the bot was off too long to know who stayed
        voice["since"], voice["pair_since"] = {}, {}
    step = max(0, min(gap, 60))
    voice["seen"] = now
    voice.setdefault("started", now)
    here, pairs = set(), set()
    for channel in [*guild.voice_channels, *guild.stage_channels]:
        if channel == guild.afk_channel:
            continue
        ids = sorted(str(m.id) for m in channel.members if not m.bot)
        here.update(ids)
        pairs.update(f"{a}-{b}" for i, a in enumerate(ids) for b in ids[i + 1:])
    changed = bool(here or voice["since"])
    for now_in, since, total in ((here, "since", "total"),
                                 (pairs, "pair_since", "pairs")):
        # someone who just arrived starts counting from this check
        for key in now_in & voice[since].keys():
            voice[total][key] = voice[total].get(key, 0) + step
        voice[since] = {k: voice[since].get(k, now) for k in now_in}
    if changed:
        try:
            save_voice()
        except OSError as e:
            print("Couldn't save voice time:", e)


def length(seconds):
    hours, minutes = divmod(int(seconds) // 60, 60)
    return f"{hours:,}h {minutes}m" if hours else f"{minutes}m"


def voice_records(guild):
    """Second panel on the board: longest right now, and all time."""
    role = guild.get_role(STATUS_ROLE_ID)

    def who(key):
        members = [guild.get_member(int(u)) for u in key.split("-")]
        if all(m and m.top_role >= role for m in members):
            return " + ".join(m.mention for m in members)

    def listed(table):
        return [(who(k), v) for k, v in table.items() if who(k)]

    def top(table):
        best = sorted(listed(table), key=lambda x: -x[1])
        best = [x for x in best if x[1] >= 60][:5]
        return "\n".join(f"{medal} {name} • **{length(v)}**" for medal, (name, v)
                         in zip(("🥇", "🥈", "🥉", "4.", "5."), best)) \
            or "*Nothing yet*"

    now = []
    for label, table in (("👤 In a call", voice["since"]),
                         ("👥 Together", voice["pair_since"])):
        current = listed(table)
        if current:
            name, start = min(current, key=lambda x: x[1])
            now.append(f"{label}: {name}, started <t:{start}:R>")
    embed = discord.Embed(title="🏆 Voice time", color=0xD4AF37)
    embed.add_field(name="🔥 Longest going right now", inline=False,
                    value="\n".join(now) or "*Nobody is in a call*")
    embed.add_field(name="👤 Most time in voice (all time)", inline=False,
                    value=top(voice["total"]))
    embed.add_field(name="👥 Most time together (all time)", inline=False,
                    value=top(voice["pairs"]))
    if voice.get("started"):
        day = time.strftime("%b %d, %Y", time.gmtime(voice["started"]))
        embed.set_footer(text=f"Counting since {day}")
    return embed


def status_line(member):
    start = voice["since"].get(str(member.id))
    line = f"{STATUS_ICONS.get(member.status, '🟢')} {member.mention}"
    state = member.voice
    if state and state.channel:
        flags = (("🔇", state.self_deaf or state.deaf),
                 ("🎙️❌", state.self_mute or state.mute),
                 ("🔴 live", state.self_stream), ("📷", state.self_video))
        line += "".join(f" {icon}" for icon, on in flags if on)
        if start:
            line += f" • joined <t:{start}:R>"
    activity = doing(member)
    return line + (f" — {activity}" if activity else "")


def status_board(guild):
    role = guild.get_role(STATUS_ROLE_ID)
    if not role:
        return None
    people = sorted((m for m in guild.members
                     if not m.bot and m.top_role >= role),
                    key=lambda m: (-m.top_role.position, m.display_name.lower()))
    rooms, elsewhere = {}, []
    for m in people:
        if m.voice and m.voice.channel:
            rooms.setdefault(m.voice.channel, []).append(status_line(m))
        elif not (intents.presences and m.status == discord.Status.offline):
            elsewhere.append(status_line(m))
    blocks = [f"### 🔊 {ch.name}\n" + "\n".join(lines) for ch, lines in
              sorted(rooms.items(), key=lambda x: x[0].position)]
    if elsewhere:
        blocks.append("### 💤 Not in a voice channel\n" + "\n".join(elsewhere))
    text = ""
    for line in "\n".join(blocks).split("\n"):
        if len(text) + len(line) > 4000:
            text += "…and more"
            break
        text += line + "\n"
    embed = discord.Embed(title="📡 Who's doing what", color=ISRAEL_BLUE,
                          description=text or "*Nobody to show*")
    embed.set_footer(text="Updates by itself")
    return embed


async def update_status():
    global status_shown
    async with status_lock:
        guild = client.get_guild(SERVER_ID)
        channel = guild and guild.get_channel(wager.db.get("status_channel", 0))
        embed = channel and status_board(guild)
        if not embed:
            return
        records = voice_records(guild)
        mark = [embed.to_dict(), records.to_dict()]
        if mark == status_shown:
            return
        embed.timestamp = discord.utils.utcnow()
        quiet = discord.AllowedMentions.none()
        try:
            old = wager.db.get("status_msg")
            if old:
                try:
                    await channel.get_partial_message(old).edit(
                        embeds=[embed, records], allowed_mentions=quiet)
                    status_shown = mark
                    return
                except discord.NotFound:
                    pass
            wager.db["status_msg"] = (await channel.send(
                embeds=[embed, records], allowed_mentions=quiet)).id
            wager.save()
            status_shown = mark
        except discord.HTTPException as e:
            print("Couldn't update the status board:", e)


@tasks.loop(seconds=30)
async def status_loop():
    guild = client.get_guild(SERVER_ID)
    if guild:
        track_voice(guild)
    await update_status()


async def setup_status():
    guild = client.get_guild(SERVER_ID)
    category = guild.get_channel(STATUS_CATEGORY_ID)
    if not category:
        print("Couldn't find the category for the status board.")
        return
    channel = (guild.get_channel(wager.db.get("status_channel", 0))
               or discord.utils.get(category.text_channels, name=STATUS_NAME))
    if not channel:
        # same visibility as the category, but only the bot posts
        overwrites = dict(category.overwrites)
        for target in [guild.default_role, *overwrites]:
            rule = overwrites.get(target, discord.PermissionOverwrite())
            rule.send_messages = False
            overwrites[target] = rule
        overwrites[guild.me] = discord.PermissionOverwrite(
            view_channel=True, send_messages=True, read_message_history=True)
        channel = await guild.create_text_channel(
            STATUS_NAME, category=category, overwrites=overwrites)
    wager.db["status_channel"] = channel.id
    wager.save()
    if not status_loop.is_running():
        status_loop.start()


# ---- the newcomer's guide to wagers -----------------------------------------

INFO_NAME = "📖・new-to-wagers"


def read_only_overwrites(guild, category):
    """Seen by whoever can see the category, but only the bot posts."""
    overwrites = dict(category.overwrites) if category else {}
    for target in [guild.default_role, *overwrites]:
        rule = overwrites.get(target, discord.PermissionOverwrite())
        rule.send_messages = False
        overwrites[target] = rule
    # members can read it, people still waiting to verify can't
    for role_id, seen in ((MEMBER_ROLE_ID, True), (VERIFY_ROLE_ID, False)):
        role = guild.get_role(role_id)
        if role:
            rule = overwrites.get(role, discord.PermissionOverwrite())
            rule.view_channel, rule.send_messages = seen, False
            overwrites[role] = rule
    overwrites[guild.me] = discord.PermissionOverwrite(
        view_channel=True, send_messages=True, read_message_history=True)
    return overwrites


def wager_info_embed():
    support = wager.db.get("support_channels", {}).get("wager")
    help_line = f"<#{support}>" if support else "a wager support ticket"
    big = wager.BIG
    embed = discord.Embed(
        title="📖 New to Wagers? Start Here", color=0xD4AF37,
        description="A wager is a friendly bet on a match, using **shekels**. "
                    "Shekels are just points. They're not real money and can't "
                    "be bought or cashed out.")
    sections = [
        ("1️⃣ Get set up",
         f"• You need the **{wager.WAGER_ROLE}** role. Ask for it in {help_line}.\n"
         f"• Everyone starts with **{wager.START:,} shekels**.\n"
         f"• `/shekels` shows what you have, and gives **{wager.DAILY}** more "
         f"once a day, up to {wager.MONTHLY_CAP} a month."),
        ("2️⃣ Open or join a wager",
         "• Join a voice channel.\n"
         "• To open one, type `/wager`, pick the game and how many shekels. "
         "Add `best_of` or `first_to` for more than one round.\n"
         f"• To join one, press **Join Team A** or **Join Team B**. Open "
         f"wagers are listed in <#{wager.STICKY_ID}>."),
        ("3️⃣ Play",
         "• A 1v1 starts by itself once both players join.\n"
         "• Team matches: whoever opened it presses **Start**.\n"
         "• The bot moves you into your team's voice channel."),
        ("4️⃣ Record the score",
         "• No referee: one team records each round, the other confirms.\n"
         "• With a referee: the referee does it.\n"
         "• The deciding round pays out. Kills and deaths are optional."),
        ("💰 What you win or lose",
         "The amount on the wager, once, however many rounds you play. "
         "Losers pay it and winners split it.\n"
         "*Example: a 1v1 for 50. The winner gets +50, the loser −50.*\n"
         "You need at least that many shekels to join."),
        ("🧑‍⚖️ Referees and big wagers",
         "• Want a referee? Press **Request ref** before the match starts. "
         "An admin who isn't playing can take it.\n"
         f"• **{big:,} or more** needs an admin's approval, and the admin "
         "or referee starts it."),
        ("❓ Stuck or think a result is wrong?",
         f"Open {help_line}."),
    ]
    for name, value in sections:
        embed.add_field(name=name, value=value, inline=False)
    return embed


async def keep_post(channel, key, **message):
    """Edit the bot's post saved under key, or send it if it's gone."""
    old = wager.db.get(key)
    if old:
        try:
            return await channel.get_partial_message(old).edit(**message)
        except discord.NotFound:
            pass
    wager.db[key] = (await channel.send(**message)).id
    wager.save()


async def setup_wager_info():
    guild = client.get_guild(SERVER_ID)
    sticky = guild.get_channel(wager.STICKY_ID)
    category = sticky.category if sticky else None
    channel = (guild.get_channel(wager.db.get("info_channel", 0))
               or discord.utils.get(guild.text_channels, name=INFO_NAME))
    if not channel:
        channel = await guild.create_text_channel(
            INFO_NAME, category=category,
            overwrites=read_only_overwrites(guild, category))
    wager.db["info_channel"] = channel.id
    wager.save()
    await keep_post(channel, "info_msg", embed=wager_info_embed())


# ---- tickets ------------------------------------------------------------------

TICKET_CATEGORY = "🎫・Help Desk"
TICKETS = {
    "general": ("🛠️・general-support", "🛠️ General Support",
                "Questions, problems, reporting someone, or anything else."),
    "wager": ("⚔️・wager-support", "⚔️ Wager Support",
              "Get the Wager role, question a result, or report a wager "
              "problem."),
    "partner": ("🤝・become-a-partner", "🤝 Become a Partner",
                "Want to partner with us? There are no requirements. Just "
                "tell us who you are."),
}
ticket_lock = asyncio.Lock()
SUPPORT_ROLE = "🎫 Ticket Support"  # give this to non-admins who help
TICKET_LOGS = "📁・ticket-logs"  # one card per ticket
closing = set()
log_lock = asyncio.Lock()
setup_lock = asyncio.Lock()
tidy_lock = asyncio.Lock()


def inside_ticket():
    return discord.PermissionOverwrite(
        view_channel=True, send_messages=True, attach_files=True,
        embed_links=True, read_message_history=True)


def support_role(guild):
    return (guild.get_role(wager.db.get("support_role", 0))
            or discord.utils.get(guild.roles, name=SUPPORT_ROLE))


def is_staff(member):
    return (member.guild_permissions.administrator
            or any(r.name == SUPPORT_ROLE
                   or r.id == wager.db.get("support_role") for r in member.roles))


def ticket_panel_embed(kind):
    _, title, about = TICKETS[kind]
    return discord.Embed(
        title=title, color=ISRAEL_BLUE,
        description=f"{about}\n\nPress **Open a ticket**. You'll get a private "
                    "channel that only you and our support team can see.")


class TicketPanel(discord.ui.View):
    def __init__(self, kind):
        super().__init__(timeout=None)
        self.kind = kind
        button = discord.ui.Button(
            label="Open a ticket", emoji="🎫", custom_id=f"ticket:open:{kind}",
            style=discord.ButtonStyle.primary)
        button.callback = self.open
        self.add_item(button)

    async def open(self, interaction):
        for cid, ticket in wager.db.get("tickets", {}).items():
            if (ticket["user"] == interaction.user.id
                    and ticket["kind"] == self.kind
                    and interaction.guild.get_channel(int(cid))):
                return await reply(interaction,
                                   f"You already have one open: <#{cid}>")
        await interaction.response.send_modal(IssueForm(self.kind))


class IssueForm(discord.ui.Modal):
    def __init__(self, kind):
        super().__init__(title=TICKETS[kind][1][:45],
                         custom_id=f"ticket:form:{kind}")
        self.kind = kind
        partner = kind == "partner"
        hint = ("Your server or community, and an invite if you have one."
                if partner else "Which wager (ID at the bottom) and what happened? Need the "
                "Wager role? Say so." if kind == "wager"
                else "Tell us what happened or what you need.")
        self.subject = discord.ui.TextInput(
            label="In a few words, what's it about?", max_length=40,
            placeholder=("our server name" if partner
                         else "need wager role" if kind == "wager"
                         else "can't hear anyone in voice"),
            custom_id="ticket:subject")
        self.add_item(self.subject)
        self.issue = discord.ui.TextInput(
            label="Tell us about you" if partner else "What's wrong?", style=discord.TextStyle.paragraph,
            placeholder=hint[:100], max_length=1000, custom_id="ticket:issue")
        self.add_item(self.issue)

    async def on_submit(self, interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            channel, new = await open_ticket(
                interaction.guild, interaction.user, self.kind,
                self.issue.value.strip(), self.subject.value)
        except discord.HTTPException as e:
            print("Couldn't open a ticket:", e)
            return await interaction.followup.send(
                "I couldn't open a ticket. Please tell an admin.", ephemeral=True)
        text = "Your ticket is ready" if new else "You already have one open"
        await interaction.followup.send(f"{text}: {channel.mention}",
                                        ephemeral=True)


def big_text(text):
    """Every line as a heading, within Discord's message limit."""
    lines = [f"# {line.strip()}" for line in text.splitlines() if line.strip()]
    return "\n".join(lines)[:2000]


def ticket_name(kind, subject):
    """Channel name that says what the ticket is for."""
    words = re.sub(r"[^\w\s-]", "", subject.lower().replace("_", " "))
    slug = "-".join(words.replace("-", " ").split())[:40].strip("-")
    emoji = {"general": "🛠️", "partner": "🤝"}.get(kind, "⚔️")
    return f"{emoji}・{slug or kind + '-help'}"


async def open_ticket(guild, member, kind, issue="", subject=""):
    async with ticket_lock:  # one ticket of each kind per person
        tickets = wager.db.setdefault("tickets", {})
        for cid, ticket in list(tickets.items()):
            if ticket["user"] == member.id and ticket["kind"] == kind:
                channel = guild.get_channel(int(cid))
                if channel:
                    return channel, False
                del tickets[cid]
        partner = kind == "partner"  # only the top role handles these
        category = guild.get_channel(wager.db.get(
            "partner_category" if partner else "ticket_category", 0))
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            member: inside_ticket(), guild.me: inside_ticket()}
        support = (guild.get_role(TOP_ROLE_ID) if partner
                   else support_role(guild))
        if support:
            overwrites[support] = inside_ticket()
        channel = await guild.create_text_channel(
            ticket_name(kind, subject), category=category,
            overwrites=overwrites)
        ticket = {"user": member.id, "kind": kind, "issue": issue,
                  "opened": int(time.time()), "events": []}
        tickets[str(channel.id)] = ticket
        wager.save()
    admins = [] if partner else [
        r for r in guild.roles
        if r.permissions.administrator and not r.managed]
    if support:
        admins.append(support)
    await channel.send(
        f"{member.mention} " + " ".join(r.mention for r in admins),
        embed=discord.Embed(
            title=TICKETS[kind][1], color=ISRAEL_BLUE,
            description="Someone will be with you. Add any screenshots or "
                        "details below."),
        view=CloseTicket(),
        allowed_mentions=discord.AllowedMentions(
            everyone=False, users=[member], roles=admins))
    if issue:
        await channel.send(big_text(issue),
                           allowed_mentions=discord.AllowedMentions.none())
    await update_log(channel, ticket)
    return channel, True


class CloseTicket(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @staticmethod
    def may_close(interaction):
        ticket = wager.db.get("tickets", {}).get(str(interaction.channel_id))
        return (is_staff(interaction.user)
                or bool(ticket) and ticket["user"] == interaction.user.id)

    @discord.ui.button(label="Close ticket", emoji="🔒", custom_id="ticket:close",
                       style=discord.ButtonStyle.danger)
    async def close(self, interaction, button):
        if not self.may_close(interaction):
            return await reply(interaction, "Only the opener or support can close this.")
        confirm = discord.ui.View(timeout=60)
        yes = discord.ui.Button(label="Yes, close it", custom_id="ticket:confirm",
                                style=discord.ButtonStyle.danger)

        async def delete(i):
            if not self.may_close(i):
                return await reply(i, "You can't close this.")
            await i.response.defer()
            if not await close_ticket(i.channel, i.user):
                await i.followup.send(CLOSE_FAILED, ephemeral=True)

        yes.callback = delete
        confirm.add_item(yes)
        await interaction.response.send_message(
            "Close this ticket? A transcript is saved, then the channel is "
            "deleted.", view=confirm, ephemeral=True)


CLOSE_FAILED = ("I couldn't save the transcript and close this, so the ticket "
                "is still here. Please tell an admin.")


async def ticket_log_channel(guild):
    channel = (guild.get_channel(wager.db.get("transcripts", 0))
               or discord.utils.get(guild.text_channels, name=TICKET_LOGS))
    if not channel:
        channel = await guild.create_text_channel(
            TICKET_LOGS, category=guild.get_channel(GUIDE_CATEGORY_ID),
            overwrites=admin_only_overwrites(guild))
    elif channel.name != TICKET_LOGS:
        await channel.edit(name=TICKET_LOGS)
    wager.db["transcripts"] = channel.id
    wager.save()
    return channel


def log_card(channel, ticket, closed):
    title = TICKETS[ticket["kind"]][1].split(" ", 1)[1]
    embed = discord.Embed(
        title=f"{'🔒' if closed else '🟢'} {title} · #{channel.name}",
        color=0x95A5A6 if closed else 0x2ECC71)
    embed.add_field(name="Opened by", value=f"<@{ticket['user']}>")
    embed.add_field(name="Status", value="Closed" if closed else "Open")
    opened = ticket.get("opened")
    embed.add_field(name="Opened", value=f"<t:{opened}:f>" if opened else "Unknown")
    embed.add_field(name="What's wrong",
                    value=ticket.get("issue", "")[:1024] or "Not given",
                    inline=False)
    lines, size = [], 0
    for line in reversed(ticket.get("events", [])):
        if size + len(line) > 950:
            lines.append("*…earlier activity not shown*")
            break
        lines.append(line)
        size += len(line) + 1
    embed.add_field(name="Activity", inline=False,
                    value="\n".join(reversed(lines)) or "Nothing yet")
    return embed


async def update_log(channel, ticket, transcript=None):
    """Edit this ticket's one log card, or post it if it doesn't have one."""
    async with log_lock:
        out = await ticket_log_channel(channel.guild)
        embed = log_card(channel, ticket, transcript is not None)

        def file():
            return discord.File(io.BytesIO(transcript),
                                filename=f"{channel.name}.txt")

        if ticket.get("log"):
            extra = {} if transcript is None else {"attachments": [file()]}
            try:
                await out.get_partial_message(ticket["log"]).edit(
                    embed=embed, **extra)
                return out
            except discord.NotFound:
                pass
        extra = {} if transcript is None else {"file": file()}
        ticket["log"] = (await out.send(
            embed=embed, allowed_mentions=discord.AllowedMentions.none(),
            **extra)).id
        wager.save()
        return out


async def ticket_event(channel_id, actor, text):
    """Add one line to a ticket's log card. actor may be None."""
    ticket = wager.db.get("tickets", {}).get(str(channel_id))
    channel = client.get_channel(channel_id)
    if not ticket or not channel or (actor and actor.id == UNLOGGED_OWNER):
        return
    who = f"{actor.mention} " if actor else ""
    ticket.setdefault("events", []).append(
        f"<t:{int(time.time())}:t> {who}{text}"[:300])
    wager.save()
    try:
        await update_log(channel, ticket)
    except discord.HTTPException as e:
        print("Couldn't update a ticket log:", e)


def in_ticket(channel_id):
    return str(channel_id) in wager.db.get("tickets", {})


async def save_transcript(channel, ticket, closer, skip):
    """Finish the log card: attach the whole conversation and its files."""
    guild = channel.guild
    lines, files = [], []
    async for m in channel.history(limit=None, oldest_first=True):
        if m.id == skip or (m.author.id == UNLOGGED_OWNER
                            and m.content.strip().lower() == "-delete"):
            continue
        parts = [m.clean_content] if m.clean_content else []
        for e in m.embeds:
            parts.append(" - ".join(x for x in (e.title, e.description) if x))
            parts.extend(f"{f.name}: {f.value}" for f in e.fields)
        for a in m.attachments:
            if a.size <= guild.filesize_limit:
                files.append(a)
                parts.append(f"[file: {a.filename}]")
            else:
                parts.append(f"[file too big to save: {a.filename}]")
        when = m.created_at.astimezone(wager.TZ).strftime("%Y-%m-%d %H:%M %Z")
        lines.append(f"[{when}] {m.author} ({m.author.id}): " + "\n    ".join(parts))
    by = "" if closer.id == UNLOGGED_OWNER else f"{closer.mention} "
    ticket.setdefault("events", []).append(
        f"<t:{int(time.time())}:t> {by}closed the ticket")
    try:
        out = await update_log(channel, ticket,
                               "\n".join(lines).encode("utf-8"))
        for a in files:
            await out.send(f"File from #{channel.name}", file=await a.to_file(),
                           allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        ticket["events"].pop()  # it isn't closed after all
        raise


async def close_ticket(channel, closer):
    """Save the transcript, then delete. Nothing is deleted if saving fails."""
    ticket = wager.db.get("tickets", {}).get(str(channel.id))
    if not ticket or channel.id in closing:
        return True
    closing.add(channel.id)
    try:
        notice = await channel.send("🔒 Deleting and transcripting this ticket…")
        await save_transcript(channel, ticket, closer, notice.id)
        await asyncio.sleep(3)  # long enough to read the notice
        await channel.delete(reason=f"Ticket closed by {closer}")
    except discord.HTTPException as e:
        print("Couldn't close the ticket:", e)
        return False
    finally:
        closing.discard(channel.id)
    wager.db["tickets"].pop(str(channel.id), None)
    wager.save()
    return True


IDLE_SECONDS = 60


async def ticket_message(message):
    """Ticket commands, and keeping track of when a ticket goes quiet."""
    ticket = wager.db.get("tickets", {}).get(str(message.channel.id))
    if not ticket or message.author.bot:
        return
    words = message.content.strip().split()
    command = words[0].lower() if words else ""
    if command in ("-delete", "-add", "-remove"):
        if not is_staff(message.author):
            extra = (" You can press **Close ticket** instead."
                     if command == "-delete" else "")
            return await message.channel.send(
                f"Only ticket support and admins can use `{command}`.{extra}")
        if command != "-delete":
            return await change_people(message, command, words[1:])
        if len(words) == 1 and not await close_ticket(message.channel,
                                                      message.author):
            await message.channel.send(CLOSE_FAILED)
        return
    ticket["last"] = time.time()
    if is_staff(message.author) and message.author.id != ticket["user"]:
        ticket["ask"] = True  # staff replied, so check in once it goes quiet
    wager.save()


async def change_people(message, command, words):
    """-add @person / -remove @person (mentions or user IDs)."""
    channel, guild = message.channel, message.channel.guild
    quiet = discord.AllowedMentions.none()
    found = [re.fullmatch(r"(?:<@!?)?(\d{15,20})>?,?", w) for w in words]
    people = [guild.get_member(int(m[1])) for m in found if m]
    if not words or None in found or None in people:
        return await channel.send(f"Use it like this: `{command} @person`")
    for member in people:
        if member.id == guild.me.id:
            continue
        if command == "-remove" and member.guild_permissions.administrator:
            await channel.send(f"{member.mention} is an admin, so they can "
                               "always see tickets.", allowed_mentions=quiet)
            continue
        overwrite = (inside_ticket() if command == "-add"
                     else discord.PermissionOverwrite(view_channel=False))
        try:
            await channel.set_permissions(member, overwrite=overwrite)
        except discord.HTTPException as e:
            print("Couldn't change who is in a ticket:", e)
            await channel.send("I couldn't do that. Please tell an admin.")
            continue
        done = "added to" if command == "-add" else "removed from"
        await channel.send(f"{member.mention} was {done} this ticket.",
                           allowed_mentions=quiet)
        await ticket_event(channel.id, message.author,
                           f"{done.split()[0]} {member.mention}")


class StillOpen(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Good to close", emoji="🔒",
                       custom_id="ticket:idle:close",
                       style=discord.ButtonStyle.danger)
    async def close(self, interaction, button):
        if not CloseTicket.may_close(interaction):
            return await reply(interaction, "Only the opener or support can close this.")
        await interaction.response.defer()
        if not await close_ticket(interaction.channel, interaction.user):
            await interaction.followup.send(CLOSE_FAILED, ephemeral=True)

    @discord.ui.button(label="Keep it open", emoji="🟢",
                       custom_id="ticket:idle:keep",
                       style=discord.ButtonStyle.success)
    async def keep(self, interaction, button):
        if not CloseTicket.may_close(interaction):
            return await reply(interaction, "Only the opener or support can answer this.")
        await interaction.response.edit_message(
            content="🟢 This ticket is staying open.", view=None)
        await ticket_event(interaction.channel_id, interaction.user,
                           "chose to keep it open")


@tasks.loop(seconds=5)
async def idle_tickets():
    for cid, ticket in list(wager.db.get("tickets", {}).items()):
        channel = client.get_channel(int(cid))
        if (not channel or not ticket.get("ask") or int(cid) in closing
                or time.time() - ticket.get("last", 0) < IDLE_SECONDS):
            continue
        ticket["ask"] = False  # not again until staff reply again
        wager.save()
        try:
            await channel.send(
                f"<@{ticket['user']}> is this ticket good to close, or should "
                "it stay open?", view=StillOpen(),
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, roles=False,
                    users=[discord.Object(ticket["user"])]))
        except discord.HTTPException as e:
            print("Couldn't check in on a ticket:", e)


@idle_tickets.before_loop
async def before_idle_tickets():
    await client.wait_until_ready()


async def setup_tickets():
    async with setup_lock:
        try:
            await build_tickets()
        except discord.NotFound as e:  # a channel vanished while we used it
            notice(f"Ticket setup is trying again: {e}")
            await asyncio.sleep(2)
            await build_tickets()


async def build_tickets():
    guild = client.get_guild(SERVER_ID)
    # Ask about one channel at a time. Loading the whole list crashes on newer
    # channel types that discord.py doesn't know yet.
    async def real(cid):
        if not cid:
            return None
        try:
            return await guild.fetch_channel(cid)
        except discord.NotFound:
            return None

    async def find(cid, name, parent=None):
        channel = await real(cid)
        if channel:
            return channel
        for x in guild.channels:
            if x.name == name and (parent is None or x.category_id == parent):
                channel = await real(x.id)  # the remembered list can be stale
                if channel:
                    return channel

    category = await find(wager.db.get("ticket_category", 0), TICKET_CATEGORY)
    if not category:
        category = await guild.create_category(TICKET_CATEGORY)
    wager.db["ticket_category"] = category.id
    support = support_role(guild)
    if not support:
        support = await guild.create_role(name=SUPPORT_ROLE, mentionable=True,
                                          colour=discord.Colour(0x2ECC71))
    wager.db["support_role"] = support.id
    logs = await find(wager.db.get("transcripts", 0), TICKET_LOGS)
    if not logs:
        wager.db.pop("transcripts", None)
    tickets = wager.db.setdefault("tickets", {})
    for cid in list(tickets):
        channel = await real(int(cid))
        if not channel:
            del tickets[cid]  # deleted by hand
        elif tickets[cid]["kind"] != "partner" and support not in channel.overwrites:
            await channel.set_permissions(support, overwrite=inside_ticket())
    wager.save()
    await ticket_log_channel(guild)
    saved = wager.db.setdefault("support_channels", {})
    for kind, (name, _, _) in TICKETS.items():
        if kind == "partner":
            continue  # partners.py puts this one in its own category
        channel = await find(saved.get(kind, 0), name, category.id)
        if not channel:
            channel = await guild.create_text_channel(
                name, category=category,
                overwrites=read_only_overwrites(guild, category))
        saved[kind] = channel.id
        wager.save()
        await keep_post(channel, f"ticket_panel_{kind}",
                        embed=ticket_panel_embed(kind), view=TicketPanel(kind))
