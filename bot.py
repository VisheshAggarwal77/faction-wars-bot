import discord
from discord.ext import commands
import os
from dotenv import load_dotenv
import aiosqlite
import random
import time

# ---------------- SETUP ---------------- #
load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

intents = discord.Intents.default()
intents.message_content = True

bot = commands.Bot(command_prefix="!", intents=intents)

DB = "game.db"
MAP_SIZE = 5
ATTACK_COST = 20
COOLDOWN = 60
DAILY = 86400

# ---------------- DATABASE ---------------- #
async def init_db():
    async with aiosqlite.connect(DB) as db:
        await db.executescript("""
        CREATE TABLE IF NOT EXISTS factions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT,
            gold INTEGER DEFAULT 100,
            last_income INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS players (
            user_id INTEGER PRIMARY KEY,
            faction_id INTEGER,
            last_attack INTEGER DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS territories (
            id INTEGER PRIMARY KEY,
            x INTEGER,
            y INTEGER,
            owner INTEGER
        );

        CREATE TABLE IF NOT EXISTS alliances (f1 INTEGER, f2 INTEGER);
        CREATE TABLE IF NOT EXISTS wars (f1 INTEGER, f2 INTEGER);
        """)

        for x in range(MAP_SIZE):
            for y in range(MAP_SIZE):
                tid = x * MAP_SIZE + y
                await db.execute(
                    "INSERT OR IGNORE INTO territories VALUES (?, ?, ?, NULL)",
                    (tid, x, y)
                )

        await db.commit()

# ---------------- HELPERS ---------------- #
def is_adjacent(x1, y1, x2, y2):
    return abs(x1 - x2) + abs(y1 - y2) == 1

async def is_allied(db, a, b):
    cur = await db.execute(
        "SELECT 1 FROM alliances WHERE (f1=? AND f2=?) OR (f1=? AND f2=?)",
        (a, b, b, a)
    )
    return await cur.fetchone() is not None

async def is_at_war(db, a, b):
    cur = await db.execute(
        "SELECT 1 FROM wars WHERE (f1=? AND f2=?) OR (f1=? AND f2=?)",
        (a, b, b, a)
    )
    return await cur.fetchone() is not None

# ---------------- TILE BUTTON ---------------- #
class TileButton(discord.ui.Button):
    def __init__(self, x, y):
        super().__init__(label=f"{x},{y}", style=discord.ButtonStyle.secondary, row=x)
        self.x = x
        self.y = y

    async def callback(self, interaction: discord.Interaction):
        async with aiosqlite.connect(DB) as db:

            cur = await db.execute(
                "SELECT faction_id, last_attack FROM players WHERE user_id=?",
                (interaction.user.id,)
            )
            player = await cur.fetchone()

            if not player:
                return await interaction.response.send_message(
                    "❌ Join a faction first (!create)", ephemeral=True
                )

            fid, last_attack = player

            if time.time() - last_attack < COOLDOWN:
                return await interaction.response.send_message(
                    "⏳ Cooldown active", ephemeral=True
                )

            tid = self.x * MAP_SIZE + self.y

            cur = await db.execute("SELECT owner FROM territories WHERE id=?", (tid,))
            defender = (await cur.fetchone())[0]

            if defender:
                if await is_allied(db, fid, defender):
                    return await interaction.response.send_message("🤝 Ally tile", ephemeral=True)
                if not await is_at_war(db, fid, defender):
                    return await interaction.response.send_message("⚠️ Declare war first (!war)", ephemeral=True)

            cur = await db.execute("SELECT x,y FROM territories WHERE owner=?", (fid,))
            owned = await cur.fetchall()

            if owned and not any(is_adjacent(self.x, self.y, ox, oy) for ox, oy in owned):
                return await interaction.response.send_message("❌ Attack adjacent tiles only", ephemeral=True)

            cur = await db.execute("SELECT gold FROM factions WHERE id=?", (fid,))
            gold = (await cur.fetchone())[0]

            if gold < ATTACK_COST:
                return await interaction.response.send_message("💰 Not enough gold", ephemeral=True)

            cur = await db.execute("SELECT COUNT(*) FROM territories WHERE owner=?", (fid,))
            atk_tiles = (await cur.fetchone())[0]

            def_tiles = 0
            if defender:
                cur = await db.execute("SELECT COUNT(*) FROM territories WHERE owner=?", (defender,))
                def_tiles = (await cur.fetchone())[0]

            atk = random.randint(1, 6) + atk_tiles
            df = random.randint(1, 6) + def_tiles

            if atk > df:
                await db.execute("UPDATE territories SET owner=? WHERE id=?", (fid, tid))
                result = "🏆 Victory!"
            else:
                result = "🛡 Defeat!"

            await db.execute("UPDATE factions SET gold=gold-? WHERE id=?", (ATTACK_COST, fid))
            await db.execute("UPDATE players SET last_attack=? WHERE user_id=?", (int(time.time()), interaction.user.id))

            await db.commit()

        embed = discord.Embed(title="⚔️ Battle", color=discord.Color.green() if atk > df else discord.Color.red())
        embed.add_field(name="Tile", value=f"({self.x},{self.y})")
        embed.add_field(name="Result", value=result)
        embed.add_field(name="Power", value=f"{atk} vs {df}")

        await interaction.response.send_message(embed=embed, ephemeral=True)

