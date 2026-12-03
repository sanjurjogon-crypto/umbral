from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QLineEdit

from umbral import paths as paths_mod
from umbral.covers import _candidate_titles, _is_strict_title_match
from umbral.models import Game
from umbral.store import Store
from umbral.ui.backdrop_dialog import BackdropPickerDialog
from umbral.ui.dialogs import AddGameDialog
from umbral.ui.pages import SettingsPage
from umbral.ui.shelf import ShelfCanvas, _apply_frosted_floor
from umbral.ui.widgets import StartupOverlay


def _app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    inst = QApplication.instance()
    return inst if isinstance(inst, QApplication) else QApplication([])


def test_wheel_does_not_step_and_drag_pans_shelf() -> None:
    _app()
    canvas = ShelfCanvas()
    canvas.resize(1200, 720)
    games = [
        Game(id=f"g{i}", title=f"Game {i}", system="PC", system_key="pc")
        for i in range(4)
    ]
    canvas.set_games(games)
    assert canvas.index == 0

    wheel_down = QWheelEvent(
        QPointF(600, 360),
        QPointF(600, 360),
        QPoint(0, -120),
        QPoint(0, -120),
        Qt.NoButton,
        Qt.NoModifier,
        Qt.NoScrollPhase,
        False,
    )
    canvas.wheelEvent(wheel_down)
    assert canvas.index == 0

    # Left drag horizontally pans to next game without flipping
    press = QMouseEvent(
        QMouseEvent.MouseButtonPress,
        QPointF(600, 360),
        Qt.LeftButton,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(420, 360),
        Qt.LeftButton,
        Qt.LeftButton,
        Qt.NoModifier,
    )
    release = QMouseEvent(
        QMouseEvent.MouseButtonRelease,
        QPointF(420, 360),
        Qt.LeftButton,
        Qt.NoButton,
        Qt.NoModifier,
    )
    canvas.mousePressEvent(press)
    canvas.mouseMoveEvent(move)
    canvas.mouseReleaseEvent(release)
    assert canvas.index == 1
    assert canvas.is_flipped() is False
    canvas.deleteLater()


def test_right_drag_3d_inspect_and_context_suppression() -> None:
    _app()
    canvas = ShelfCanvas()
    canvas.resize(1200, 720)
    canvas.set_games([Game(id="g1", title="Zelda", system="N64", system_key="n64")])
    canvas.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_F, Qt.NoModifier))
    assert canvas.is_back_zoomed() is True
    assert canvas.is_flipped() is False

    r_press = QMouseEvent(
        QMouseEvent.MouseButtonPress,
        QPointF(600, 360),
        Qt.RightButton,
        Qt.RightButton,
        Qt.NoModifier,
    )
    r_move = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(640, 390),
        Qt.RightButton,
        Qt.RightButton,
        Qt.NoModifier,
    )
    r_rel = QMouseEvent(
        QMouseEvent.MouseButtonRelease,
        QPointF(640, 390),
        Qt.RightButton,
        Qt.NoButton,
        Qt.NoModifier,
    )
    canvas.mousePressEvent(r_press)
    canvas.mouseMoveEvent(r_move)
    assert canvas._inspect_yaw != 0.0
    assert canvas._inspect_pitch != 0.0
    canvas.mouseReleaseEvent(r_rel)
    assert canvas._suppress_context_menu is True
    canvas.deleteLater()


def test_frosted_floor_blur_multiplier() -> None:
    import numpy as np

    arr = np.zeros((100, 100, 3), dtype=np.float32)
    arr[60:, ::2, :] = 255.0
    out0 = _apply_frosted_floor(arr, floor_y=50.0, blur=0)
    out10 = _apply_frosted_floor(arr, floor_y=50.0, blur=10)
    assert not np.array_equal(out0[60:], out10[60:])


