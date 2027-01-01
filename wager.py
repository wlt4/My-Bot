import asyncio, json, os, re, sys, time
import discord
from datetime import datetime
from zoneinfo import ZoneInfo
from discord import app_commands as ac
from discord.ext import tasks

from games import GENRES, WAGER_GAMES

WAGER_ROLE, BLACKLIST_ROLE = "Wager", "Wager Blacklist"
CURRENCY, START, BIG = "shekels", 100, 1001
BOARD_ID = 1585848380565753886
OWNER_IDS = {453889233397219329, 821784659146178580}
STICKY_ID = 1585906464977981530
CATEGORY_ID = 1585848458013708309
GAME_CHANNELS = {"Siege X": 1585859271067828357, "CS2": 1585859479558160536,
                 "MW4": 1585860874567159929}
PING_ROLE = 1585896473793663090  # told when a wager is announced
PING_CHANNEL = 1585177786887446579  # where the announcement goes
LOG_CH = "wager-logs"
HOME = "💸・wagers"  # one forum (or channel) with a post for each kind of game
OLD_ROOMS = ("wagers", "high-wagers", "💸・other-wagers",
             "💸・high-stakes-wagers")
STAFF_CATEGORY_ID = 1585863504034926784
ACTIVE = "🎯・active-wagers"  # admins only
FILE = "wagers.json"
db = {"next": 1, "bal": {}, "wagers": {},
      "games": ["Siege X", "CS2", "MW4", "Apex Legends", "Rocket League"]}
if os.path.exists(FILE) or os.path.exists(FILE + ".bak"):
    try:
        with open(FILE) as f:
            db = json.load(f)
    except (OSError, ValueError):
        if not os.path.exists(FILE + ".bak"):
            raise
        print("Couldn't read wagers.json, so the backup was loaded.")
        with open(FILE + ".bak") as f:
            db = json.load(f)
# one-time x100 rescale of anything saved under the old values
if not db.get("x100"):
    db["bal"] = {u: v * 100 for u, v in db["bal"].items()}
    for w in db["wagers"].values():
        w["stake"] *= 100
        if "delta" in w:
            w["delta"] = {u: v * 100 for u, v in w["delta"].items()}
    db["x100"] = True
    if os.path.exists(FILE):
        with open(FILE + ".tmp", "w") as f:
            json.dump(db, f)
        os.replace(FILE + ".tmp", FILE)
client = None
home_guild = None
test_room = None  # set by community.py: where test wagers are posted


def save():
    with open(FILE + ".tmp", "w") as f:
        json.dump(db, f)
    if os.path.exists(FILE):
        os.replace(FILE, FILE + ".bak")
    os.replace(FILE + ".tmp", FILE)


def bal(uid):
    return db["bal"].setdefault(str(uid), START)


def is_admin(m):
    return m.guild_permissions.administrator


def has(m, name):
    return any(r.name == name for r in m.roles)


def allowed(m):
    return not m.bot and has(m, WAGER_ROLE) and not has(m, BLACKLIST_ROLE)


def need(w):
    return w.get("best", 1) // 2 + 1


def format_name(w):
    if w.get("first_to"):
        return f"First to {need(w)}"
    return f"Best of {w.get('best', 1)}"


ONE_FORMAT = "Pick `best_of` or `first_to`, not both."


def decided(w):
    return max(w["sa"], w["sb"]) >= need(w)


TZ = ZoneInfo("America/New_York")
DAILY, MONTHLY_CAP = 5, 300
def num(wid):
    return db["wagers"][wid].get("num", int(wid))


def next_num():
    n = db.get("num", db["next"])
    db["num"] = n + 1
    return n


def players(w):
    return w["a"] + w["b"]


def payouts(w):
    """Every loser pays the stake once; winners split the pot."""
    net = w["sa"] - w["sb"]
    if not net:
        return {}
    win, lose = (w["a"], w["b"]) if net > 0 else (w["b"], w["a"])
    each = w["stake"]  # the same however many rounds it went
    share, extra = divmod(each * len(lose), len(win))
    out = {str(u): -each for u in lose}
    for i, u in enumerate(win):
        out[str(u)] = share + (i < extra)
    return out


def apply(delta, sign=1):
    for u, d in delta.items():
        db["bal"][u] = bal(u) + sign * d


def card(wid):
    w = db["wagers"][wid]
    color, badge = {"setup": (0xD4AF37, "🟡 Open"), "live": (0x2ECC71, "🟢 Live"),
                    "finished": (0x0038B8, "🏁 Final"),
                    "cancelled": (0x747F8D, "⚫ Cancelled")}[w["status"]]
    title = f"{w['game']}  •  Wager #{num(wid)}"
    if w.get("test"):
        title = "🧪 TEST  •  " + title
    elif w["stake"] >= BIG:
        title = "🔥 HIGH STAKES  •  " + title
    e = discord.Embed(title=title, color=color,
                      description=f"**{badge}**\n▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬")
    e.add_field(name="💰 Stake", value=f"**{w['stake']:,}**\nwin it or lose it")
    e.add_field(name="🎯 Format", value=format_name(w))
    e.add_field(name="🧑‍⚖️ Referee",
                value=f"<@{w['ref']}>" if w["ref"]
                else "🙋 Requested" if w.get("want_ref") else "None")
    played = w["sa"] + w["sb"]
    head = (f"Round {played + 1}" if w["status"] == "live" and not decided(w)
            else f"Rounds played: {played}")
    e.add_field(name=f"📊 {head}", inline=False,
                value=f"```\nTEAM A   {w['sa']}  -  {w['sb']}   TEAM B\n```")
    def line(u):
        text = f"<@{u}>" + (" ✅" if u in w["ok"] else "")
        if str(u) in w.get("stats", {}):
            k, d = w["stats"][str(u)]
            text += f" • `{k}/{d}`"
        if str(u) in w.get("delta", {}):
            text += f" • **{w['delta'][str(u)]:+,}**"
        return text
    for t, icon in (("a", "🔵"), ("b", "🔴")):
        won = w["status"] == "finished" and w["s" + t] >= need(w)
        e.add_field(name=f"{icon} Team {t.upper()}" + (" 👑" if won else ""),
                    value="\n".join(map(line, w[t]))[:1024] or "*Open slot*")
    if w["pending"]:
        e.add_field(name="⏳ Waiting on the other team",
                    value=w["pending"]["text"][:1024], inline=False)
    times = [f"{label} <t:{w[key]}:f>" for label, key in
             (("Started", "start"), ("Ended", "end")) if w.get(key)]
    if times:
        e.add_field(name="🕒 Time", value="\n".join(times), inline=False)
    if w.get("closed_by"):
        verb = "Cancelled" if w["status"] == "cancelled" else "Ended"
        e.add_field(name=f"🔒 {verb} by", value=f"<@{w['closed_by']}>")
    if w.get("overridden_by"):
        e.add_field(name="⚖️ Overridden by", value=f"<@{w['overridden_by']}>")
    e.set_footer(text=f"ID {wid} • Shekels are points with no cash value")
    return e


def standings(days=0, game=None, top=10):
    since = max(db.get("board_since", 0),
        time.time() - days * 86400 if days else 0)
    s = {}
    for w in db["wagers"].values():
        if (w["status"] != "finished" or w.get("test") or w["end"] < since
                or game and w["game"] != game):
            continue
        for u in players(w):
            r = s.setdefault(u, [0, 0, 0, 0, 0])
            d = w["delta"].get(str(u), 0)
            k, dead = w.get("stats", {}).get(str(u), (0, 0))
            for n, v in enumerate((d, d > 0, 1, k, dead)):
                r[n] += v
    rows = sorted(s.items(), key=lambda x: x[1][0], reverse=True)[:top]
    medals = ["🥇", "🥈", "🥉"]
    return "\n".join(
        f"{medals[n] if n < 3 else f'`{n + 1}.`'} <@{u}>  **{r[0]:+,}**  •  "
        f"{r[1] / r[2]:.0%} WR  •  {r[3] / max(r[4], 1):.2f} K/D"
        for n, (u, r) in enumerate(rows)) or "*No wagers yet*"


def guide():
    e = discord.Embed(title="📌 How to Wager", color=0xD4AF37, description=(
        f"**Before you start:** you need the **{WAGER_ROLE}** role. Join a "
        "voice channel and type `/shekels` to see yours and collect the daily ones.\n\n"
        "**1. Open** — press **🎲 Start a Wager** below, or use `/wager`. "
        "Every wager gets its own post. Optional: `best_of` "
        "or `first_to` (up to 10 rounds), "
        "`request_ref`, `match_type` (1v1 or teams).\n"
        "**2. Join** — press **Join Team A** or **Join Team B** on the wager. "
        "If the referee adds you, press **Accept**.\n"
        f"**Want a referee?** ({BIG - 1:,} or less) Press **Request ref** and "
        "the wager waits for one. Any admin who isn't playing can press "
        "**Be the referee**.\n"
        "**3. Start**\n"
        f"> **{BIG - 1:,} or less, no referee:** a 1v1 starts as soon as both "
        "sides are filled. For team wagers, whoever opened it presses "
        "**Start**.\n"
        "> **With a referee:** the referee presses **Start** once everyone "
        "is in.\n"
        f"> **{BIG:,} or more:** an admin who isn't playing approves it first, "
        "then the referee starts it.\n"
        "**4. Score** — the referee records each round. With no referee, one "
        "team records it and the other confirms.\n"
        "**5. Done** — the deciding round pays out. Then **Add K/D** if you "
        "like, or hit **Rematch**.\n"
        "Extra controls are under **⚙️ More** on each wager."))
    rows = [f"• [#{num(n)} {w['game']}]({w['url']}) — **{w['stake']:,}** • "
            f"{len(w['a'])} vs {len(w['b'])}"
            for n, w in db["wagers"].items()
            if w["status"] == "setup" and w.get("url")]
    e.add_field(name="🟡 Open wagers",
                value="\n".join(rows[-8:]) or "*None right now*")
    e.add_field(name="📜 Latest results", inline=False,
                value=results_text(count=4, limit=1000))
    return e


class StakeForm(discord.ui.Modal, title="Your stake"):
    stake = discord.ui.TextInput(label="Shekels", placeholder="e.g. 100",
                                 max_length=10)

    def __init__(self, choices):
        super().__init__()
        self.choices = choices

    async def on_submit(self, i):
        text = self.stake.value.strip().replace(",", "")
        if not text.isdecimal() or not 1 <= int(text) <= 10_000_000:
            return await i.response.send_message(
                "Type a whole number from 1 to 10,000,000, then press "
                "**Enter stake** again.", ephemeral=True)
        await open_wager(i, stake=int(text), **self.choices)


def menu(place, rows, chosen, row=None):
    pick = discord.ui.Select(placeholder=place, row=row, options=[
        discord.SelectOption(label=label, value=str(value))
        for label, value in rows][:25])

    async def callback(i):
        await chosen(i, pick.values[0])

    pick.callback = callback
    return pick