# ---------------- MAP VIEW ---------------- #
class MapView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        for x in range(MAP_SIZE):
            for y in range(MAP_SIZE):
                self.add_item(TileButton(x, y))

# ---------------- COMMANDS ---------------- #

@bot.command()
async def create(ctx, *, name):
    async with aiosqlite.connect(DB) as db:
        await db.execute("INSERT INTO factions (name) VALUES (?)", (name,))
        cur = await db.execute("SELECT last_insert_rowid()")
        fid = (await cur.fetchone())[0]

        await db.execute("INSERT OR REPLACE INTO players VALUES (?, ?, 0)", (ctx.author.id, fid))
        await db.commit()

    await ctx.send(f"🏰 Faction **{name}** created! (ID: {fid})")

@bot.command()
async def game(ctx):
    embed = discord.Embed(
        title="🎮 Faction Wars",
        description="Click tiles to attack",
        color=discord.Color.blue()
    )
    await ctx.send(embed=embed, view=MapView())

@bot.command()
async def map(ctx):
    grid = [["⬜" for _ in range(MAP_SIZE)] for _ in range(MAP_SIZE)]

    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("SELECT x,y,owner FROM territories")
        rows = await cur.fetchall()

        for x, y, owner in rows:
            if owner:
                grid[x][y] = "🟥"

    text = "\n".join(" ".join(row) for row in grid)

    embed = discord.Embed(
        title="🗺 Map",
        description=f"```\n{text}\n```",
        color=discord.Color.blue()
    )

    await ctx.send(embed=embed)

@bot.command()
async def leaderboard(ctx):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("""
        SELECT f.name, COUNT(t.id), f.gold
        FROM factions f
        LEFT JOIN territories t ON f.id=t.owner
        GROUP BY f.id
        ORDER BY COUNT(t.id) DESC
        """)
        rows = await cur.fetchall()

    embed = discord.Embed(title="🏆 Leaderboard", color=discord.Color.gold())

    for i, (name, terr, gold) in enumerate(rows, 1):
        embed.add_field(name=f"{i}. {name}", value=f"🗺 {terr} | 💰 {gold}", inline=False)

    await ctx.send(embed=embed)

@bot.command()
async def war(ctx, target: int):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("SELECT faction_id FROM players WHERE user_id=?", (ctx.author.id,))
        fid = (await cur.fetchone())[0]

        await db.execute("INSERT INTO wars VALUES (?, ?)", (fid, target))
        await db.commit()

    await ctx.send("💣 War declared!")

@bot.command()
async def ally(ctx, target: int):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("SELECT faction_id FROM players WHERE user_id=?", (ctx.author.id,))
        fid = (await cur.fetchone())[0]

        await db.execute("INSERT INTO alliances VALUES (?, ?)", (fid, target))
        await db.commit()

    await ctx.send("🤝 Alliance formed!")

@bot.command()
async def collect(ctx):
    async with aiosqlite.connect(DB) as db:
        cur = await db.execute("SELECT faction_id FROM players WHERE user_id=?", (ctx.author.id,))
        fid = (await cur.fetchone())[0]

        cur = await db.execute("SELECT last_income FROM factions WHERE id=?", (fid,))
        last = (await cur.fetchone())[0]

        if time.time() - last < DAILY:
            return await ctx.send("⏳ Already collected")

        cur = await db.execute("SELECT COUNT(*) FROM territories WHERE owner=?", (fid,))
        terr = (await cur.fetchone())[0]

        income = terr * 10

        await db.execute(
            "UPDATE factions SET gold=gold+?, last_income=? WHERE id=?",
            (income, int(time.time()), fid)
        )

        await db.commit()

    await ctx.send(f"💰 +{income} gold")

# ---------------- START ---------------- #
@bot.event
async def on_ready():
    print(f"Logged in as {bot.user}")
    await init_db()

bot.run(TOKEN)