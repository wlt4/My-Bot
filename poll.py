"""A simple /poll feature: anyone can start one, anyone can vote with buttons.

Nothing here is tied to this server - no hardcoded channel, category or role
IDs. A poll lives in whatever channel it was started in, and the data is
stored in wagers.json like everything else, so this keeps working as-is
after a move to a new server.
"""
import time

import discord
from discord import app_commands
from discord.ext import tasks

import wager
from community import ISRAEL_BLUE, SERVER_ID, also, client, reply, server, tree

BAR_LEN = 12
MAX_OPTIONS = 5


def polls():
    return wager.db.setdefault("polls", {})


def get_poll(pid):
    return polls().get(str(pid))


def tally(poll):
    counts = [0] * len(poll["options"])
    for picks in poll.get("votes", {}).values():
        for idx in picks:
            if 0 <= idx < len(counts):
                counts[idx] += 1
    return counts


def poll_embed(pid, poll):
    counts = tally(poll)
    total = sum(counts) or 1
    lines = []
    for opt, n in zip(poll["options"], counts):
        pct = n / total
        filled = round(pct * BAR_LEN)
        bar = "█" * filled + "░" * (BAR_LEN - filled)
        lines.append(f"**{opt}**\n{bar} {n} ({pct:.0%})")
    closed = poll.get("closed")
    if closed:
        lines.append("🔒 *Poll closed*")
    elif poll.get("ends"):
        lines.append(f"⏳ Closes <t:{int(poll['ends'])}:R>")
    if poll.get("multi") and not closed:
        lines.append("*Pick as many options as you like.*")
    embed = discord.Embed(title=f"📊 {poll['question']}",
                          description="\n\n".join(lines), color=ISRAEL_BLUE)
    embed.set_footer(text=f"Poll #{pid} • {sum(counts)} vote"
                          f"{'s' if sum(counts) != 1 else ''}")
    return embed


def poll_view(pid, poll):
    if poll.get("closed"):
        return None
    view = discord.ui.View(timeout=None)
    for idx, opt in enumerate(poll["options"]):
        view.add_item(PollButton(pid, idx, opt))
    return view


class PollButton(discord.ui.DynamicItem[discord.ui.Button],
                 template=r"poll:(?P<pid>[0-9]+):(?P<idx>[0-9]+)"):
    """One option's button. Still works after a restart."""

    def __init__(self, pid, idx, label):
        self.pid, self.idx = pid, idx
        super().__init__(discord.ui.Button(
            label=label[:80], style=discord.ButtonStyle.primary,
            custom_id=f"poll:{pid}:{idx}"))

    @classmethod
    async def from_custom_id(cls, interaction, item, match):
        pid, idx = int(match["pid"]), int(match["idx"])
        poll = get_poll(pid)
        label = poll["options"][idx] if poll and idx < len(poll["options"]) else "?"
        return cls(pid, idx, label)

    async def callback(self, interaction: discord.Interaction):
        poll = get_poll(self.pid)
        if not poll or poll.get("closed"):
            return await reply(interaction, "This poll has ended.")
        uid = str(interaction.user.id)
        votes = poll.setdefault("votes", {})
        mine = votes.get(uid, [])
        if poll.get("multi"):
            mine = [i for i in mine if i != self.idx] if self.idx in mine \
                else mine + [self.idx]
        else:
            mine = [] if mine == [self.idx] else [self.idx]
        if mine:
            votes[uid] = mine
        else:
            votes.pop(uid, None)
        wager.save()
        await interaction.response.edit_message(
            embed=poll_embed(self.pid, poll), view=poll_view(self.pid, poll))


async def close_poll(pid):
    poll = get_poll(pid)
    if not poll or poll.get("closed"):
        return False
    poll["closed"] = True
    wager.save()
    guild = client.get_guild(SERVER_ID)
    channel = guild and guild.get_channel(poll.get("channel", 0))
    if channel:
        try:
            msg = await channel.fetch_message(poll["message"])
            await msg.edit(embed=poll_embed(pid, poll), view=None)
        except discord.HTTPException:
            pass
    return True


@tasks.loop(seconds=30)
async def poll_loop():
    now = time.time()
    for pid_s, poll in list(polls().items()):
        if not poll.get("closed") and poll.get("ends") and poll["ends"] <= now:
            await close_poll(int(pid_s))


async def start_polls():
    if not poll_loop.is_running():
        poll_loop.start()


group = app_commands.Group(name="poll", description="Start or manage a poll")


@group.command(name="create", description="Start a poll anyone can vote on")
@app_commands.describe(
    question="What are you asking?",
    option1="First choice", option2="Second choice",
    option3="Third choice (optional)", option4="Fourth choice (optional)",
    option5="Fifth choice (optional)",
    minutes="Auto-close after this many minutes (optional, stays open otherwise)",
    multi="Let people pick more than one option")
async def poll_create(interaction: discord.Interaction, question: str,
                       option1: str, option2: str, option3: str = None,
                       option4: str = None, option5: str = None,
                       minutes: int = None, multi: bool = False):
    options = [o for o in (option1, option2, option3, option4, option5) if o]
    if len(options) > MAX_OPTIONS:
        return await reply(interaction, f"Up to {MAX_OPTIONS} options only.")
    if len({o.lower() for o in options}) != len(options):
        return await reply(interaction, "Two options can't be the same.")
    if minutes is not None and minutes < 1:
        return await reply(interaction, "Minutes has to be at least 1.")
    pid = polls_state_next()
    ends = time.time() + minutes * 60 if minutes else None
    poll = {"question": question, "options": options, "votes": {},
            "multi": multi, "creator": interaction.user.id,
            "channel": interaction.channel_id, "ends": ends, "closed": False}
    polls()[str(pid)] = poll
    wager.save()
    await interaction.response.send_message(
        embed=poll_embed(pid, poll), view=poll_view(pid, poll))
    msg = await interaction.original_response()
    poll["message"] = msg.id
    wager.save()
    if not poll_loop.is_running():
        poll_loop.start()


def polls_state_next():
    pid = wager.db.get("poll_next", 1)
    wager.db["poll_next"] = pid + 1
    return pid


@group.command(name="close", description="Close a poll early")
@app_commands.describe(poll_id="The number shown in the poll's footer")
async def poll_close(interaction: discord.Interaction, poll_id: int):
    poll = get_poll(poll_id)
    if not poll:
        return await reply(interaction, "No poll with that number.")
    if poll.get("closed"):
        return await reply(interaction, "That poll is already closed.")
    if not (interaction.user.id == poll["creator"]
            or wager.is_admin(interaction.user)):
        return await reply(
            interaction, "Only whoever started it, or an admin, can close it early.")
    await close_poll(poll_id)
    await reply(interaction, "Closed.")


@group.command(name="results", description="See a poll's current results")
@app_commands.describe(poll_id="The number shown in the poll's footer")
async def poll_results(interaction: discord.Interaction, poll_id: int):
    poll = get_poll(poll_id)
    if not poll:
        return await reply(interaction, "No poll with that number.")
    await interaction.response.send_message(
        embed=poll_embed(poll_id, poll), ephemeral=True)


def install():
    tree.add_command(group, guild=server)
    also("on_ready", start_polls)
