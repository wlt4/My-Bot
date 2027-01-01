"""Live channels for Vibecode Royale: status, leaderboard, active games.

Reads a public, read-only HTTP API (no key, no login) and keeps three
self-editing embeds up to date. Nothing here is tied to this server beyond
the category/channel IDs it creates and remembers itself, so /gamesetup on
a new server just makes its own fresh set.
"""
import asyncio
import json
import re
import sys
import time

import aiohttp
import discord
from discord.ext import tasks

import wager
from community import ISRAEL_BLUE, SERVER_ID, admin_only, also, client, reply, server, tree

BASE = "https://the-game-production-fa760153.up.railway.app"
CATEGORY_NAME = "🎮・Vibecode Royale"
STATUS_NAME = "📡・server-status"
LEADERBOARD_NAME = "🏆・leaderboard"
GAMES_NAME = "⚔️・active-games"
HOWTO_NAME = "📖・how-to-install"
HOWTO_LINK = ("https://drive.google.com/drive/folders/"
              "1gCrb_D6tv__CTWNRX0OSGLTqVbf1IKr5?usp=sharing")
CHANGELOG_NAME = "📰・change-log"
ABOUT_NAME = "📜・about-the-game"
DIVIDER = "✡️ ━━━━━ 🕎 ━━━━━ ✡️"
FAILS_BEFORE_OFFLINE = 3
CONNECTED_RE = re.compile(r"Connected:\s*(\d+)")
STATE_EMOJI = {"lobby": "🕑", "playing": "▶️"}
REQUIRED_PERMS = ("manage_channels", "view_channel", "send_messages",
                  "embed_links", "read_message_history")

_session = None


def vibe():
    return wager.db.setdefault("vibe", {})


def vibe_log(text):
    """Routine 'I posted/edited something' notes: console only (get_bot_logs),
    never the error-log channel — main.py's Tee sweeps ordinary print() output
    there, which is right for real failures but not for business as usual."""
    print(text, file=sys.__stdout__, flush=True)


def missing_perms(guild):
    have = guild.me.guild_permissions
    return [p.replace("_", " ").title() for p in REQUIRED_PERMS
            if not getattr(have, p)]


# ---- talking to the game server ---------------------------------------------

async def http():
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8))
    return _session


async def fetch_text(path):
    """(text, status). status is None on a network error or timeout."""
    try:
        s = await http()
        async with s.get(BASE + path) as r:
            status = r.status
            text = await r.text() if status == 200 else None
            return text, status
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError):
        return None, None


async def fetch_json(path):
    text, status = await fetch_text(path)
    if status != 200 or text is None:
        return None, status
    try:
        return json.loads(text), status
    except ValueError:
        return None, status


async def check_once():
    """One round of checks: updates vibe() in place."""
    v = vibe()
    root_text, root_status = await fetch_text("/")
    games_data, games_status = await fetch_json("/games.json")

    v["fails"] = 0 if root_status == 200 and root_text is not None else \
        v.get("fails", 0) + 1

    if games_status == 200 and games_data:
        v["connected"] = games_data.get("connected", v.get("connected"))
        v["version"] = games_data.get("version", v.get("version"))
        v["games"] = games_data.get("games", [])
        v["games_state"] = "ok"
    else:
        m = CONNECTED_RE.search(root_text or "")
        if m:
            v["connected"] = int(m.group(1))
        # games.json 404s until it's added, and any other failure falls back
        # to the same "not ready yet" display rather than looking broken
        v["games_state"] = "coming_soon"
    v["last_checked"] = time.time()


def online(v=None):
    v = v if v is not None else vibe()
    return v.get("fails", 0) < FAILS_BEFORE_OFFLINE


# ---- rendering ----------------------------------------------------------------

