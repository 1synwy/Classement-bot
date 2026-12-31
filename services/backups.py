import shutil
import zipfile
from datetime import datetime
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent


def create_backup() -> Path:
    backup_dir = BASE_DIR / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    name = datetime.now().strftime("backup-%Y%m%d-%H%M%S.zip")
    path = backup_dir / name
    source = BASE_DIR / "data" / "voice.db"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        if source.exists():
            archive.write(source, arcname="voice.db")
    old = sorted(backup_dir.glob("backup-*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    for obsolete in old[7:]:
        obsolete.unlink()
    return path
