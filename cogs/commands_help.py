import discord
from discord.ext import commands

from ui.help_view import HelpLayout


STATISTICS_COMMANDS = {"voc", "compare", "history", "record", "rank"}
ADMIN_COMMANDS = {
    "config", "setleaderboard", "addleaderboardtime", "removetime", "resetuser",
    "resetall", "resetday", "resetweek", "resetmonth", "refresh", "backup",
    "setrecord",
}
ADDITIONAL_ADMIN_COMMANDS = {
    "setleaderboard", "addleaderboardtime", "removetime", "resetuser",
    "resetday", "resetweek", "resetmonth", "resetall", "setrecord",
}


async def available_commands(bot, ctx: commands.Context) -> set[str]:
    available = set()
    for command in bot.commands:
        if command.hidden or command.name == "help":
            continue
        try:
            if await command.can_run(ctx):
                available.add(command.name)
        except commands.CommandError:
            continue
    return available


def help_command_count(available: set[str], is_admin: bool) -> int:
    member_commands = STATISTICS_COMMANDS | {"top"}
    count = sum(5 if name == "top" else 1 for name in member_commands & available)
    if is_admin:
        count += len(ADMIN_COMMANDS & available)
    return count


def additional_admin_command_count(available: set[str]) -> int:
    return len(ADDITIONAL_ADMIN_COMMANDS & available)


class CommandsHelpCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.command(name="help")
    async def help_command(self, ctx: commands.Context) -> None:
        is_admin = bool(
            ctx.guild
            and isinstance(ctx.author, discord.Member)
            and ctx.author.guild_permissions.administrator
        )
        available = await available_commands(self.bot, ctx)
        command_count = help_command_count(available, is_admin)
        additional_admin_count = (
            additional_admin_command_count(available) if is_admin else 0
        )

        requester_name = getattr(ctx.author, "display_name", ctx.author.name)
        view = HelpLayout(
            self.bot,
            ctx.author.id,
            is_admin,
            requester_name=requester_name,
            command_count=command_count,
            additional_admin_count=additional_admin_count,
        )
        banner_file = view.banner_upload()
        if banner_file is None:
            message = await ctx.send(view=view)
        else:
            message = await ctx.send(view=view, file=banner_file)
        view.message = message


async def setup(bot):
    await bot.add_cog(CommandsHelpCog(bot))
