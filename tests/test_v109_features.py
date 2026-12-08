from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from umbral.launcher import windows_idle_seconds
from umbral.models import Game
from umbral.store import Store
from umbral.stores import store_statuses
from umbral.ui.cases import case_profile
from umbral.ui.dialogs import ManualBookletDialog
from umbral.ui.gl_cases import _build_hinge_cylinder, _mat4_rotate_z
from umbral.ui.media_templates import build_manual_cover_image
from umbral.ui.pages import SettingsPage
from umbral.ui.shelf import ShelfCanvas


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_manual_cover_and_hinge_geometry() -> None:
    _app()
    cover = QImage(128, 180, QImage.Format_RGBA8888)
    cover.fill(QColor("#1d4ed8"))
    profile = case_profile(Game(id="er", title="Elden Ring", system="PS5", system_key="ps5"))
    manual = build_manual_cover_image(cover, profile, "Elden Ring")
    assert not manual.isNull()
    assert manual.width() == 256
    assert manual.height() == 352

    hinge = _build_hinge_cylinder(0.9, 0.025, segments=12)
    assert hinge.ndim == 2
    assert hinge.shape[0] == 12 * 6
    assert hinge.shape[1] == 8

    rot = _mat4_rotate_z(90.0)
    assert abs(float(rot[0, 1]) + 1.0) < 1e-5
    assert abs(float(rot[1, 0]) - 1.0) < 1e-5


def test_case_style_override_and_session_history() -> None:
    game = Game(id="zelda", title="Zelda", system="Switch", system_key="switch", case_style="steelbook")
    assert case_profile(game).key == "steelbook"
    game.case_style = "switch_red"
    assert case_profile(game).key == "switch_red"
    game.case_style = "collectors"
    assert case_profile(game).key == "collectors"

    game.touch_play(125)
    assert game.playtime_seconds == 125
    assert game.sessions == 1
    assert len(game.session_history) == 1
    assert game.session_history[0]["duration"] == 125
    assert windows_idle_seconds() >= 0.0


def test_manual_booklet_dialog_pages_and_notes(tmp_path: Path, monkeypatch) -> None:
    _app()
    monkeypatch.setenv("UMBRAL_DATA_DIR", str(tmp_path))
    store = Store()
    game = Game(
        id="elden-ring",
        title="Elden Ring",
        system="PC",
        system_key="pc",
        genre="Action RPG",
        year=2022,
        description="Rise, Tarnished.",
    )
    game.touch_play(600)
    store.games.append(game)
    store.save_library()

    dlg = ManualBookletDialog(game, store)
    assert dlg.stack.count() == 3
    assert dlg.stack.currentIndex() == 0
    dlg._go(1)
    assert dlg.stack.currentIndex() == 1
    dlg._go(1)
    assert dlg.stack.currentIndex() == 2
    dlg.notes_edit.setPlainText("Usar escudo medio contra Margit")
    dlg._save_notes()
    assert game.notes == "Usar escudo medio contra Margit"
    dlg.close()


def test_settings_and_shelf_stage_and_stores(tmp_path: Path, monkeypatch) -> None:
    _app()
    monkeypatch.setenv("UMBRAL_DATA_DIR", str(tmp_path))
    store = Store()
    page = SettingsPage(store)
    page.refresh()
    assert page.launch_anim_check.isChecked() is True
    page.launch_anim_check.setChecked(False)
    assert store.settings["launch_animation"] is False

    idx = page.stage_combo.findData("led_showcase")
    assert idx >= 0
    page.stage_combo.setCurrentIndex(idx)
    assert store.settings["shelf_stage"] == "led_showcase"
    page.close()

    canvas = ShelfCanvas()
    canvas.set_stage_style("wood")
    assert canvas._stage_style == "wood"
    canvas.close()

    keys = {k for k, _label, _found in store_statuses()}
    assert {"steam", "epic", "gog", "xbox", "itch", "battlenet"}.issubset(keys)


def test_mainwindow_play_launches_from_shelf_and_startup_overlay(tmp_path: Path, monkeypatch) -> None:
    _app()
    monkeypatch.setenv("UMBRAL_DATA_DIR", str(tmp_path))
    exe = tmp_path / "demo.exe"
    exe.write_bytes(b"MZ")

    from umbral.ui import main_window as mw_mod
    from umbral.ui.widgets import StartupOverlay

    win = mw_mod.MainWindow()
    game = Game(
        id="demo-pc",
        title="Demo PC",
        system="PC",
        system_key="pc",
        executable=str(exe),
        working_dir=str(tmp_path),
    )
    win.store.games.append(game)
    win._refresh_all()
    win._navigate("library")
    win.library.canvas.select_game_by_id(game.id)

    launched: list[str] = []

    class DummyProc:
        pid = 0

        def poll(self):
            return 0

    monkeypatch.setattr(mw_mod, "launch_game", lambda g: (launched.append(g.id) or DummyProc(), tmp_path / "log.txt"))
    monkeypatch.setattr(mw_mod, "validate", lambda _g: [])

    # With launch_animation disabled, _play launches immediately
    win.store.settings["launch_animation"] = False
    win._play(game)
    assert launched == ["demo-pc"]

    # With launch_animation enabled, _play uses stack.currentWidget() without AttributeError
    # and triggers play_launch_animation which launches when animation completes
    launched.clear()
    win.watchers.clear()
    win.store.settings["launch_animation"] = True
    monkeypatch.setattr(
        win.library.canvas,
        "play_launch_animation",
        lambda cb, enabled=True, on_expand=None: cb(),
    )
    win._play(game)
    assert launched == ["demo-pc"]

    # LaunchTransitionOverlay covers the full window and skips cleanly
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QPixmap

    pix = QPixmap(64, 64)
    pix.fill(QColor("#38bdf8"))
    fired: list[bool] = []
    win._launch_overlay.start(pix, True, QRectF(10, 10, 64, 64), lambda: fired.append(True))
    assert win._launch_overlay.isHidden() is False
    assert win._launch_overlay._timer.isActive() is True
    win._launch_overlay.skip()
    assert fired == [True]
    assert win._launch_overlay.isHidden() is True

    overlay = StartupOverlay(win)
    overlay.show_loading()
    assert overlay._elapsed_ms == 0
    assert overlay._timer.isActive() is False
    overlay.start()
    assert overlay._timer.isActive() is True
    overlay.close()
    win.close()


