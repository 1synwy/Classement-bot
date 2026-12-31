import logging

import discord

from ui import components, theme


log = logging.getLogger(__name__)


CATEGORIES = {
    "statistics": ("Statistiques", "Consultez votre activité vocale."),
    "leaderboards": ("Classements", "Découvrez les différents classements."),
    "administration": ("Administration", "Gérez les commandes accessibles à votre compte."),
}


class HelpCategorySelect(discord.ui.Select):
    def __init__(self, parent: "HelpLayout"):
        options = []
        if parent.category != "home":
            options.append(
                discord.SelectOption(
                    label="Retour à l'accueil",
                    value="home",
                    description="Revenir au centre d'aide.",
                )
            )
        options.extend(
            discord.SelectOption(label=label, value=value, description=description)
            for value, (label, description) in CATEGORIES.items()
            if value != "administration" or parent.is_admin or parent.is_owner
        )
        options.append(
            discord.SelectOption(
                label="Fermer",
                value="close",
                description="Fermer ce panneau.",
            )
        )
        super().__init__(
            placeholder="Sélectionner une catégorie",
            min_values=1,
            max_values=1,
            options=options,
            custom_id="help:category",
        )
        self.parent_view = parent

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.parent_view.navigate(interaction, self.values[0])


class HelpLayout(discord.ui.LayoutView):
    def __init__(
        self,
        bot,
        owner_id: int,
        is_admin: bool,
        is_owner: bool = False,
        requester_name: str = "membre",
        command_count: int = 0,
        additional_admin_count: int = 0,
        category: str = "home",
    ):
        super().__init__(timeout=300)
        self.bot = bot
        self.owner_id = owner_id
        self.is_admin = is_admin
        self.is_owner = is_owner
        self.requester_name = requester_name
        self.command_count = command_count
        self.additional_admin_count = additional_admin_count
        self.category = category
        self.banner_path = theme.THEME.banner_path
        self.add_item(self._build_container())

    @property
    def category_count(self) -> int:
        return sum(
            1 for category in CATEGORIES
            if category != "administration" or self.is_admin or self.is_owner
        )

    def banner_upload(self) -> discord.File | None:
        if not self.banner_path.is_file():
            return None
        return discord.File(self.banner_path, filename=self.banner_path.name)

    def _build_container(self) -> discord.ui.Container:
        box = components.container()
        banner = components.banner(self.banner_path)
        if banner is not None:
            box.add_item(banner)

        if self.category == "home":
            self._home_page(box)
        elif self.category == "statistics":
            self._statistics_page(box)
        elif self.category == "leaderboards":
            self._leaderboards_page(box)
        elif self.category == "administration" and (
            self.is_admin or self.is_owner
        ):
            self._administration_page(box)
        else:
            self.category = "home"
            self._home_page(box)

        box.add_item(theme.separator())
        box.add_item(discord.ui.ActionRow(HelpCategorySelect(self)))
        box.add_item(theme.footer(f"Demandé par {self.requester_name}"))
        return box

    def _home_page(self, box: discord.ui.Container) -> None:
        box.add_item(
            components.text(
                "## Centre d'aide\n"
                "-# Découvrez les fonctionnalités de Leaderboard.\n\n"
                f"**Préfixe** `'`   **Commandes** `{self.command_count}`   "
                f"**Catégories** `{self.category_count}`"
            )
        )
        box.add_item(theme.separator())
        content = [
            "**Statistiques vocales**\n"
            "-# Consultez votre activité et votre progression.\n"
            "`'voc` `'compare` `'history` `'record` `'rank`",
            "**Classements**\n"
            "-# Retrouvez les membres les plus actifs.\n"
            "`'top` `'top day` `'top week` `'top month` `'top all`",
        ]
        if self.is_admin or self.is_owner:
            admin_commands = []
            if self.is_admin:
                admin_commands.extend(("`'config`", "`'refresh`", "`'backup`"))
            if self.is_owner:
                admin_commands.append("`'custom`")
            content.append(
                "**Administration**\n"
                "-# Gérez les paramètres accessibles depuis votre compte.\n"
                f"{' '.join(admin_commands)} `+{self.additional_admin_count}`"
            )
        box.add_item(components.text("\n".join(content)))

    def _statistics_page(self, box: discord.ui.Container) -> None:
        box.add_item(
            components.text(
                "## Statistiques vocales\n"
                "-# Retrouvez les commandes permettant de consulter votre activité vocale.\n"
                "`'voc [membre]`\nAffiche votre profil vocal ou celui d'un membre.\n"
                "`'compare @membre`\nCompare vos statistiques avec celles d'un autre membre.\n"
                "`'history`\nConsulte vos dernières sessions vocales.\n"
                "`'record [membre]`\nAffiche le Hall of Fame ou les performances d'un membre.\n"
                "`'record me` `'record history`\nConsulte vos records personnels ou l'historique du serveur.\n"
                "`'rank`\nAffiche votre position dans les différents classements."
            )
        )

    def _leaderboards_page(self, box: discord.ui.Container) -> None:
        box.add_item(
            components.text(
                "## Classements\n"
                "-# Consultez les membres les plus actifs du serveur selon la période souhaitée.\n"
                "`'top`\nAffiche le classement par défaut.\n"
                "`'top day`\nAffiche le classement du jour.\n"
                "`'top week`\nAffiche le classement de la semaine.\n"
                "`'top month`\nAffiche le classement du mois.\n"
                "`'top all`\nAffiche le classement général."
            )
        )

    def _administration_page(self, box: discord.ui.Container) -> None:
        if not self.is_admin:
            box.add_item(
                components.text(
                    "## Administration\n"
                    "-# Commandes accessibles au propriétaire du bot.\n"
                    "**Classement permanent**\n"
                    "`'lb [#salon] [day|week|month|all]`\n"
                    "Installe ou déplace le classement permanent.\n"
                    "`'lb remove` / `'lb refresh`\n"
                    "Retire ou actualise le classement permanent.\n"
                    "**Profil global**\n"
                    "`'custom`\n"
                    "Ouvre le panneau de personnalisation du profil global."
                )
            )
            return

        box.add_item(
            components.text(
                "## Administration\n"
                "-# Gérez les paramètres et les statistiques du serveur.\n"
                "**Configuration**\n"
                "`'config`\nOuvre le panel administrateur et affiche la configuration actuelle.\n"
                "`'setleaderboard #salon`\nDéfinit le salon du classement permanent.\n"
                "`'lb [#salon] [day|week|month|all]`\n"
                "Installe ou déplace le classement permanent avec la période choisie.\n"
                "`'lb remove` / `'lb refresh`\n"
                "Retire ou actualise immédiatement le classement permanent.\n"
                "`'setrecord #salon`\nDéfinit le salon des annonces de records.\n"
                "`'refresh`\nActualise immédiatement le classement permanent.\n"
                "`'backup`\nCrée une sauvegarde ZIP de la base de données."
            )
        )
        box.add_item(theme.separator())
        box.add_item(
            components.text(
                "**Gestion du temps vocal**\n"
                "`'addleaderboardtime @membre 2h30m`\n"
                "Ajoute une durée aux statistiques vocales globales.\n"
                "`'removetime @membre 30m`\n"
                "Retire une durée des statistiques globales, sans passer sous zéro."
            )
        )
        if self.is_owner:
            box.add_item(theme.separator())
            box.add_item(
                components.text(
                    "**Profil global du bot**\n"
                    "`'custom`\n"
                    "Personnalise le nom, la photo de profil et la bannière du bot."
                )
            )
        box.add_item(theme.separator())
        box.add_item(
            components.text(
                "**Réinitialisation**\n"
                "`'resetuser @membre`\n"
                "Après confirmation, supprime les sessions et statistiques du membre, avec sauvegarde préalable.\n"
                "`'resetday`\n"
                "Indique que le classement journalier est dynamique ; ne supprime aucune donnée.\n"
                "`'resetweek`\n"
                "Crée une sauvegarde et annonce le recalcul à la prochaine frontière de semaine.\n"
                "`'resetmonth`\n"
                "Crée une sauvegarde et annonce le recalcul à la prochaine frontière de mois.\n"
                "`'resetall`\n"
                "Après confirmation et sauvegarde, supprime les sessions et statistiques du serveur."
            )
        )

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message(
                "Utilisez `'help` pour ouvrir votre propre panneau.", ephemeral=True
            )
            return False
        return True

    async def navigate(self, interaction: discord.Interaction, category: str) -> None:
        if category == "close":
            await interaction.response.defer()
            try:
                await interaction.message.delete()
            except discord.NotFound:
                return
            except discord.HTTPException:
                log.exception("Impossible de supprimer le panneau d'aide.")
            return
        is_owner = False
        if category == "administration":
            try:
                is_owner = await self.bot.is_owner(interaction.user)
            except (discord.HTTPException, discord.RateLimited):
                log.exception("Impossible de vérifier le propriétaire dans le panneau d'aide.")
        if category == "administration" and not (
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.administrator
        ) and not is_owner:
            await interaction.response.send_message(
                "La catégorie Administration est réservée aux administrateurs.",
                ephemeral=True,
            )
            return
        if category not in {"home", *CATEGORIES}:
            await interaction.response.send_message(
                "Cette catégorie n'est pas disponible.", ephemeral=True
            )
            return
        await self._edit(interaction, category)

    async def _edit(self, interaction: discord.Interaction, category: str) -> None:
        is_admin = bool(
            isinstance(interaction.user, discord.Member)
            and interaction.user.guild_permissions.administrator
        )
        try:
            is_owner = await self.bot.is_owner(interaction.user)
        except (discord.HTTPException, discord.RateLimited):
            log.exception("Impossible de vérifier le propriétaire dans le panneau d'aide.")
            is_owner = False
        new_view = HelpLayout(
            self.bot,
            self.owner_id,
            is_admin,
            is_owner=is_owner,
            requester_name=self.requester_name,
            command_count=self.command_count,
            additional_admin_count=self.additional_admin_count,
            category=category,
        )
        new_view.message = interaction.message
        try:
            banner_file = new_view.banner_upload()
            if banner_file is None:
                await interaction.response.edit_message(view=new_view)
            else:
                await interaction.response.edit_message(
                    view=new_view, attachments=[banner_file]
                )
        except discord.NotFound:
            await self._notify(interaction, "Ce panneau n'est plus disponible.")
        except discord.HTTPException:
            log.exception("Impossible d'actualiser le panneau d'aide.")
            await self._notify(
                interaction,
                "Impossible d'actualiser le panneau. Réessayez avec `'help.",
            )

    async def _notify(self, interaction: discord.Interaction, message: str) -> None:
        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except discord.HTTPException:
            log.debug("Impossible d'envoyer la notification d'interaction.", exc_info=True)

    async def on_timeout(self) -> None:
        for item in self.walk_children():
            if hasattr(item, "disabled"):
                item.disabled = True
        message = getattr(self, "message", None)
        if message is None:
            return
        try:
            await message.edit(view=self)
        except discord.NotFound:
            pass
        except discord.HTTPException:
            log.exception("Impossible de désactiver le panneau d'aide expiré.")
