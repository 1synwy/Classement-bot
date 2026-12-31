from dataclasses import dataclass


@dataclass
class GuildConfig:
    guild_id: int
    leaderboard_channel_id: int | None = None
    rewards_channel_id: int | None = None
    logs_channel_id: int | None = None
    leaderboard_message_id: int | None = None
    leaderboard_period: str = "week"
    leaderboard_show_icon: bool = True