def test_external_session_tracker_confirms_exact_exe_and_rom() -> None:
    from umbral.launcher import ExternalSessionTracker, _norm_path, is_game_process_running

    pc_game = Game(
        id="hades",
        title="Hades",
        system="PC",
        system_key="pc",
        executable=r"C:\Games\Hades\Hades.exe",
    )
    wrong_folder_procs = [(101, _norm_path(r"D:\Other\Hades.exe"))]
    assert is_game_process_running(pc_game, wrong_folder_procs) is False

    right_procs = [(102, _norm_path(r"C:\Games\Hades\Hades.exe"))]
    assert is_game_process_running(pc_game, right_procs) is True

    emu_starfox = Game(
        id="3ds-starfox",
        title="Star Fox 64 3D",
        system="3DS",
        system_key="3ds",
        executable=r"C:\Azahar\azahar.exe",
        rom_path=r"C:\ROMs\3DS\StarFox64.3ds",
    )
    emu_mario = Game(
        id="3ds-mario",
        title="Super Mario 3D Land",
        system="3DS",
        system_key="3ds",
        executable=r"C:\Azahar\azahar.exe",
        rom_path=r"C:\ROMs\3DS\Mario3DLand.3ds",
    )
    azahar_procs = [(201, _norm_path(r"C:\Azahar\azahar.exe"))]
    cmd_starfox = lambda pid: '"C:\\Azahar\\azahar.exe" "C:\\ROMs\\3DS\\StarFox64.3ds"'
    assert is_game_process_running(emu_starfox, azahar_procs, cmdline_reader=cmd_starfox) is True
    assert is_game_process_running(emu_mario, azahar_procs, cmdline_reader=cmd_starfox) is False

    # ExternalSessionTracker active + AFK + finish
    t_now = [100.0]
    running_procs = [list(right_procs)]
    idle_val = [0.0]
    tracker = ExternalSessionTracker(
        process_lister=lambda: list(running_procs[0]),
        cmdline_reader=lambda _pid: "",
        steam_state_reader=lambda _aid: (False, False),
        idle_reader=lambda: idle_val[0],
        clock=lambda: t_now[0],
    )
    assert tracker.poll([pc_game]) == []
    t_now[0] = 120.0
    ev1 = tracker.poll([pc_game])
    assert len(ev1) == 1
    assert ev1[0][1] == 20 and ev1[0][2] is False

    # AFK >= 300s should not add playtime
    t_now[0] = 150.0
    idle_val[0] = 350.0
    assert tracker.poll([pc_game]) == []

    # Process closes -> emits finished=True
    running_procs[0] = []
    t_now[0] = 155.0
    ev_end = tracker.poll([pc_game])
    assert len(ev_end) == 1
    assert ev_end[0][2] is True


def test_steam_local_playtimes_and_sync(tmp_path: Path) -> None:
    from umbral.stores import steam_local_playtimes, sync_store_playtimes

    vdf_dir = tmp_path / "userdata" / "12345" / "config"
    vdf_dir.mkdir(parents=True)
    (vdf_dir / "localconfig.vdf").write_text(
        '"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n\t\t\t\t"apps"\n\t\t\t\t{\n'
        '\t\t\t\t\t"3763830"\n\t\t\t\t\t{\n\t\t\t\t\t\t"LastPlayed"\t\t"1796641605"\n\t\t\t\t\t\t"Playtime"\t\t"337"\n\t\t\t\t\t}\n'
        '\t\t\t\t\t"570940"\n\t\t\t\t\t{\n\t\t\t\t\t\t"LastPlayed"\t\t"1796000000"\n\t\t\t\t\t\t"Playtime"\t\t"1200"\n\t\t\t\t\t}\n'
        '\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n',
        encoding="utf-8",
    )
    times = steam_local_playtimes(roots=[tmp_path])
    assert times["3763830"] == (337, 1796641605)
    assert times["570940"] == (1200, 1796000000)

    dad = Game(
        id="steam-3763830",
        title="Dead as Disco Demo",
        system="PC",
        system_key="pc",
        source="steam",
        arguments=["-applaunch", "3763830"],
        playtime_seconds=60,
    )
    ds = Game(
        id="steam-570940",
        title="DARK SOULS: REMASTERED",
        system="PC",
        system_key="pc",
        source="steam",
        arguments=["-applaunch", "570940"],
        playtime_seconds=80000,  # already higher than Steam's 1200*60=72000
    )
    changed = sync_store_playtimes([dad, ds], steam_times=times, gog_times={})
    assert changed == 2  # dad updated playtime+last_played, ds updated last_played
    assert dad.playtime_seconds == 337 * 60
    assert dad.sessions >= 1
    assert ds.playtime_seconds == 80000
