from __future__ import annotations

import json
import os
import re
import shlex
import shutil
from pathlib import Path
from typing import Iterable

from .models import Game, slugify

STEAM_ACCENT = "#66c0f4"
EPIC_ACCENT = "#c7c9cc"
GOG_ACCENT = "#a87cd8"

STEAM_TOOL_NAMES = (
    "steamworks common redistributables",
    "steam linux runtime",
    "proton",
    "steamvr",
    "steam vr",
)


def _is_steam_tool(name: str) -> bool:
    lowered = name.strip().lower()
    return any(part in lowered for part in STEAM_TOOL_NAMES)


def _vdf_library_paths(text: str) -> list[Path]:
    raw_paths = [match.group(1) for match in re.finditer(r'"path"\s*"([^"]+)"', text)]
    raw_paths += [
        match.group(1)
        for match in re.finditer(r'"\d+"\s*"([^"]+)"', text)
        if ":" in match.group(1)
        or match.group(1).startswith("\\\\")
        or match.group(1).startswith("/")
    ]
    paths: list[Path] = []
    for raw in raw_paths:
        extra = Path(raw.replace("\\\\", "\\"))
        if extra.is_dir() and extra not in paths:
            paths.append(extra)
    return paths


def steam_roots() -> list[Path]:
    candidates: list[Path] = []
    try:
        import winreg

        registry_keys = (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        )
        for root, subkey, value_name in registry_keys:
            try:
                with winreg.OpenKey(root, subkey) as handle:
                    value, _ = winreg.QueryValueEx(handle, value_name)
                    if value and Path(str(value)) not in candidates:
                        candidates.append(Path(str(value)))
            except (OSError, FileNotFoundError):
                continue
    except ImportError:
        pass

    if os.name == "nt":
        for base in (
            Path(r"C:\Program Files (x86)\Steam"),
            Path(r"C:\Program Files\Steam"),
            Path(r"C:\Steam"),
        ):
            if base not in candidates:
                candidates.append(base)
    else:
        home = Path.home()
        for base in (
            home / ".local" / "share" / "Steam",
            home / ".steam" / "steam",
            home / ".steam" / "debian-installation",
            home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
            home / "snap" / "steam" / "common" / ".local" / "share" / "Steam",
        ):
            if base not in candidates:
                candidates.append(base)

    libraries: list[Path] = []
    seen_real: set[str] = set()
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        steamapps = candidate / "steamapps"
        if not steamapps.is_dir():
            continue
        try:
            real_key = os.path.normcase(os.path.realpath(candidate))
        except OSError:
            real_key = os.path.normcase(str(candidate))
        if real_key not in seen_real:
            seen_real.add(real_key)
            libraries.append(candidate)
        vdf = steamapps / "libraryfolders.vdf"
        if not vdf.is_file():
            continue
        try:
            text = vdf.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for extra in _vdf_library_paths(text):
            try:
                extra_key = os.path.normcase(os.path.realpath(extra))
            except OSError:
                extra_key = os.path.normcase(str(extra))
            if extra_key not in seen_real:
                seen_real.add(extra_key)
                libraries.append(extra)
    return libraries


def _acf_value(text: str, key: str) -> str:
    match = re.search(rf'"{re.escape(key)}"\s*"([^"]*)"', text)
    return match.group(1).strip() if match else ""


def _steam_launcher(roots: list[Path], is_windows: bool | None = None) -> Path | None:
    win = (os.name == "nt") if is_windows is None else is_windows
    exe = next((root / "steam.exe" for root in roots if (root / "steam.exe").is_file()), None)
    if exe is not None or win:
        return exe
    for candidate in (
        *(root / "steam.sh" for root in roots),
        Path("/usr/bin/steam"),
        Path("/usr/games/steam"),
        Path("/var/lib/flatpak/exports/bin/com.valvesoftware.Steam"),
        Path.home() / ".local" / "share" / "flatpak" / "exports" / "bin" / "com.valvesoftware.Steam",
    ):
        if candidate.is_file():
            return candidate
    which = shutil.which("steam")
    return Path(which) if which else None


