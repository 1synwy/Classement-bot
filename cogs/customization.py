import logging

import discord
from discord.ext import commands

from services.customization import CustomizationError, CustomizationService
from views.customization_view import CustomizationView


log = logging.getLogger(__name__)


class CustomizationCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.service = CustomizationService(bot)

    @commands.command(name="custom")
    @commands.is_owner()
    async def custom(self, ctx: commands.Context) -> None:
        if not await self.service.is_owner(ctx.author):
            await ctx.send("Seul le propriétaire du bot peut utiliser cette commande.")
            return
        try:
            view = CustomizationView(self.service, ctx.author.id)
            view.message = await ctx.send(
                view=view,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except CustomizationError as error:
            await ctx.send(str(error))
        except discord.HTTPException:
            log.exception("Impossible d'ouvrir le panneau de personnalisation.")
            await ctx.send("Le panneau de personnalisation n'a pas pu être ouvert.")


async def setup(bot):
    await bot.add_cog(CustomizationCog(bot))