def options_step(game):
    """Last step. The defaults are fine, so Enter stake is enough."""
    choices = {"game": game, "best_of": 1, "first_to": None, "multi": False,
               "request_ref": False}
    view = discord.ui.View(timeout=600)

    def setter(key, turn):
        async def chosen(i, value):
            choices[key] = turn(value)
            await i.response.defer()
        return chosen

    async def length(i, value):  # one menu, so only one kind can be picked
        kind, n = value.split()
        choices.update(best_of=int(n) if kind == "best" else 1,
                       first_to=int(n) if kind == "first" else None)
        await i.response.defer()

    view.add_item(menu("Best of 1 (or pick best of / first to)", [
        *((f"Best of {n}", f"best {n}") for n in (1, 3, 5, 7)),
        *((f"First to {n}", f"first {n}") for n in range(1, 11))], length, 0))
    view.add_item(menu("1v1 (change if you like)", [
        ("1v1", 0), ("Teams", 1)], setter("multi", lambda v: v == "1"), 1))
    ref = discord.ui.Button(label="Referee: no", emoji="🧑‍⚖️", row=2)

    async def toggle(i):
        choices["request_ref"] = not choices["request_ref"]
        ref.label = f"Referee: {'yes' if choices['request_ref'] else 'no'}"
        await i.response.edit_message(view=view)

    go = discord.ui.Button(label="Enter stake", emoji="💰", row=2,
                           style=discord.ButtonStyle.success)

    async def ask(i):
        await i.response.send_modal(StakeForm(choices))

    ref.callback, go.callback = toggle, ask
    view.add_item(ref)
    view.add_item(go)
    return view


class StartWager(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="Start a Wager", emoji="🎲", custom_id="wager:start",
                       style=discord.ButtonStyle.success)
    async def start(self, i, button):
        if not allowed(i.user):
            return await i.response.send_message(
                "You need the Wager role.", ephemeral=True)

        async def type_chosen(i, kind):
            names = [g for g in db["games"] if type_of(g) == kind]

            async def game_chosen(i, game):
                await i.response.edit_message(
                    content=f"**{game}**: set it up, then enter your stake.",
                    view=options_step(game))

            view = discord.ui.View(timeout=600)
            view.add_item(menu("Which game?", [(g, g) for g in names],
                               game_chosen))
            extra = " (more games: use `/wager`)" if len(names) > 25 else ""
            await i.response.edit_message(content=f"Pick a game{extra}:",
                                          view=view)

        kinds = [t for t in (*TYPES, "Other")
                 if any(type_of(g) == t for g in db["games"])]
        view = discord.ui.View(timeout=600)
        view.add_item(menu("What kind of game?", [(k, k) for k in kinds],
                           type_chosen))
        await i.response.send_message("Let's set up your wager.", view=view,
                                      ephemeral=True)


async def open_wager(i, game, stake, best_of=1, first_to=None,
                     request_ref=False, multi=False):
    """Used by /wager and the button."""
    if not allowed(i.user):
        return await i.response.send_message(
            "You need the Wager role.", ephemeral=True)
    if game not in db["games"]:
        return await i.response.send_message(
            "Pick a game from the list.", ephemeral=True)
    await i.response.defer(ephemeral=True, thinking=True)
    wid = str(db["next"])
    db["next"] += 1
    db["wagers"][wid] = dict(
        num=next_num(), game=game, stake=stake, by=i.user.id,
        best=first_to * 2 - 1 if first_to else best_of,
        first_to=bool(first_to), multi=multi,
        ref=None, want_ref=request_ref and stake < BIG,
        a=[], b=[], ok=[], sa=0, sb=0, status="setup", approved=False,
        pending=None, vcs=[])
    save()
    try:
        posted = await new_post(i.guild, wid)
    except (discord.HTTPException, RuntimeError) as e:
        db["wagers"].pop(wid, None)  # no half-made wager left behind
        save()
        return await i.followup.send(f"Couldn't post the wager: {e}",
                                     ephemeral=True)
    await log_wager(i.guild, wid)
    await sticky()
    await i.followup.send(
        f"✅ Wager #{num(wid)} is open: **[go to your wager]({posted.jump_url})**",
        ephemeral=True)


sticky_lock = asyncio.Lock()


async def sticky(repost=False):
    async with sticky_lock:
        try:
            ch = client.get_channel(STICKY_ID) or await client.fetch_channel(STICKY_ID)
            old = db.get("sticky")
            if old:
                msg = ch.get_partial_message(old)
                try:
                    if not repost:
                        await msg.edit(embed=guide(), view=StartWager())
                        return
                    await msg.delete()
                except discord.NotFound:
                    pass
            db["sticky"] = (await ch.send(embed=guide(),
                                        view=StartWager())).id
            save()
        except discord.HTTPException as e:
            print("Couldn't update the sticky message:", e)


def finished(games=None, count=5):
    rows = [(wid, w) for wid, w in db["wagers"].items()
            if w["status"] == "finished" and not w.get("test")
            and (games is None or w["game"] in games)]
    return sorted(rows, key=lambda x: x[1]["end"], reverse=True)[:count]


def result_line(w):
    a_won = w["sa"] > w["sb"]
    winners, losers = (w["a"], w["b"]) if a_won else (w["b"], w["a"])

    def names(team):
        more = f" +{len(team) - 3}" if len(team) > 3 else ""
        return " ".join(f"<@{u}>" for u in team[:3]) + more

    pot = sum(v for v in w.get("delta", {}).values() if v > 0)
    return (f"🏆 {names(winners)} beat {names(losers)}\n"
            f"┗ **{max(w['sa'], w['sb'])}–{min(w['sa'], w['sb'])}** • "
            f"{w['game']} • 💰 {pot:,} • <t:{w['end']}:R>")


def results_text(games=None, count=5, limit=3800):
    text = ""
    for _, w in finished(games, count):
        line = result_line(w) + "\n"
        if len(text) + len(line) > limit:
            break
        text += line
    return text or "*No results yet. Be the first!*"


async def delete_posts(guild, wagers):
    """Remove these wagers' posts. Returns how many went."""
    deleted = 0
    for w in wagers.values():
        if not own_post(w):
            continue
        try:
            thread = await fetch_thread(guild, w["post"])
            if thread:
                await thread.delete()
            cid = int(w["url"].split("/")[-2])
            if cid != w["post"]:  # the card sits in the channel itself
                await guild.get_channel(cid).get_partial_message(w["post"]).delete()
            deleted += 1
        except discord.NotFound:
            deleted += 1
        except (discord.HTTPException, AttributeError) as e:
            print("Couldn't delete a wager post:", e)
        w.pop("post", None)
    save()
    return deleted


async def refresh_board():
    await sticky()
    embeds = [discord.Embed(title=t, color=c, description=standings(d))
              for t, c, d in (("🏆 All-Time Leaderboard", 0xD4AF37, 0),
                              ("📅 Monthly (last 30 days)", 0x0038B8, 30),
                              ("⚡ Weekly (last 7 days)", 0x2ECC71, 7))]
    games_e = discord.Embed(title="🎮 Top 3 by Game", color=0x9B59B6,
                            timestamp=discord.utils.utcnow())
    played = [x["game"] for x in db["wagers"].values()
              if x["status"] == "finished" and not x.get("test")]
    for g in sorted(set(played), key=played.count, reverse=True)[:8]:
        games_e.add_field(name=g, value=standings(0, g, 3)[:400], inline=False)
    games_e.set_footer(text="Updates automatically")
    if games_e.fields:
        embeds.append(games_e)
    room = 5800 - sum(len(x) for x in embeds)
    if room > 300:
        embeds.append(discord.Embed(
            title="📜 Recent Results", color=0x0038B8,
            description=results_text(count=8, limit=min(room - 100, 3800))))
    try:
        ch = await client.fetch_channel(BOARD_ID)
        if db.get("board"):
            try:
                await ch.get_partial_message(db["board"]).edit(embeds=embeds)
                return
            except discord.NotFound:
                pass
        db["board"] = (await ch.send(embeds=embeds)).id
        save()
    except discord.HTTPException as e:
        print("Couldn't update the leaderboard:", e)


@tasks.loop(hours=1)
async def board_loop():
    guild = client.get_guild(home_guild)
    await refresh_board()
    if guild and db.get("wager_home"):
        await retire_old(guild)
        for wid, w in list(db["wagers"].items()):
            if own_post(w) and (w["status"] in ("setup", "live")
                                or w.get("post_state") != post_state(wid)):
                await sync_post(guild, wid)


@board_loop.before_loop
async def before_board():
    await client.wait_until_ready()


def category(guild):
    cat = guild.get_channel(CATEGORY_ID)
    if not isinstance(cat, discord.CategoryChannel):
        raise RuntimeError("Wager category not found.")
    return cat


async def channel(guild, name):
    if name == LOG_CH and guild.get_channel(db.get("wager_log", 0)):
        return guild.get_channel(db["wager_log"])
    cat = category(guild)
    return (discord.utils.get(cat.text_channels, name=name)
            or await guild.create_text_channel(name, category=cat))


TYPES = {name.split("・")[-1]: games for name, games in GENRES.items()}
STATUS_TAGS = {"setup": "Open", "live": "Live", "finished": "Final",
               "cancelled": "Cancelled"}


def type_of(game):
    return next((t for t, games in TYPES.items() if game in games), "Other")


def post_title(wid):
    w = db["wagers"][wid]
    title = f"#{num(wid)} · {w['game']} · {w['stake']:,}"
    if w["status"] == "finished":
        x, y = w["sa"], w["sb"]
        title += f" · Team {'A' if x > y else 'B'} wins {max(x, y)}-{min(x, y)}"
    elif w["status"] == "cancelled":
        title += " · Cancelled"
    return title[:100]


def post_state(wid):
    return [post_title(wid), db["wagers"][wid]["status"]]


def own_post(w):
    return bool(w.get("post") and w.get("url", "").endswith(f"/{w['post']}"))


def post_tags(home, wid):
    w = db["wagers"][wid]
    wanted = (type_of(w["game"]), STATUS_TAGS[w["status"]])
    return [t for t in home.available_tags if t.name in wanted]


async def fetch_thread(guild, cid):
    try:
        return guild.get_channel_or_thread(cid) or await client.fetch_channel(cid)
    except discord.NotFound:
        return None


background = set()


def spawn(job):
    """Run something on the side, so buttons and commands never wait on it."""
    def done(task):
        background.discard(task)
        if not task.cancelled() and task.exception():
            print("Wager background job failed:", task.exception())

    task = asyncio.create_task(job)
    background.add(task)
    task.add_done_callback(done)


async def home_channel(guild):
    """A forum if Discord allows one here, otherwise a channel with threads."""
    cat = category(guild)
    found = (guild.get_channel(db.get("wager_home", 0))
             or discord.utils.get(cat.channels, name=HOME))
    if not found:
        rules = dict(cat.overwrites)
        # posts are made by the bot; people talk inside them
        for target in (guild.default_role, *rules):
            rule = rules.get(target, discord.PermissionOverwrite())
            rule.update(send_messages=False)
            rules[target] = rule
        about = "Every wager has its own post. Filter by tag, or search a game."
        try:
            found = await guild.create_forum(
                HOME, category=cat, overwrites=rules, topic=about)
        except discord.HTTPException as e:  # forums need a Community server
            print("No forum here, so a channel with threads is used:", e,
                  file=sys.__stdout__)
            found = await guild.create_text_channel(
                HOME, category=cat, overwrites=rules, topic=about)
    db["wager_home"] = found.id
    save()
    return found


async def ensure_tags(home):
    """Forum tags for the kind of game and where the wager stands."""
    if not isinstance(home, discord.ForumChannel):
        return
    have = {t.name for t in home.available_tags}
    for name in [*TYPES, "Other", *STATUS_TAGS.values()]:
        if name not in have:
            try:
                await home.create_tag(name=name)
            except discord.HTTPException as e:
                print(f"Couldn't add the {name} tag:", e)


