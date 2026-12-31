import logging

import discord
from discord.ext import commands

from ui.help_view import HelpLayout


log = logging.getLogger(__name__)


STATISTICS_COMMANDS = {"voc", "compare", "history", "record", "rank"}
ADMIN_COMMANDS = {
    "config", "setleaderboard", "addleaderboardtime", "removetime", "resetuser",
    "resetall", "resetday", "resetweek", "resetmonth", "refresh", "backup",
    "setrecord", "lb",
}
ADDITIONAL_ADMIN_COMMANDS = {
    "setleaderboard", "lb", "addleaderboardtime", "removetime", "resetuser",
    "resetday", "resetweek", "resetmonth", "resetall", "setrecord",
}
OWNER_COMMANDS = {"custom"}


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


def help_command_count(
    available: set[str], is_admin: bool, is_owner: bool = False
) -> int:
    member_commands = STATISTICS_COMMANDS | {"top"}
    count = sum(5 if name == "top" else 1 for name in member_commands & available)
    if is_admin:
        count += len(ADMIN_COMMANDS & available)
    elif is_owner:
        count += len({"lb"} & available)
    if is_owner:
        count += len(OWNER_COMMANDS & available)
    return count


def additional_admin_command_count(
    available: set[str], is_owner: bool = False
) -> int:
    extra_commands = ADDITIONAL_ADMIN_COMMANDS.copy()
    if is_owner:
        extra_commands.update(OWNER_COMMANDS)
    extra_commands.discard("custom")
    return len(extra_commands & available)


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
        try:
            is_owner = await self.bot.is_owner(ctx.author)
        except (discord.HTTPException, discord.RateLimited):
            log.exception("Impossible de vérifier le propriétaire dans l'aide.")
            is_owner = False
        available = await available_commands(self.bot, ctx)
        command_count = help_command_count(available, is_admin, is_owner)
        additional_admin_count = (
            additional_admin_command_count(available, is_owner)
            if is_admin or is_owner
            else 0
        )

        requester_name = getattr(ctx.author, "display_name", ctx.author.name)
        view = HelpLayout(
            self.bot,
            ctx.author.id,
            is_admin,
            is_owner=is_owner,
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