def test_strict_cover_matching_and_emulator_titles() -> None:
    assert _is_strict_title_match("Doom", "Doom") is True
    assert _is_strict_title_match("Doom", "Kingdom Hearts") is False
    assert _is_strict_title_match("60 Seconds! Reatomized", "60 Seconds! Reatomized") is True
    assert _is_strict_title_match("Mario", "Mario & Sonic at the Olympic Games") is False

    emu_game = Game(
        id="ps3-demon",
        title="Demon's Souls",
        system="PlayStation 3",
        system_key="ps3",
        executable="C:/Emulators/rpcs3.exe",
        rom_path="",
        emulator="RPCS3",
    )
    titles = _candidate_titles(emu_game)
    assert "rpcs3" not in [t.lower() for t in titles]
    assert "Demon's Souls" in titles


def test_dialogs_and_appearance_ui(monkeypatch, tmp_path: Path) -> None:
    app = _app()
    monkeypatch.setattr(paths_mod, "data_dir", lambda: tmp_path)
    monkeypatch.setattr("umbral.ui.backdrop_dialog.search_backdrops", lambda *a, **kw: [])
    store = Store()
    page = SettingsPage(store)
    page.set_section("appearance")
    page.refresh()
    assert "Color de acento" not in " ".join(
        lbl.text() for lbl in page.findChildren(type(page.body.itemAt(0).widget()))
    )
    page.deleteLater()

    dlg = AddGameDialog()
    collapsed_h = dlg.sizeHint().height()
    dlg.advanced_button.setChecked(True)
    expanded_h = dlg.height()
    dlg.advanced_button.setChecked(False)
    recollapsed_h = dlg.height()
    assert expanded_h > collapsed_h
    assert recollapsed_h <= collapsed_h + 20
    dlg.deleteLater()

    bp = BackdropPickerDialog(Game(id="g1", title="Portal", system="PC", system_key="pc"))
    assert bp.findChildren(QLineEdit) == []
    app.processEvents()
    bp.reject()
    bp.deleteLater()
    app.processEvents()


