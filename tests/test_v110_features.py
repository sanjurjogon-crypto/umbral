import json
import os
import time

from PySide6.QtWidgets import QApplication

from umbral import achievements, hltb, launcher
from umbral.models import Game
from umbral.ui.dialogs import CommandPaletteDialog
from umbral.ui.gl_cases import material_metallic


def test_pbr_steelbook_metallic():
    assert material_metallic("steelbook") > 0.5
    assert material_metallic("dvd") == 0.0
    assert material_metallic("cardboard") == 0.0


def test_game_v110_fields_roundtrip():
    game = Game(
        id="test-v110",
        title="Hollow Knight",
        system="PC",
        system_key="pc",
        launch_uri="com.epicgames.launcher://apps/hk?action=launch&silent=true",
        hltb_main_hours=27.0,
        hltb_extra_hours=41.5,
        hltb_100_hours=64.0,
        achievements_unlocked=12,
        achievements_total=63,
    )
    restored = Game.from_dict(game.to_dict())
    assert restored.launch_uri == game.launch_uri
    assert restored.hltb_main_hours == 27.0
    assert restored.hltb_extra_hours == 41.5
    assert restored.hltb_100_hours == 64.0
    assert restored.achievements_unlocked == 12
    assert restored.achievements_total == 63


def test_hltb_uses_local_cache(tmp_path, monkeypatch):
    cache_file = tmp_path / "hltb_cache.json"
    cache_file.write_text(
        json.dumps({"dark souls": {"ts": time.time(), "hours": [42.0, 60.0, 95.0]}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(hltb, "_cache_path", lambda: cache_file)
    res = hltb.fetch_hltb("Dark Souls", use_cache=True)
    assert res == (42.0, 60.0, 95.0)


def test_steam_achievement_schema_count(tmp_path):
    stats_dir = tmp_path / "appcache" / "stats"
    stats_dir.mkdir(parents=True)
    schema = stats_dir / "UserGameStatsSchema_570940.bin"
    schema.write_bytes(b"\x00ACH_FIRST_DEATH\x00ACH_SECOND_BOSS\x00")
    assert achievements.read_steam_achievement_schema_count("570940", roots=[tmp_path]) == 2


def test_launch_uri_uses_startfile(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "logs_dir", lambda: tmp_path)
    game = Game(
        id="epic-test",
        title="Alan Wake 2",
        system="Epic Games",
        system_key="epic",
        launch_uri="com.epicgames.launcher://apps/aw2?action=launch&silent=true",
    )
    called = []
    monkeypatch.setattr(os, "startfile", lambda uri: called.append(uri), raising=False)
    proc, log_path = launcher.launch_game(game)
    assert proc is None
    assert called == [game.launch_uri]
    assert log_path.is_file()


def test_command_palette_filters_games_and_actions():
    _app = QApplication.instance() or QApplication([])
    games = [
        Game(id="g1", title="Dark Souls Remastered", system="Steam", system_key="steam"),
        Game(id="g2", title="Mario Kart 8", system="Wii U", system_key="wiiu"),
    ]
    actions = [("nav:settings", "Ir a Ajustes")]
    dlg = CommandPaletteDialog(games, actions)
    dlg.query_edit.setText("dark")
    assert dlg.results.count() == 1
    assert dlg.results.item(0).data(256) == ("game", "g1")  # Qt.UserRole == 256
    dlg.query_edit.setText("ajustes")
    assert dlg.results.count() == 1
    assert dlg.results.item(0).data(256) == ("action", "nav:settings")
    dlg.close()
