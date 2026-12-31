import discord


def format_duration(seconds: int | float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}h {minutes:02d}min {secs:02d}s"


def member_name(member: discord.Member | discord.User) -> str:
    if hasattr(member, "display_name"):
        return member.display_name
    return getattr(member, "name", str(member))
