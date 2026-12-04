from __future__ import annotations

import json
from pathlib import Path

import umbral.stores as stores


def _manifest(path: Path, app_id: str, name: str, install_dir: str) -> None:
    path.write_text(
        '"AppState"\n{\n'
        f'\t"appid"\t\t"{app_id}"\n'
        f'\t"name"\t\t"{name}"\n'
        f'\t"installdir"\t\t"{install_dir}"\n'
        "}\n",
        encoding="utf-8",
    )


def test_secondary_library_without_steam_exe_is_scanned(monkeypatch, tmp_path: Path) -> None:
    main = tmp_path / "main"
    secondary = tmp_path / "secondary"
    (main / "steamapps" / "common" / "GameA").mkdir(parents=True)
    (main / "steamapps" / "common" / "GameA" / "gamea.exe").write_bytes(b"MZ")
    (secondary / "steamapps" / "common" / "GameB").mkdir(parents=True)
    (secondary / "steamapps" / "common" / "GameB" / "gameb.exe").write_bytes(b"MZ")
    (main / "steam.exe").write_bytes(b"MZ")
    _manifest(main / "steamapps" / "appmanifest_100.acf", "100", "Game A", "GameA")
    _manifest(secondary / "steamapps" / "appmanifest_200.acf", "200", "Game B", "GameB")
    monkeypatch.setattr(stores, "steam_roots", lambda: [main, secondary])

    games = {game.title: game for game in stores.steam_games()}

    assert set(games) == {"Game A", "Game B"}
    assert games["Game B"].executable == str(main / "steam.exe")
    assert games["Game B"].arguments == ["-applaunch", "200"]
    assert games["Game B"].working_dir == str(secondary / "steamapps" / "common" / "GameB")


def test_vdf_new_format_paths(monkeypatch, tmp_path: Path) -> None:
    library = tmp_path / "library"
    library.mkdir()
    text = '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"' + str(library).replace("\\", "\\\\") + '"\n\t}\n}\n'
    assert stores._vdf_library_paths(text) == [library]


def test_vdf_old_format_paths(monkeypatch, tmp_path: Path) -> None:
    library = tmp_path / "old"
    library.mkdir()
    text = '"LibraryFolders"\n{\n\t"1"\t\t"' + str(library).replace("\\", "\\\\") + '"\n}\n'
    assert stores._vdf_library_paths(text) == [library]


def test_steam_tools_are_skipped(monkeypatch, tmp_path: Path) -> None:
    root = tmp_path / "steam"
    (root / "steamapps" / "common" / "Steamworks Shared").mkdir(parents=True)
    (root / "steam.exe").write_bytes(b"MZ")
    _manifest(
        root / "steamapps" / "appmanifest_228980.acf",
        "228980",
        "Steamworks Common Redistributables",
        "Steamworks Shared",
    )
    monkeypatch.setattr(stores, "steam_roots", lambda: [root])
    assert stores.steam_games() == []


def test_gog_info_game_is_detected(monkeypatch, tmp_path: Path) -> None:
    game_dir = tmp_path / "Hollow Knight"
    game_dir.mkdir()
    exe = game_dir / "hollow_knight.exe"
    exe.write_bytes(b"MZ")
    info = game_dir / "goggame-1308320804.info"
    info.write_text(
        json.dumps(
            {
                "gameId": "1308320804",
                "name": "Hollow Knight",
                "playTasks": [
                    {
                        "category": "game",
                        "isPrimary": True,
                        "path": "hollow_knight.exe",
                        "arguments": "--skip-intro",
                        "workingDir": ".",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(stores, "_gog_registry_games", lambda: [])
    monkeypatch.setattr(stores, "gog_roots", lambda _folders=None: [tmp_path])

    games = stores.gog_games([str(tmp_path)])
    assert len(games) == 1
    assert games[0].title == "Hollow Knight"
    assert games[0].source == "gog"
    assert games[0].system_key == "gog"
    assert games[0].executable == str(exe)
    assert games[0].arguments == ["--skip-intro"]


def test_epic_folder_fallback_skips_services_and_detects_games(
    monkeypatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(stores, "epic_manifests_dir", lambda: tmp_path / "missing-manifests")
    monkeypatch.setattr(stores, "_launcher_installed_locations", lambda: [])

    game_dir = tmp_path / "rocketleague"
    (game_dir / ".egstore").mkdir(parents=True)
    exe = game_dir / "Binaries" / "Win64" / "RocketLeague.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")

    eos_dir = tmp_path / "Epic Online Services"
    (eos_dir / ".egstore").mkdir(parents=True)
    eos_exe = eos_dir / "EOSOverlayRenderer-Win64-Shipping.exe"
    eos_exe.write_bytes(b"MZ")

    games = stores.epic_games(roots=[tmp_path])
    assert [game.title for game in games] == ["Rocket League"]
    assert games[0].executable == str(exe)


def test_store_statuses_reports_all_stores(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(stores, "steam_roots", lambda: [tmp_path])
    monkeypatch.setattr(stores, "epic_manifests_dir", lambda: tmp_path / "missing")
    monkeypatch.setattr(stores, "epic_install_roots", lambda: [])
    monkeypatch.setattr(stores, "gog_roots", lambda: [])
    monkeypatch.setattr(stores, "_gog_registry_games", lambda: [])
    monkeypatch.setattr(stores, "xbox_roots", lambda: [])
    monkeypatch.setattr(stores, "battlenet_games", lambda: [])
    monkeypatch.setenv("APPDATA", str(tmp_path))

    statuses = stores.store_statuses()
    assert statuses == [
        ("steam", "Steam", True),
        ("epic", "Epic Games", False),
        ("gog", "GOG", False),
        ("xbox", "Xbox / Game Pass", False),
        ("itch", "itch.io", False),
        ("battlenet", "Battle.net", False),
    ]


def test_steam_launcher_falls_back_to_steam_sh_on_posix(tmp_path: Path) -> None:
    root = tmp_path / "steam"
    root.mkdir()
    launcher = root / "steam.sh"
    launcher.write_text("#!/bin/sh\n", encoding="utf-8")
    assert stores._steam_launcher([root], is_windows=False) == launcher