async def new_post(guild, wid):
    """Give a wager its own post. Returns the message with its card."""
    w = db["wagers"][wid]
    home = await home_channel(guild)
    done = w["status"] in ("finished", "cancelled")
    extra = {"embed": card(wid),
             "allowed_mentions": discord.AllowedMentions.none()}
    if done:
        extra["content"] = f"📅 Played <t:{int(w.get('end', 0))}:D>"
    else:
        extra["view"] = Panel(wid)
    title = post_title(wid)
    if isinstance(home, discord.ForumChannel):
        made = await home.create_thread(
            name=title, applied_tags=post_tags(home, wid),
            auto_archive_duration=10080, **extra)
        thread, message = made.thread, made.message
    else:
        message = await home.send(**extra)
        thread = await message.create_thread(
            name=title, auto_archive_duration=10080)
    w.update(post=message.id, url=message.jump_url, post_state=post_state(wid))
    save()
    if done:  # finished ones sit under "older posts"
        try:
            await thread.edit(archived=True)
        except discord.HTTPException as e:
            print("Couldn't close a finished wager post:", e)
    return message


post_locks = {}


async def sync_post(guild, wid):
    """Bring a post's title, tags and card up to date with its wager."""
    async with post_locks.setdefault(wid, asyncio.Lock()):
        w = db["wagers"].get(wid)
        if not w or not own_post(w):
            return
        try:
            thread = await fetch_thread(guild, w["post"])
            if not thread:
                return
            done = w["status"] in ("finished", "cancelled")
            state = post_state(wid)
            if w.get("post_state") == state:
                if not done and thread.archived:  # or its buttons freeze
                    await thread.edit(archived=False)
                return
            if thread.archived:
                await thread.edit(archived=False)
            cid = int(w["url"].split("/")[-2])
            where = thread if cid == thread.id else guild.get_channel(cid)
            await where.get_partial_message(w["post"]).edit(
                embed=card(wid), view=view_for(wid))
            changed = {"archived": w["status"] == "cancelled"}
            if w["status"] == "finished":  # stays up a day for a rematch
                changed["auto_archive_duration"] = 1440
            home = await home_channel(guild)
            if isinstance(home, discord.ForumChannel):
                changed["applied_tags"] = post_tags(home, wid)
            if thread.name != state[0]:  # Discord limits renaming, so rarely
                changed["name"] = state[0]
            await thread.edit(**changed)
            w["post_state"] = state
            save()
        except (discord.HTTPException, RuntimeError, AttributeError) as e:
            print(f"Couldn't update the post for wager {wid}:", e)


def active_embed():
    rows = []
    for wid, w in db["wagers"].items():
        if w["status"] not in ("setup", "live") or w.get("test"):
            continue
        need_admin = (
            "🛡️ needs approval" if w["stake"] >= BIG and not w["approved"]
            else "🧑‍⚖️ wants a referee" if w.get("want_ref") and not w["ref"]
            else "")
        line = (f"{'🟢' if w['status'] == 'live' else '🟡'} "
                f"**[#{num(wid)} {w['game']}]({w.get('url', '')})** • "
                f"{w['stake']:,} • {len(w['a'])} vs {len(w['b'])}")
        if w["status"] == "live":
            line += f" • score {w['sa']}-{w['sb']}"
        if need_admin:
            line += f" • {need_admin}"
        rows.append((not need_admin, line))
    text = ""
    for _, line in sorted(rows, key=lambda x: x[0]):  # waiting on you first
        if len(text) + len(line) > 3900:
            text += "…and more\n"
            break
        text += line + "\n"
    return discord.Embed(
        title="🎯 Active Wagers", color=0xD4AF37,
        description=text or "*Nothing open right now.*")


active_lock = asyncio.Lock()


async def update_active(guild):
    """The admins' list of open and live wagers, with a link to each."""
    async with active_lock:
        embed = active_embed()
        try:
            ch = (guild.get_channel(db.get("active_channel", 0))
                  or discord.utils.get(guild.text_channels, name=ACTIVE))
            if not ch:
                hidden = discord.PermissionOverwrite(view_channel=False)
                ch = await guild.create_text_channel(
                    ACTIVE, category=guild.get_channel(STAFF_CATEGORY_ID),
                    overwrites={guild.default_role: hidden,
                                guild.me: discord.PermissionOverwrite(
                                    view_channel=True)})
                db.pop("active_text", None)
            db["active_channel"] = ch.id
            if db.get("active_msg") and db.get("active_text") == embed.description:
                return
            if db.get("active_msg"):
                try:
                    await ch.get_partial_message(db["active_msg"]).edit(embed=embed)
                    db["active_text"] = embed.description
                    save()
                    return
                except discord.NotFound:
                    pass
            db["active_msg"] = (await ch.send(embed=embed)).id
            db["active_text"] = embed.description
            save()
        except discord.HTTPException as e:
            print("Couldn't update the active wagers list:", e)


def old_channels(guild):
    """The separate wager channels from before, wherever they are now."""
    homes = {CATEGORY_ID, db.get("wager_archive")}
    ids = {*GAME_CHANNELS.values(), *db.get("genre_channels", {}).values()}
    ids |= {c.id for c in guild.text_channels
            if c.category_id in homes
            and (c.name in OLD_ROOMS or c.name in GAME_CHANNELS
                 or (c.category_id == db.get("wager_archive")
                     and "wager" in c.name))}
    ids -= {db.get("wager_home"), db.get("wager_log"), db.get("info_channel"),
            BOARD_ID, STICKY_ID, PING_CHANNEL}
    return [ch for ch in (guild.get_channel(i) for i in sorted(ids)) if ch]


def open_in(channel_id):
    """Open wagers whose card is in that channel."""
    return [wid for wid, w in db["wagers"].items()
            if w["status"] in ("setup", "live") and w.get("url")
            and int(w["url"].split("/")[-2]) == channel_id]


async def move_open(guild, ch):
    """Give open wagers a new card in their post, so the channel can go."""
    for wid in open_in(ch.id):
        w = db["wagers"][wid]
        old = int(w["url"].split("/")[-1])
        await new_post(guild, wid)
        try:
            await ch.get_partial_message(old).delete()
        except discord.NotFound:
            pass
        await update_ping(guild, wid)  # announcements link to the new card


async def copy_message(log, m):
    """One message into the log. Raises rather than leaving anything out."""
    parts = [m, *getattr(m, "message_snapshots", [])]  # forwards count too
    body = "\n".join(p.content for p in parts if p.content)
    body += "".join(f"\n[sticker: {x.name}]" for x in m.stickers)
    if getattr(m, "poll", None):
        body += f"\n[poll: {m.poll.question}] " + ", ".join(
            f"{a.text} ({a.vote_count})" for a in m.poll.answers)
    text = (f"**{m.author.display_name}** (<@{m.author.id}>) • "
            f"<t:{int(m.created_at.timestamp())}:f>")
    if body:
        text += "\n" + body
    embeds = [e for p in parts for e in p.embeds if e.type == "rich"][:10]
    files = [await a.to_file(spoiler=a.is_spoiler())
             for p in parts for a in p.attachments]
    quiet = discord.AllowedMentions.none()
    chunks = [text[i:i + 2000] for i in range(0, len(text), 2000)]
    for n, chunk in enumerate(chunks, 1):
        await log.send(chunk, embeds=embeds if n == len(chunks) else [],
                       allowed_mentions=quiet)
    for file in files:
        await log.send(file=file)


async def copy_channel(log, ch):
    """Copy what hasn't been copied yet. Returns how many messages that was."""
    sources = [ch, *getattr(ch, "threads", [])]
    seen = {x.id for x in sources}
    # a post is itself a thread, so only channels have more inside them
    for private in (False, True) if hasattr(ch, "archived_threads") else ():
        async for thread in ch.archived_threads(limit=None, private=private):
            if thread.id not in seen:
                seen.add(thread.id)
                sources.append(thread)
    done = db.setdefault("copied", {})  # so a restart carries on, not over
    count = 0
    for source in sources:
        last = done.get(str(source.id))
        if not last:
            await log.send(f"📦 **Old wager channel: #{source.name}**",
                           allowed_mentions=discord.AllowedMentions.none())
            done[str(source.id)] = last = 1
            save()
        async for m in source.history(limit=None, oldest_first=True,
                                      after=discord.Object(last)):
            if not m.is_system():
                await copy_message(log, m)
                count += 1
            done[str(source.id)] = m.id
            save()
    return count


retire_lock = asyncio.Lock()
stuck = set()  # channels that failed, left alone until the next restart


async def has_chat(post):
    """Did people talk in there? Cards can be rebuilt, chat can't."""
    async for m in post.history(limit=None):
        if not m.author.bot and not m.is_system():
            return True
    return False


async def own_posts(guild):
    """Give every wager that lacks one its own post, oldest first."""
    todo = [(wid, w) for wid, w in db["wagers"].items()
            if not w.get("test") and not own_post(w)
            and (w["status"] == "finished"
                 or w["status"] in ("setup", "live") and w.get("url"))]
    for wid, w in sorted(todo, key=lambda x: x[1].get("end", time.time())):
        if own_post(w):
            continue
        old = w.get("url")
        try:
            await new_post(guild, wid)
        except (discord.HTTPException, RuntimeError, KeyError) as e:
            print(f"Couldn't make a post for wager {wid}:", e)
            continue
        if old and w["status"] in ("setup", "live"):
            try:
                cid, mid = map(int, old.split("/")[-2:])
                ch = await fetch_thread(guild, cid)
                if ch:
                    await ch.get_partial_message(mid).delete()
            except discord.HTTPException as e:
                print("Couldn't remove an old card:", e)
            await update_ping(guild, wid)


async def drop_shared_posts(guild, log):
    """Remove the one-post-per-game-type posts from before."""
    for name, pid in list(db.get("posts", {}).items()):
        if pid in stuck or open_in(pid):
            continue
        try:
            post = await fetch_thread(guild, pid)
            if post:
                if post.archived:
                    await post.edit(archived=False)
                if await has_chat(post):
                    if not log or not client.intents.message_content:
                        continue
                    while await copy_channel(log, post):
                        pass
                home = await home_channel(guild)
                await post.delete()
                if not isinstance(home, discord.ForumChannel):
                    try:
                        await home.get_partial_message(pid).delete()
                    except discord.NotFound:
                        pass
            db["posts"].pop(name)
            save()
        except (discord.HTTPException, RuntimeError) as e:
            stuck.add(pid)
            print(f"Kept the {name} post:", e)


async def retire_old(guild):
    """Copy the old channels into the wager log, then delete them."""
    async with retire_lock:
        await own_posts(guild)
        log = guild.get_channel(db.get("wager_log", 0))
        await drop_shared_posts(guild, log)
        if not log:
            return  # nowhere to copy to yet; the next round tries again
        olds = [ch for ch in old_channels(guild) if ch.id not in stuck]
        if olds and not client.intents.message_content:
            print("Old wager channels were kept: turn on Message Content "
                  "Intent so their messages can be copied.")
            stuck.update(ch.id for ch in olds)
            return
        for ch in olds:
            try:
                await move_open(guild, ch)
                while await copy_channel(log, ch):
                    pass  # catch anything posted during the copy
                if open_in(ch.id):
                    continue
                await ch.delete(reason="Copied to the wager log")
            except discord.NotFound:
                pass
            except (discord.HTTPException, RuntimeError) as e:
                stuck.add(ch.id)
                print(f"Kept #{ch.name}, not everything could be copied:", e)
        archive = guild.get_channel(db.get("wager_archive", 0))
        if archive and not archive.channels:
            try:
                await archive.delete(reason="Nothing left in it")
                db.pop("wager_archive")
                save()
            except discord.HTTPException as e:
                print("Couldn't delete the old wagers category:", e)