def test_data_dir_defaults_to_downloads_umbral(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("UMBRAL_DATA_DIR", raising=False)
    monkeypatch.setattr(paths_mod, "downloads_dir", lambda: tmp_path / "Downloads")
    monkeypatch.setattr(paths_mod, "_legacy_data_dir", lambda: tmp_path / "AppData" / "Umbral")
    monkeypatch.setattr(paths_mod, "_MIGRATED", False)
    result = paths_mod.data_dir()
    assert result == tmp_path / "Downloads" / "Umbral"
    assert result.is_dir()


def test_startup_overlay_no_crash_and_miter() -> None:
    from PySide6.QtWidgets import QWidget

    app = _app()
    host = QWidget()
    host.resize(800, 600)
    overlay = StartupOverlay(host)
    overlay._elapsed_ms = 1700
    overlay.repaint()
    app.processEvents()
    host.deleteLater()


def test_v866_home_library_synopsis_and_backdrop_fixes(monkeypatch, tmp_path: Path) -> None:
    from datetime import datetime, timedelta, timezone
    from umbral.backdrops import game_backdrop
    from umbral.synopsis import _looks_spanish
    from umbral.ui.pages import HomePage, LibraryPage, _added_within_days

    _app()
    monkeypatch.setattr(paths_mod, "data_dir", lambda: tmp_path)

    # 3-day recent filter
    recent_g = Game(
        id="r1",
        title="Recent",
        system="PC",
        system_key="pc",
        added_at=datetime.now(timezone.utc).isoformat(),
    )
    old_g = Game(
        id="r2",
        title="Old",
        system="PC",
        system_key="pc",
        added_at=(datetime.now(timezone.utc) - timedelta(days=5)).isoformat(),
    )
    assert _added_within_days(recent_g, 3) is True
    assert _added_within_days(old_g, 3) is False

    # English with accented loanword should not be treated as Spanish
    assert _looks_spanish("Catch Pokémon across the region in this classic RPG.") is False
    assert _looks_spanish("Un juego de rol clásico en el que exploras la región.") is True

    # Backdrop fallback across migrated data_dir
    bd_dir = tmp_path / "backdrops"
    bd_dir.mkdir(parents=True, exist_ok=True)
    bd_file = bd_dir / "hero.jpg"
    bd_file.write_bytes(b"\xff\xd8\xff\xe0" + b"\x00" * 400)
    g_bd = Game(
        id="gbd",
        title="Hero",
        system="PC",
        system_key="pc",
        backdrop="C:/old/AppData/Umbral/backdrops/hero.jpg",
    )
    assert game_backdrop(g_bd) == bd_file

    # HomePage includes featured in console lists, "Todos los juegos" at bottom, and Library empty filter clears canvas
    store = Store()
    store.games = [recent_g, old_g]
    home = HomePage(store)
    home.refresh()
    home.deleteLater()

    lib = LibraryPage(store)
    lib.resize(1200, 720)
    lib.refresh()
    assert len(lib.canvas.items) == 2
    lib.set_filter("n64")
    assert len(lib.canvas.items) == 0
    assert lib._empty.isHidden() is False
    lib.deleteLater()


def test_gamepad_identifies_ps3_ps4_ps5_xbox_switch() -> None:
    from umbral.ui.gamepad import identify_controller

    assert "PS3" in identify_controller(0x054C, 0x0268)
    assert "PS4" in identify_controller(0x054C, 0x05C4)
    assert "PS5" in identify_controller(0x054C, 0x0CE6)
    assert "Xbox" in identify_controller(0x045E, 0x0B12)
    assert "Switch" in identify_controller(0x057E, 0x2009)


def test_gamepad_navigation_zoom_inspect_and_synopsis_scroll() -> None:
    from umbral.ui.gamepad import GamepadWatcher
    from umbral.ui.shelf import ShelfCanvas

    _app()
    gp = GamepadWatcher()
    gp._device_name = "Mando de PS5 (DualSense)"
    assert gp.device_family() == "ps"
    gp._device_name = "Mando de Xbox Series X|S"
    assert gp.device_family() == "xbox"

    canvas = ShelfCanvas()
    canvas.resize(1200, 720)
    canvas.set_games([Game(id="g1", title="Zelda", system="N64", system_key="n64", description="A" * 400)])
    canvas.toggle_back_zoom()
    assert canvas.is_back_zoomed() is True
    canvas.inspect_by(12.0, -8.0)
    assert canvas._inspect_yaw == 12.0
    assert canvas._inspect_pitch == -8.0
    canvas.toggle_flip()
    assert canvas.is_flipped() is True
    assert canvas._inspect_yaw == 0.0
    canvas.deleteLater()


def test_gl_material_params_and_shelf_spotlight() -> None:
    from umbral.ui.gl_cases import material_params

    cb = material_params("cardboard")
    jc = material_params("jewel_clear")
    pl = material_params("plastic")
    assert cb[1] < pl[1] < jc[1]
    assert cb[0] < pl[0] < jc[0]

    _app()
    canvas = ShelfCanvas()
    canvas.resize(1200, 720)
    canvas.set_games([Game(id="g1", title="Zelda", system="N64", system_key="n64")])
    assert len(canvas._particles) == 24
    pix = canvas.grab()
    assert not pix.isNull()
    canvas.deleteLater()


def test_open_case_3d_media_and_shelf_toggle() -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QKeyEvent
    from umbral.ui.cases import CASE_PROFILES
    from umbral.ui.gl_cases import (
        _build_disc_mesh,
        _build_flat_quad,
        _build_simple_box,
        _procedural_interior_art,
        _procedural_tray_image,
    )
    from umbral.ui.media_templates import (
        build_cartridge_image,
        build_disc_image,
        media_kind_for_profile,
    )
    from umbral.ui.sfx import _build_sound
    from umbral.ui.shelf import ShelfCanvas

    assert media_kind_for_profile("ps2") == "disc"
    assert media_kind_for_profile("psp") == "umd"
    assert media_kind_for_profile("switch") == "cartridge"
    assert media_kind_for_profile("switch2") == "cartridge"
    assert media_kind_for_profile("3ds") == "cartridge"
    assert media_kind_for_profile("n64") == "cartridge"

    img = QImage(64, 64, QImage.Format_RGBA8888)
    img.fill(0xFF336699)
    for key, prof in CASE_PROFILES.items():
        kind = media_kind_for_profile(key)
        if kind == "cartridge":
            out = build_cartridge_image(img, prof, f"Test {key}")
        else:
            out = build_disc_image(img, prof, f"Test {key}")
        assert not out.isNull()

    ps2_prof = CASE_PROFILES["ps2"]
    interior = _procedural_interior_art(img, ps2_prof, "Shadow of the Colossus")
    tray = _procedural_tray_image(ps2_prof)
    assert not interior.isNull() and interior.pixelColor(10, 10).alpha() == 255
    assert not tray.isNull() and tray.pixelColor(10, 10).alpha() == 255

    assert _build_disc_mesh(0.35, 0.06, 0.01).shape[1] == 8
    assert _build_simple_box(0.4, 0.5, 0.02).shape == (36, 8)
    assert _build_flat_quad(0.5, 0.8, 0.0, facing=-1.0).shape == (6, 8)
    assert len(_build_sound("open_case")) > 44
    assert len(_build_sound("open_cardboard")) > 44

    _app()
    canvas = ShelfCanvas()
    canvas.resize(1200, 720)
    canvas.set_games([
        Game(id="g1", title="Shadow of the Colossus", system="PS2", system_key="ps2"),
        Game(id="g2", title="Ocarina of Time", system="N64", system_key="n64"),
    ])
    assert canvas.is_case_open() is False
    canvas.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_O, Qt.NoModifier))
    assert canvas.is_case_open() is True
    assert canvas.is_back_zoomed() is True
    canvas.set_back_zoom(False)
    assert canvas.is_case_open() is False

    from umbral.ui.gl_cases import _build_cartridge_side_walls, _build_disc_edge_mesh
    from umbral.ui.media_templates import (
        build_cartridge_back_image,
        build_disc_back_image,
        cartridge_box_layout,
        media_depth_for_profile,
    )

    assert media_depth_for_profile("ps2") < media_depth_for_profile("switch2") < media_depth_for_profile("3ds") < media_depth_for_profile("n64")
    sw_w, sw_h, _ = cartridge_box_layout("switch2", 0.62, 1.0)
    assert sw_h > sw_w * 1.35
    ds_w, ds_h, _ = cartridge_box_layout("3ds", 0.91, 1.0)
    assert abs(ds_h - ds_w) < 0.03
    assert _build_disc_edge_mesh(0.35, 0.06, 0.005, -0.005).shape[1] == 8
    assert _build_cartridge_side_walls(0.3, 0.3, 0.015, -0.015, "3ds_tab").shape[1] == 8

    ps1_back = build_disc_back_image(CASE_PROFILES["ps1"])
    ps3_back = build_disc_back_image(CASE_PROFILES["ps3"])
    assert not ps1_back.isNull() and not ps3_back.isNull()
    assert ps1_back.pixelColor(128, 45).lightness() < 40
    assert not build_cartridge_back_image(CASE_PROFILES["3ds"]).isNull()
    assert not build_cartridge_back_image(CASE_PROFILES["amiga"]).isNull()
    assert _build_disc_mesh(0.35, 0.06, 0.0, facing=-1.0).shape[1] == 8
    assert len(_build_sound("eject_media")) > 44
    assert len(_build_sound("insert_media")) > 44

    canvas.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_E, Qt.NoModifier))
    assert canvas.is_media_pulled() is True
    assert canvas.is_case_open() is True
    canvas.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    assert canvas.is_media_pulled() is False
    assert canvas.is_case_open() is True
    canvas.keyPressEvent(QKeyEvent(QKeyEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
    assert canvas.is_case_open() is False
    canvas.deleteLater()


def test_home_summary_bar_surprise_me_and_view_in_3d() -> None:
    from umbral.ui.pages import HomePage
    from umbral.ui.shelf import ShelfCanvas

    _app()
    store = Store()
    g1 = Game(id="g1", title="Done Game", system="PS2", system_key="ps2", progress="finished", playtime_seconds=7200, last_played="2026-12-01T10:00:00")
    g2 = Game(id="g2", title="Backlog Gem", system="Switch", system_key="switch", favorite=True)
    store.games = [g1, g2]

    home = HomePage(store)
    home.refresh()
    txt = home._summary_label.text()
    assert "2 juegos" in txt
    assert "2.0 h jugadas" in txt
    assert "1 terminados" in txt
    assert "1 favoritos" in txt

    chosen = home.surprise_me()
    assert chosen is not None and chosen.id == "g2"

    seen: list[str] = []
    home.shelf_requested.connect(lambda g: seen.append(g.id))
    home._open_hero_in_shelf()
    assert seen == ["g2"]

    canvas = ShelfCanvas()
    canvas.set_games([g1, g2])
    assert canvas.select_game_by_id("g2") is True
    assert canvas.current_game() is not None and canvas.current_game().id == "g2"
    assert canvas.select_game_by_id("missing") is False

    home.deleteLater()
    canvas.deleteLater()


def test_v878_ux_controls_plain_home_and_fullscreen_sidebar() -> None:
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from umbral.ui.main_window import MainWindow
    from umbral.ui.pages import HomePage
    from umbral.ui.shelf import ShelfCanvas
    from umbral.ui.widgets import GameCard

    _app()
    store = Store()
    g1 = Game(id="g1", title="Super Mario 3D Land", system="Nintendo 3DS", system_key="3ds")
    store.games = [g1]

    home = HomePage(store)
    home.refresh()
    cards = home.findChildren(GameCard)
    assert cards and cards[0].cover._plain_cover is True
    home.deleteLater()

    canvas = ShelfCanvas()
    canvas.resize(1200, 720)
    canvas.set_games([g1])
    launched: list[str] = []
    canvas.activated.connect(lambda g: launched.append(g.id))

    # Hover must not tilt
    mv = QMouseEvent(QMouseEvent.MouseMove, QPointF(620, 360), Qt.NoButton, Qt.NoButton, Qt.NoModifier)
    canvas.mouseMoveEvent(mv)
    assert canvas._tilt_x == 0.0 and canvas._tilt_y == 0.0

    # Left click on selected closed case launches game
    pr = QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(600, 360), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    rl = QMouseEvent(QMouseEvent.MouseButtonRelease, QPointF(600, 360), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
    canvas.mousePressEvent(pr)
    canvas.mouseReleaseEvent(rl)
    assert launched == ["g1"]

    # Open case keeps media seated until left click on right/media half
    canvas.set_case_open(True)
    assert canvas.is_media_pulled() is False
    pr2 = QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(660, 360), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
    rl2 = QMouseEvent(QMouseEvent.MouseButtonRelease, QPointF(660, 360), Qt.LeftButton, Qt.NoButton, Qt.NoModifier)
    canvas.mousePressEvent(pr2)
    canvas.mouseReleaseEvent(rl2)
    assert canvas.is_media_pulled() is True
    canvas.deleteLater()

    win = MainWindow()
    win.toggle_fullscreen_mode()
    assert win._fullscreen_mode is True
    assert win.sidebar.isVisibleTo(win) is True or win._sidebar_width > 0
    win.toggle_fullscreen_mode()
    assert win._fullscreen_mode is False
    assert win.isMinimized() is False
    win.close()
    win.deleteLater()


def test_strict_routes_emulator_compatibility_and_standalone_exe(
    monkeypatch, tmp_path: Path
) -> None:
    from umbral.models import Game
    from umbral.profiles import EMULATOR_COMPATIBLE_EXTENSIONS
    from umbral.relink import is_installed
    from umbral.rom_rules import is_compatible_rom
    from umbral.standalone import discover_standalone_games
    import umbral.stores as stores

    # 1. Compatibility memory exists for emulators; Fritchii only accepts .nup (Ocarina of Time)
    assert ".cci" in EMULATOR_COMPATIBLE_EXTENSIONS["azahar"]
    assert EMULATOR_COMPATIBLE_EXTENSIONS["fritchii"] == (".nup",)
    assert ".iso" in EMULATOR_COMPATIBLE_EXTENSIONS["rpcs3"]
    assert ".rvz" in EMULATOR_COMPATIBLE_EXTENSIONS["dolphin"]

    # 2. Empty Steam folder (e.g. leftover Hades folder) is never eligible
    steam_root = tmp_path / "Steam"
    (steam_root / "steamapps" / "common" / "Hades").mkdir(parents=True)
    (steam_root / "steam.exe").write_bytes(b"MZ")
    (steam_root / "steamapps" / "appmanifest_1145360.acf").write_text(
        '"AppState"\n{\n\t"appid"\t\t"1145360"\n\t"name"\t\t"Hades"\n\t"installdir"\t\t"Hades"\n}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(stores, "steam_roots", lambda: [steam_root])
    assert stores.steam_games() == []

    ghost_hades = Game(
        id="pc-steam-1145360",
        title="Hades",
        system="Steam",
        system_key="steam",
        executable=str(steam_root / "steam.exe"),
        working_dir=str(steam_root / "steamapps" / "common" / "Hades"),
        source="steam",
    )
    assert is_installed(ghost_hades) is False

    # 3. Emulated game requires valid emulator + compatible game file
    azahar = tmp_path / "azahar.exe"
    azahar.write_bytes(b"MZ")
    rom_3ds = tmp_path / "zelda.cci"
    rom_3ds.write_bytes(b"\x00" * 64)
    rom_switch = tmp_path / "hollow.nsp"
    rom_switch.write_bytes(b"\x00" * 64)

    assert is_compatible_rom(rom_3ds, EMULATOR_COMPATIBLE_EXTENSIONS["azahar"], "3ds") is True
    assert is_compatible_rom(rom_switch, EMULATOR_COMPATIBLE_EXTENSIONS["azahar"], "3ds") is False

    valid_3ds = Game(
        id="3ds-zelda",
        title="Zelda",
        system="3DS",
        system_key="3ds",
        executable=str(azahar),
        rom_path=str(rom_3ds),
        emulator="Azahar",
        source="auto",
    )
    assert is_installed(valid_3ds) is True

    incompat_3ds = Game(
        id="3ds-bad",
        title="Hollow",
        system="3DS",
        system_key="3ds",
        executable=str(azahar),
        rom_path=str(rom_switch),
        emulator="Azahar",
        source="auto",
    )
    assert is_installed(incompat_3ds) is False

    missing_emu = Game(
        id="3ds-noemu",
        title="Zelda",
        system="3DS",
        system_key="3ds",
        executable=str(tmp_path / "missing_azahar.exe"),
        rom_path=str(rom_3ds),
        emulator="Azahar",
        source="auto",
    )
    assert is_installed(missing_emu) is False

    # 4. Standalone .exe game detection finds Unreal games and skips utilities
    games_dir = tmp_path / "Videojuegos"
    routine_dir = games_dir / "Routine-SteamRIP.com" / "Routine"
    (routine_dir / "Engine").mkdir(parents=True)
    (routine_dir / "Routine" / "Binaries" / "Win64").mkdir(parents=True)
    routine_exe = routine_dir / "Routine" / "Binaries" / "Win64" / "Routine-Win64-Shipping.exe"
    routine_exe.write_bytes(b"MZ" + b"\x00" * 300_000)

    util_dir = games_dir / "7-Zip"
    util_dir.mkdir(parents=True)
    (util_dir / "7zG.exe").write_bytes(b"MZ" + b"\x00" * 300_000)

    aw_dir = games_dir / "AlternateWatch_5_1" / "AlternateWatch_5_1" / "Windows"
    (aw_dir / "Engine").mkdir(parents=True)
    (aw_dir / "AlternateWatch" / "Binaries" / "Win64").mkdir(parents=True)
    (aw_dir / "AlternateWatch" / "Binaries" / "Win64" / "AlternateWatch-Win64-Shipping.exe").write_bytes(
        b"MZ" + b"\x00" * 300_000
    )

    found = discover_standalone_games(roots_override=[games_dir], include_steam=False)
    titles = [c.title for c in found]
    assert "Routine" in titles
    assert "AlternateWatch" in titles
    assert "7zG" not in titles

    # 5. Fritchii only matches Ocarina of Time (.nup), never Hollow Knight (.nsp)
    from umbral.detect import _profile_for_rom
    from umbral.profiles import PROFILE_BY_KEY
    fritchii = PROFILE_BY_KEY["fritchii"]
    assert _profile_for_rom(tmp_path / "Hollow Knight [0100633007D48000][v0].nsp", [fritchii]) is None
    assert _profile_for_rom(tmp_path / "The Legend of Zelda Ocarina of Time.nup", [fritchii]) == fritchii

    # 6. Playtime and custom backdrops persist in version-independent data_dir and restore on merge
    data_root = tmp_path / "UmbralData"
    monkeypatch.setenv("UMBRAL_DATA_DIR", str(data_root))
    from umbral.paths import backdrops_dir
    from umbral.store import Store

    bd = backdrops_dir() / "custom-bg.jpg"
    bd.write_bytes(b"JPG")
    st1 = Store()
    g_orig = Game(
        id="pc-routine",
        title="Routine",
        system="PC",
        system_key="pc",
        executable=str(routine_exe),
        playtime_seconds=3600,
        sessions=4,
        last_played="2026-12-02T20:00:00",
        backdrop=str(bd),
        source="standalone",
    )
    st1.upsert(g_orig)
    st1.save_library()

    # Simulate new Umbral version with fresh library.json but same version-independent data_dir
    (data_root / "library.json").unlink()
    st2 = Store()
    g_fresh = Game(
        id="pc-routine",
        title="Routine",
        system="PC",
        system_key="pc",
        executable=str(routine_exe),
        source="standalone",
    )
    st2.merge_detected([g_fresh])
    assert st2.games[0].playtime_seconds == 3600
    assert st2.games[0].sessions == 4
    assert st2.games[0].backdrop == str(bd)

    # 7. Title-based fallback restores playtime/backdrop even if game.id changed, plus full ZIP export/import
    st2.games.clear()
    g_renamed_id = Game(
        id="pc-routine-new-id",
        title="Routine",
        system="PC",
        system_key="pc",
        executable=str(routine_exe),
        source="standalone",
    )
    st2.merge_detected([g_renamed_id])
    matched = st2.get("pc-routine-new-id")
    assert matched is not None
    assert matched.playtime_seconds == 3600
    assert matched.backdrop == str(bd)

    zip_path = tmp_path / "full-backup.zip"
    st2.export_full_zip(zip_path)
    assert zip_path.is_file()

    # 8. Versioning v.102 > 8.80.0 and Steam StateFlags validation
    from umbral import __version__, format_version
    from umbral.updater import is_newer, parse_version

    assert __version__ == "v.103"
    assert format_version(__version__) == "v.103"
    assert parse_version("v.103") == (103,)
    assert is_newer("v.103", "8.80.0") is True

    steam_dir2 = tmp_path / "SteamFlags"
    (steam_dir2 / "steamapps" / "common" / "Unfinished").mkdir(parents=True)
    (steam_dir2 / "steamapps" / "common" / "Unfinished" / "game.exe").write_bytes(b"MZ")
    (steam_dir2 / "steam.exe").write_bytes(b"MZ")
    (steam_dir2 / "steamapps" / "appmanifest_999.acf").write_text(
        '"AppState"\n{\n\t"appid"\t\t"999"\n\t"name"\t\t"Unfinished"\n\t"installdir"\t\t"Unfinished"\n\t"StateFlags"\t\t"2"\n}\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(stores, "steam_roots", lambda: [steam_dir2])
    assert stores.steam_games() == []