def _folder_has_game_content(folder: Path) -> bool:
    if not folder.is_dir():
        return False
    base_parts = len(folder.parts)
    for dirpath, dirnames, filenames in os.walk(folder, topdown=True, onerror=lambda _e: None):
        depth = len(Path(dirpath).parts) - base_parts
        if depth >= 4:
            dirnames[:] = []
        for name in filenames:
            lower = name.lower()
            if os.name == "nt" and not lower.endswith((".exe", ".bat", ".cmd", ".lnk")):
                continue
            try:
                if (Path(dirpath) / name).stat().st_size > 0:
                    return True
            except OSError:
                continue
    return False


def steam_games() -> list[Game]:
    games: dict[str, Game] = {}
    roots = steam_roots()
    steam_exe = _steam_launcher(roots)
    if steam_exe is None:
        return []
    for library in roots:
        steamapps = library / "steamapps"
        common = steamapps / "common"
        if not steamapps.is_dir():
            continue
        for manifest in steamapps.glob("appmanifest_*.acf"):
            try:
                text = manifest.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            app_id = _acf_value(text, "appid")
            name = _acf_value(text, "name")
            install_dir = _acf_value(text, "installdir")
            state_flags = _acf_value(text, "StateFlags")
            if state_flags:
                try:
                    if (int(state_flags) & 4) == 0:
                        continue
                except ValueError:
                    pass
            if not app_id or not name or not install_dir:
                continue
            if _is_steam_tool(name):
                continue
            folder = common / install_dir
            if not _folder_has_game_content(folder):
                continue
            if app_id in games:
                continue
            games[app_id] = Game(
                id=slugify(f"pc-steam-{app_id}"),
                title=name,
                system="Steam",
                system_key="steam",
                subtitle="Steam",
                description=f"Juego de Steam instalado en {folder}.",
                executable=str(steam_exe),
                arguments=["-applaunch", app_id],
                working_dir=str(folder),
                rom_path="",
                emulator="Steam",
                accent=STEAM_ACCENT,
                source="steam",
                notes=f"AppID de Steam: {app_id}",
            )
    return list(games.values())


EPIC_SKIP_EXE = (
    "crashreport",
    "epicwebhelper",
    "uninstall",
    "_eac",
    "eac_",
    "easyanticheat",
    "bootstrap",
    "prereq",
    "dxsetup",
    "dxwebsetup",
    "vcredist",
    "oalinst",
    "epiconlineservices",
)

EPIC_SKIP_DIRS = {
    ".egstore",
    "engine",
    "content",
    "paks",
    "cloud",
    "saved",
    "config",
    "prerequisites",
    "redist",
    "directxredist",
    "gameinputredist",
}

EPIC_LAUNCH_NAMES = {
    "fortnite": ("fortnitelauncher.exe",),
    "rocketleague": ("rocketleague.exe",),
}

EPIC_TITLE_OVERRIDES = {
    "fortnite": "Fortnite",
    "rocketleague": "Rocket League",
}

EPIC_SKIP_FOLDERS = {
    "epic online services",
    "epic games launcher",
    "launcher",
    "unreal engine",
    "directxredist",
    "gameinputredist",
}


def epic_manifests_dir() -> Path:
    program_data = os.environ.get("PROGRAMDATA", "").strip()
    if program_data:
        return Path(program_data) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    if os.name == "nt":
        return Path(r"C:\ProgramData") / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    return (
        Path.home()
        / ".local"
        / "share"
        / "Epic"
        / "EpicGamesLauncher"
        / "Data"
        / "Manifests"
    )


def _epic_compact(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.lower())


def _epic_title(folder: Path) -> str:
    override = EPIC_TITLE_OVERRIDES.get(folder.name.lower())
    if override:
        return override
    text = re.sub(r"[_.]+", " ", folder.name)
    text = re.sub(r"\s+", " ", text).strip()
    if text.islower():
        text = text.title()
    return text or folder.name