async def setup_games():
    """Add the game list once, set up the wager posts and tidy the category."""
    guild = client.get_guild(home_guild)
    if not db.get("games_added"):  # once, so removed games stay removed
        have = {g.lower() for g in db["games"]}
        db["games"] += [g for g in WAGER_GAMES if g.lower() not in have]
        db["games_added"] = True
        save()
    home = await home_channel(guild)
    await ensure_tags(home)
    await arrange(guild, home)
    await update_active(guild)
    await sticky()  # puts the Start a Wager button up
    spawn(retire_old(guild))  # can take a while


async def arrange(guild, home):
    """Guide first, then how to wager, the leaderboard and the wagers."""
    cat = category(guild)
    ids = (db.get("info_channel"), STICKY_ID, BOARD_ID, home.id)
    wanted = [ch for ch in (guild.get_channel(i or 0) for i in ids) if ch]
    for ch in wanted:  # Discord only lets one channel change category at once
        if ch.category_id != cat.id:
            try:
                await ch.edit(category=cat)
            except discord.HTTPException as e:
                print(f"Couldn't move {ch.name}:", e)
    if sorted(wanted, key=lambda x: (x.position, x.id)) == wanted:
        return
    try:
        await client.http.bulk_channel_update(guild.id, [
            {"id": ch.id, "position": n} for n, ch in enumerate(wanted)])
    except discord.HTTPException as e:
        print("Couldn't sort the wager channels:", e)


log_lock = asyncio.Lock()


def changes(old, w, actor):
    """Describe what happened since the last time the wager was logged."""
    by = f" • by <@{actor}>" if actor else ""
    if old is None:
        return [f"📂 Opened by <@{w['by']}>"]
    if w.get("restarts", 0) != old.get("restarts", 0):
        return [f"🔁 Restarted{by}"]
    out = []
    for t in "ab":
        out += [f"➕ <@{u}> joined Team {t.upper()}" for u in w[t] if u not in old[t]]
        out += [f"➖ <@{u}> left Team {t.upper()}" for u in old[t] if u not in w[t]]
    out += [f"✅ <@{u}> accepted" for u in w["ok"]
            if u not in old["ok"] and u in old["a"] + old["b"]]
    if w["ref"] and w["ref"] != old["ref"]:
        out.append(f"🧑‍⚖️ <@{w['ref']}> is referee")
    if w["approved"] and not old["approved"]:
        out.append(f"🛡️ Approved{by}")
    if w["status"] == "live" and old["status"] == "setup":
        out.append(f"🚀 Started{by}")
    if (w["sa"], w["sb"]) != (old["sa"], old["sb"]):
        word = "Result overridden" if old["status"] == "finished" else "Score"
        out.append(f"📊 {word}: **{w['sa']}–{w['sb']}**{by}")
    if w["status"] != old["status"] and w["status"] in ("finished", "cancelled"):
        closer = w.get("closed_by") or actor
        out.append(f"{'🏁 Finished' if w['status'] == 'finished' else '✖️ Cancelled'}"
                   + (f" • by <@{closer}>" if closer else ""))
    return out


async def log_wager(guild, wid, actor=None, note=None):
    """One embed per wager in the log channel, edited as things happen."""
    async with log_lock:
        w = db["wagers"].get(wid)
        if not w:
            return
        await update_ping(guild, wid)
        new = changes(w.get("logged"), w, actor)
        if note:
            new.append(note + (f" • by <@{actor}>" if actor else ""))
        if not new:
            return
        stamp = f"<t:{int(time.time())}:T>"
        w.setdefault("events", []).extend(f"{stamp} {line}" for line in new)
        w["logged"] = {k: (list(w[k]) if isinstance(w[k], list) else w[k])
                       for k in ("a", "b", "ok", "ref", "approved", "status",
                                 "sa", "sb")}
        w["logged"]["restarts"] = w.get("restarts", 0)
        save()
        spawn(sync_post(guild, wid))
        spawn(update_active(guild))
        embed = card(wid)
        lines = w["events"][:]
        while len("\n".join(lines)) > 1000:
            lines.pop(0)
        embed.add_field(name="🧾 Timeline", value="\n".join(lines), inline=False)
        view = Override(wid) if w["status"] == "finished" else None
        quiet = discord.AllowedMentions.none()
        try:
            ch = await channel(guild, LOG_CH)
            if w.get("logmsg"):
                try:
                    await ch.get_partial_message(w["logmsg"]).edit(
                        embed=embed, view=view, allowed_mentions=quiet)
                    return
                except discord.NotFound:
                    pass
            extra = {"view": view} if view else {}
            w["logmsg"] = (await ch.send(
                embed=embed, allowed_mentions=quiet, **extra)).id
            save()
        except (discord.HTTPException, RuntimeError) as e:
            print("Couldn't update the wager log:", e)


async def make_vcs(guild, wid):
    w = db["wagers"][wid]
    join = discord.PermissionOverwrite(view_channel=True, connect=True)
    lock = discord.PermissionOverwrite(view_channel=True, connect=False)
    mover = discord.PermissionOverwrite(
        view_channel=True, connect=True, move_members=True)
    members = {u: await guild.fetch_member(u) for u in players(w)}
    ref = await guild.fetch_member(w["ref"]) if w["ref"] else None
    cat = category(guild)
    missed = []
    for side, team, other in (("A", "a", "b"), ("B", "b", "a")):
        over = {guild.default_role: discord.PermissionOverwrite(
            view_channel=False, connect=False), guild.me: mover}
        over.update({members[u]: join for u in w[team]})
        duel = len(w["a"]) == 1 and len(w["b"]) == 1
        over.update({members[u]: join if duel else lock for u in w[other]})
        over[guild.me] = mover
        if ref:
            over[ref] = mover
        vc = await guild.create_voice_channel(
            f"{w['game']} #{num(wid)} • Team {side}", category=cat, overwrites=over)
        w["vcs"].append(vc.id)
        save()
        for u in w[team]:
            if members[u].bot:
                continue
            state = members[u].voice
            if state and state.channel:
                w.setdefault("back", {})[str(u)] = state.channel.id
                save()
            try:
                await members[u].move_to(vc)
            except discord.HTTPException:
                missed.append(u)
    return missed


async def close(guild, wid):
    w = db["wagers"][wid]
    for u, cid in w.pop("back", {}).items():
        try:
            m = await guild.fetch_member(int(u))
            old = guild.get_channel(cid)
            if (old and m.voice and m.voice.channel
                    and m.voice.channel.id in w["vcs"]):
                await m.move_to(old)
        except discord.HTTPException as e:
            print("Couldn't move a player back:", e)
    for cid in w["vcs"]:
        try:
            await (await guild.fetch_channel(cid)).delete()
        except discord.HTTPException as e:
            print("Couldn't delete voice channel:", e)
    w["vcs"] = []
    save()
    await log_wager(guild, wid)
    await refresh_board()


async def finish(i, wid, stats):
    w = db["wagers"][wid]
    w.update(status="finished", end=int(time.time()), stats=stats,
             pending=None, delta=payouts(w), closed_by=i.user.id)
    if not w.get("test"):
        apply(w["delta"])
    save()
    await i.message.edit(embed=card(wid), view=view_for(wid))
    await close(i.guild, wid)


KD = re.compile(r"\s*(\d{1,4})\s*[/\- ]\s*(\d{1,4})\s*")


class Stats(discord.ui.Modal, title="Final kills and deaths"):
    def __init__(self, wid, names):
        super().__init__()
        self.wid = wid
        w = db["wagers"][wid]
        draft = w.get("draft", {})
        ids = [str(u) for u in players(w)]
        self.boxes = []
        if len(ids) <= 5:  # one box per player
            for u, name in zip(ids, names):
                icon = "🔵" if int(u) in w["a"] else "🔴"
                self.add(discord.ui.TextInput(
                    label=f"{icon} {name}"[:45], default=draft.get(u),
                    placeholder="Kills Deaths, e.g. 12 4", max_length=9), [u])
        else:  # Discord allows only 5 boxes, so one per team
            for t, icon in (("a", "🔵"), ("b", "🔴")):
                team = [str(u) for u in w[t]]
                self.add(discord.ui.TextInput(
                    label=f"{icon} Team {t.upper()}: type kills deaths",
                    style=discord.TextStyle.paragraph,
                    default="\n".join(
                        f"{w['names'].get(u, u)}: {draft.get(u, '')}"
                        for u in team)), team)

    def add(self, box, ids):
        self.boxes.append((box, ids))
        self.add_item(box)

    async def on_submit(self, i):
        w = db["wagers"].get(self.wid)
        if not w or w["status"] != "finished":
            return await i.response.send_message(
                "That wager isn't finished anymore.", ephemeral=True)
        entries, bad = {}, []
        for box, ids in self.boxes:
            if len(ids) == 1 and box.style == discord.TextStyle.short:
                values = [box.value]
            else:
                values = [x.rsplit(":", 1)[-1]
                          for x in box.value.strip().splitlines()]
            values += [""] * (len(ids) - len(values))
            for u, value in zip(ids, values):
                entries[u] = value.strip()
                if not KD.fullmatch(value):
                    bad.append(w.get("names", {}).get(u, u))
        w["draft"] = entries
        save()
        if bad:
            return await i.response.send_message(
                "Check these players: " + ", ".join(bad) + ". Type kills then "
                "deaths, like `12 4`. Press **Add K/D** again; what you typed "
                "is kept.", ephemeral=True)
        stats = {u: [int(n) for n in KD.fullmatch(v).groups()]
                 for u, v in entries.items()}
        await i.response.defer()
        w["stats"] = stats
        save()
        await show_card(self.wid)
        await log_wager(i.guild, self.wid, i.user.id, "📊 Kills and deaths added")
        await refresh_board()


def view_for(wid):
    """The buttons a wager's card should have right now."""
    w = db["wagers"][wid]
    if w["status"] in ("setup", "live"):
        return Panel(wid)
    if w["status"] == "finished":
        return Override(wid) if w.get("test") else After(wid)


class After(discord.ui.View):
    def __init__(self, wid):
        super().__init__(timeout=None)
        self.wid = wid
        for label, emoji, key, style, callback in (
                ("Rematch", "🔁", "rematch", discord.ButtonStyle.success,
                 self.rematch),
                ("Add K/D", "📊", "kd", discord.ButtonStyle.secondary,
                 self.kd)):
            b = discord.ui.Button(label=label, emoji=emoji, style=style,
                                  custom_id=f"w{wid}:{key}")
            b.callback = callback
            self.add_item(b)

    async def check(self, i):
        w = db["wagers"].get(self.wid)
        if not w or w["status"] != "finished":
            problem = "That wager isn't finished anymore."
        elif has(i.user, BLACKLIST_ROLE) or not (
                i.user.id in players(w) or is_admin(i.user)):
            problem = "Only its players or an admin can do that."
        else:
            return w
        await i.response.send_message(problem, ephemeral=True)

    async def kd(self, i):
        w = await self.check(i)
        if w:
            names = [w.setdefault("names", {}).get(str(p), str(p))
                     for p in players(w)]
            await i.response.send_modal(Stats(self.wid, names))

    async def rematch(self, i):
        w = await self.check(i)
        if not w:
            return
        u = i.user.id
        if u not in players(w) or not allowed(i.user):
            return await i.response.send_message(
                "Only the players can ask for a rematch.", ephemeral=True)
        old = db["wagers"].get(w.get("rematch"))
        if old and old["status"] in ("setup", "live") and old.get("url"):
            return await i.response.send_message(
                f"There's already one: **[go to the rematch]({old['url']})**",
                ephemeral=True)
        await i.response.defer(ephemeral=True, thinking=True)
        wid = str(db["next"])
        db["next"] += 1
        db["wagers"][wid] = dict(
            num=next_num(), game=w["game"], stake=w["stake"], by=u,
            best=w["best"], first_to=w.get("first_to", False),
            multi=w.get("multi", False), ref=None,
            want_ref=bool(w.get("want_ref")) and w["stake"] < BIG,
            a=list(w["a"]), b=list(w["b"]), ok=[u], sa=0, sb=0,
            status="setup", approved=False, pending=None, vcs=[],
            names=dict(w.get("names", {})), rematch_of=self.wid)
        w["rematch"] = wid  # set before posting, so a double press can't pair
        save()
        try:
            posted = await new_post(i.guild, wid)
        except (discord.HTTPException, RuntimeError) as e:
            db["wagers"].pop(wid, None)
            w.pop("rematch", None)
            save()
            return await i.followup.send(f"Couldn't post the rematch: {e}",
                                         ephemeral=True)
        await log_wager(i.guild, wid)
        await sticky()
        others = [p for p in players(w) if p != u]
        try:
            thread = await fetch_thread(i.guild, posted.id)
            await thread.send(
                " ".join(f"<@{p}>" for p in others) + f" <@{u}> wants a "
                f"rematch. [Press **Accept** on the wager]({posted.jump_url}).",
                allowed_mentions=discord.AllowedMentions(
                    everyone=False, roles=False,
                    users=[discord.Object(p) for p in others]))
        except (discord.HTTPException, AttributeError) as e:
            print("Couldn't tell the players about the rematch:", e)
        await i.followup.send(
            f"🔁 **[Go to the rematch]({posted.jump_url})**", ephemeral=True)


