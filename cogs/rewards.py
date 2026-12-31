import discord
from discord.ext import commands, tasks

from services.ranking import ranking
from services.periods import period_key
from utils.formatting import format_duration


class RewardsCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.period_loop.start()

    def cog_unload(self) -> None:
        self.period_loop.cancel()

    @tasks.loop(minutes=1)
    async def period_loop(self) -> None:
        for guild in self.bot.guilds:
            await self.process_periods(guild)
            await self.process_tiers(guild)

    @period_loop.before_loop
    async def before_period_loop(self) -> None:
        await self.bot.wait_until_ready()

    async def process_periods(self, guild: discord.Guild) -> None:
        for period in ("day", "week", "month"):
            key = period_key(period)
            row = await self.bot.db.fetchone(
                "SELECT period_key FROM period_state WHERE guild_id=? AND period=?",
                (guild.id, period),
            )
            if row and row["period_key"] == key:
                continue
            if row:
                old_key = row["period_key"]
                ranking_rows = await ranking(self.bot.db, guild.id, period)
                for index, (user_id, seconds) in enumerate(ranking_rows[:10], start=1):
                    await self.bot.db.execute(
                        "INSERT OR REPLACE INTO period_archives(guild_id,period,period_start,period_end,user_id,seconds)"
                        " VALUES (?,?,?,?,?,?)",
                        (guild.id, period, old_key, key, user_id, seconds),
                    )
                await self.publish_podium(guild, period, ranking_rows)
            await self.bot.db.execute(
                "INSERT INTO period_state(guild_id,period,period_key) VALUES (?,?,?) "
                "ON CONFLICT(guild_id,period) DO UPDATE SET period_key=?",
                (guild.id, period, key, key),
            )

    async def publish_podium(self, guild: discord.Guild, period: str, rows) -> None:
        config = await self.bot.db.fetchone(
            "SELECT * FROM guild_config WHERE guild_id=?", (guild.id,)
        )
        if not config or not config["rewards_channel_id"]:
            return
        channel = guild.get_channel(config["rewards_channel_id"])
        if not isinstance(channel, discord.TextChannel):
            return
        names = []
        for place, (user_id, seconds) in enumerate(rows[:3], start=1):
            member = guild.get_member(user_id)
            names.append(f"{place}. {member.display_name if member else user_id} — {format_duration(seconds)}")
            role_row = await self.bot.db.fetchone(
                "SELECT role_id FROM reward_roles WHERE guild_id=? AND place=?", (guild.id, place)
            )
            if member and role_row:
                role = guild.get_role(role_row["role_id"])
                if role:
                    await member.add_roles(role, reason="Récompense du classement vocal")
        old_roles = await self.bot.db.fetchall(
            "SELECT place,role_id FROM reward_roles WHERE guild_id=?", (guild.id,)
        )
        if names:
            labels = {"day": "journalier", "week": "hebdomadaire", "month": "mensuel"}
            await channel.send(
                embed=discord.Embed(
                    title=f"Podium {labels[period]}",
                    description="\n".join(names),
                    color=0x5865F2,
                )
            )

    async def process_tiers(self, guild: discord.Guild) -> None:
        config = await self.bot.db.fetchone(
            "SELECT * FROM guild_config WHERE guild_id=?", (guild.id,)
        )
        if not config or not config["rewards_enabled"]:
            return
        tiers = await self.bot.db.fetchall(
            "SELECT * FROM tier_rewards WHERE guild_id=? AND enabled=1 ORDER BY threshold_seconds",
            (guild.id,),
        )
        for tier in tiers:
            rows = await ranking(self.bot.db, guild.id, "all")
            for user_id, seconds in rows:
                if seconds < tier["threshold_seconds"]:
                    continue
                claim = await self.bot.db.fetchone(
                    "SELECT 1 FROM tier_claims WHERE guild_id=? AND user_id=? AND threshold_seconds=?",
                    (guild.id, user_id, tier["threshold_seconds"]),
                )
                if claim:
                    continue
                await self.bot.db.execute(
                    "INSERT INTO tier_claims(guild_id,user_id,threshold_seconds) VALUES (?,?,?)",
                    (guild.id, user_id, tier["threshold_seconds"]),
                )
                member = guild.get_member(user_id)
                if member and tier["role_id"]:
                    role = guild.get_role(tier["role_id"])
                    if role:
                        await member.add_roles(role, reason="Palier vocal atteint")
                if member and config["rewards_channel_id"] and tier["announcement"]:
                    channel = guild.get_channel(config["rewards_channel_id"])
                    if isinstance(channel, discord.TextChannel):
                        await channel.send(tier["announcement"].replace("{member}", member.mention))


async def setup(bot):
    await bot.add_cog(RewardsCog(bot))
