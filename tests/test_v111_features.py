import zipfile

from PySide6.QtWidgets import QApplication

from umbral import save_backup
from umbral.models import Game
from umbral.store import Store
from umbral.ui import sfx
from umbral.ui.gamepad import GamepadWatcher
from umbral.ui.ost import OstPlayer
from umbral.ui.pages import StatsPage
from umbral.ui.shelf import ShelfCanvas


def test_game_v111_fields_roundtrip():
    game = Game(
        id="test-v111",
        title="Bloodborne",
        system="PlayStation 4",
        system_key="ps4",
        case_color="#1d4ed8",
        disc_label_path="C:/tmp/disc.png",
        stickers=["GOTY", "Favorito"],
        ost_path="C:/tmp/ost.mp3",
        save_dir="C:/tmp/saves",
    )
    restored = Game.from_dict(game.to_dict())
    assert restored.case_color == "#1d4ed8"
    assert restored.disc_label_path == "C:/tmp/disc.png"
    assert restored.stickers == ["GOTY", "Favorito"]
    assert restored.ost_path == "C:/tmp/ost.mp3"
    assert restored.save_dir == "C:/tmp/saves"


def test_save_backup_creates_zip_prunes_and_mirrors(tmp_path, monkeypatch):
    data_root = tmp_path / "data"
    cloud_root = tmp_path / "cloud"
    src_saves = tmp_path / "game_saves"
    src_saves.mkdir()
    (src_saves / "slot1.sav").write_bytes(b"SAVE_DATA_1234")
    monkeypatch.setattr(save_backup, "data_dir", lambda: data_root)

    game = Game(id="zelda-totk", title="Tears of the Kingdom", system="Switch", system_key="switch", save_dir=str(src_saves))
    archive = save_backup.backup_game_saves(game, cloud_dir=str(cloud_root), keep_last=2)
    assert archive is not None and archive.is_file()
    with zipfile.ZipFile(archive, "r") as zf:
        assert "slot1.sav" in zf.namelist()
    cloud_copies = list((cloud_root / "UmbralSaves" / "zelda-totk").glob("*.zip"))
    assert len(cloud_copies) == 1


def test_shelf_display_modes():
    _app = QApplication.instance() or QApplication([])
    canvas = ShelfCanvas()
    for mode in ("shelf", "showcase", "wall", "carousel"):
        canvas.set_display_mode(mode)
        assert canvas.display_mode() == mode
        geo = canvas._slot_geometry(0.0, 200.0, 180.0)
        assert geo is not None and "scale" in geo and "turn" in geo
    canvas.close()


def test_sfx_material_sounds_generated():
    for kind in ("open_steelbook", "open_cartridge", "disc_spin"):
        wav = sfx._build_sound(kind)
        assert wav.startswith(b"RIFF")
        assert len(wav) > 100


def test_gamepad_controller_style_and_ost_mute():
    _app = QApplication.instance() or QApplication([])
    gp = GamepadWatcher()
    gp._connected_name = "Mando de PS5 (DualSense)"
    assert gp.controller_style() == "playstation"
    gp._connected_name = "Mando de Xbox Series X|S"
    assert gp.controller_style() == "xbox"
    gp._connected_name = "Mando de Nintendo Switch Pro"
    assert gp.controller_style() == "nintendo"

    ost = OstPlayer()
    assert ost.is_muted is False
    assert ost.toggle_mute() is True
    assert ost.toggle_mute() is False


def test_stats_wrapped_refresh(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("UMBRAL_DATA_DIR", str(tmp_path))
    store = Store()
    store.games = [
        Game(id="g1", title="Elden Ring", system="PC", system_key="pc", playtime_seconds=7200, sessions=3, progress="finished"),
    ]
    page = StatsPage(store)
    from PySide6.QtWidgets import QLabel
    page.refresh()
    texts = [lbl.text() for lbl in page.wrapped_tiles[0].findChildren(QLabel)]
    assert "Elden Ring" in texts
    page.close()