class Score(discord.ui.Modal, title="Override the result"):
    a = discord.ui.TextInput(label="Team A rounds", max_length=2)
    b = discord.ui.TextInput(label="Team B rounds", max_length=2)

    def __init__(self, wid):
        super().__init__()
        self.wid = wid

    async def on_submit(self, i):
        w = db["wagers"][self.wid]
        x, y = self.a.value.strip(), self.b.value.strip()
        ok = x.isdecimal() and y.isdecimal() and (
            max(int(x), int(y)) == need(w) > min(int(x), int(y)))
        if not ok:
            return await i.response.send_message(
                f"The winner needs {need(w)}, the loser fewer.", ephemeral=True)
        if not w.get("test") and w.get("start", 0) > db.get("bal_reset", 0):
            apply(w.get("delta", {}), -1)
        w.update(sa=int(x), sb=int(y), overridden_by=i.user.id)
        w["delta"] = payouts(w)
        if not w.get("test") and w.get("start", 0) > db.get("bal_reset", 0):
            apply(w["delta"])
        save()
        await i.response.edit_message(embed=card(self.wid), view=Override(self.wid))
        await log_wager(i.guild, self.wid, i.user.id)
        await refresh_board()


class SetScore(discord.ui.Modal, title="Rounds already won"):
    a = discord.ui.TextInput(label="Team A rounds", max_length=2, default="0")
    b = discord.ui.TextInput(label="Team B rounds", max_length=2, default="0")

    def __init__(self, wid):
        super().__init__()
        self.wid = wid

    async def on_submit(self, i):
        w = db["wagers"].get(self.wid)
        if not w or w["status"] not in ("setup", "live"):
            return await i.response.send_message(
                "That wager is closed.", ephemeral=True)
        x, y = self.a.value.strip(), self.b.value.strip()
        if not (x.isdecimal() and y.isdecimal()
                and max(int(x), int(y)) < need(w)):
            return await i.response.send_message(
                f"Each team can have {need(w) - 1} at most in "
                f"{format_name(w).lower()}, so there's still a match to play.",
                ephemeral=True)
        w.update(sa=int(x), sb=int(y), pending=None)
        save()
        await i.response.edit_message(embed=card(self.wid), view=Panel(self.wid))
        await log_wager(i.guild, self.wid, i.user.id)


class Override(discord.ui.View):
    def __init__(self, wid):
        super().__init__(timeout=None)
        self.wid = wid
        b = discord.ui.Button(label="Override", emoji="⚖️", custom_id=f"w{wid}:override",
                              style=discord.ButtonStyle.danger)
        b.callback = self.press
        self.add_item(b)

    async def press(self, i):
        w = db["wagers"].get(self.wid)
        if not w:
            return await i.response.send_message(
                "That wager's history was wiped.", ephemeral=True)
        if (not is_admin(i.user) or (i.user.id in players(w) and not w.get("test"))
                or w["status"] != "finished"):
            return await i.response.send_message(
                "Only an admin who didn't play can override.", ephemeral=True)
        await i.response.send_modal(Score(self.wid))


def blocker(w):
    if not w["a"] or not w["b"] or set(players(w)) - set(w["ok"]):
        return "Set both teams and have everyone Accept."
    busy = {p for x in db["wagers"].values()
            if x["status"] == "live" and not x.get("test") for p in players(x)}
    cost = w["stake"]
    problems = []
    for p in players(w):
        if p in busy:
            n = next(wid for wid, x in db["wagers"].items() if x["status"] == "live"
                     and not x.get("test") and p in players(x))
            problems.append(f"<@{p}> is still in live wager #{num(n)} (ID {n}).")
        elif bal(p) < cost:
            problems.append(f"<@{p}> has {bal(p):,} {CURRENCY} but needs {cost:,}.")
    if problems:
        return "\n".join(problems)


BLUE, RED = discord.ButtonStyle.primary, discord.ButtonStyle.danger
GREEN, GREY = discord.ButtonStyle.success, discord.ButtonStyle.secondary
LOOKS = {"joina": (BLUE, "🔵"), "joinb": (RED, "🔴"), "leave": (GREY, "🚪"),
         "accept": (GREEN, "✅"), "start": (GREEN, "🚀"),
         "approve": (GREEN, "🛡️"), "clear": (GREY, "🧹"),
         "cancel": (RED, "✖️"), "ra": (BLUE, "🔵"), "rb": (RED, "🔴"),
         "finish": (GREEN, "🏁"), "confirm": (GREEN, "👍"),
         "reject": (RED, "👎"), "reqref": (GREY, "🙋"),
         "takeref": (GREY, "🧑‍⚖️"), "more": (GREY, "⚙️"), "setscore": (GREY, "🔢"), "wina": (BLUE, "👑"), "winb": (RED, "👑")}


