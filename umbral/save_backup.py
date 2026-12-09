from __future__ import annotations

import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

from .models import Game
from .paths import data_dir


def local_saves_dir(game_id: str) -> Path:
    return data_dir() / "saves" / str(game_id)


def list_backups(game_id: str) -> list[Path]:
    folder = local_saves_dir(game_id)
    if not folder.is_dir():
        return []
    return sorted(folder.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)


def backup_game_saves(
    game: Game,
    cloud_dir: str = "",
    keep_last: int = 5,
) -> Optional[Path]:
    """Compress game.save_dir into a timestamped .zip backup and optionally mirror to cloud_dir."""
    raw_dir = (getattr(game, "save_dir", "") or "").strip()
    if not raw_dir:
        return None
    src = Path(raw_dir)
    if not src.exists():
        return None

    target_dir = local_saves_dir(game.id)
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    archive = target_dir / f"{game.id}_{stamp}.zip"

    try:
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if src.is_file():
                zf.write(src, arcname=src.name)
            else:
                for item in src.rglob("*"):
                    if item.is_file():
                        zf.write(item, arcname=str(item.relative_to(src)))
    except OSError:
        archive.unlink(missing_ok=True)
        return None

    # Prune older backups beyond keep_last
    backups = list_backups(game.id)
    for old in backups[max(1, keep_last):]:
        try:
            old.unlink(missing_ok=True)
        except OSError:
            pass

    # Mirror to configurable cloud sync folder (e.g. OneDrive / Google Drive)
    cloud = (cloud_dir or "").strip()
    if cloud:
        try:
            cloud_target = Path(cloud) / "UmbralSaves" / str(game.id)
            cloud_target.mkdir(parents=True, exist_ok=True)
            shutil.copy2(archive, cloud_target / archive.name)
            cloud_backups = sorted(
                cloud_target.glob("*.zip"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for old in cloud_backups[max(1, keep_last):]:
                old.unlink(missing_ok=True)
        except OSError:
            pass

    return archive
