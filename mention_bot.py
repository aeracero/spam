"""
mention_bot.py — 指定した1人を、全チャンネルでメンションし続ける遊び用bot

コマンド:
  /mention start [target:@誰か] [text:メッセージ]   ※target省略でランダム
  /mention stop
  /mention status

環境変数:
  DISCORD_TOKEN  (必須) botのトークン
  GUILD_ID       (任意) 自鯖のID。入れるとコマンドが即反映される
"""

import asyncio
import os
import random

import discord
from discord import app_commands
from discord.ext import commands

TOKEN = os.environ["DISCORD_TOKEN"]
GUILD_ID = os.environ.get("GUILD_ID")

# 待ち時間なし。チャンネルごとに並行して送り、速度はDiscordのレート制限（discord.pyが自動処理）まで出す
REFRESH_SECONDS = 30   # チャンネル一覧を取り直す間隔（新しいチャンネルにも自動で参戦）

DEFAULT_MESSAGES = [
    "おーい",
    "呼ばれてますよ",
    "見てる？",
    "返事して〜",
    "ここにもいますよ",
    "逃がしません",
]

intents = discord.Intents.default()
intents.members = True  # ランダム選択のためメンバー一覧が必要（Developer PortalでServer Members Intentをオン）
bot = commands.Bot(command_prefix="!", intents=intents)

# guild_id -> セッション情報
sessions: dict[int, dict] = {}


def target_channels(guild: discord.Guild, target: discord.Member) -> list[discord.TextChannel]:
    """botが送信でき、かつターゲットが見られるテキストチャンネル一覧"""
    me = guild.me
    result = []
    for ch in guild.text_channels:
        bot_perms = ch.permissions_for(me)
        if not (bot_perms.view_channel and bot_perms.send_messages):
            continue
        if not ch.permissions_for(target).view_channel:
            continue
        result.append(ch)
    return result


async def channel_worker(guild: discord.Guild, ch: discord.TextChannel,
                         target: discord.Member, text: str | None,
                         mentions: discord.AllowedMentions) -> None:
    """1チャンネル担当。待ち時間なしで送り続ける"""
    while True:
        body = text or random.choice(DEFAULT_MESSAGES)
        try:
            await ch.send(f"{target.mention} {body}", allowed_mentions=mentions)
            s = sessions.get(guild.id)
            if s:
                s["count"] += 1
        except (discord.Forbidden, discord.NotFound):
            return  # 権限がない／消えたチャンネルは諦める
        except discord.HTTPException:
            await asyncio.sleep(1)  # 一時的なエラーは少し待って再挑戦


async def ping_loop(guild: discord.Guild, target: discord.Member, text: str | None) -> None:
    mentions = discord.AllowedMentions(everyone=False, roles=False, users=[target])
    workers: dict[int, asyncio.Task] = {}
    try:
        while True:  # /mention stop まで無限に続く
            for ch in target_channels(guild, target):
                t = workers.get(ch.id)
                if t is None or t.done():
                    workers[ch.id] = asyncio.create_task(
                        channel_worker(guild, ch, target, text, mentions))
            await asyncio.sleep(REFRESH_SECONDS)
    finally:
        for t in workers.values():
            t.cancel()
        sessions.pop(guild.id, None)


group = app_commands.Group(name="mention", description="メンション連打bot")


@group.command(name="start", description="指定した人を全チャンネルでメンションし続けます")
@app_commands.describe(
    target="メンションする相手（省略するとランダム）",
    text="メンションに添えるメッセージ（省略でランダム）",
)
@app_commands.checks.has_permissions(manage_guild=True)
async def start(interaction: discord.Interaction, target: discord.Member | None = None,
                text: str | None = None):
    guild = interaction.guild
    if guild.id in sessions:
        cur = sessions[guild.id]["target"]
        await interaction.response.send_message(
            f"すでに {cur.mention} を狙っています。先に `/mention stop` してください。",
            ephemeral=True)
        return
    picked_randomly = target is None
    if picked_randomly:
        candidates = [m for m in guild.members
                      if not m.bot and target_channels(guild, m)]
        if not candidates:
            await interaction.response.send_message("選べるメンバーがいません。", ephemeral=True)
            return
        target = random.choice(candidates)
    if target.bot:
        await interaction.response.send_message("botは対象にできません。", ephemeral=True)
        return

    channels = target_channels(guild, target)
    if not channels:
        await interaction.response.send_message("送信できるチャンネルがありません。", ephemeral=True)
        return

    intro = f"🎲 ランダムで選ばれたのは… {target.mention}！\n" if picked_randomly else ""
    task = asyncio.create_task(ping_loop(guild, target, text))
    sessions[guild.id] = {"target": target, "task": task, "count": 0,
                          "starter": interaction.user}
    await interaction.response.send_message(
        f"{intro}開始しました：{target.display_name} を {len(channels)} チャンネルで "
        f"全力でメンションし続けます。\n"
        f"止めるときは `/mention stop`（本人も使えます）。")


@group.command(name="stop", description="メンション連打を止めます（管理者 or 標的本人）")
async def stop(interaction: discord.Interaction):
    guild = interaction.guild
    s = sessions.get(guild.id)
    if not s:
        await interaction.response.send_message("今は何も動いていません。", ephemeral=True)
        return
    is_admin = interaction.user.guild_permissions.manage_guild
    is_target = interaction.user.id == s["target"].id
    if not (is_admin or is_target):
        await interaction.response.send_message("止められるのは管理者か標的本人だけです。",
                                                ephemeral=True)
        return
    s["task"].cancel()
    sessions.pop(guild.id, None)
    await interaction.response.send_message(
        f"停止しました（合計 {s['count']} 回メンションしました）。")


@group.command(name="status", description="現在の状態を表示します")
async def status(interaction: discord.Interaction):
    s = sessions.get(interaction.guild.id)
    if not s:
        await interaction.response.send_message("今は何も動いていません。", ephemeral=True)
    else:
        await interaction.response.send_message(
            f"標的：{s['target'].display_name} ／ 送信回数：{s['count']} ／ "
            f"開始者：{s['starter'].display_name}", ephemeral=True)


@start.error
async def start_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        await interaction.response.send_message("「サーバー管理」権限が必要です。", ephemeral=True)
    else:
        raise error


bot.tree.add_command(group)


@bot.event
async def setup_hook():
    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        bot.tree.copy_global_to(guild=guild)
        await bot.tree.sync(guild=guild)
    else:
        await bot.tree.sync()


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user}")


bot.run(TOKEN)