class Panel(discord.ui.View):
    def __init__(self, wid):
        super().__init__(timeout=None)
        self.wid = wid
        w = db["wagers"][wid]
        small, more = w["stake"] < BIG, bool(w.get("more"))
        main, extra, picks = [], [], []  # extra and picks hide under More
        if w["status"] == "setup":
            main += [("Join Team A", "joina"), ("Join Team B", "joinb")]
            if players(w):
                main.append(("Leave", "leave"))
            if set(players(w)) - set(w["ok"]):
                main.append(("Accept", "accept"))
            if w["a"] and w["b"]:
                main.append(("Start", "start"))
            if not small and not w["approved"]:
                main.append(("Admin approve", "approve"))
            if small:
                asked = w.get("want_ref") and not w["ref"]
                (main if asked else extra).append(
                    ("Step down" if w["ref"] else "Be the referee", "takeref"))
                if not w["ref"]:
                    extra.append(("Drop ref request" if w.get("want_ref")
                                  else "Request ref", "reqref"))
            extra.append(("Set score", "setscore"))
            if w["ref"]:
                extra.append(("Clear teams", "clear"))
                picks += [("a", "Referee: add to Team A"),
                          ("b", "Referee: add to Team B")]
            if not small:
                picks.append(("ref", "Admin: assign referee"))
        else:
            if w["pending"]:
                main += [("Confirm", "confirm"), ("Reject", "reject")]
            elif decided(w):
                main.append(("Finish", "finish"))
            else:
                word = "wins" if need(w) == 1 else "won a round"
                main += [(f"Team A {word}", "ra"), (f"Team B {word}", "rb")]
            if not decided(w):
                extra += [("Admin: Team A wins", "wina"),
                          ("Admin: Team B wins", "winb"),
                          ("Set score", "setscore")]
            if not w["ref"] and small:
                extra.append(("Be the referee", "takeref"))
        extra.append(("Cancel", "cancel"))
        if more:
            for row, (key, text) in enumerate(picks):
                self.pick(key, discord.ui.UserSelect, text, row)
        for label, key in main:
            self.button(label, key, None)
        self.button("Less" if more else "More", "more", None)
        for label, key in extra if more else []:
            self.button(label, key, None)

    def button(self, label, key, row):
        style, emoji = LOOKS[key]
        b = discord.ui.Button(label=label, row=row, style=style, emoji=emoji,
                              custom_id=f"w{self.wid}:{key}")
        async def cb(i):
            await self.press(i, key)
            await log_wager(i.guild, self.wid, i.user.id)
        b.callback = cb
        self.add_item(b)

    def pick(self, key, kind, text, row):
        s = kind(placeholder=text, row=row, custom_id=f"w{self.wid}:{key}",
                 max_values=1 if key == "ref" else 10)
        async def cb(i):
            await self.choose(i, key, s.values)
            await log_wager(i.guild, self.wid, i.user.id)
        s.callback = cb
        self.add_item(s)

    async def no(self, i, text):
        await i.response.send_message(text, ephemeral=True)

    async def update(self, i):
        save()
        await i.response.edit_message(embed=card(self.wid), view=Panel(self.wid))

    async def end(self, i):
        """The winner is settled: pay out. Kills and deaths can follow."""
        db["wagers"][self.wid]["pending"] = None
        save()
        await i.response.defer()
        await finish(i, self.wid, {})

    async def begin(self, i):
        w = db["wagers"][self.wid]
        w.update(status="live", start=int(time.time()), ok=[])
        w.pop("more", None)
        save()
        await i.response.edit_message(embed=card(self.wid), view=Panel(self.wid))
        await sticky()
        try:
            missed = await make_vcs(i.guild, self.wid)
            if missed:
                await i.followup.send(
                    "Couldn't move these players (are they in a voice "
                    "channel?): " + " ".join(f"<@{p}>" for p in missed))
        except discord.HTTPException as e:
            await i.followup.send(f"Couldn't make voice channels: {e}")

    async def choose(self, i, key, members):
        w = db["wagers"][self.wid]
        admin = is_admin(i.user)
        if w["status"] != "setup":
            return await self.no(i, "Teams are locked.")
        if key == "ref":
            m = members[0]
            if not admin or m.id in players(w) or has(m, BLACKLIST_ROLE):
                return await self.no(i, "Admins only, and not a player.")
            w["ref"] = m.id
            w["ok"] = [p for p in w["ok"] if p in players(w)]
        else:
            if i.user.id != w["ref"]:
                return await self.no(i, "Only the referee can add people.")
            other = w["b" if key == "a" else "a"]
            new = [m for m in members if m.id not in w[key]]
            if (any(not allowed(m) or m.id in other or m.id == w["ref"]
                    for m in new) or len(w[key]) + len(new) > 10):
                return await self.no(i, "Each player needs the wager role, one "
                                        "team, can't be the referee. Max 10.")
            w[key] += [m.id for m in new]
            w.setdefault("names", {}).update(
                {str(m.id): m.display_name for m in new})
        await self.update(i)

    async def press(self, i, key):
        w = db["wagers"][self.wid]
        u, admin = i.user.id, is_admin(i.user)
        boss = u == w["ref"]
        side = "a" if u in w["a"] else "b" if u in w["b"] else None
        judge = admin and not side  # non-playing admin
        if w["status"] not in ("setup", "live") or has(i.user, BLACKLIST_ROLE):
            return await self.no(i, "You can't use this.")
        if key == "more":  # just shows or hides the other controls
            w["more"] = not w.get("more")
            return await self.update(i)
        if w.get("test") and u not in OWNER_IDS:
            return await self.no(i, "This is a private test wager.")
        if key == "setscore":
            if not (boss or judge or (w.get("test") and u in OWNER_IDS)):
                return await self.no(i, "Only the referee or an admin who isn't "
                                        "playing can set the score.")
            return await i.response.send_modal(SetScore(self.wid))
        if key in ("wina", "winb"):
            if w["status"] != "live" or decided(w) or not (judge or w.get("test")):
                return await self.no(i, "Only an admin who isn't playing can do that.")
            w["s" + key[-1]] = need(w)
            return await self.end(i)
        if key == "cancel":
            if not (boss or judge or (w["status"] == "setup" and u == w["by"])):
                return await self.no(i, "Only the referee or an admin can cancel.")
            w.update(status="cancelled", end=int(time.time()), pending=None,
                     closed_by=i.user.id)
            save()
            await i.response.edit_message(embed=card(self.wid), view=None)
            return await close(i.guild, self.wid)
        if key == "reqref":
            if w["status"] != "setup" or w["ref"] or w["stake"] >= BIG:
                return await self.no(i, "You can't request a referee now.")
            if not (side or u == w["by"]):
                return await self.no(i, "Only the players can request one.")
            w["want_ref"] = not w.get("want_ref")
        elif key == "takeref":
            if w["stake"] >= BIG:
                return await self.no(i, "High wagers need admin approval.")
            if boss and w["status"] == "setup":
                w["ref"] = None
            elif w["ref"]:
                return await self.no(i, "This wager already has a referee.")
            elif not judge:
                return await self.no(i, "Only an admin who isn't playing can referee.")
            else:
                w.update(ref=u, pending=None)
                for cid in w["vcs"]:  # joined mid-match: let them move people
                    vc = i.guild.get_channel(cid)
                    if vc:
                        try:
                            await vc.set_permissions(i.user, view_channel=True,
                                                     connect=True, move_members=True)
                        except discord.HTTPException as e:
                            print("Couldn't give the referee the voice channel:", e)
        elif key == "approve":
            if not admin or side:
                return await self.no(i, "A non-playing admin must approve.")
            w["approved"] = True
            w["ref"] = w["ref"] or u
        elif key in ("joina", "joinb"):
            team = key[-1]
            if not allowed(i.user) or u == w["ref"]:
                return await self.no(i, "You need the Wager role, and the "
                                        "referee can't play.")
            if u not in w[team] and len(w[team]) >= 10:
                return await self.no(i, "That team is full.")
            solo = not w["ref"] and w["stake"] < BIG and not w.get("multi")
            if solo and any(p != u for p in w[team]):
                return await self.no(i, "This wager is 1v1 and that side is taken.")
            for t in "ab":
                if u in w[t]:
                    w[t].remove(u)
            w[team].append(u)
            if u not in w["ok"]:
                w["ok"].append(u)
            w.setdefault("names", {})[str(u)] = i.user.display_name
            if solo and w["a"] and w["b"] and not w.get("want_ref"):
                problem = blocker(w)
                if not problem:
                    return await self.begin(i)
                await self.update(i)
                return await i.followup.send(problem, ephemeral=True)
        elif key == "leave":
            if not side:
                return await self.no(i, "You're not on a team.")
            w[side].remove(u)
            if u in w["ok"]:
                w["ok"].remove(u)
        elif key == "clear":
            if not boss:
                return await self.no(i, "Only the referee can clear teams.")
            w.update(a=[], b=[], ok=[])
        elif key == "accept":
            if not side or not allowed(i.user):
                return await self.no(i, "You're not on a team.")
            if u not in w["ok"]:
                w["ok"].append(u)
            # a 1v1 rematch starts once both are in, like any other 1v1
            if (w.get("rematch_of") and w["a"] and w["b"]
                    and not set(players(w)) - set(w["ok"])
                    and not (w["ref"] or w.get("multi") or w.get("want_ref")
                             or w["stake"] >= BIG)):
                problem = blocker(w)
                if not problem:
                    return await self.begin(i)
                await self.update(i)
                return await i.followup.send(problem, ephemeral=True)
        elif key == "start":
            if not (boss if w["ref"] else u == w["by"]):
                return await self.no(i, "Only the referee can start it.")
            if w.get("want_ref") and not w["ref"]:
                return await self.no(i, "Waiting for a referee. Drop the request "
                                        "to start without one.")
            if w["stake"] >= BIG and not w["approved"]:
                return await self.no(i, "An admin has to approve this first.")
            problem = blocker(w)
            if problem:
                return await self.no(i, problem)
            return await self.begin(i)
        elif key in ("confirm", "reject"):
            p = w["pending"]
            if not p or not (side and side != p["side"]):
                return await self.no(i, "The other team has to answer.")
            w["pending"] = None
            if key == "confirm" and p["kind"] == "finish":
                await i.response.defer()
                return await finish(i, self.wid, p["stats"])
            if key == "confirm":
                w[p["kind"]] += 1
                if decided(w):
                    return await self.end(i)
        else:
            if not ((boss if w["ref"] else side) or (key == "finish" and judge)):
                return await self.no(i, "Only the referee can do that.")
            if w["pending"]:
                return await self.no(i, "Answer the pending request first.")
            if key == "finish":
                if not decided(w):
                    return await self.no(i, "There's no winner yet.")
                if w["ref"] or judge:
                    return await self.end(i)
                w["pending"] = {"kind": "finish", "stats": {}, "side": side,
                                "text": "Finish the match"}
                return await self.update(i)
            if decided(w):
                return await self.no(i, "The series is already decided.")
            score = "sa" if key == "ra" else "sb"
            if not boss:
                text = (f"Team {key[1].upper()} wins the match"
                        if w[score] + 1 >= need(w)
                        else f"Round for Team {key[1].upper()}")
                w["pending"] = {"kind": score, "side": side, "text": text}
            else:
                w[score] += 1
                if decided(w):
                    return await self.end(i)
        await self.update(i)


async def show_card(wid):
    """Refresh the wager's own message, or post it again if it's gone."""
    w = db["wagers"][wid]
    cid, mid = map(int, w["url"].split("/")[-2:])
    try:
        ch = client.get_channel(cid) or await client.fetch_channel(cid)
        if getattr(ch, "archived", False):
            await ch.edit(archived=False)
        await ch.get_partial_message(mid).edit(embed=card(wid),
                                              view=view_for(wid))
    except discord.NotFound:
        guild = client.get_guild(home_guild)
        await new_post(guild, wid)


async def restart(guild, wid, actor, best=None, first_to=None):
    w = db["wagers"][wid]
    w["restarts"] = w.get("restarts", 0) + 1
    if w["status"] in ("finished", "cancelled"):
        if (w["status"] == "finished" and not w.get("test")
                and w.get("start", 0) > db.get("bal_reset", 0)):
            apply(w.get("delta", {}), -1)  # take the payout back
        for key in ("start", "end", "delta", "closed_by", "overridden_by"):
            w.pop(key, None)
        w.update(status="setup", ok=players(w))
    for key in ("stats", "draft", "more", "rematch"):
        w.pop(key, None)
    w.update(sa=0, sb=0, pending=None)
    if first_to:  # after the refund, so the old payout is what gets undone
        w.update(best=first_to * 2 - 1, first_to=True)
    elif best:
        w.update(best=best, first_to=False)
    save()
    await log_wager(guild, wid, actor)
    try:
        await show_card(wid)
    except (discord.HTTPException, KeyError, ValueError) as e:
        print("Couldn't update the restarted wager:", e)
    await sticky()
    await refresh_board()


def announcement(guild, wid):
    """The ping line, the scoreboard, and buttons to the voice channels."""
    w = db["wagers"][wid]
    status = w["status"]
    headline, color = {
        "setup": ("🟡 Wager #{} is open!", 0xD4AF37),
        "live": ("🔥 Wager #{} is live!", 0x2ECC71),
        "finished": ("🏁 Wager #{} is over!", 0x0038B8),
        "cancelled": ("⚫ Wager #{} was cancelled.", 0x747F8D)}[status]
    blocks, seats, channels = [], [], {}
    for t, icon in (("a", "🔵"), ("b", "🔴")):
        title = f"{icon} Team {t.upper()}"
        if status != "cancelled":
            title += f"  —  {w['s' + t]}"
        if status == "finished" and w["s" + t] >= need(w):
            title += "  👑"
        names = " ".join(f"<@{u}>" for u in w[t]) or "*open slot*"
        blocks.append(f"## {title}\n{names}")
        if status in ("setup", "live"):
            for u in w[t]:
                member = guild.get_member(u)
                vc = member and member.voice and member.voice.channel
                name = member.display_name if member else w.get("names", {}).get(str(u), u)
                seats.append(f"{icon} {name}: {vc.name if vc else 'not in voice'}")
                if vc and vc.id not in w.get("vcs", []):  # team rooms are private
                    channels[vc.id] = vc.name
    if w.get("url"):
        blocks.append(f"**[➡️ Go to the wager]({w['url']})**")
    embed = discord.Embed(description="\n".join(blocks), color=color)
    embed.set_author(name=f"{w['game']} • {format_name(w)} • "
                          f"{w['stake']:,} {CURRENCY}")
    if seats:
        embed.set_footer(text="\n".join(seats)[:2048])  # small print, at the bottom
    view = discord.ui.View(timeout=None)  # link buttons sit under the embed
    for cid, name in list(channels.items())[:10]:
        view.add_item(discord.ui.Button(
            label=f"Join {name}"[:80], emoji="🔊",
            url=f"https://discord.com/channels/{guild.id}/{cid}"))
    text = f"<@&{PING_ROLE}> **{headline.format(num(wid))}**"
    return text, embed, view if channels else None


def snapshot(text, embed, view):
    links = [b.url for b in view.children] if view else []
    return text + json.dumps([embed.to_dict(), links], sort_keys=True)


def pings(w):
    """Every announcement posted for a wager."""
    return w.get("pings") or ([w["ping"]] if w.get("ping") else [])


ping_lock = asyncio.Lock()


async def post_result(wid):
    """A new message saying who won, for wagers that were announced."""
    w = db["wagers"][wid]
    if w["status"] != "finished" or time.time() - w.get("end", 0) > 600:
        return  # not over, or old news from before a restart of the bot
    won = "a" if w["sa"] > w["sb"] else "b"
    lost = "b" if won == "a" else "a"
    delta = w.get("delta", {})

    def side(t):
        return " ".join(f"<@{u}> **{delta.get(str(u), 0):+,}**" for u in w[t])

    text = (f"🏆 **Team {won.upper()} wins Wager #{num(wid)}, "
            f"{w['s' + won]}-{w['s' + lost]}!**\n"
            f"{w['game']} • Winners: {side(won)}\nLosers: {side(lost)}")
    if w.get("url"):
        text += f"\n[Go to the wager]({w['url']})"
    round_no = w.get("restarts", 0)
    last = w.get("result")  # [restart number, message, text]
    if last and last[0] == round_no and last[2] == text:
        return
    try:
        ch = client.get_channel(PING_CHANNEL) or await client.fetch_channel(PING_CHANNEL)
        winners = discord.AllowedMentions(
            everyone=False, roles=False,
            users=[discord.Object(u) for u in w[won]])
        if last and last[0] == round_no:  # an admin overrode the result
            await ch.get_partial_message(last[1]).edit(
                content=text, allowed_mentions=discord.AllowedMentions.none())
            mid = last[1]
        else:
            mid = (await ch.send(text, allowed_mentions=winners)).id
    except discord.HTTPException as e:
        print("Couldn't announce the winner:", e)
        return
    w["result"] = [round_no, mid, text]
    save()