def _epic_executable(folder: Path, title: str) -> Path | None:
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(
        folder, topdown=True, onerror=lambda _error: None
    ):
        current = Path(dirpath)
        try:
            depth = len(current.relative_to(folder).parts)
        except ValueError:
            depth = 0
        if depth >= 5:
            dirnames[:] = []
        else:
            dirnames[:] = [
                name for name in dirnames if name.lower() not in EPIC_SKIP_DIRS
            ]
        for name in filenames:
            lower = name.lower()
            if not lower.endswith(".exe"):
                continue
            if any(token in lower for token in EPIC_SKIP_EXE):
                continue
            found.append(current / name)
    if not found:
        return None
    by_name = {path.name.lower(): path for path in found}
    for name in EPIC_LAUNCH_NAMES.get(folder.name.lower(), ()):
        if name in by_name:
            return by_name[name]
    for wanted in (_epic_compact(title), _epic_compact(folder.name)):
        if not wanted:
            continue
        for path in found:
            if _epic_compact(path.stem) == wanted:
                return path
    return max(found, key=lambda path: path.stat().st_size)


def epic_install_roots() -> list[Path]:
    roots: list[Path] = []
    for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)"):
        base = os.environ.get(variable)
        if not base:
            continue
        path = Path(base) / "Epic Games"
        if path.is_dir() and path not in roots:
            roots.append(path)
    return roots


def _launcher_installed_locations() -> list[Path]:
    base = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    path = base / "Epic" / "UnrealEngineLauncher" / "LauncherInstalled.dat"
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return []
    entries = data.get("InstallationList") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    locations: list[Path] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        location = str(entry.get("InstallLocation") or "").strip()
        if location and Path(location).is_dir():
            locations.append(Path(location))
    return locations


def _is_epic_skip_name(folder: Path) -> bool:
    name = folder.name.strip().lower()
    if name in EPIC_SKIP_FOLDERS:
        return True
    return name.startswith("ue_") or name.startswith("unreal engine")


def _is_epic_game_folder(folder: Path) -> bool:
    if _is_epic_skip_name(folder):
        return False
    return (folder / ".egstore").is_dir()


def _epic_game_from_folder(folder: Path) -> Game | None:
    title = _epic_title(folder)
    executable = _epic_executable(folder, title)
    if executable is None:
        return None
    return Game(
        id=slugify(f"pc-epic-{folder.name}"),
        title=title,
        system="Epic Games",
        system_key="epic",
        subtitle="Epic Games",
        description=f"Juego de Epic Games instalado en {folder}.",
        executable=str(executable),
        arguments=[],
        working_dir=str(folder),
        rom_path="",
        emulator="Epic Games",
        accent=EPIC_ACCENT,
        source="epic",
        notes=f"Carpeta de Epic: {folder.name}",
    )