def fmt_duration(seconds):
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return "?"
    m, s = divmod(max(seconds, 0), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h {m}m"
    if m:
        return f"{m}m {s}s"
    return f"{s}s"


def esc(text, limit=60):
    return discord.utils.escape_markdown(str(text))[:limit]


def render_status_embed(v):
    up = online(v)
    dot = "🟢" if up else "🔴"
    tagline = ("Running smoother than Bubbe's brisket recipe." if up
               else "Took a quick break for Shabbat. Back soon.")
    embed = discord.Embed(
        title=f"{dot} VIBECODE ROYALE — {'ONLINE' if up else 'OFFLINE'} {dot}",
        description=f"{DIVIDER}\n{tagline}",
        color=0x2ECC71 if up else 0xE74C3C)
    embed.add_field(name="Game version", value=str(v.get("version") or "—"))
    connected = v.get("connected")
    embed.add_field(name="Connected", value=str(connected) if connected is not None else "—")
    checked = v.get("last_checked")
    if checked:
        embed.add_field(name="Last checked", value=f"<t:{int(checked)}:R>")
    if not up:
        embed.set_footer(text="Still showing the last numbers seen before it went quiet.")
    return embed


def render_games_embed(v):
    embed = discord.Embed(title="⚔️ ACTIVE WARS ⚔️", color=ISRAEL_BLUE)
    if not online(v):
        embed.description = f"{DIVIDER}\n🔴 The game server is offline right now."
        return embed
    if v.get("games_state") != "ok":
        embed.description = f"{DIVIDER}\nComing soon."
        return embed
    games = v.get("games") or []
    if not games:
        embed.description = f"{DIVIDER}\nNo games right now."
        return embed
    lines = [f"{DIVIDER}\nLet the games begin, oy vey.\n"]
    for g in games:
        emoji = STATE_EMOJI.get(g.get("state"), "•")
        lines.append(
            f"**{esc(g.get('map', '?'))}** — {esc(g.get('mode', '?'), 40)}\n"
            f"{emoji} {str(g.get('state', '?')).title()} • "
            f"{g.get('players', 0)}/{g.get('max', '?')} players "
            f"(+{g.get('bots', 0)} bots) • running {fmt_duration(g.get('seconds', 0))}")
    embed.description = "\n\n".join(lines)[:4000]
    return embed


def render_leaderboard_embed(v):
    embed = discord.Embed(title="🏆 VIBECODE ROYALE LEADERBOARD 🏆", color=ISRAEL_BLUE)
    top = v.get("top_cache") or []
    if not top:
        embed.description = f"{DIVIDER}\nNo standings yet."
        return embed
    lines = [f"{DIVIDER}\nThe mishpacha's finest, ranked by blood and bullets.\n"]
    for n, p in enumerate(top[:10], 1):
        name = esc(p.get("name", "?"), 32)
        w, k, d, h, m = (p.get("w", 0), p.get("k", 0), p.get("d", 0),
                         p.get("h", 0), p.get("m", 0))
        kd = k / d if d else float(k)
        lines.append(f"**{n}. {name}** — 🏆{w}  🔫{k}  💀{d}  🎯{h}  🎮{m}  •  K/D {kd:.2f}")
    embed.description = "\n".join(lines)
    if v.get("top_stale"):
        embed.set_footer(text="Couldn't refresh just now — showing the last known standings.")
    return embed


def render_howto_embed():
    embed = discord.Embed(
        title="📖 HOW TO INSTALL 📖",
        description=f"{DIVIDER}\nGetting in shouldn't be harder than getting "
                    "into the Promised Land.",
        color=ISRAEL_BLUE)
    embed.add_field(
        name="1️⃣ Download the setup",
        value=f"**[📁 Click here to download]({HOWTO_LINK})**", inline=False)
    embed.add_field(
        name="2️⃣ Open it",
        value="If Windows warns you: **More info** > **Run anyway**", inline=False)
    embed.add_field(
        name="3️⃣ Install", value="Click **Install**, then **Play**", inline=False)
    embed.add_field(
        name="4️⃣ Pick a name", value="Accept the update", inline=False)
    embed.add_field(
        name="5️⃣ Clean up", value="Delete the setup file. Done!", inline=False)
    return embed


# Pictures only ever come from the game's own server, never anywhere else.
IMAGE_PREFIX = BASE + "/"


def safe_images(images, limit):
    """[(url, caption_or_None), ...] — only same-origin URLs, silently capped."""
    out = []
    if not isinstance(images, list):
        return out
    for img in images:
        if not isinstance(img, dict):
            continue
        url = img.get("url")
        if not isinstance(url, str) or not url.startswith(IMAGE_PREFIX):
            continue  # wrong origin, or a picture that didn't load right
        caption = img.get("caption")
        caption = esc(caption, 200) if isinstance(caption, str) and caption.strip() else None
        out.append((url, caption))
        if len(out) >= limit:
            break
    return out


def caption_line(images):
    captions = [c for _, c in images if c]
    return " • ".join(captions) if captions else None


def locked_images(key, fresh, limit):
    """#change-log is an archive: once a picture has been shown for a post,
    it never gets removed or swapped out — even if it later drops out of
    the API's list or stops loading. New pictures can still be added, up
    to the limit, but nothing already shown is ever replaced."""
    v = vibe()
    locked = [tuple(pair) for pair in (v.get(f"{key}_images") or [])]
    seen = {url for url, _ in locked}
    for url, caption in fresh:
        if len(locked) >= limit:
            break
        if url not in seen:
            locked.append((url, caption))
            seen.add(url)
    v[f"{key}_images"] = [list(pair) for pair in locked]
    return locked


def gallery_embeds(images):
    """Bare image-only embeds sharing a URL, so Discord renders them as one gallery.

    The shared "url" has to be something Discord's link-crawler can actually
    fetch and recognize, or the whole group renders blank instead of showing
    the pictures — the API's own plain-text root doesn't qualify, but a real
    picture does, so every embed in the group anchors on the first picture's
    own URL.
    """
    if not images:
        return []
    anchor = images[0][0]
    return [discord.Embed(url=anchor).set_image(url=u) for u, _ in images]


def render_changelog_embed(update, images):
    version = update.get("version", "?")
    title = esc(update.get("title", ""), 200)
    date = update.get("date")
    changes = [c for c in (update.get("changes") or []) if str(c).strip()]
    embed = discord.Embed(
        title=f"Update {version}: {title}"[:256],
        description=DIVIDER, color=ISRAEL_BLUE)
    lines = "\n".join(f"• {esc(c, 200)}" for c in changes) if changes \
        else "• No changes listed."
    embed.add_field(name="📋 What's new", value=lines[:1024], inline=False)
    caption = caption_line(images)
    if caption:
        embed.add_field(name="📷 Pictures", value=caption[:1024], inline=False)
    if date:
        embed.set_footer(text=esc(date, 2048))
    return [embed, *gallery_embeds(images)]


def render_preview_embed(version, data, released, images):
    """A "coming next" teaser. Same version, same message: only the
    label and color flip once the real update is actually out."""
    title = esc(data.get("title") or "", 200)
    teaser = [str(t) for t in (data.get("teaser") or []) if str(t).strip()]
    label = "✅ Out now" if released else "🔧 Coming soon"
    color = 0x2ECC71 if released else 0xF1C40F
    desc = [DIVIDER, f"**{label}**"]
    if title:
        desc.append(title)
    embed = discord.Embed(
        title=f"Coming next: Update {version}"[:256],
        description="\n\n".join(desc)[:4096], color=color)
    if teaser:
        lines = "\n".join(f"• {esc(t, 200)}" for t in teaser)
        embed.add_field(name="👀 Teaser", value=lines[:1024], inline=False)
    return [embed, *gallery_embeds(images)]


ABOUT_FIELD_RE = re.compile(r"^\*\*([^*]+?):\*\*\s*(.*)", re.DOTALL)


def render_about_embeds(text, about_images=None):
    # Sections written as "**Label:** body" become real embed fields (bold
    # headers), instead of showing up as literal asterisks; a plain leading
    # paragraph (no such header) becomes the intro description.
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", str(text).strip()) if p.strip()]
    intro, fields = [], []
    for p in paragraphs:
        m = ABOUT_FIELD_RE.match(p)
        if m and m.group(1).strip() and m.group(2).strip():
            fields.append((m.group(1).strip()[:256], m.group(2).strip()[:1024]))
        else:
            intro.append(p)
    images = safe_images(about_images, 8)
    banner, rest = (images[0], images[1:]) if images else (None, [])
    embed = discord.Embed(
        title="📜 ABOUT VIBECODE ROYALE 📜",
        description=(f"{DIVIDER}\n" + "\n\n".join(intro) if intro else DIVIDER)[:4096],
        color=ISRAEL_BLUE)
    for name, value in fields[:25]:
        embed.add_field(name=name, value=value, inline=False)
    caption = caption_line(rest)
    if caption:
        embed.add_field(name="🖼️ Gallery", value=caption[:1024], inline=False)
    embeds = []
    if banner:
        embeds.append(discord.Embed(color=ISRAEL_BLUE).set_image(url=banner[0]))
    embeds.append(embed)
    embeds.extend(gallery_embeds(rest))
    return embeds


# ---- channels, messages, and keeping them in sync ------------------------------

def overwrites(guild):
    return {
        guild.default_role: discord.PermissionOverwrite(
            view_channel=True, send_messages=False, read_message_history=True),
        guild.me: discord.PermissionOverwrite(
            view_channel=True, send_messages=True, embed_links=True,
            read_message_history=True, manage_messages=True),
    }


async def ensure_category(guild):
    v = vibe()
    cat = guild.get_channel(v.get("category", 0))
    if not isinstance(cat, discord.CategoryChannel):
        cat = discord.utils.get(guild.categories, name=CATEGORY_NAME)
    if not cat:
        cat = await guild.create_category(CATEGORY_NAME)
    if cat.name != CATEGORY_NAME:
        await cat.edit(name=CATEGORY_NAME)
    if v.get("category") != cat.id:
        v["category"] = cat.id
        wager.save()
    return cat


async def ensure_channel(guild, category, key, name):
    v = vibe()
    ch = guild.get_channel(v.get(f"{key}_channel", 0))
    if not ch:
        ch = discord.utils.get(category.text_channels, name=name)
    if not ch:
        ch = await guild.create_text_channel(
            name, category=category, overwrites=overwrites(guild))
        v.pop(f"{key}_msg", None)
        v.pop(f"{key}_hash", None)
    if v.get(f"{key}_channel") != ch.id:
        v[f"{key}_channel"] = ch.id
        wager.save()
    fixes = {}
    if ch.category_id != category.id:
        fixes["category"] = category
    if ch.name != name:
        fixes["name"] = name
    if fixes:
        await ch.edit(**fixes)
    return ch


async def cleanup_old_download(guild):
    """One-time: the download channel got folded into how-to-install."""
    v = vibe()
    ch_id = v.pop("download_channel", None)
    v.pop("download_msg", None)
    v.pop("download_hash", None)
    if ch_id:
        ch = guild.get_channel(ch_id)
        if ch:
            try:
                await ch.delete(reason="Merged into the how-to-install channel")
            except discord.HTTPException as e:
                print("Couldn't delete the old Vibecode download channel:", e)
        wager.save()


def as_embed_list(embeds):
    """A renderer may return one embed or a list (a gallery); always use a list."""
    return embeds if isinstance(embeds, list) else [embeds]


def changed(key, embeds):
    v = vibe()
    embeds = as_embed_list(embeds)
    h = json.dumps([e.to_dict() for e in embeds], sort_keys=True)
    if v.get(f"{key}_hash") == h:
        return False
    v[f"{key}_hash"] = h
    return True


async def post_or_edit(channel, key, embeds):
    """Returns "posted", "edited", or None (nothing sent)."""
    if not channel:
        return None
    embeds = as_embed_list(embeds)
    v = vibe()
    quiet = discord.AllowedMentions.none()
    msg_id = v.get(f"{key}_msg")
    if msg_id:
        try:
            await channel.get_partial_message(msg_id).edit(
                embeds=embeds, allowed_mentions=quiet)
            return "edited"
        except discord.NotFound:
            pass
        except discord.HTTPException as e:
            print(f"Couldn't edit the Vibecode {key} message:", e)
            return None
    try:
        msg = await channel.send(embeds=embeds, allowed_mentions=quiet)
    except discord.HTTPException as e:
        print(f"Couldn't post the Vibecode {key} message:", e)
        return None
    v[f"{key}_msg"] = msg.id
    return "posted"


async def maybe_update(channel, key, embeds):
    """Returns "posted"/"edited" if something actually went out, else None."""
    if channel and changed(key, embeds):
        return await post_or_edit(channel, key, embeds)
    return None


async def pin_once(channel, key):
    """Pin the channel's one tracked message, but only the first time."""
    v = vibe()
    msg_id = v.get(f"{key}_msg")
    if not channel or not msg_id or v.get(f"{key}_pinned"):
        return
    try:
        await channel.get_partial_message(msg_id).pin(
            reason="Keeping the Vibecode Royale info message pinned")
        v[f"{key}_pinned"] = True
    except discord.HTTPException as e:
        print(f"Couldn't pin the Vibecode {key} message:", e)



# ---- the two refresh loops ------------------------------------------------------

async def refresh_status_and_games():
    guild = client.get_guild(SERVER_ID)
    v = vibe()
    if not guild or not v.get("category"):
        return
    await check_once()
    category = guild.get_channel(v.get("category", 0))
    if not isinstance(category, discord.CategoryChannel):
        return  # /gamesetup hasn't been run again since it was removed
    category = await ensure_category(guild)
    await cleanup_old_download(guild)
    status_ch = await ensure_channel(guild, category, "status", STATUS_NAME)
    games_ch = await ensure_channel(guild, category, "games", GAMES_NAME)
    howto_ch = await ensure_channel(guild, category, "howto", HOWTO_NAME)
    await maybe_update(status_ch, "status", render_status_embed(v))
    await maybe_update(games_ch, "games", render_games_embed(v))
    await maybe_update(howto_ch, "howto", render_howto_embed())
    wager.save()


async def refresh_leaderboard():
    guild = client.get_guild(SERVER_ID)
    v = vibe()
    if not guild or not v.get("category"):
        return
    data, status = await fetch_json("/top.json")
    if status == 200 and data and isinstance(data.get("all"), list):
        v["top_cache"] = sorted(data["all"], key=lambda p: p.get("w", 0), reverse=True)
        v["top_stale"] = False
    else:
        v["top_stale"] = True
    category = guild.get_channel(v.get("category", 0))
    if not isinstance(category, discord.CategoryChannel):
        return
    category = await ensure_category(guild)
    lb_ch = await ensure_channel(guild, category, "leaderboard", LEADERBOARD_NAME)
    await maybe_update(lb_ch, "leaderboard", render_leaderboard_embed(v))
    wager.save()


async def refresh_changelog():
    guild = client.get_guild(SERVER_ID)
    v = vibe()
    if not guild or not v.get("category"):
        return
    category = guild.get_channel(v.get("category", 0))
    if not isinstance(category, discord.CategoryChannel):
        return
    category = await ensure_category(guild)
    cl_ch = await ensure_channel(guild, category, "changelog", CHANGELOG_NAME)
    about_ch = await ensure_channel(guild, category, "about", ABOUT_NAME)
    data, status = await fetch_json("/changelog.json")
    if status != 200 or not data:
        # down or erroring: post nothing, leave the old messages as they are,
        # and just try again at the next check
        print(f"Vibecode changelog check failed (HTTP {status}); will retry in 5 minutes")
        return
    updates = data.get("updates")
    # sticky: once a version has shown up in "updates" it stays "released" even
    # if a later check's list happens not to include it (e.g. it only keeps
    # the most recent N) — otherwise an already-released preview could flip
    # back to "coming next"
    released_versions = set(v.get("released_versions") or [])
    if isinstance(updates, list):
        released_versions |= {u.get("version") for u in updates
                               if isinstance(u, dict) and u.get("version") is not None}
    v["released_versions"] = sorted(released_versions)
    if isinstance(updates, list):
        # oldest first, so a first run (or a gap) posts them in the right order
        for update in sorted(updates, key=lambda u: u.get("version", 0)):
            if update.get("version") is None:
                continue
            key = f"cl_{update['version']}"
            images = locked_images(key, safe_images(update.get("images"), 4), 4)
            result = await maybe_update(cl_ch, key, render_changelog_embed(update, images))
            if result:
                vibe_log(f"Vibecode change-log: {result} the entry for update {update['version']}")

    next_data = data.get("next")
    if isinstance(next_data, dict):
        nv = next_data.get("version")
        previewed = set(v.get("previewed_versions") or [])
        # only start a fresh preview for a version that isn't out yet; once
        # we're already previewing one, keep its snapshot current either way
        if nv is not None and (nv in previewed or nv not in released_versions):
            v[f"next_{nv}_data"] = {"title": next_data.get("title"),
                                     "teaser": next_data.get("teaser"),
                                     "images": next_data.get("images")}
            previewed.add(nv)
            v["previewed_versions"] = sorted(previewed)
    for pv in v.get("previewed_versions") or []:
        snapshot = v.get(f"next_{pv}_data") or {}
        released = pv in released_versions
        key = f"next_{pv}"
        images = locked_images(key, safe_images(snapshot.get("images"), 4), 4)
        result = await maybe_update(cl_ch, key, render_preview_embed(pv, snapshot, released, images))
        if result:
            state = "out now" if released else "coming next"
            vibe_log(f"Vibecode change-log: {result} the {state} preview for update {pv}")

    about_text = data.get("about")
    if isinstance(about_text, str) and about_text.strip():
        about_images = data.get("about_images")
        result = await maybe_update(about_ch, "about", render_about_embeds(about_text, about_images))
        if result:
            vibe_log(f"Vibecode about-the-game: {result} the about message")
        await pin_once(about_ch, "about")
    wager.save()


@tasks.loop(seconds=60)
async def fast_loop():
    try:
        await refresh_status_and_games()
    except Exception as e:  # one bad cycle must not kill the loop
        print("Vibecode status/games refresh failed:", repr(e))


@tasks.loop(minutes=5)
async def slow_loop():
    try:
        await refresh_leaderboard()
    except Exception as e:
        print("Vibecode leaderboard refresh failed:", repr(e))
    try:
        await refresh_changelog()
    except Exception as e:
        print("Vibecode changelog refresh failed:", repr(e))


def start_loops():
    if not fast_loop.is_running():
        fast_loop.start()
    if not slow_loop.is_running():
        slow_loop.start()


async def start_if_configured():
    if vibe().get("category"):
        start_loops()


# ---- commands ------------------------------------------------------------------

@tree.command(description="Set up the Vibecode Royale live channels", guild=server)
@admin_only
async def gamesetup(interaction: discord.Interaction):
    guild = interaction.guild
    missing = missing_perms(guild)
    if missing:
        return await reply(
            interaction, "I'm missing: " + ", ".join(missing) +
            ". Grant those to my role and try again.")
    await interaction.response.defer(ephemeral=True)
    category = await ensure_category(guild)
    await cleanup_old_download(guild)
    status_ch = await ensure_channel(guild, category, "status", STATUS_NAME)
    games_ch = await ensure_channel(guild, category, "games", GAMES_NAME)
    lb_ch = await ensure_channel(guild, category, "leaderboard", LEADERBOARD_NAME)
    howto_ch = await ensure_channel(guild, category, "howto", HOWTO_NAME)
    cl_ch = await ensure_channel(guild, category, "changelog", CHANGELOG_NAME)
    about_ch = await ensure_channel(guild, category, "about", ABOUT_NAME)
    await check_once()
    v = vibe()
    data, status = await fetch_json("/top.json")
    if status == 200 and data and isinstance(data.get("all"), list):
        v["top_cache"] = sorted(data["all"], key=lambda p: p.get("w", 0), reverse=True)
        v["top_stale"] = False
    for key, ch, embed in (("status", status_ch, render_status_embed(v)),
                           ("games", games_ch, render_games_embed(v)),
                           ("leaderboard", lb_ch, render_leaderboard_embed(v)),
                           ("howto", howto_ch, render_howto_embed())):
        v.pop(f"{key}_hash", None)  # force the first post after setup
        await maybe_update(ch, key, embed)
    wager.save()
    await refresh_changelog()  # posts/pins change-log + about right away
    start_loops()
    await interaction.followup.send(
        f"Set up {category.name}: {status_ch.mention}, {games_ch.mention}, "
        f"{lb_ch.mention}, {howto_ch.mention}, {cl_ch.mention} and "
        f"{about_ch.mention}. Status and active games refresh every minute, "
        "the leaderboard and change-log every 5.", ephemeral=True)


@tree.command(description="Remove the Vibecode Royale channels the bot made", guild=server)
@admin_only
async def gameremove(interaction: discord.Interaction):
    guild = interaction.guild
    v = vibe()
    if not v.get("category"):
        return await reply(interaction, "There's nothing set up to remove.")
    await interaction.response.defer(ephemeral=True)
    removed = []
    for key, name in (("status", STATUS_NAME), ("games", GAMES_NAME),
                       ("leaderboard", LEADERBOARD_NAME), ("howto", HOWTO_NAME),
                       ("changelog", CHANGELOG_NAME), ("about", ABOUT_NAME)):
        ch = guild.get_channel(v.get(f"{key}_channel", 0))
        if ch:
            try:
                await ch.delete(reason="Removed by /gameremove")
                removed.append(name)
            except discord.HTTPException:
                pass
    category = guild.get_channel(v.get("category", 0))
    if category:
        try:
            await category.delete(reason="Removed by /gameremove")
        except discord.HTTPException:
            pass
    if fast_loop.is_running():
        fast_loop.cancel()
    if slow_loop.is_running():
        slow_loop.cancel()
    wager.db["vibe"] = {}
    wager.save()
    await interaction.followup.send(
        "Removed: " + (", ".join(removed) if removed else "nothing was left to delete") + ".",
        ephemeral=True)


def install():
    also("on_ready", start_if_configured)