async def update_ping(guild, wid):
    """Keep announcements current. Editing one doesn't ping anyone again."""
    async with ping_lock:
        w = db["wagers"].get(wid)
        if not w or not pings(w):
            return
        await post_result(wid)
        text, embed, view = announcement(guild, wid)
        mark = snapshot(text, embed, view)
        if mark == w.get("ping_text"):
            return
        kept, failed = [], False
        for mid in pings(w):
            try:
                ch = (client.get_channel(PING_CHANNEL)
                      or await client.fetch_channel(PING_CHANNEL))
                await ch.get_partial_message(mid).edit(
                    content=text, embed=embed, view=view,
                    allowed_mentions=discord.AllowedMentions.none())
                kept.append(mid)
            except discord.NotFound:
                pass  # someone deleted it
            except discord.HTTPException as e:
                print("Couldn't update the wager announcement:", e)
                kept.append(mid)
                failed = True
        w.pop("ping", None)
        w["pings"] = kept
        if not failed:
            w["ping_text"] = mark
        save()


@tasks.loop(seconds=20)
async def ping_loop():
    """Catches voice channel moves, and restyles old announcements on startup."""
    guild = client.get_guild(home_guild)
    if not guild:
        return
    if db.get("active_channel"):
        await update_active(guild)
    for wid, w in list(db["wagers"].items()):
        if pings(w):
            await update_ping(guild, wid)


@ping_loop.before_loop
async def before_pings():
    await client.wait_until_ready()


async def open_wagers(i, current):
    found = [(n, w) for n, w in db["wagers"].items()
             if w["status"] in ("setup", "live") and not w.get("test")]
    return [ac.Choice(name=f"#{num(n)} {w['game']} • {w['stake']:,} (ID {n})"[:100],
                      value=int(n))
            for n, w in reversed(found) if current in n][:25]


def find_wiped(wid):
    """A wiped wager's saved copy, or None. Doesn't change anything."""
    old = db.get("wiped", {}).get(wid)
    if old is None:  # wiped before the bot started keeping them
        try:
            with open("wagers-before-wipe.json") as f:
                old = json.load(f)["wagers"].get(wid)
        except (OSError, ValueError, KeyError):
            return None
    return old


def unwipe(wid, old):
    if old["status"] in ("setup", "live"):
        old["status"] = "cancelled"
    old.pop("back", None)
    old.update(vcs=[], num=next_num())  # its old number may be taken now
    db["wagers"][wid] = old
    db.get("wiped", {}).pop(wid, None)
    save()


async def games(i, current):
    return [ac.Choice(name=g, value=g) for g in db["games"]
            if current.lower() in g.lower()][:25]