def epic_games(roots: list[Path] | None = None) -> list[Game]:
    games: dict[str, Game] = {}
    covered: set[str] = set()
    manifests = epic_manifests_dir()
    if manifests.is_dir():
        for item in manifests.glob("*.item"):
            try:
                data = json.loads(item.read_text(encoding="utf-8", errors="ignore"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            if data.get("bIsIncompleteInstall"):
                continue
            if data.get("bIsApplication") is False:
                continue
            title = str(data.get("DisplayName") or "").strip()
            location = str(data.get("InstallLocation") or "").strip()
            launch = str(data.get("LaunchExecutable") or "").strip()
            app_name = str(data.get("AppName") or "").strip()
            if not title or not location or not app_name:
                continue
            if app_name in games:
                continue
            folder = Path(location)
            if not folder.is_dir():
                continue
            executable = folder / launch if launch else None
            try:
                if executable is None or not executable.is_file() or executable.stat().st_size <= 0:
                    continue
            except OSError:
                continue
            covered.add(os.path.normcase(str(folder)))
            games[app_name] = Game(
                id=slugify(f"pc-epic-{app_name}"),
                title=title,
                system="Epic Games",
                system_key="epic",
                subtitle="Epic Games",
                description=f"Juego de Epic Games instalado en {folder}.",
                executable=str(executable),
                arguments=[],
                working_dir=str(folder),
                rom_path="",
                emulator="Epic Games",
                accent=EPIC_ACCENT,
                source="epic",
                launch_uri=f"com.epicgames.launcher://apps/{app_name}?action=launch&silent=true",
                notes=f"AppName: {app_name}",
            )

    for folder in _launcher_installed_locations():
        if _is_epic_skip_name(folder):
            continue
        key = os.path.normcase(str(folder))
        if key in covered:
            continue
        game = _epic_game_from_folder(folder)
        if game is not None:
            covered.add(key)
            games.setdefault(game.id, game)

    for root in roots if roots is not None else epic_install_roots():
        try:
            children = list(root.iterdir())
        except OSError:
            continue
        for folder in children:
            if not folder.is_dir():
                continue
            if not _is_epic_game_folder(folder):
                continue
            key = os.path.normcase(str(folder))
            if key in covered:
                continue
            game = _epic_game_from_folder(folder)
            if game is not None:
                covered.add(key)
                games.setdefault(game.id, game)
    return list(games.values())


def _gog_info_game(info_file: Path) -> Game | None:
    try:
        data = json.loads(info_file.read_text(encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    game_id = str(data.get("gameId") or "").strip()
    title = str(data.get("name") or "").strip()
    if not game_id or not title:
        return None
    folder = info_file.parent
    tasks = data.get("playTasks") or []
    if not isinstance(tasks, list):
        return None
    chosen: dict | None = None
    for task in tasks:
        if not isinstance(task, dict):
            continue
        if task.get("isHidden"):
            continue
        if task.get("isPrimary") and task.get("category") == "game":
            chosen = task
            break
        if chosen is None and task.get("category") == "game":
            chosen = task
        elif chosen is None and task.get("path"):
            chosen = task
    if chosen is None:
        return None
    rel_exe = str(chosen.get("path") or "").strip()
    if not rel_exe:
        return None
    exe_path = Path(rel_exe)
    if not exe_path.is_absolute():
        exe_path = folder / exe_path
    if not exe_path.is_file():
        return None
    raw_args = str(chosen.get("arguments") or "").strip()
    arguments = shlex.split(raw_args, posix=(os.name != "nt")) if raw_args else []
    rel_wd = str(chosen.get("workingDir") or "").strip()
    working_dir = (folder / rel_wd) if rel_wd and not Path(rel_wd).is_absolute() else (Path(rel_wd) if rel_wd else exe_path.parent)
    if not working_dir.is_dir():
        working_dir = exe_path.parent
    return Game(
        id=slugify(f"pc-gog-{game_id}"),
        title=title,
        system="GOG",
        system_key="gog",
        subtitle="GOG",
        description=f"Juego de GOG instalado en {folder}.",
        executable=str(exe_path),
        arguments=arguments,
        working_dir=str(working_dir),
        rom_path="",
        emulator="GOG",
        accent=GOG_ACCENT,
        source="gog",
        notes=f"GOG ID: {game_id}",
    )


def _gog_registry_games() -> list[Game]:
    try:
        import winreg
    except ImportError:
        return []
    games: list[Game] = []
    registry_roots = (
        r"SOFTWARE\WOW6432Node\GOG.com\Games",
        r"SOFTWARE\GOG.com\Games",
    )
    for subkey in registry_roots:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, subkey) as root:
                index = 0
                while True:
                    try:
                        game_id = winreg.EnumKey(root, index)
                    except OSError:
                        break
                    index += 1
                    try:
                        with winreg.OpenKey(root, game_id) as handle:
                            def _val(name: str) -> str:
                                try:
                                    value, _ = winreg.QueryValueEx(handle, name)
                                    return str(value or "").strip()
                                except OSError:
                                    return ""

                            title = _val("gameName")
                            exe = _val("exe")
                            folder = _val("path")
                            working_dir = _val("workingDir")
                            launch_param = _val("launchParam")
                    except OSError:
                        continue
                    if not title or not exe or not Path(exe).is_file():
                        continue
                    wd = Path(working_dir) if working_dir and Path(working_dir).is_dir() else Path(exe).parent
                    games.append(
                        Game(
                            id=slugify(f"pc-gog-{game_id}"),
                            title=title,
                            system="GOG",
                            system_key="gog",
                            subtitle="GOG",
                            description=f"Juego de GOG instalado en {folder or wd}.",
                            executable=exe,
                            arguments=shlex.split(launch_param, posix=False) if launch_param else [],
                            working_dir=str(wd),
                            rom_path="",
                            emulator="GOG",
                            accent=GOG_ACCENT,
                            source="gog",
                            notes=f"GOG ID: {game_id}",
                        )
                    )
        except OSError:
            continue
    return games


def gog_roots(scan_folders: Iterable[str] | None = None) -> list[Path]:
    if os.name == "nt":
        candidates = [
            Path(r"C:\GOG Games"),
            Path(r"C:\Program Files (x86)\GOG Galaxy\Games"),
            Path(r"C:\Program Files\GOG Galaxy\Games"),
        ]
    else:
        home = Path.home()
        candidates = [
            home / "GOG Games",
            home / "Games" / "GOG",
            home / "Games" / "Heroic",
        ]
    for folder in scan_folders or []:
        if folder:
            candidates.append(Path(folder))
    unique: list[Path] = []
    seen: set[str] = set()
    for root in candidates:
        key = os.path.normcase(str(root))
        if key in seen or not root.is_dir():
            continue
        seen.add(key)
        unique.append(root)
    return unique


def gog_games(scan_folders: Iterable[str] | None = None) -> list[Game]:
    games: dict[str, Game] = {}
    for game in _gog_registry_games():
        games.setdefault(game.id, game)
    for root in gog_roots(scan_folders):
        base_parts = len(root.parts)
        for dirpath, dirnames, filenames in os.walk(root, topdown=True, onerror=lambda _e: None):
            depth = len(Path(dirpath).parts) - base_parts
            if depth >= 3:
                dirnames[:] = []
            for filename in filenames:
                if filename.lower().startswith("goggame-") and filename.lower().endswith(".info"):
                    game = _gog_info_game(Path(dirpath) / filename)
                    if game is not None and game.id not in games:
                        games[game.id] = game
    return list(games.values())


def xbox_roots() -> list[Path]:
    roots: list[Path] = []
    if os.name != "nt":
        return roots
    for drive in "CDEFGHIJKLMNOPQRSTUVWXYZ":
        cand = Path(f"{drive}:\\XboxGames")
        if cand.is_dir():
            roots.append(cand)
    return roots


def xbox_games() -> list[Game]:
    games: dict[str, Game] = {}
    for root in xbox_roots():
        try:
            entries = sorted(root.iterdir())
        except OSError:
            continue
        for folder in entries:
            if not folder.is_dir():
                continue
            content_dir = folder / "Content"
            search_dir = content_dir if content_dir.is_dir() else folder
            exe = _epic_executable(search_dir, folder.name)
            if exe is None:
                continue
            title = folder.name.strip()
            gid = slugify(f"xbox-{title}")
            if gid not in games:
                games[gid] = Game(
                    id=gid,
                    title=title,
                    system="PC · Xbox / Game Pass",
                    system_key="pc",
                    executable=str(exe),
                    working_dir=str(exe.parent),
                    source="xbox",
                    notes="Detectado desde XboxGames.",
                )
    return list(games.values())


def itch_games() -> list[Game]:
    games: dict[str, Game] = {}
    if os.name != "nt":
        return []
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return []
    apps_dir = Path(appdata) / "itch" / "apps"
    if not apps_dir.is_dir():
        return []
    try:
        entries = sorted(apps_dir.iterdir())
    except OSError:
        return []
    for folder in entries:
        if not folder.is_dir():
            continue
        exe = _epic_executable(folder, folder.name)
        if exe is None:
            continue
        title = folder.name.replace("-", " ").replace("_", " ").strip().title()
        gid = slugify(f"itch-{folder.name}")
        if gid not in games:
            games[gid] = Game(
                id=gid,
                title=title,
                system="PC · itch.io",
                system_key="pc",
                executable=str(exe),
                working_dir=str(exe.parent),
                source="itch",
                notes="Detectado desde itch.io.",
            )
    return list(games.values())


def battlenet_games() -> list[Game]:
    games: dict[str, Game] = {}
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []
    reg_paths = [
        r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
    ]
    for reg_path in reg_paths:
        try:
            root_key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, reg_path)
        except OSError:
            continue
        with root_key:
            idx = 0
            while True:
                try:
                    sub_name = winreg.EnumKey(root_key, idx)
                    idx += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root_key, sub_name) as sub:
                        pub, _ = winreg.QueryValueEx(sub, "Publisher")
                        if "blizzard" not in str(pub).lower():
                            continue
                        name, _ = winreg.QueryValueEx(sub, "DisplayName")
                        loc, _ = winreg.QueryValueEx(sub, "InstallLocation")
                        title = str(name).strip()
                        if not title or "battle.net" in title.lower():
                            continue
                        folder = Path(str(loc))
                        if not folder.is_dir():
                            continue
                        exe = _epic_executable(folder, title)
                        if exe is None:
                            continue
                        gid = slugify(f"bnet-{title}")
                        if gid not in games:
                            bnet_codes = {
                                "overwatch": "Pro",
                                "world of warcraft": "WoW",
                                "diablo iv": "Fen",
                                "diablo iii": "D3",
                                "diablo ii": "OSI",
                                "diablo immortal": "ANBS",
                                "hearthstone": "WTCG",
                                "heroes of the storm": "Hero",
                                "starcraft ii": "S2",
                                "starcraft": "S1",
                                "warcraft iii": "W3",
                                "call of duty": "VIPR",
                                "avowed": "AVWD",
                            }
                            title_low = title.lower()
                            bnet_code = next((code for key, code in bnet_codes.items() if key in title_low), "")
                            games[gid] = Game(
                                id=gid,
                                title=title,
                                system="PC · Battle.net",
                                system_key="pc",
                                executable=str(exe),
                                working_dir=str(exe.parent),
                                source="battlenet",
                                launch_uri=f"battlenet://{bnet_code}" if bnet_code else "",
                                notes="Detectado desde Battle.net.",
                            )
                except OSError:
                    continue
    return list(games.values())


def _steam_app_id_for_game(game: Game) -> str:
    args = list(game.arguments or [])
    for idx, arg in enumerate(args):
        if arg == "-applaunch" and idx + 1 < len(args):
            cand = str(args[idx + 1]).strip()
            if cand.isdigit():
                return cand
    m = re.search(r"AppID de Steam:\s*(\d+)", game.notes or "")
    return m.group(1) if m else ""


def steam_local_playtimes(roots: Iterable[Path] | None = None) -> dict[str, tuple[int, int]]:
    """Parse Steam userdata/*/config/localconfig.vdf -> {app_id: (playtime_minutes, last_played_ts)}."""
    result: dict[str, tuple[int, int]] = {}
    search_roots = list(roots) if roots is not None else steam_roots()
    entry_re = re.compile(r'"(\d+)"\s*\{([^{}]*)\}', re.DOTALL)
    play_re = re.compile(r'"Playtime"\s+"(\d+)"', re.IGNORECASE)
    last_re = re.compile(r'"LastPlayed"\s+"(\d+)"', re.IGNORECASE)
    for root in search_roots:
        userdata = root / "userdata"
        if not userdata.is_dir():
            continue
        for vdf in userdata.glob("*/config/localconfig.vdf"):
            try:
                text = vdf.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for m in entry_re.finditer(text):
                app_id = m.group(1)
                block = m.group(2)
                pm = play_re.search(block)
                lm = last_re.search(block)
                if not pm and not lm:
                    continue
                mins = int(pm.group(1)) if pm else 0
                last_ts = int(lm.group(1)) if lm else 0
                prev_mins, prev_ts = result.get(app_id, (0, 0))
                result[app_id] = (max(prev_mins, mins), max(prev_ts, last_ts))
    return result


def gog_galaxy_playtimes() -> dict[str, int]:
    """Read GOG Galaxy galaxy-2.0.db GameTimes (minutes) if installed on Windows."""
    if os.name != "nt":
        return {}
    progdata = os.environ.get("PROGRAMDATA", "")
    if not progdata:
        return {}
    db_path = Path(progdata) / "GOG.com" / "Galaxy" / "storage" / "galaxy-2.0.db"
    if not db_path.is_file():
        return {}
    out: dict[str, int] = {}
    try:
        import sqlite3

        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
        try:
            for rel_key, mins in con.execute("SELECT releaseKey, minutesInGame FROM GameTimes"):
                if rel_key and str(rel_key).startswith("gog_"):
                    gid = str(rel_key)[4:]
                    if gid and mins:
                        out[gid] = max(out.get(gid, 0), int(mins))
        finally:
            con.close()
    except Exception:
        pass
    return out


def sync_store_playtimes(
    games: Iterable[Game],
    steam_times: dict[str, tuple[int, int]] | None = None,
    gog_times: dict[str, int] | None = None,
) -> int:
    """Contrast library games against Steam/GOG local playtime records; return count updated."""
    from datetime import datetime, timezone

    s_map = steam_times if steam_times is not None else steam_local_playtimes()
    g_map = gog_times if gog_times is not None else gog_galaxy_playtimes()
    updated = 0
    for game in games:
        changed = False
        if game.source == "steam":
            app_id = _steam_app_id_for_game(game)
            if app_id and app_id in s_map:
                mins, last_ts = s_map[app_id]
                secs = mins * 60
                if secs > int(game.playtime_seconds):
                    game.playtime_seconds = secs
                    changed = True
                if secs > 0 and int(game.sessions) == 0:
                    game.sessions = 1
                    changed = True
                if last_ts > 0:
                    iso = datetime.fromtimestamp(last_ts, tz=timezone.utc).astimezone().isoformat(timespec="seconds")
                    if not game.last_played or iso > game.last_played:
                        game.last_played = iso
                        changed = True
        elif game.source == "gog":
            m = re.search(r"ID de GOG:\s*(\d+)", game.notes or "")
            gid = m.group(1) if m else ""
            if gid and gid in g_map:
                secs = g_map[gid] * 60
                if secs > int(game.playtime_seconds):
                    game.playtime_seconds = secs
                    changed = True
                if secs > 0 and int(game.sessions) == 0:
                    game.sessions = 1
                    changed = True
        if changed:
            updated += 1
    return updated


def store_games(scan_folders: Iterable[str] | None = None) -> list[Game]:
    found = [
        *steam_games(),
        *epic_games(),
        *gog_games(scan_folders),
        *xbox_games(),
        *itch_games(),
        *battlenet_games(),
    ]
    sync_store_playtimes(found)
    return found


def store_statuses() -> list[tuple[str, str, bool]]:
    steam_found = bool(steam_roots())
    epic_found = epic_manifests_dir().is_dir() or bool(epic_install_roots())
    gog_found = bool(gog_roots()) or bool(_gog_registry_games())
    xbox_found = bool(xbox_roots())
    itch_found = bool(os.environ.get("APPDATA")) and (Path(os.environ["APPDATA"]) / "itch").is_dir()
    bnet_found = Path(r"C:\Program Files (x86)\Battle.net").is_dir() or Path(
        r"C:\ProgramData\Battle.net"
    ).is_dir()
    return [
        ("steam", "Steam", steam_found),
        ("epic", "Epic Games", epic_found),
        ("gog", "GOG", gog_found),
        ("xbox", "Xbox / Game Pass", xbox_found),
        ("itch", "itch.io", itch_found),
        ("battlenet", "Battle.net", bnet_found),
    ]
