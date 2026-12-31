from dataclasses import dataclass
from zoneinfo import ZoneInfo


PARIS = ZoneInfo("Europe/Paris")
UTC = ZoneInfo("UTC")
COMMAND_PREFIX = "'"


@dataclass(frozen=True)
class Theme:
    primary: int = 0x5865F2
    success: int = 0x57F287
    warning: int = 0xFEE75C
    error: int = 0xED4245
    accent_image: tuple = (88, 101, 242)


THEME = Theme()