def setup(bot, tree, server):
    global client, home_guild
    client, home_guild = bot, server.id

    def admin_cmd(c):
        c = ac.checks.has_permissions(administrator=True)(c)
        return ac.default_permissions(administrator=True)(c)

    @bot.event
    async def on_message(message):
        if message.channel.id == STICKY_ID and message.author.id != bot.user.id:
            await sticky(repost=True)

    def say(i, text):
        return i.response.send_message(text, ephemeral=True)

    @tree.command(description="Open a new wager", guild=server)
    @ac.choices(match_type=[
        ac.Choice(name="1v1 (starts as soon as both join)", value=0),
        ac.Choice(name="Teams (you press Start when ready)", value=1)])
    @ac.describe(game="Start typing to find your game",
                 match_type="1v1 or teams? Only matters with no referee",
                 request_ref="Wait for an admin to referee (1,000 or less)")
    @ac.choices(best_of=[ac.Choice(name=f"Best of {n}", value=n)
                         for n in (1, 3, 5, 7)])
    @ac.autocomplete(game=games)
    async def wager(i: discord.Interaction, game: str,
                    stake: ac.Range[int, 1, 10000000],
                    best_of: ac.Choice[int] = None,
                    request_ref: bool = False,
                    match_type: ac.Choice[int] = None,
                    first_to: ac.Range[int, 1, 10] = None):
        if best_of and first_to:
            return await say(i, ONE_FORMAT)
        await open_wager(
            i, game, stake, best_of.value if best_of else 1, first_to,
            request_ref, bool(match_type and match_type.value))

    @tree.command(description="Add a game", guild=server)
    @admin_cmd
    async def addgame(i: discord.Interaction, name: ac.Range[str, 1, 50]):
        if name not in db["games"]:
            db["games"].append(name)
            save()
        await say(i, f"{name} added.")

    async def owner_only(i):
        if i.user.id in OWNER_IDS:
            return True
        await say(i, "This command is private.")
        return False

    @tree.command(name="shekels_add", description="Give a player shekels",
                  guild=server)
    @ac.default_permissions(administrator=True)
    async def shekels_add(i: discord.Interaction, player: discord.Member,
                          amount: ac.Range[int, 1, 100000000]):
        if not await owner_only(i):
            return
        if player.bot or has(player, BLACKLIST_ROLE):
            return await say(i, "That member can't receive shekels.")
        db["bal"][str(player.id)] = bal(player.id) + amount
        save()
        await say(i, f"Added. {player.mention} now has {bal(player.id):,}.")

    @tree.command(description="Reset everyone to 100 shekels", guild=server)
    @ac.default_permissions(administrator=True)
    async def shekels_reset(i: discord.Interaction, confirm: bool):
        if not await owner_only(i):
            return
        if not confirm:
            return await say(i, "Nothing was reset.")
        if any(w["status"] == "live" and not w.get("test")
               for w in db["wagers"].values()):
            return await say(i, "Finish or cancel live wagers first.")
        db["bal"], db["bal_reset"] = {}, int(time.time())
        save()
        await say(i, f"Everyone now has {START} shekels.")

    @tree.command(name="shekels_edit", description="Set a player's shekels",
                  guild=server)
    @ac.describe(amount="Their new balance")
    @ac.default_permissions(administrator=True)
    async def shekels_edit(i: discord.Interaction, player: discord.Member,
                           amount: ac.Range[int, 0, 100000000]):
        if not await owner_only(i):
            return
        if player.bot:
            return await say(i, "Bots don't have shekels.")
        old = bal(player.id)
        db["bal"][str(player.id)] = amount
        save()
        await say(i, f"{player.mention}: **{old:,}** → **{amount:,}** shekels.")

    @tree.command(description="Cancel every open and live wager", guild=server)
    @ac.default_permissions(administrator=True)
    async def wager_closeall(i: discord.Interaction, confirm: bool):
        if not await owner_only(i):
            return
        if not confirm:
            return await say(i, "Nothing was closed.")
        await i.response.defer(ephemeral=True)
        closed = 0
        for wid, w in list(db["wagers"].items()):
            if w["status"] not in ("setup", "live"):
                continue
            w.update(status="cancelled", end=int(time.time()), pending=None,
                     closed_by=i.user.id)
            save()
            closed += 1
            try:
                if w.get("url"):
                    ch_id, msg_id = map(int, w["url"].split("/")[-2:])
                    try:
                        ch = await i.guild.fetch_channel(ch_id)
                        if getattr(ch, "archived", False):
                            await ch.edit(archived=False)
                        await ch.get_partial_message(msg_id).edit(
                            embed=card(wid), view=None)
                    except discord.NotFound:
                        pass
                await close(i.guild, wid)
            except discord.HTTPException as e:
                print(f"Problem closing wager {wid}:", e)
        db["num"] = 1
        save()
        await sticky()
        await i.followup.send(
            f"Closed {closed} wager(s). The next one will be #1.")

    @tree.command(description="Erase all wager and leaderboard history", guild=server)
    @ac.default_permissions(administrator=True)
    async def wager_wipe(i: discord.Interaction, confirm: bool):
        if not await owner_only(i):
            return
        if not confirm:
            return await say(i, "Nothing was wiped.")
        await i.response.defer(ephemeral=True)
        with open("wagers-before-wipe.json", "w") as f:
            json.dump(db, f)
        closed = 0
        for wid, w in list(db["wagers"].items()):
            if w["status"] not in ("setup", "live"):
                continue
            w.update(status="cancelled", end=int(time.time()), pending=None,
                     closed_by=i.user.id)
            save()
            closed += 1
            try:  # moves players back, deletes voice channels, logs it
                await close(i.guild, wid)
            except discord.HTTPException as e:
                print(f"Problem closing wager {wid}:", e)
        removed = len(db["wagers"])
        gone = dict(db["wagers"])
        db.setdefault("wiped", {}).update(db["wagers"])
        db["wagers"], db["num"] = {}, 1
        posts = db.pop("results", {})
        db.pop("board_since", None)
        save()
        for cid, (msg_id, _) in posts.items():
            try:
                ch = await client.fetch_channel(int(cid))
                await ch.get_partial_message(msg_id).delete()
            except discord.HTTPException as e:
                print("Couldn't delete a results post:", e)
        await refresh_board()
        cards = await delete_posts(i.guild, gone)
        try:
            await i.followup.send(
                f"Cancelled {closed} active wager(s), wiped {removed} in total and "
                f"deleted {cards} card(s). "
                "Logs and shekel balances are unchanged.", ephemeral=True)
        except discord.HTTPException:
            pass  # long clean-ups can outlast the reply window

    @tree.command(description="Clear the leaderboards", guild=server)
    @ac.default_permissions(administrator=True)
    async def leaderboard_reset(i: discord.Interaction, confirm: bool):
        if not await owner_only(i):
            return
        if not confirm:
            return await say(i, "Nothing was reset.")
        db["board_since"] = time.time()
        save()
        await i.response.defer(ephemeral=True)
        await refresh_board()
        await i.followup.send("Leaderboards cleared. Wager history is kept.")

    async def shekels_all(i: discord.Interaction):
        rows = sorted(db["bal"].items(), key=lambda x: x[1], reverse=True)
        text = "\n".join(f"<@{u}>  **{v:,}**" for u, v in rows) or "No balances yet."
        if len(text) > 4000:
            text = text[:4000].rsplit("\n", 1)[0] + "\n…"
        await i.response.send_message(ephemeral=True, embed=discord.Embed(
            title="💰 All balances", description=text, color=0xD4AF37))

    @tree.command(description="Private wager test", guild=server)
    @ac.default_permissions(administrator=True)
    @ac.autocomplete(game=games)
    async def wagertest(i: discord.Interaction, game: str,
                        first_to: ac.Range[int, 1, 10] = None):
        if i.user.id not in OWNER_IDS:
            return await say(i, "This command is private.")
        if game not in db["games"]:
            return await say(i, "Pick a game from the list.")
        await i.response.defer(ephemeral=True)
        me, dummy = i.user.id, i.guild.me.id
        wid = str(db["next"])
        db["next"] += 1
        db["wagers"][wid] = dict(
            num=next_num(), game=game, stake=100, by=me, ref=me, a=[me], b=[dummy], ok=[],
            sa=0, sb=0, best=first_to * 2 - 1 if first_to else 3,
            first_to=bool(first_to), multi=False, status="live", approved=True,
            pending=None, vcs=[], test=True, start=int(time.time()),
            names={str(me): i.user.display_name, str(dummy): "Test dummy"})
        save()
        try:
            ch = await test_room(i.guild)
            sent = await ch.send(embed=card(wid), view=Panel(wid))
            await log_wager(i.guild, wid)
            await make_vcs(i.guild, wid)
        except (discord.HTTPException, RuntimeError) as e:
            return await i.followup.send(f"Test failed: {e}")
        await i.followup.send(
            f"Test wager #{num(wid)}: **[go to it]({sent.jump_url})**")

    def claim_daily(member):
        """Give today's free shekels if they are due. Returns how many."""
        if has(member, BLACKLIST_ROLE):
            return 0
        today = datetime.now(TZ).strftime("%Y-%m-%d")
        claims = db.setdefault("daily", {})
        r = claims.get(str(member.id), {"day": "", "got": 0})
        if r["day"] == today:
            return 0
        got = r["got"] if r["day"][:7] == today[:7] else 0
        amount = min(DAILY, MONTHLY_CAP - got)
        if amount <= 0:
            return 0
        claims[str(member.id)] = {"day": today, "got": got + amount}
        db["bal"][str(member.id)] = bal(member.id) + amount
        return amount

    @tree.command(description="Your shekels. Also collects your daily ones",
                  guild=server)
    async def shekels(i: discord.Interaction, player: discord.Member = None):
        who = player or i.user
        if who.id != i.user.id and not is_admin(i.user):
            return await say(i, "You can only check your own shekels.")
        got = claim_daily(who) if who.id == i.user.id else 0
        text = f"💰 {who.mention} has **{bal(who.id):,}** shekels."
        if got:
            text += f"\n🎁 That includes today's free **{got}**."
        save()
        await say(i, text)

    @tree.command(description="Restart a wager from 0-0", guild=server)
    @ac.describe(wager_id="The ID at the bottom of the wager",
                 best_of="Change the format (leave empty to keep it)")
    @ac.choices(best_of=[ac.Choice(name=f"Best of {n}", value=n)
                         for n in (1, 3, 5, 7)])
    @admin_cmd
    async def wager_restart(i: discord.Interaction, wager_id: int,
                            best_of: ac.Choice[int] = None,
                            first_to: ac.Range[int, 1, 10] = None):
        wid = str(wager_id)
        wiped = wid not in db["wagers"]
        w = find_wiped(wid) if wiped else db["wagers"][wid]
        if not w:
            return await say(i, "There's no wager with that ID.")
        if w.get("test") and i.user.id not in OWNER_IDS:
            return await say(i, "This is a private test wager.")
        if i.user.id in players(w) and not w.get("test"):
            return await say(i, "You're in that wager, so another admin has "
                                "to restart it.")
        if best_of and first_to:
            return await say(i, ONE_FORMAT)
        await i.response.defer(ephemeral=True)
        if wiped:
            unwipe(wid, w)
        reopened = w["status"] in ("finished", "cancelled")
        await restart(i.guild, wid, i.user.id,
                      best_of and best_of.value, first_to)
        await i.followup.send(
            f"Wager #{num(wid)} is back to 0-0, {format_name(w).lower()}. "
            + ("It's open again, so press **Start** when ready."
               if reopened or w["status"] == "setup" else "It's still live.")
            + (f" **[Go to the wager]({w['url']})**" if w.get("url") else ""))

    @tree.command(description="Ping everyone about a wager", guild=server)
    @ac.describe(wager_id="Which wager to announce")
    @ac.autocomplete(wager_id=open_wagers)
    @admin_cmd
    async def wager_ping(i: discord.Interaction, wager_id: int):
        w = db["wagers"].get(str(wager_id))
        if not w or w["status"] not in ("setup", "live") or w.get("test"):
            return await say(i, "Pick an open or live wager.")
        if not players(w):
            return await say(i, "Nobody has joined that wager yet.")
        await i.response.defer(ephemeral=True)
        text, embed, view = announcement(i.guild, str(wager_id))
        try:
            ch = client.get_channel(PING_CHANNEL) or await client.fetch_channel(PING_CHANNEL)
            posted = await ch.send(text, embed=embed, view=view, allowed_mentions=discord.AllowedMentions(
                everyone=False, users=False, roles=[discord.Object(PING_ROLE)]))
        except discord.HTTPException as e:
            return await i.followup.send(f"Couldn't post it: {e}")
        w["pings"] = (pings(w) + [posted.id])[-5:]  # they all stay current
        w.pop("ping", None)
        w.pop("ping_text", None)
        save()
        link = f" • [the wager]({w['url']})" if w.get("url") else ""
        await i.followup.send(
            f"Posted: **[see the announcement]({posted.jump_url})**{link}. "
            "It updates with the score.")

    @tree.command(description="Start a wager for a match already being played",
                  guild=server)
    @ac.describe(score_a="Rounds Team A has won", score_b="Rounds Team B has won")
    @ac.choices(best_of=[ac.Choice(name=f"Best of {n}", value=n)
                         for n in (1, 3, 5, 7)])
    @ac.autocomplete(game=games)
    @admin_cmd
    async def wager_midgame(
            i: discord.Interaction, game: str,
            stake: ac.Range[int, 1, 10000000],
            score_a: ac.Range[int, 0, 9], score_b: ac.Range[int, 0, 9],
            a1: discord.Member, b1: discord.Member,
            best_of: ac.Choice[int] = None,
            first_to: ac.Range[int, 1, 10] = None,
            a2: discord.Member = None, b2: discord.Member = None,
            a3: discord.Member = None, b3: discord.Member = None,
            a4: discord.Member = None, b4: discord.Member = None,
            a5: discord.Member = None, b5: discord.Member = None):
        team_a = [m for m in (a1, a2, a3, a4, a5) if m]
        team_b = [m for m in (b1, b2, b3, b4, b5) if m]
        everyone = team_a + team_b
        ids = [m.id for m in everyone]
        if game not in db["games"]:
            return await say(i, "Pick a game from the list.")
        if bool(best_of) == bool(first_to):
            return await say(i, "Fill in either `best_of` or `first_to`.")
        if len(set(ids)) != len(ids):
            return await say(i, "Each player can only be listed once.")
        blocked = [m.mention for m in everyone if not allowed(m)]
        if blocked:
            return await say(i, "These need the Wager role (and no blacklist): "
                                + " ".join(blocked))
        if i.user.id in ids:
            return await say(i, "You're in this match, so another admin has "
                                "to start it.")
        state = dict(
            game=game, stake=stake, by=i.user.id,
            best=first_to * 2 - 1 if first_to else best_of.value,
            first_to=bool(first_to),
            multi=len(everyone) > 2, ref=i.user.id,
            a=[m.id for m in team_a], b=[m.id for m in team_b], ok=ids[:],
            sa=score_a, sb=score_b, status="setup", approved=True,
            pending=None, vcs=[],
            names={str(m.id): m.display_name for m in everyone})
        if max(score_a, score_b) >= need(state):
            return await say(i, f"In {format_name(state).lower()}, a team can only "
                                f"have {need(state) - 1} so far.")
        problem = blocker(state)  # enough shekels, not already in a match
        if problem:
            return await say(i, problem)
        await i.response.defer(ephemeral=True)
        try:
            wid = str(db["next"])
            db["next"] += 1
            state.update(num=next_num(), status="live", ok=[],
                         start=int(time.time()))
            db["wagers"][wid] = state
            save()
            posted = await new_post(i.guild, wid)
        except (discord.HTTPException, RuntimeError) as e:
            db["wagers"].pop(wid, None)
            save()
            return await i.followup.send(f"Couldn't open the wager: {e}")
        await log_wager(i.guild, wid, i.user.id)
        await sticky()
        note = ""
        try:
            missed = await make_vcs(i.guild, wid)
            if missed:
                note = (" Couldn't move (not in voice?): "
                        + " ".join(f"<@{p}>" for p in missed))
        except discord.HTTPException as e:
            note = f" Couldn't make voice channels: {e}"
        await i.followup.send(
            f"✅ Wager #{num(wid)} (ID {wid}) is live: "
            f"**[go to the wager]({posted.jump_url})**{note}")

    async def history(i: discord.Interaction, player: discord.Member = None,
                      wager_id: int = None):
        if wager_id is not None:
            if str(wager_id) not in db["wagers"]:
                return await say(i, "Not found.")
            url = db["wagers"][str(wager_id)].get("url")
            return await i.response.send_message(
                f"**[Go to the wager]({url})**" if url else None,
                embed=card(str(wager_id)), ephemeral=True)
        rows = [f"#{num(n)} (ID {n}) {w['game']} • {w['sa']}-{w['sb']} • {w['stake']} • "
                f"<t:{w['end']}:d>"
                for n, w in db["wagers"].items() if w["status"] == "finished" and not w.get("test")
                and (not player or player.id in players(w))]
        await say(i, "\n".join(rows[-20:]) or "No wagers yet.")

    async def leaderboard(i: discord.Interaction, period: int = 0,
                          sort: str = CURRENCY, game: str = None):
        since = max(db.get("board_since", 0),
        time.time() - period * 86400 if period else 0)
        s = {}
        for w in db["wagers"].values():
            if (w["status"] != "finished" or w.get("test") or w["end"] < since
                    or game and w["game"] != game):
                continue
            for u in players(w):
                r = s.setdefault(u, [0, 0, 0, 0, 0])  # net, wins, played, k, d
                r[0] += w["delta"].get(str(u), 0)
                r[1] += w["delta"].get(str(u), 0) > 0
                r[2] += 1
                k, d = w.get("stats", {}).get(str(u), (0, 0))
                r[3] += k
                r[4] += d
        key = {CURRENCY: lambda r: r[0], "winrate": lambda r: r[1] / r[2],
               "k/d": lambda r: r[3] / max(r[4], 1)}[sort]
        top = sorted(s.items(), key=lambda x: key(x[1]), reverse=True)[:10]
        text = "\n".join(
            f"**{n}.** <@{u}> • {r[0]:+} • {r[1] / r[2]:.0%} • "
            f"{r[3] / max(r[4], 1):.2f} K/D"
            for n, (u, r) in enumerate(top, 1)) or "No wagers yet."
        label = {7: "Weekly", 30: "Monthly", 0: "All time"}[period]
        await i.response.send_message(embed=discord.Embed(
            title=f"🏆 {label} • {game or 'All games'}",
            description=text, color=0x0038B8))

    @tree.command(description="Leaderboard and past wagers", guild=server)
    @ac.describe(show="Leaderboard if left empty",
                 wager_id="Show one past wager in full",
                 player="Show this player's past wagers")
    @ac.autocomplete(game=games)
    @ac.choices(
        show=[ac.Choice(name=n, value=v) for n, v in
              (("Leaderboard", "board"), ("Past wagers", "past"),
               ("Everyone's shekels (admins)", "balances"))],
        period=[ac.Choice(name=n, value=v) for n, v in
                (("Weekly", 7), ("Monthly", 30), ("All time", 0))],
        sort=[ac.Choice(name=n, value=n) for n in (CURRENCY, "winrate", "k/d")])
    async def stats(i: discord.Interaction, show: str = None, period: int = 0,
                    sort: str = CURRENCY, game: str = None,
                    player: discord.Member = None, wager_id: int = None):
        if show == "balances":
            if not is_admin(i.user):
                return await say(i, "Only admins can see everyone's shekels.")
            return await shekels_all(i)
        if show == "past" or (show is None and (player or wager_id is not None)):
            return await history(i, player, wager_id)
        await leaderboard(i, period, sort, game)


def restore():
    client.add_view(StartWager())
    board_loop.start()
    ping_loop.start()
    for wid, w in db["wagers"].items():
        if w["status"] in ("setup", "live"):
            client.add_view(Panel(wid))
        elif w["status"] == "finished":
            client.add_view(Override(wid))
            client.add_view(After(wid))
