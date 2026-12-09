from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QAction, QActionGroup, QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QGridLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from .. import __version__
from ..consoles import SYSTEM_LABELS
from ..launcher import validate
from ..models import Emulator, Game
from ..paths import executable_file_filter
from ..profiles import EmulatorProfile, PROFILE_BY_KEY, all_profiles
from ..store import Store, format_seconds
from ..stores import store_statuses
from ..updater import UpdateInfo, relative_time
from .shelf import ShelfCanvas, emulator_badge_pixmap
from .style import active as active_style
from .widgets import (
    CardRow,
    EmptyState,
    FlowLayout,
    GameCard,
    HealthRow,
    HeroBanner,
    SectionHeader,
    StatTile,
    UmbralButton,
    apply_download_progress,
)

SORT_OPTIONS = [
    ("title", "Alfabético"),
    ("played", "Última vez jugado"),
    ("hours", "Más horas jugadas"),
    ("sessions", "Más sesiones"),
    ("added", "Añadido recientemente"),
    ("year", "Año"),
]

STATE_OPTIONS = [
    ("", "Todos"),
    ("unplayed", "Sin jugar"),
    ("playing", "En curso"),
    ("finished", "Terminados"),
]

HOME_SHELVES = [
    ("En curso", "playing"),
    ("Sin jugar", "unplayed"),
    ("Terminados", "finished"),
]


def shelf_games(games: list[Game], state_key: str, limit: int = 8) -> list[Game]:
    selected = [game for game in games if game.state == state_key]
    if state_key == "unplayed":
        selected.sort(key=lambda game: game.added_at, reverse=True)
    elif state_key == "finished":
        selected.sort(
            key=lambda game: (game.last_played, game.playtime_seconds),
            reverse=True,
        )
    else:
        selected.sort(
            key=lambda game: (game.playtime_seconds, game.last_played),
            reverse=True,
        )
    return selected[:limit]

SORT_DEFAULT_ASC = {
    "title": True,
    "played": False,
    "hours": False,
    "sessions": False,
    "added": False,
    "year": False,
}


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
            continue
        child = item.layout()
        if child is not None:
            clear_layout(child)
            child.deleteLater()


def _scroll_page() -> tuple[QScrollArea, QWidget, QVBoxLayout]:
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    content = QWidget()
    body = QVBoxLayout(content)
    body.setContentsMargins(32, 24, 32, 32)
    body.setSpacing(24)
    scroll.setWidget(content)
    return scroll, content, body


def _added_within_days(game: Game, days: int = 3) -> bool:
    raw = (game.added_at or "").strip()
    if not raw:
        return False
    from datetime import datetime, timedelta, timezone

    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return dt >= cutoff


class HomePage(QWidget):
    play_requested = Signal(object)
    details_requested = Signal(object)
    shelf_requested = Signal(object)
    context_requested = Signal(object, object)
    add_requested = Signal()
    backdrop_change_requested = Signal(object)
    ost_mute_toggled = Signal()
    selection_changed = Signal(object)
    delete_many_requested = Signal(list)

    def __init__(self, store: Store, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.store = store
        self._filter = ""
        self._selected_ids: set[str] = set()
        self._hero_game: Optional[Game] = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        scroll, _content, self.body = _scroll_page()
        outer.addWidget(scroll)

        self._batch_bar = QFrame()
        self._batch_bar.setObjectName("card")
        batch_row = QHBoxLayout(self._batch_bar)
        batch_row.setContentsMargins(14, 10, 14, 10)
        batch_row.setSpacing(10)
        self._batch_label = QLabel("")
        self._batch_label.setObjectName("muted")
        batch_row.addWidget(self._batch_label)
        batch_row.addStretch(1)
        clear_sel = QPushButton("Limpiar selección")
        clear_sel.setObjectName("ghost")
        clear_sel.setCursor(Qt.PointingHandCursor)
        clear_sel.clicked.connect(self._clear_selection)
        batch_row.addWidget(clear_sel)
        del_sel = QPushButton("Eliminar seleccionados")
        del_sel.setObjectName("primary")
        del_sel.setCursor(Qt.PointingHandCursor)
        del_sel.clicked.connect(self._delete_selected)
        batch_row.addWidget(del_sel)
        self._batch_bar.hide()
        self.body.addWidget(self._batch_bar)

        self.hero = HeroBanner()
        self.hero.play_requested.connect(self.play_requested)
        self.hero.details_requested.connect(self.details_requested)
        self.body.addWidget(self.hero)

        self._summary_bar = QFrame()
        self._summary_bar.setObjectName("card")
        summary_row = QHBoxLayout(self._summary_bar)
        summary_row.setContentsMargins(16, 10, 16, 10)
        summary_row.setSpacing(14)
        self._summary_label = QLabel("")
        self._summary_label.setObjectName("muted")
        self._summary_label.setWordWrap(True)
        summary_row.addWidget(self._summary_label, 1)
        self.view_3d_button = UmbralButton("Ver en 3D", icon_name="flip", icon_size=14)
        self.view_3d_button.setObjectName("ghost")
        self.view_3d_button.setCursor(Qt.PointingHandCursor)
        self.view_3d_button.setToolTip("Abrir este juego en la Estantería 3D")
        self.view_3d_button.refresh_icon()
        self.view_3d_button.clicked.connect(self._open_hero_in_shelf)
        summary_row.addWidget(self.view_3d_button)
        self.surprise_button = UmbralButton("Sorpréndeme", icon_name="play", icon_size=14)
        self.surprise_button.setObjectName("primary")
        self.surprise_button.setCursor(Qt.PointingHandCursor)
        self.surprise_button.setToolTip("Elegir un juego al azar (prioriza Sin jugar y En curso)")
        self.surprise_button.refresh_icon()
        self.surprise_button.clicked.connect(self.surprise_me)
        summary_row.addWidget(self.surprise_button)
        self._summary_bar.hide()
        self.body.addWidget(self._summary_bar)

        self.rows = QVBoxLayout()
        self.rows.setSpacing(22)
        self.body.addLayout(self.rows)
        self.body.addStretch(1)

    def _sync_batch_bar(self) -> None:
        valid_ids = {game.id for game in self.store.games}
        self._selected_ids &= valid_ids
        count = len(self._selected_ids)
        self._batch_bar.setVisible(count > 0)
        if count > 0:
            self._batch_label.setText(
                f"{count} juego seleccionado" if count == 1 else f"{count} juegos seleccionados"
            )

    def _on_selection_toggled(self, game: Game, checked: bool) -> None:
        if checked:
            self._selected_ids.add(game.id)
        else:
            self._selected_ids.discard(game.id)
        from .widgets import GameCard

        for card in self.findChildren(GameCard):
            if card.game.id == game.id and hasattr(card, "select_check"):
                card.select_check.blockSignals(True)
                card.select_check.setChecked(checked)
                card.select_check.setVisible(checked or bool(card.property("hovered")))
                card.select_check.blockSignals(False)
        self._sync_batch_bar()

    def _clear_selection(self) -> None:
        self._selected_ids.clear()
        self.refresh()

    def _delete_selected(self) -> None:
        selected = [game for game in self.store.games if game.id in self._selected_ids]
        if selected:
            self.delete_many_requested.emit(selected)

    def refresh(self) -> None:
        clear_layout(self.rows)
        self._sync_batch_bar()
        games = self.store.games
        if self._filter:
            games = [game for game in games if game.system_key == self._filter]
        featured = self._featured(games)
        self._hero_game = featured
        self.hero.set_game(featured)
        self._update_summary_bar(games)

        # Keep featured game in all listed rows so console submenus and shelves stay complete
        recent = sorted(
            (game for game in games if game.last_played),
            key=lambda game: game.last_played,
            reverse=True,
        )[:8]
        if recent:
            self._add_row("Recientes", recent)
        for label, state_key in HOME_SHELVES:
            shelf = shelf_games(games, state_key)
            if shelf:
                self._add_row(label, shelf)
        favorites = [game for game in games if game.favorite][:8]
        if favorites:
            self._add_row("Favoritos", favorites)
        for col_name, _count in self.store.collections():
            col_games = [game for game in games if col_name in game.collections][:8]
            if col_games:
                self._add_row(col_name, col_games)
        added = sorted(
            (game for game in games if _added_within_days(game, 3)),
            key=lambda game: game.added_at,
            reverse=True,
        )[:8]
        if added:
            self._add_row("Añadidos recientes", added)
        if not self._filter and games:
            self._add_row(
                "Todos los juegos",
                sorted(games, key=lambda game: game.title.lower()),
            )

        if not games:
            if self._filter:
                label = SYSTEM_LABELS.get(self._filter, self._filter)
                empty = EmptyState(
                    f"No hay juegos de {label}",
                    "Prueba con otro sistema desde la barra lateral.",
                )
                self.rows.addWidget(empty)
            else:
                empty = EmptyState(
                    "Aún no hay juegos",
                    "Umbral puede detectar tus emuladores y ports, o puedes añadir un juego a mano.",
                    "Añadir juego",
                )
                empty.action.connect(self.add_requested)
                self.rows.addWidget(empty)

    def set_filter(self, key: str) -> None:
        self._filter = key
        self.refresh()

    def current_filter(self) -> str:
        return self._filter

    def _update_summary_bar(self, games: list[Game]) -> None:
        if not games:
            self._summary_bar.hide()
            return
        total = len(games)
        hours = sum(max(0, int(g.playtime_seconds)) for g in games) / 3600.0
        sessions = sum(max(0, int(g.sessions)) for g in games)
        playing = sum(1 for g in games if g.state == "playing")
        completed = sum(1 for g in games if g.state == "finished")
        favs = sum(1 for g in games if g.favorite)
        hours_txt = f"{hours:.1f} h" if hours >= 0.1 else "0 h"
        self._summary_label.setText(
            f"{total} juegos  ·  {hours_txt} jugadas ({sessions} sesiones)  ·  "
            f"{playing} en curso  ·  {completed} terminados  ·  {favs} favoritos"
        )
        self.view_3d_button.setEnabled(self._hero_game is not None)
        self.surprise_button.setEnabled(total > 0)
        self._summary_bar.show()

    def _open_hero_in_shelf(self) -> None:
        if self._hero_game is not None:
            self.shelf_requested.emit(self._hero_game)

    def surprise_me(self) -> Optional[Game]:
        import random

        games = self.store.games
        if self._filter:
            games = [game for game in games if game.system_key == self._filter]
        if not games:
            return None
        current_id = self._hero_game.id if self._hero_game is not None else ""
        pool = [g for g in games if g.state in ("unplayed", "playing") and g.id != current_id]
        if not pool:
            pool = [g for g in games if g.id != current_id] or list(games)
        chosen = random.choice(pool)
        self._hero_game = chosen
        self.hero.set_game(chosen)
        self.view_3d_button.setEnabled(True)
        from .sfx import play_ui_sound

        play_ui_sound("step")
        return chosen

    def _featured(self, games: list[Game]) -> Optional[Game]:
        if not games:
            return None
        played = [game for game in games if game.last_played]
        if played:
            return max(played, key=lambda game: game.last_played)
        favorites = [game for game in games if game.favorite]
        if favorites:
            return favorites[0]
        return games[0]

    def _add_row(self, title: str, games: list[Game]) -> None:
        row = CardRow(title, games, selected_ids=self._selected_ids, plain_cover=True)
        row.play_requested.connect(self.play_requested)
        row.details_requested.connect(self.details_requested)
        row.context_requested.connect(self.context_requested)
        row.selection_toggled.connect(self._on_selection_toggled)
        self.rows.addWidget(row)


def _is_demo_game(game: Game) -> bool:
    return bool(re.search(r"\b(demo|playtest|play\s+test)\b", game.title or "", re.I))


class LibraryPage(QWidget):
    play_requested = Signal(object)
    details_requested = Signal(object)
    context_requested = Signal(object, object)
    add_requested = Signal()
    backdrop_change_requested = Signal(object)
    ost_mute_toggled = Signal()
    selection_changed = Signal(object)

    def __init__(self, store: Store, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.store = store
        self._filter = ""
        self._query = ""
        self._favorites_only = False
        self._favorites_filter = ""
        self._state_filter = ""
        self._collection_filter = ""
        self._tag_filter = ""
        self._genre_filter = ""
        self._inset_left = 0
        self._inset_top = 0
        self._hide_demos = bool(store.settings.get("hide_demos", False))
        self._view_mode = str(store.settings.get("library_view", "shelf"))
        if self._view_mode not in {"shelf", "grid"}:
            self._view_mode = "shelf"
        self._sort_key = str(store.settings.get("sort_key", "title"))
        self._sort_asc = bool(store.settings.get("sort_asc", True))
        if self._sort_key not in SORT_DEFAULT_ASC:
            self._sort_key = "title"

        header = QWidget(self)
        header.setObjectName("shelfHeader")
        self.header = header
        header_body = QVBoxLayout(header)
        header_body.setContentsMargins(32, 6, 32, 4)
        header_body.setSpacing(6)

        top_row = QHBoxLayout()
        top_row.setSpacing(10)

        self.title_box_frame = QFrame()
        self.title_box_frame.setObjectName("shelfTitleBox")
        title_box = QVBoxLayout(self.title_box_frame)
        title_box.setContentsMargins(14, 6, 14, 6)
        title_box.setSpacing(2)
        self.title_label = QLabel("Biblioteca")
        self.title_label.setObjectName("shelfWord")
        self.count_label = QLabel("")
        self.count_label.setObjectName("shelfCount")
        title_box.addWidget(self.title_label)
        title_box.addWidget(self.count_label)
        top_row.addWidget(self.title_box_frame)
        top_row.addStretch(1)

        self.state_pills_bar = QFrame()
        self.state_pills_bar.setObjectName("statePillsBar")
        self.state_pills_bar.setStyleSheet(
            "#statePillsBar { background: rgba(12, 15, 22, 165); "
            "border: 1px solid rgba(255, 255, 255, 22); border-radius: 10px; }"
            "#statePillsBar QPushButton { background: transparent; border: none; color: rgba(203, 213, 225, 190); "
            "padding: 4px 10px; border-radius: 7px; font-size: 11px; font-weight: 600; }"
            "#statePillsBar QPushButton:hover { background: rgba(255, 255, 255, 24); color: #ffffff; }"
            "#statePillsBar QPushButton[active='true'] { background: rgba(245, 158, 11, 55); color: #fde68a; }"
        )
        pills_row = QHBoxLayout(self.state_pills_bar)
        pills_row.setContentsMargins(4, 3, 4, 3)
        pills_row.setSpacing(2)
        self._state_pill_buttons: dict[str, QPushButton] = {}
        for key, label in (("", "Todos"), ("playing", "En curso"), ("unplayed", "Sin jugar"), ("finished", "Terminados")):
            btn = QPushButton(label)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.clicked.connect(lambda _checked=False, s=key: self._set_state_filter(s))
            pills_row.addWidget(btn)
            self._state_pill_buttons[key] = btn
        top_row.addWidget(self.state_pills_bar, 0, Qt.AlignVCenter)

        self.display_mode_combo = QComboBox()
        self.display_mode_combo.setFocusPolicy(Qt.NoFocus)
        for dm_key, dm_label in (
            ("shelf", "Estantería"),
            ("showcase", "Vitrina"),
            ("wall", "Muro 3D"),
            ("carousel", "Carrusel"),
        ):
            self.display_mode_combo.addItem(dm_label, dm_key)
        saved_dm = str(store.settings.get("display_mode", "shelf"))
        dm_idx = self.display_mode_combo.findData(saved_dm)
        self.display_mode_combo.setCurrentIndex(dm_idx if dm_idx >= 0 else 0)
        self.display_mode_combo.currentIndexChanged.connect(self._on_display_mode_changed)
        top_row.addWidget(self.display_mode_combo, 0, Qt.AlignVCenter)

        self.ost_mute_btn = QPushButton("🔊 OST")
        self.ost_mute_btn.setObjectName("ghost")
        self.ost_mute_btn.setCursor(Qt.PointingHandCursor)
        self.ost_mute_btn.setFocusPolicy(Qt.NoFocus)
        self.ost_mute_btn.setToolTip("Silenciar / activar música OST")
        self.ost_mute_btn.clicked.connect(self._toggle_ost_mute)
        top_row.addWidget(self.ost_mute_btn, 0, Qt.AlignVCenter)

        self.filters_button = UmbralButton("Filtros  ▾", icon_name="filter", icon_size=14)
        self.filters_button.setObjectName("filterBtn")
        self.filters_button.setCursor(Qt.PointingHandCursor)
        self.filters_button.setFocusPolicy(Qt.NoFocus)
        self.filters_button.refresh_icon()
        self._filters_menu = self._build_filters_menu()
        self.filters_button.setMenu(self._filters_menu)
        top_row.addWidget(self.filters_button, 0, Qt.AlignVCenter)
        header_body.addLayout(top_row)
        self._sync_filters_ui()

        self.canvas = ShelfCanvas(self)
        self.canvas.set_display_mode(str(store.settings.get("display_mode", "shelf")))
        self.canvas.set_halo_enabled(bool(store.settings.get("shelf_halo", True)))
        self.canvas.activated.connect(self.play_requested)
        self.canvas.details_requested.connect(self.details_requested)
        self.canvas.context_requested.connect(self.context_requested)
        self.canvas.selection_changed.connect(self._on_selection)
        self.canvas.selection_changed.connect(self.selection_changed)
        self.canvas.flipped_changed.connect(self._on_flipped_changed)
        self.canvas.back_zoom_changed.connect(self._on_back_zoom_changed)
        self.canvas.case_open_changed.connect(self._on_case_open_changed)
        self.canvas.media_pulled_changed.connect(self._on_media_pulled_changed)

        self.grid_scroll = QScrollArea(self)
        self.grid_scroll.setWidgetResizable(True)
        self.grid_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_scroll.setFrameShape(QFrame.NoFrame)
        grid_content = QWidget()
        grid_outer = QVBoxLayout(grid_content)
        grid_outer.setContentsMargins(38, 12, 38, 32)
        grid_outer.setSpacing(0)
        grid_wrap = QWidget()
        self.grid_layout = FlowLayout(grid_wrap, margin=0, h_spacing=18, v_spacing=22)
        grid_outer.addWidget(grid_wrap)
        grid_outer.addStretch(1)
        self.grid_scroll.setWidget(grid_content)
        self.grid_scroll.hide()

        self.info = QWidget(self)
        self.info.setObjectName("shelfInfo")
        info_body = QVBoxLayout(self.info)
        info_body.setContentsMargins(38, 8, 38, 8)
        info_body.setSpacing(4)
        self.info_title_row = QHBoxLayout()
        self.info_title_row.setContentsMargins(0, 0, 0, 0)
        self.info_title_row.setSpacing(10)
        self.info_emu_icon = QLabel("")
        self.info_emu_icon.setObjectName("shelfEmuIcon")
        self.info_emu_icon.setFixedSize(26, 26)
        self.info_emu_icon.setAlignment(Qt.AlignCenter)
        self.info_emu_icon.hide()
        self.info_title = QLabel("")
        self.info_title.setObjectName("shelfTitle")
        self.info_title.setAlignment(Qt.AlignCenter)
        self.info_title.setWordWrap(True)
        self.info_title.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.info_title_row.addStretch(1)
        self.info_title_row.addWidget(self.info_emu_icon, 0, Qt.AlignVCenter)
        self.info_title_row.addWidget(self.info_title, 0, Qt.AlignVCenter)
        self.info_title_row.addStretch(1)
        self.info_meta = QLabel("")
        self.info_meta.setObjectName("shelfMeta")
        self.info_meta.setAlignment(Qt.AlignCenter)
        self.info_meta.setWordWrap(True)
        self.info_meta.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.info_actions = QHBoxLayout()
        self.info_actions.setSpacing(10)
        self.info_actions.setAlignment(Qt.AlignHCenter)
        self.play_button = UmbralButton("Jugar ahora", icon_name="play", icon_size=14)
        self.play_button.setObjectName("primary")
        self.play_button.setFocusPolicy(Qt.NoFocus)
        self.play_button.setCursor(Qt.PointingHandCursor)
        self.play_button.refresh_icon()
        self.play_button.clicked.connect(self._play_current)
        self.info_actions.addWidget(self.play_button)
        self.flip_button = UmbralButton("Girar caja", icon_name="flip", icon_size=14)
        self.flip_button.setObjectName("ghost")
        self.flip_button.setFocusPolicy(Qt.NoFocus)
        self.flip_button.setCursor(Qt.PointingHandCursor)
        self.flip_button.setToolTip("Ver contracaratula (tecla G)")
        self.flip_button.refresh_icon()
        self.flip_button.clicked.connect(self.canvas.toggle_flip)
        self.info_actions.addWidget(self.flip_button)
        self.open_case_button = UmbralButton("Abrir caja", icon_name="book", icon_size=14)
        self.open_case_button.setObjectName("ghost")
        self.open_case_button.setFocusPolicy(Qt.NoFocus)
        self.open_case_button.setCursor(Qt.PointingHandCursor)
        self.open_case_button.setToolTip("Abrir caja para ver el disco o cartucho interior (tecla O)")
        self.open_case_button.refresh_icon()
        self.open_case_button.clicked.connect(self.canvas.toggle_case_open)
        self.open_case_button.hide()
        self.info_actions.addWidget(self.open_case_button)
        self.eject_media_button = UmbralButton("Sacar disco/cartucho", icon_name="flip", icon_size=14)
        self.eject_media_button.setObjectName("ghost")
        self.eject_media_button.setFocusPolicy(Qt.NoFocus)
        self.eject_media_button.setCursor(Qt.PointingHandCursor)
        self.eject_media_button.setToolTip("Sacar o guardar disco/cartucho para verlo en 360° (tecla E o clic)")
        self.eject_media_button.refresh_icon()
        self.eject_media_button.clicked.connect(self.canvas.toggle_media_pulled)
        self.eject_media_button.hide()
        self.info_actions.addWidget(self.eject_media_button)
        self.fav_button = UmbralButton("☆ Favorito")
        self.fav_button.setObjectName("ghost")
        self.fav_button.setFocusPolicy(Qt.NoFocus)
        self.fav_button.setCursor(Qt.PointingHandCursor)
        self.fav_button.setToolTip("Marcar o quitar de favoritos")
        self.fav_button.clicked.connect(self._toggle_current_favorite)
        self.info_actions.addWidget(self.fav_button)
        self.state_button = UmbralButton("Estado: Sin jugar")
        self.state_button.setObjectName("ghost")
        self.state_button.setFocusPolicy(Qt.NoFocus)
        self.state_button.setCursor(Qt.PointingHandCursor)
        self.state_button.setToolTip("Cambiar estado (Sin jugar / En curso / Terminado)")
        self.state_button.clicked.connect(self._cycle_current_state)
        self.info_actions.addWidget(self.state_button)
        self.manual_button = UmbralButton("Manual (PDF)", icon_name="book", icon_size=14)
        self.manual_button.setObjectName("ghost")
        self.manual_button.setFocusPolicy(Qt.NoFocus)
        self.manual_button.setCursor(Qt.PointingHandCursor)
        self.manual_button.refresh_icon()
        self.manual_button.clicked.connect(self._open_current_manual)
        self.manual_button.hide()
        self.info_actions.addWidget(self.manual_button)
        info_body.addLayout(self.info_title_row)
        info_body.addWidget(self.info_meta)
        info_body.addSpacing(4)
        info_body.addLayout(self.info_actions)

        self.quick_jump_bar = QFrame()
        self.quick_jump_bar.setObjectName("quickJumpBar")
        self.quick_jump_bar.setStyleSheet(
            "#quickJumpBar { background: rgba(12, 15, 22, 175); "
            "border: 1px solid rgba(255, 255, 255, 24); border-radius: 12px; }"
            "#quickJumpBar QLabel { color: rgba(226, 232, 240, 210); font-size: 11px; font-weight: 600; }"
            "#quickJumpBar QPushButton { background: transparent; border: none; color: rgba(203, 213, 225, 185); "
            "padding: 2px 6px; border-radius: 6px; font-size: 11px; font-weight: 600; }"
            "#quickJumpBar QPushButton:hover { background: rgba(255, 255, 255, 26); color: #ffffff; }"
            "#quickJumpBar QPushButton[active='true'] { background: rgba(245, 158, 11, 55); color: #fde68a; }"
        )
        jump_row = QHBoxLayout(self.quick_jump_bar)
        jump_row.setContentsMargins(10, 3, 8, 3)
        jump_row.setSpacing(6)
        self.jump_pos_label = QLabel("0 / 0")
        jump_row.addWidget(self.jump_pos_label)
        self.jump_letters_layout = QHBoxLayout()
        self.jump_letters_layout.setContentsMargins(4, 0, 4, 0)
        self.jump_letters_layout.setSpacing(2)
        jump_row.addLayout(self.jump_letters_layout)
        self.random_button = QPushButton("Aleatorio")
        self.random_button.setCursor(Qt.PointingHandCursor)
        self.random_button.setFocusPolicy(Qt.NoFocus)
        self.random_button.setToolTip("Saltar a un juego al azar")
        self.random_button.clicked.connect(self._jump_random_game)
        jump_row.addWidget(self.random_button)
        self._jump_letter_buttons: dict[str, QPushButton] = {}
        self.quick_jump_bar.hide()
        info_body.addSpacing(6)
        info_body.addWidget(self.quick_jump_bar, 0, Qt.AlignHCenter)

        self.bottom = QWidget(self)
        bottom_body = QVBoxLayout(self.bottom)
        bottom_body.setContentsMargins(0, 0, 0, 10)
        bottom_body.setSpacing(0)
        bottom_body.addWidget(self.info)

        self.backdrop_button = UmbralButton("Fondo  ▾", icon_name="image", icon_size=14, parent=self)
        self.backdrop_button.setObjectName("filterBtn")
        self.backdrop_button.setCursor(Qt.PointingHandCursor)
        self.backdrop_button.setFocusPolicy(Qt.NoFocus)
        self.backdrop_button.refresh_icon()
        self._backdrop_menu = QMenu(self)
        self._backdrop_menu.aboutToShow.connect(self._populate_backdrop_menu)
        self.backdrop_button.setMenu(self._backdrop_menu)

        self._empty = EmptyState(
            "No hay juegos en esta vista",
            "Prueba otro sistema, vuelve a detectar o añade un juego a mano.",
            "Añadir juego",
            parent=self,
        )
        self._empty.action.connect(self.add_requested)
        self._empty.hide()

    def resizeEvent(self, event) -> None:  # noqa: N802 - API de Qt
        super().resizeEvent(event)
        self._layout_overlays()

    def _bottom_height(self, width: int) -> int:
        layout = self.bottom.layout()
        if layout is None:
            return self.bottom.sizeHint().height()
        if layout.hasHeightForWidth():
            return layout.totalHeightForWidth(width)
        return layout.sizeHint().height()

    def _on_display_mode_changed(self) -> None:
        mode = str(self.display_mode_combo.currentData() or "shelf")
        self.store.settings["display_mode"] = mode
        self.store.save_settings()
        self.canvas.set_display_mode(mode)

    def cycle_display_mode(self) -> str:
        idx = (self.display_mode_combo.currentIndex() + 1) % self.display_mode_combo.count()
        self.display_mode_combo.setCurrentIndex(idx)
        return str(self.display_mode_combo.currentData() or "shelf")

    def _toggle_ost_mute(self) -> None:
        self.ost_mute_toggled.emit()

    def set_ost_muted(self, muted: bool) -> None:
        self.ost_mute_btn.setText("🔇 OST" if muted else "🔊 OST")

    def set_chrome_insets(self, left: int, top: int) -> None:
        self._inset_left = max(0, int(left))
        self._inset_top = max(0, int(top))
        self.canvas.set_chrome_insets(self._inset_left, self._inset_top)
        self._layout_overlays()

    def _sync_info_title_height(self, inner_w: int) -> None:
        if not hasattr(self, "info_title"):
            return
        from PySide6.QtCore import QRect
        from PySide6.QtGui import QFont, QFontMetrics

        icon_w = 36 if self.info_emu_icon.isVisible() else 0
        avail_w = max(240, inner_w - 64 - icon_w)
        self.info_title.setMinimumSize(0, 0)
        self.info_title.setMaximumSize(16777215, 16777215)

        style = active_style()
        measure_font = QFont(style.heading_font or "Cinzel")
        measure_font.setPixelSize(29)
        measure_font.setLetterSpacing(QFont.AbsoluteSpacing, 2.0)
        raw = self.info_title.text() or ""
        shown = raw.upper() if style.uppercase_headings else raw
        fm = QFontMetrics(measure_font)
        single_w = max(fm.horizontalAdvance(shown), fm.boundingRect(shown).width()) + 36
        target_w = min(avail_w, max(120, single_w))
        self.info_title.setFixedWidth(target_w)
        h_fm = fm.boundingRect(
            QRect(0, 0, target_w, 1000),
            Qt.AlignHCenter | Qt.TextWordWrap,
            shown,
        ).height()
        h_qlabel = self.info_title.heightForWidth(target_w)
        needed_h = max(h_qlabel, h_fm)
        if needed_h > 0:
            self.info_title.setFixedHeight(needed_h + 16)
        self.info_title.updateGeometry()

    def _layout_overlays(self) -> None:
        if not hasattr(self, "canvas"):
            return
        width = self.width()
        height = self.height()
        left = self._inset_left
        top = self._inset_top
        inner_w = max(0, width - left)
        inner_h = max(0, height - top)
        self.canvas.setGeometry(0, 0, width, height)
        header_h = self.header.sizeHint().height()
        self.header.setGeometry(left, top, inner_w, header_h)
        if hasattr(self, "grid_scroll"):
            self.grid_scroll.setGeometry(left, top + header_h, inner_w, max(0, inner_h - header_h))
        if not self.canvas._chrome_animating:
            self._sync_info_title_height(inner_w)
        bottom_h = self._bottom_height(inner_w)
        self.canvas.set_chrome_insets(left, top, bottom_h, header_h)
        self.bottom.setGeometry(left, height - bottom_h, inner_w, bottom_h)
        if self._view_mode == "grid" and hasattr(self, "grid_scroll"):
            self.grid_scroll.lower()
        else:
            self.canvas.lower()
        self.header.raise_()
        self.bottom.raise_()
        if hasattr(self, "backdrop_button"):
            show_bg_btn = self._view_mode == "shelf" and bool(self.canvas.items)
            self.backdrop_button.setVisible(show_bg_btn)
            if show_bg_btn:
                btn_sz = self.backdrop_button.sizeHint()
                self.backdrop_button.setGeometry(
                    max(left, width - btn_sz.width() - 28),
                    max(top, height - btn_sz.height() - 18),
                    btn_sz.width(),
                    btn_sz.height(),
                )
                self.backdrop_button.raise_()
        if hasattr(self, "_empty"):
            empty_h = max(120, inner_h - header_h - bottom_h)
            self._empty.setGeometry(left, top + header_h, inner_w, empty_h)
            if self._empty.isVisible():
                self._empty.raise_()
                self.header.raise_()
                self.bottom.raise_()

    def set_mode(self, favorites_only: bool) -> None:
        changed = self._favorites_only != favorites_only
        had_filter = bool(self._favorites_filter)
        self._favorites_only = favorites_only
        self._favorites_filter = ""
        self.title_label.setText("Favoritos" if favorites_only else "Biblioteca")
        if changed or had_filter or not self.canvas.items:
            self.refresh()

    def current_filter(self) -> str:
        return self._favorites_filter if self._favorites_only else self._filter

    def set_filter(self, key: str) -> None:
        if self._favorites_only:
            self._favorites_filter = key or ""
        else:
            self._filter = key or ""
        self.refresh()

    def set_query(self, text: str) -> None:
        self._query = text
        if text.strip() and self._filter:
            self._filter = ""
        self.refresh()

    def _build_filters_menu(self) -> QMenu:
        menu = QMenu(self)
        view_group = QActionGroup(menu)
        view_group.setExclusive(True)
        self._view_actions: dict[str, QAction] = {}
        for mode, label in (("shelf", "Vista: Estantería"), ("grid", "Vista: Cuadrícula")):
            act = QAction(label, menu, checkable=True)
            act.setChecked(self._view_mode == mode)
            act.triggered.connect(lambda _c, m=mode: self._set_view_mode(m))
            view_group.addAction(act)
            menu.addAction(act)
            self._view_actions[mode] = act

        menu.addSeparator()
        sort_menu = menu.addMenu("Ordenar por")
        sort_group = QActionGroup(sort_menu)
        sort_group.setExclusive(True)
        self._sort_actions: dict[str, QAction] = {}
        for key, label in SORT_OPTIONS:
            act = QAction(label, sort_menu, checkable=True)
            act.setChecked(self._sort_key == key)
            act.triggered.connect(lambda _c, k=key: self._set_sort_key(k))
            sort_group.addAction(act)
            sort_menu.addAction(act)
            self._sort_actions[key] = act

        self.order_action = QAction("", menu)
        self.order_action.triggered.connect(self._toggle_order)
        menu.addAction(self.order_action)

        state_menu = menu.addMenu("Estado")
        state_group = QActionGroup(state_menu)
        state_group.setExclusive(True)
        self._state_actions: dict[str, QAction] = {}
        for key, label in STATE_OPTIONS:
            act = QAction(label, state_menu, checkable=True)
            act.setChecked(self._state_filter == key)
            act.triggered.connect(lambda _c, k=key: self._set_state_filter(k))
            state_group.addAction(act)
            state_menu.addAction(act)
            self._state_actions[key] = act

        menu.addSeparator()
        self._collection_menu = menu.addMenu("Colección")
        self._tag_menu = menu.addMenu("Etiqueta")
        self._genre_menu = menu.addMenu("Género")
        menu.aboutToShow.connect(self._populate_dynamic_filters)

        menu.addSeparator()
        self.hide_demos_action = QAction("Ocultar demos", menu, checkable=True)
        self.hide_demos_action.setChecked(self._hide_demos)
        self.hide_demos_action.toggled.connect(self._demos_toggled)
        menu.addAction(self.hide_demos_action)
        self.clear_filters_action = QAction("Limpiar filtros", menu)
        self.clear_filters_action.triggered.connect(self.clear_advanced_filters)
        menu.addAction(self.clear_filters_action)
        return menu

    def _populate_dynamic_filters(self) -> None:
        self._collection_menu.clear()
        all_col = QAction("Todas", self._collection_menu, checkable=True)
        all_col.setChecked(not self._collection_filter)
        all_col.triggered.connect(lambda _c: self.set_collection_filter(""))
        self._collection_menu.addAction(all_col)
        for name, count in self.store.collections():
            act = QAction(f"{name} ({count})", self._collection_menu, checkable=True)
            act.setChecked(self._collection_filter == name)
            act.triggered.connect(lambda _c, v=name: self.set_collection_filter(v))
            self._collection_menu.addAction(act)

        self._tag_menu.clear()
        all_tag = QAction("Todas", self._tag_menu, checkable=True)
        all_tag.setChecked(not self._tag_filter)
        all_tag.triggered.connect(lambda _c: self._set_tag_filter(""))
        self._tag_menu.addAction(all_tag)
        for tag in self.store.all_tags():
            act = QAction(tag, self._tag_menu, checkable=True)
            act.setChecked(self._tag_filter == tag)
            act.triggered.connect(lambda _c, v=tag: self._set_tag_filter(v))
            self._tag_menu.addAction(act)

        self._genre_menu.clear()
        all_genre = QAction("Todos", self._genre_menu, checkable=True)
        all_genre.setChecked(not self._genre_filter)
        all_genre.triggered.connect(lambda _c: self._set_genre_filter(""))
        self._genre_menu.addAction(all_genre)
        for genre in self.store.all_genres():
            act = QAction(genre, self._genre_menu, checkable=True)
            act.setChecked(self._genre_filter.lower() == genre.lower())
            act.triggered.connect(lambda _c, v=genre: self._set_genre_filter(v))
            self._genre_menu.addAction(act)

        if hasattr(self, "clear_filters_action"):
            has_any = bool(
                self._state_filter
                or self._hide_demos
                or self._collection_filter
                or self._tag_filter
                or self._genre_filter
            )
            self.clear_filters_action.setEnabled(has_any)

    def set_collection_filter(self, name: str) -> None:
        self._collection_filter = str(name or "")
        self._sync_filters_ui()
        self.refresh(reset=True)

    def current_collection_filter(self) -> str:
        return self._collection_filter

    def _set_tag_filter(self, tag: str) -> None:
        self._tag_filter = str(tag or "")
        self._sync_filters_ui()
        self.refresh(reset=True)

    def _set_genre_filter(self, genre: str) -> None:
        self._genre_filter = str(genre or "")
        self._sync_filters_ui()
        self.refresh(reset=True)

    def clear_advanced_filters(self) -> None:
        self._state_filter = ""
        self._collection_filter = ""
        self._tag_filter = ""
        self._genre_filter = ""
        self._hide_demos = False
        self.store.settings["hide_demos"] = False
        self.store.save_settings()
        if hasattr(self, "hide_demos_action"):
            self.hide_demos_action.setChecked(False)
        self._sync_filters_ui()
        self.refresh(reset=True)

    def _set_sort_key(self, key: str) -> None:
        if not key:
            return
        self._sort_key = str(key)
        self._sort_asc = SORT_DEFAULT_ASC.get(self._sort_key, True)
        self._save_sort()
        self._sync_filters_ui()
        self.refresh(reset=True)

    def _toggle_order(self) -> None:
        self._sort_asc = not self._sort_asc
        self._save_sort()
        self._sync_filters_ui()
        self.refresh(reset=True)

    def _set_state_filter(self, key: str) -> None:
        self._state_filter = str(key or "")
        self._sync_filters_ui()
        self.refresh(reset=True)

    def _demos_toggled(self, checked: bool) -> None:
        self._hide_demos = bool(checked)
        self.store.settings["hide_demos"] = self._hide_demos
        self.store.save_settings()
        self._sync_filters_ui()
        self.refresh(reset=True)

    def _set_view_mode(self, mode: str) -> None:
        if mode not in {"shelf", "grid"}:
            return
        self._view_mode = mode
        self._sync_filters_ui()
        self.store.settings["library_view"] = mode
        self.store.save_settings()
        self.refresh()
        self.focus_canvas()

    def _save_sort(self) -> None:
        self.store.settings["sort_key"] = self._sort_key
        self.store.settings["sort_asc"] = self._sort_asc
        self.store.save_settings()

    def _sync_filters_ui(self) -> None:
        if hasattr(self, "order_action"):
            self.order_action.setText("Orden: ↑ Ascendente" if self._sort_asc else "Orden: ↓ Descendente")
        if hasattr(self, "_view_actions"):
            for mode, act in self._view_actions.items():
                act.setChecked(self._view_mode == mode)
        if hasattr(self, "_sort_actions"):
            for key, act in self._sort_actions.items():
                act.setChecked(self._sort_key == key)
        if hasattr(self, "_state_actions"):
            for key, act in self._state_actions.items():
                act.setChecked(self._state_filter == key)
        if hasattr(self, "_state_pill_buttons"):
            for key, btn in self._state_pill_buttons.items():
                is_active = self._state_filter == key
                if btn.property("active") != is_active:
                    btn.setProperty("active", is_active)
                    btn.style().unpolish(btn)
                    btn.style().polish(btn)
        if hasattr(self, "filters_button"):
            active_badge = bool(
                self._state_filter
                or self._hide_demos
                or self._collection_filter
                or self._tag_filter
                or self._genre_filter
            )
            self.filters_button.setText("Filtros •  ▾" if active_badge else "Filtros  ▾")

    def _add_slider_action(
        self,
        menu: QMenu,
        title: str,
        min_val: int,
        max_val: int,
        current: int,
        fmt,
        on_change,
    ) -> None:
        container = QWidget(menu)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(4)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        lbl = QLabel(title)
        val_lbl = QLabel(fmt(current))
        val_lbl.setObjectName("muted")
        header.addWidget(lbl)
        header.addStretch(1)
        header.addWidget(val_lbl)
        slider = QSlider(Qt.Horizontal, container)
        slider.setRange(min_val, max_val)
        slider.setValue(current)
        slider.setFixedWidth(180)
        slider.setCursor(Qt.PointingHandCursor)

        def _changed(val: int) -> None:
            val_lbl.setText(fmt(val))
            on_change(val)

        slider.valueChanged.connect(_changed)
        layout.addLayout(header)
        layout.addWidget(slider)
        action = QWidgetAction(menu)
        action.setDefaultWidget(container)
        menu.addAction(action)

    def _populate_backdrop_menu(self) -> None:
        menu = self._backdrop_menu
        menu.clear()
        game = self.canvas.current_game()
        if game is None:
            return

        cur_dim = int(round(float(getattr(game, "backdrop_dim", 0.0) or 0.0) * 100))
        self._add_slider_action(
            menu,
            "Oscuridad",
            0,
            70,
            max(0, min(70, cur_dim)),
            lambda v: f"{v}%",
            lambda v: self._update_backdrop_setting(backdrop_dim=v / 100.0),
        )

        cur_blur = int(getattr(game, "backdrop_blur", 0) or 0)
        self._add_slider_action(
            menu,
            "Desenfoque",
            0,
            24,
            max(0, min(24, cur_blur)),
            lambda v: "Nítido" if v == 0 else f"{v} px",
            lambda v: self._update_backdrop_setting(backdrop_blur=v),
        )

        menu.addSeparator()
        pick_act = QAction("Cambiar fondo...", menu)
        pick_act.triggered.connect(lambda: self.backdrop_change_requested.emit(game))
        menu.addAction(pick_act)
        if game.backdrop:
            reset_act = QAction("Restaurar por defecto", menu)
            reset_act.triggered.connect(self._reset_current_backdrop)
            menu.addAction(reset_act)

    def _update_backdrop_setting(self, **kwargs) -> None:
        game = self.canvas.current_game()
        if game is None:
            return
        for key, value in kwargs.items():
            setattr(game, key, value)
        self.store.save_library()
        self.canvas._backdrop_cache.clear()
        self.canvas.update()

    def _reset_current_backdrop(self) -> None:
        game = self.canvas.current_game()
        if game is None:
            return
        game.backdrop = ""
        game.backdrop_dim = 0.0
        game.backdrop_blur = 0
        game.backdrop_align = "center"
        self.store.save_library()
        self.canvas._backdrop_cache.clear()
        self.canvas.update()

    def _visible_games(self) -> list[Game]:
        games = self.store.games
        if self._favorites_only:
            games = [game for game in games if game.favorite]
        active_filter = self.current_filter()
        if active_filter:
            games = [game for game in games if game.system_key == active_filter]
        if self._state_filter:
            games = [game for game in games if game.state == self._state_filter]
        if self._collection_filter:
            games = [game for game in games if self._collection_filter in game.collections]
        if self._tag_filter:
            games = [game for game in games if self._tag_filter in game.tags]
        if self._genre_filter:
            wanted_genre = self._genre_filter.lower()
            games = [
                game
                for game in games
                if wanted_genre in [part.strip().lower() for part in re.split(r"[,/]", game.genre)]
            ]
        if self._hide_demos:
            games = [game for game in games if not _is_demo_game(game)]
        query = self._query.strip().lower()
        if query:
            games = [
                game
                for game in games
                if query in game.title.lower()
                or query in game.subtitle.lower()
                or query in game.genre.lower()
                or query in game.system.lower()
                or query in game.emulator.lower()
                or query in game.notes.lower()
                or any(query in tag.lower() for tag in game.tags)
                or any(query in col.lower() for col in game.collections)
                or (game.year is not None and query in str(game.year))
            ]
        games = sorted(games, key=lambda game: game.title.lower())
        reverse = not self._sort_asc
        if self._sort_key == "played":
            present = sorted(
                (game for game in games if game.last_played),
                key=lambda game: game.last_played,
                reverse=reverse,
            )
            missing = [game for game in games if not game.last_played]
            games = present + missing
        elif self._sort_key == "hours":
            games.sort(key=lambda game: game.playtime_seconds, reverse=reverse)
        elif self._sort_key == "sessions":
            games.sort(key=lambda game: game.sessions, reverse=reverse)
        elif self._sort_key == "added":
            present = sorted(
                (game for game in games if game.added_at),
                key=lambda game: game.added_at,
                reverse=reverse,
            )
            missing = [game for game in games if not game.added_at]
            games = present + missing
        elif self._sort_key == "year":
            present = sorted(
                (game for game in games if game.year),
                key=lambda game: game.year or 0,
                reverse=reverse,
            )
            missing = [game for game in games if not game.year]
            games = present + missing
        else:
            games.sort(key=lambda game: game.title.lower(), reverse=reverse)
        return games

    def _on_selection(self, game: Game) -> None:
        badge = emulator_badge_pixmap(game, 26)
        if badge is not None and not badge.isNull():
            scaled = badge.scaled(24, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.info_emu_icon.setPixmap(scaled)
            self.info_emu_icon.setToolTip(game.emulator or game.system)
            self.info_emu_icon.show()
        else:
            self.info_emu_icon.clear()
            self.info_emu_icon.setToolTip("")
            self.info_emu_icon.hide()
        self.info_title.setText(game.title)
        bits = [game.system] if game.system else []
        if game.year:
            bits.append(str(game.year))
        if game.genre:
            bits.append(game.genre)
        if game.playtime_seconds:
            bits.append(game.playtime_text)
        self.info_meta.setText("     ·     ".join(bits))
        has_manual = bool(game.manual_path and Path(game.manual_path).is_file())
        if hasattr(self, "manual_button"):
            self.manual_button.setVisible(has_manual and self._view_mode == "shelf")
        if hasattr(self, "flip_button"):
            self.flip_button.setVisible(self._view_mode == "shelf")
        self._on_flipped_changed(self.canvas.is_flipped())
        self._update_quick_action_buttons(game)
        self._update_quick_jump_state(game)
        self._layout_overlays()

    def _update_quick_action_buttons(self, game: Game) -> None:
        if hasattr(self, "fav_button"):
            self.fav_button.setText("★ Favorito" if game.favorite else "☆ Favorito")
            self.fav_button.setVisible(self._view_mode == "shelf")
        if hasattr(self, "state_button"):
            labels = {"playing": "En curso", "finished": "Terminado"}
            self.state_button.setText(f"Estado: {labels.get(game.state, 'Sin jugar')}")
            self.state_button.setVisible(self._view_mode == "shelf")

    def _toggle_current_favorite(self) -> None:
        game = self.canvas.current_game()
        if game is None:
            return
        game.favorite = not game.favorite
        self.store.save_library()
        self._update_quick_action_buttons(game)
        self.canvas.update()
        if self._favorites_only and not game.favorite:
            self.refresh()

    def _cycle_current_state(self) -> None:
        game = self.canvas.current_game()
        if game is None:
            return
        if game.playtime_seconds > 0 or game.sessions > 0:
            game.progress = "playing" if game.state == "finished" else "finished"
        else:
            order = ("", "playing", "finished")
            cur = game.progress if game.progress in order else ""
            game.progress = order[(order.index(cur) + 1) % len(order)]
        self.store.save_library()
        self._update_quick_action_buttons(game)
        item = self.canvas._current_item()
        if item is not None:
            item.back_cache = None
            item.back_cache_key = ()
        self.canvas.update()

    def _on_flipped_changed(self, flipped: bool) -> None:
        if hasattr(self, "flip_button"):
            self.flip_button.setText("Ver frontal" if flipped else "Girar caja")

    def _on_back_zoom_changed(self, zoomed: bool) -> None:
        if hasattr(self, "open_case_button"):
            self.open_case_button.setVisible(bool(zoomed) and self._view_mode == "shelf" and bool(self.canvas.items))
        if hasattr(self, "quick_jump_bar"):
            items = self.canvas.items
            self.quick_jump_bar.setVisible(
                self._view_mode == "shelf" and len(items) >= 2 and not zoomed
            )

    def _on_case_open_changed(self, opened: bool) -> None:
        if hasattr(self, "open_case_button"):
            self.open_case_button.setText("Cerrar caja" if opened else "Abrir caja")
        if hasattr(self, "eject_media_button"):
            self.eject_media_button.setVisible(bool(opened) and self._view_mode == "shelf" and bool(self.canvas.items))

    def _on_media_pulled_changed(self, pulled: bool) -> None:
        if hasattr(self, "eject_media_button"):
            self.eject_media_button.setText("Guardar en caja" if pulled else "Sacar disco/cartucho")

    @staticmethod
    def _game_initial(title: str) -> str:
        for ch in (title or "").strip().upper():
            if ch.isalpha():
                return ch
            if ch.isdigit():
                return "#"
        return "#"

    def _rebuild_quick_jump(self) -> None:
        if not hasattr(self, "jump_letters_layout"):
            return
        clear_layout(self.jump_letters_layout)
        self._jump_letter_buttons.clear()
        items = self.canvas.items
        if self._view_mode != "shelf" or len(items) < 2:
            self.quick_jump_bar.hide()
            return
        first_by_letter: dict[str, int] = {}
        for idx, item in enumerate(items):
            letter = self._game_initial(item.game.title)
            first_by_letter.setdefault(letter, idx)
        for letter, target_idx in first_by_letter.items():
            btn = QPushButton(letter)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.clicked.connect(lambda _checked=False, idx=target_idx: self._jump_to_index(idx))
            self.jump_letters_layout.addWidget(btn)
            self._jump_letter_buttons[letter] = btn
        self.quick_jump_bar.setVisible(not self.canvas.is_back_zoomed())

    def _update_quick_jump_state(self, game: Game) -> None:
        if not hasattr(self, "jump_pos_label"):
            return
        total = len(self.canvas.items)
        if self._view_mode != "shelf" or total < 2:
            self.quick_jump_bar.hide()
            return
        self.jump_pos_label.setText(f"{self.canvas.index + 1} / {total}")
        active_letter = self._game_initial(game.title)
        for letter, btn in self._jump_letter_buttons.items():
            is_active = letter == active_letter
            if btn.property("active") != is_active:
                btn.setProperty("active", is_active)
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        self.quick_jump_bar.setVisible(not self.canvas.is_back_zoomed())

    def _jump_to_index(self, target_idx: int) -> None:
        if not self.canvas.items:
            return
        delta = target_idx - self.canvas.index
        if delta != 0:
            self.canvas.step(delta)

    def _jump_random_game(self) -> None:
        import random

        total = len(self.canvas.items)
        if total < 2:
            return
        candidates = [i for i in range(total) if i != self.canvas.index]
        self._jump_to_index(random.choice(candidates))

    def _open_current_manual(self) -> None:
        game = self.canvas.current_game()
        if game is None or not game.manual_path or not Path(game.manual_path).is_file():
            return
        import os

        try:
            if hasattr(os, "startfile"):
                os.startfile(game.manual_path)
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(game.manual_path))
        except OSError:
            pass

    def _play_current(self) -> None:
        from .sfx import play_ui_sound

        game = self.canvas.current_game()
        if game is not None:
            play_ui_sound("launch")
            self.play_requested.emit(game)

    def _details_current(self) -> None:
        game = self.canvas.current_game()
        if game is not None:
            self.details_requested.emit(game)

    def refresh(self, reset: bool = False) -> None:
        games = self._visible_games()
        self.count_label.setText(f"{len(games)} JUEGOS" if len(games) != 1 else "1 JUEGO")
        if not games:
            self.canvas.set_games([])
            if self._favorites_only:
                self._empty.set_text(
                    "Todavía no hay favoritos",
                    "Abre la ficha de un juego y pulsa la estrella para guardarlo aquí.",
                    "",
                )
            else:
                self._empty.set_text(
                    "No hay juegos en esta vista",
                    "Prueba otro sistema, vuelve a detectar o añade un juego a mano.",
                    "Añadir juego",
                )
            self.canvas.hide()
            self.grid_scroll.hide()
            self.info.hide()
            self.bottom.hide()
            clear_layout(self.grid_layout)
            self._empty.show()
            self._layout_overlays()
            return
        self._empty.hide()
        if self._view_mode == "grid":
            self.canvas.hide()
            self.info.hide()
            self.bottom.hide()
            self.grid_scroll.show()
            clear_layout(self.grid_layout)
            for game in games:
                card = GameCard(game)
                card.play_requested.connect(self.play_requested)
                card.details_requested.connect(self.details_requested)
                card.context_requested.connect(self.context_requested)
                self.grid_layout.addWidget(card)
                card.show()
            self.grid_layout.parentWidget().updateGeometry()
            if reset:
                self.grid_scroll.verticalScrollBar().setValue(0)
        else:
            clear_layout(self.grid_layout)
            self.grid_scroll.hide()
            self.canvas.show()
            self.info.show()
            self.bottom.show()
            self.canvas.set_games(games)
            if reset:
                self.canvas.reset_position()
            self._rebuild_quick_jump()
            game = self.canvas.current_game()
            if game is not None:
                self._on_selection(game)
        self._layout_overlays()

    def focus_canvas(self) -> None:
        target = self.grid_scroll if self._view_mode == "grid" else self.canvas
        target.setFocus(Qt.OtherFocusReason)


class StatsPage(QWidget):
    def __init__(self, store: Store, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.store = store
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll, _content, self.body = _scroll_page()
        outer.addWidget(scroll)

        title = QLabel("Estadísticas")
        title.setObjectName("h2")
        self.body.addWidget(title)

        self.tiles_row = QHBoxLayout()
        self.tiles_row.setSpacing(14)
        self.tiles: list[StatTile] = []
        for _ in range(4):
            tile = StatTile("0", "")
            self.tiles.append(tile)
            self.tiles_row.addWidget(tile)
        self.body.addLayout(self.tiles_row)

        self.body.addWidget(SectionHeader("Tiempo por sistema"))
        self.systems_box = QVBoxLayout()
        self.systems_box.setSpacing(10)
        self.body.addLayout(self.systems_box)

        self.body.addWidget(SectionHeader("Juego más jugado"))
        self.most_played_frame = QFrame()
        self.most_played_frame.setObjectName("tile")
        most_body = QVBoxLayout(self.most_played_frame)
        most_body.setContentsMargins(18, 16, 18, 16)
        most_body.setSpacing(4)
        heading_font = active_style().heading_font or "Cinzel"
        self.most_played_title = QLabel("Todavía no hay datos")
        self.most_played_title.setStyleSheet(
            f'font-family: "{heading_font}"; font-size: 16px; font-weight: 500; letter-spacing: 1px;'
        )
        self.most_played_detail = QLabel("Juega algo y aquí aparecerá tu título con más horas.")
        self.most_played_detail.setObjectName("muted")
        most_body.addWidget(self.most_played_title)
        most_body.addWidget(self.most_played_detail)
        self.body.addWidget(self.most_played_frame)

        self.body.addWidget(SectionHeader("Umbral Wrapped"))
        self.wrapped_frame = QFrame()
        self.wrapped_frame.setObjectName("tile")
        w_lay = QVBoxLayout(self.wrapped_frame)
        w_lay.setContentsMargins(20, 18, 20, 18)
        w_lay.setSpacing(12)
        w_hdr = QHBoxLayout()
        w_title = QLabel("Tu Resumen Anual · Umbral Wrapped")
        w_title.setStyleSheet(f'font-family: "{heading_font}"; font-size: 16px; font-weight: 600;')
        w_hdr.addWidget(w_title)
        w_hdr.addStretch(1)
        self.export_wrapped_btn = QPushButton("Exportar Wrapped (PNG)")
        self.export_wrapped_btn.setObjectName("ghost")
        self.export_wrapped_btn.setCursor(Qt.PointingHandCursor)
        self.export_wrapped_btn.clicked.connect(self._export_wrapped_png)
        w_hdr.addWidget(self.export_wrapped_btn)
        w_lay.addLayout(w_hdr)
        self.wrapped_grid = QHBoxLayout()
        self.wrapped_grid.setSpacing(12)
        self.wrapped_tiles: list[StatTile] = []
        for _ in range(4):
            wt = StatTile("—", "")
            self.wrapped_tiles.append(wt)
            self.wrapped_grid.addWidget(wt)
        w_lay.addLayout(self.wrapped_grid)
        self.body.addWidget(self.wrapped_frame)

        self.body.addStretch(1)

    def refresh(self) -> None:
        stats = self.store.stats()
        total = stats["total_seconds"]
        self.tiles[0].set_values(format_seconds(total), "Tiempo total")
        self.tiles[1].set_values(str(stats["sessions"]), "Sesiones")
        self.tiles[2].set_values(str(stats["games"]), "Juegos")
        self.tiles[3].set_values(str(len(stats["systems"])), "Sistemas")

        clear_layout(self.systems_box)
        systems: dict[str, int] = stats["systems"]
        if not systems:
            label = QLabel("Aún no hay tiempo registrado por sistema.")
            label.setObjectName("muted")
            self.systems_box.addWidget(label)
        else:
            largest = max(1, max(systems.values()))
            for name, seconds in sorted(systems.items(), key=lambda item: item[1], reverse=True):
                row = QWidget()
                row_body = QHBoxLayout(row)
                row_body.setContentsMargins(0, 0, 0, 0)
                row_body.setSpacing(14)
                name_label = QLabel(name)
                name_label.setFixedWidth(120)
                bar = QProgressBar()
                bar.setRange(0, largest)
                bar.setValue(seconds)
                bar.setTextVisible(False)
                value_label = QLabel(format_seconds(seconds))
                value_label.setObjectName("muted")
                value_label.setFixedWidth(100)
                value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                row_body.addWidget(name_label)
                row_body.addWidget(bar, 1)
                row_body.addWidget(value_label)
                self.systems_box.addWidget(row)

        most = stats["most_played"]
        if most is None:
            self.most_played_title.setText("Todavía no hay datos")
            self.most_played_detail.setText("Juega algo y aquí aparecerá tu título con más horas.")
        else:
            self.most_played_title.setText(most.title)
            self.most_played_detail.setText(
                f"{most.subtitle or most.system}   ·   {most.playtime_text}   ·   {most.sessions} sesiones"
            )

        games = self.store.games
        finished_count = sum(1 for g in games if g.state == "finished")
        completion_pct = int(round((finished_count / len(games)) * 100)) if games else 0
        top_sys = max(systems.items(), key=lambda kv: kv[1])[0] if systems else "—"
        unique_days = {
            str(entry.get("ended_at", ""))[:10]
            for g in games
            for entry in (getattr(g, "session_history", []) or [])
            if entry.get("ended_at")
        }
        self.wrapped_tiles[0].set_values(most.title[:22] if most else "—", "Juego Rey")
        self.wrapped_tiles[1].set_values(format_seconds(total), "Horas totales")
        self.wrapped_tiles[2].set_values(top_sys, "Sistema Rey")
        self.wrapped_tiles[3].set_values(f"{completion_pct}% · {len(unique_days)}d", "Completados / Días")

    def _export_wrapped_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Guardar Umbral Wrapped",
            str(Path.home() / "Downloads" / "Umbral_Wrapped.png"),
            "Imagen PNG (*.png)",
        )
        if not path:
            return
        self.export_wrapped_btn.setVisible(False)
        pix = self.wrapped_frame.grab()
        self.export_wrapped_btn.setVisible(True)
        pix.save(path, "PNG")


class HealthPage(QWidget):
    rescan_requested = Signal()
    relink_requested = Signal(object)
    add_folder_requested = Signal()

    def __init__(self, store: Store, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.store = store
        self.emulators: list[Emulator] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll, _content, self.body = _scroll_page()
        outer.addWidget(scroll)

    def set_emulators(self, emulators: list[Emulator]) -> None:
        self.emulators = emulators

    def refresh(self) -> None:
        clear_layout(self.body)

        header = QHBoxLayout()
        title = QLabel("Salud de la biblioteca")
        title.setObjectName("h2")
        header.addWidget(title)
        header.addStretch(1)
        rescan = UmbralButton("Volver a detectar", icon_name="refresh", icon_size=14)
        rescan.setObjectName("ghost")
        rescan.setCursor(Qt.PointingHandCursor)
        rescan.refresh_icon()
        rescan.clicked.connect(self.rescan_requested)
        header.addWidget(rescan)
        self.body.addLayout(header)

        issues: list[tuple[str, str, str, Optional[Game]]] = []
        for game in self.store.games:
            messages = validate(game)
            if messages:
                issues.append(("error", game.title, " ".join(messages), game))
        for emulator in self.emulators:
            if not emulator.found:
                issues.append(("warn", emulator.name, emulator.note or "No se encontró el ejecutable.", None))

        profiles_by_key = {
            profile.key: profile for profile in all_profiles(self.store.settings)
        }
        for emulator in self.emulators:
            profile = profiles_by_key.get(emulator.key)
            if profile is not None and not profile.auto_scan:
                continue
            if emulator.key == "retroarch":
                continue
            if not any(game.system_key == emulator.system_key for game in self.store.games):
                issues.append(
                    (
                        "info",
                        emulator.name,
                        f"Emulador detectado, pero no hay juegos de {emulator.system} en las carpetas escaneadas.",
                        "__add_folder__",
                    )
                )

        for emulator in self.emulators:
            profile = profiles_by_key.get(emulator.key) or PROFILE_BY_KEY.get(emulator.key)
            if not profile or not profile.firmware_paths:
                continue
            if not any(path.exists() for path in profile.expanded_firmware_paths(emulator.executable)):
                issues.append(
                    (
                        "warn",
                        emulator.name,
                        "Detectado, pero falta el firmware. Instálalo desde el propio emulador.",
                        None,
                    )
                )

        dup_groups: dict[tuple[str, str, str], list[Game]] = {}
        for game in self.store.games:
            norm_title = re.sub(r"[^a-z0-9]+", " ", (game.title or "").lower()).strip()
            if not norm_title:
                continue
            key = (game.system_key, (game.emulator or "").strip().lower(), norm_title)
            dup_groups.setdefault(key, []).append(game)
        for group in dup_groups.values():
            if len(group) > 1:
                sample = group[0]
                issues.append(
                    (
                        "info",
                        f"Copias duplicadas: {sample.title}",
                        f"Hay {len(group)} entradas en {sample.system}"
                        + (f" ({sample.emulator})" if sample.emulator else "")
                        + ". Puedes ocultar la que sobre desde su ficha.",
                        None,
                    )
                )

        if not issues:
            self.body.addWidget(
                HealthRow("ok", "Todo en orden", "Los ejecutables y los archivos de tus juegos están en su sitio.")
            )
        else:
            for level, title_text, detail, action_target in issues:
                if isinstance(action_target, Game):
                    row = HealthRow(level, title_text, detail, "Reasignar")
                    row.action_clicked.connect(
                        lambda _checked=False, target=action_target: self.relink_requested.emit(target)
                    )
                    self.body.addWidget(row)
                elif action_target == "__add_folder__":
                    row = HealthRow(level, title_text, detail, "Añadir carpeta")
                    row.action_clicked.connect(lambda _checked=False: self.add_folder_requested.emit())
                    self.body.addWidget(row)
                else:
                    self.body.addWidget(HealthRow(level, title_text, detail))

        self.body.addWidget(SectionHeader("Emuladores y ports"))
        for emulator in self.emulators:
            level = "ok" if emulator.found else "warn"
            detail = emulator.executable if emulator.found else (emulator.note or "Sin ruta configurada.")
            self.body.addWidget(HealthRow(level, emulator.name, detail))

        self.body.addWidget(SectionHeader("Tiendas"))
        store_counts: dict[str, int] = {}
        for game in self.store.games:
            if game.source in {"steam", "epic", "gog"}:
                store_counts[game.source] = store_counts.get(game.source, 0) + 1
        for source_key, label, installed in store_statuses():
            count = store_counts.get(source_key, 0)
            active_store = installed or count > 0
            level = "ok" if active_store else "info"
            if count > 0:
                detail = f"Detectada · {count} juego" if count == 1 else f"Detectada · {count} juegos"
            elif installed:
                detail = "Detectada · sin juegos añadidos en la biblioteca"
            else:
                detail = "No detectada en este equipo"
            self.body.addWidget(HealthRow(level, label, detail))

        self.body.addStretch(1)


class SettingsPage(QWidget):
    accent_changed = Signal(str)
    style_changed = Signal(str)
    rescan_requested = Signal()
    scan_pc_requested = Signal()
    covers_requested = Signal()
    manage_emulators = Signal()
    open_data = Signal()
    export_diagnostics = Signal()
    export_library = Signal()
    import_library = Signal()
    export_zip = Signal()
    import_zip = Signal()
    unhide_game_requested = Signal(str)
    unhide_path_requested = Signal(str)
    halo_changed = Signal(bool)
    reduce_animations_changed = Signal(bool)
    stage_changed = Signal(str)
    sync_achievements_requested = Signal()
    check_updates = Signal()
    install_update = Signal()
    later_update = Signal()

    def __init__(self, store: Store, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.store = store
        self.emulators: list[Emulator] = []
        self.profiles: list[EmulatorProfile] = []
        self.available_update: Optional[UpdateInfo] = None
        self.update_checking = False
        self.update_downloading = False
        self.update_installing = False
        self.update_done_bytes = 0
        self.update_total_bytes = 0
        self.update_download_text = ""
        self.update_error = ""
        self.update_message = ""
        self._update_install_btn: Optional[QPushButton] = None
        self._update_later_btn: Optional[QPushButton] = None
        self._update_status_note: Optional[QLabel] = None
        self._update_progress_bar: Optional[QProgressBar] = None
        self._active_tab = "emulators"
        self._tab_buttons: dict[str, QPushButton] = {}
        self._tab_indices: dict[str, int] = {}
        self._stack: Optional[QStackedWidget] = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll, _content, self.body = _scroll_page()
        outer.addWidget(scroll)

    def set_emulators(self, emulators: list[Emulator]) -> None:
        self.emulators = emulators

    def set_profiles(self, profiles: list[EmulatorProfile]) -> None:
        self.profiles = profiles

    def set_section(self, key: str) -> None:
        if key not in self._tab_indices:
            return
        self._active_tab = key
        for tab_key, button in self._tab_buttons.items():
            button.setChecked(tab_key == key)
        if self._stack is not None:
            self._stack.setCurrentIndex(self._tab_indices[key])

    def refresh(self) -> None:
        clear_layout(self.body)
        self._tab_buttons.clear()
        self._tab_indices.clear()
        self._update_install_btn = None
        self._update_later_btn = None
        self._update_status_note = None
        self._update_progress_bar = None

        title = QLabel("Ajustes")
        title.setObjectName("h2")
        self.body.addWidget(title)

        tabs_row = QHBoxLayout()
        tabs_row.setSpacing(8)
        style = active_style()
        tab_style = (
            "QPushButton {"
            " padding: 8px 16px;"
            " border-radius: 8px;"
            " background: rgba(255, 255, 255, 0.05);"
            " border: 1px solid rgba(255, 255, 255, 0.09);"
            f" color: {style.muted};"
            " font-weight: 600;"
            "}"
            "QPushButton:hover {"
            " background: rgba(255, 255, 255, 0.09);"
            f" color: {style.text};"
            "}"
            "QPushButton:checked {"
            f" background: {style.accent};"
            f" border-color: {style.accent};"
            f" color: {style.bg};"
            " font-weight: 700;"
            "}"
        )
        for key, label in (
            ("emulators", "Emuladores"),
            ("library", "Biblioteca"),
            ("appearance", "Apariencia"),
            ("maintenance", "Mantenimiento"),
        ):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked(key == self._active_tab)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setStyleSheet(tab_style)
            btn.clicked.connect(lambda _checked=False, k=key: self.set_section(k))
            self._tab_buttons[key] = btn
            tabs_row.addWidget(btn)
        tabs_row.addStretch(1)
        self.body.addLayout(tabs_row)

        stack = QStackedWidget()
        self._stack = stack
        builders = (
            ("emulators", self._build_emulators_tab()),
            ("library", self._build_library_tab()),
            ("appearance", self._build_appearance_tab()),
            ("maintenance", self._build_maintenance_tab()),
        )
        for idx, (key, page_widget) in enumerate(builders):
            stack.addWidget(page_widget)
            self._tab_indices[key] = idx
        stack.setCurrentIndex(self._tab_indices.get(self._active_tab, 0))
        self.body.addWidget(stack, 1)

    def _make_tab_container(self) -> tuple[QWidget, QVBoxLayout]:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 6, 0, 0)
        layout.setSpacing(12)
        return container, layout

    def _build_emulators_tab(self) -> QWidget:
        container, layout = self._make_tab_container()
        layout.addWidget(SectionHeader("Emuladores y ports"))
        for emulator in self.emulators:
            frame = QFrame()
            frame.setObjectName("tile")
            row = QHBoxLayout(frame)
            row.setContentsMargins(16, 12, 16, 12)
            row.setSpacing(12)
            dot = QLabel("●")
            dot.setStyleSheet(
                f"color: {active_style().success}; font-size: 12px;"
                if emulator.found
                else f"color: {active_style().accent}; font-size: 12px;"
            )
            row.addWidget(dot)
            text = QVBoxLayout()
            text.setSpacing(2)
            name = QLabel(emulator.name)
            name.setStyleSheet("font-weight: 700;")
            path = QLabel(emulator.executable or emulator.note or "Sin ruta configurada")
            path.setObjectName("muted")
            path.setWordWrap(True)
            path.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            text.addWidget(name)
            text.addWidget(path)
            row.addLayout(text, 1)
            browse = QPushButton("Examinar")
            browse.setObjectName("icon")
            browse.setCursor(Qt.PointingHandCursor)
            browse.clicked.connect(lambda _checked=False, key=emulator.key: self._browse_executable(key))
            row.addWidget(browse)
            layout.addWidget(frame)

        if not self.emulators:
            hint = QLabel("No hay emuladores detectados. Puedes indicar la ruta de cada uno a mano.")
            hint.setObjectName("tiny")
            hint.setWordWrap(True)
            layout.addWidget(hint)
        manage = QPushButton("Añadir o detectar emulador")
        manage.setObjectName("ghost")
        manage.setCursor(Qt.PointingHandCursor)
        manage.clicked.connect(self.manage_emulators)
        layout.addWidget(manage, 0, Qt.AlignLeft)

        layout.addWidget(SectionHeader("Compatibles por consola"))
        groups: dict[tuple[str, str], list[EmulatorProfile]] = {}
        for profile in self.profiles:
            groups.setdefault((profile.system_key, profile.system), []).append(profile)
        found_keys = {emulator.key for emulator in self.emulators if emulator.found}
        for (_key, label), items in sorted(groups.items(), key=lambda item: item[0][1].lower()):
            frame = QFrame()
            frame.setObjectName("tile")
            row = QHBoxLayout(frame)
            row.setContentsMargins(16, 10, 16, 10)
            row.setSpacing(12)
            title = QLabel(label)
            title.setStyleSheet("font-weight: 700;")
            title.setMinimumWidth(190)
            row.addWidget(title)
            names = QVBoxLayout()
            names.setSpacing(2)
            for profile in items:
                found = profile.key in found_keys
                color = active_style().success if found else active_style().accent
                mark = "●" if found else "○"
                exts = ", ".join(profile.rom_extensions) if profile.rom_extensions else "Port nativo"
                line = QLabel(f"{mark} {profile.name}  ({exts})")
                line.setStyleSheet(f"color: {color};")
                names.addWidget(line)
            row.addLayout(names, 1)
            layout.addWidget(frame)
        if not self.profiles:
            hint = QLabel("Sin perfiles compatibles todavía.")
            hint.setObjectName("tiny")
            layout.addWidget(hint)
        layout.addStretch(1)
        return container

    def _build_library_tab(self) -> QWidget:
        container, layout = self._make_tab_container()
        layout.addWidget(SectionHeader("Detección automática"))
        hint = QLabel(
            "Umbral analiza automáticamente todas las unidades y carpetas del equipo "
            "para localizar juegos, emuladores y ports de forma estricta."
        )
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        layout.addWidget(SectionHeader("Juegos de PC"))
        pc_text = QLabel(
            "Umbral busca ejecutables de PC en tus carpetas y comprueba el nombre en Steam, "
            "itch.io y PCGamingWiki antes de proponerlos. También detecta descargas recientes "
            "de ROMs y te avisa si falta el emulador."
        )
        pc_text.setObjectName("muted")
        pc_text.setWordWrap(True)
        layout.addWidget(pc_text)
        steam_check = QCheckBox("No proponer juegos que ya estén instalados en Steam")
        steam_check.setChecked(bool(self.store.settings.get("steam_scrape", True)))
        steam_check.toggled.connect(self._toggle_steam)
        layout.addWidget(steam_check)
        scan_pc = QPushButton("Buscar juegos de PC")
        scan_pc.setObjectName("ghost")
        scan_pc.setCursor(Qt.PointingHandCursor)
        scan_pc.clicked.connect(self.scan_pc_requested)
        layout.addWidget(scan_pc, 0, Qt.AlignLeft)

        layout.addWidget(SectionHeader("Logros y RetroAchievements"))
        ra_hint = QLabel(
            "Opcional: introduce tu usuario y Web API Key de RetroAchievements para mostrar logros en tus ROMs. "
            "Los logros de Steam se detectan localmente."
        )
        ra_hint.setObjectName("muted")
        ra_hint.setWordWrap(True)
        layout.addWidget(ra_hint)
        ra_row = QHBoxLayout()
        ra_row.setSpacing(8)
        self.ra_user_edit = QLineEdit(str(self.store.settings.get("ra_user", "")))
        self.ra_user_edit.setPlaceholderText("Usuario RetroAchievements")
        self.ra_key_edit = QLineEdit(str(self.store.settings.get("ra_key", "")))
        self.ra_key_edit.setPlaceholderText("Web API Key")
        self.ra_key_edit.setEchoMode(QLineEdit.Password)
        ra_btn = QPushButton("Sincronizar logros")
        ra_btn.setObjectName("ghost")
        ra_btn.setCursor(Qt.PointingHandCursor)
        ra_btn.clicked.connect(self._save_ra_credentials)
        ra_row.addWidget(self.ra_user_edit, 1)
        ra_row.addWidget(self.ra_key_edit, 1)
        ra_row.addWidget(ra_btn)
        layout.addLayout(ra_row)

        layout.addWidget(SectionHeader("Copias de partidas guardadas (Save Backup)"))
        save_hint = QLabel(
            "Umbral comprime en .zip las partidas guardadas al cerrar cada juego (conserva los últimos 5 backups) "
            "y puede copiarlas a tu carpeta en la nube (OneDrive, Google Drive, etc.)."
        )
        save_hint.setObjectName("muted")
        save_hint.setWordWrap(True)
        layout.addWidget(save_hint)
        cloud_row = QHBoxLayout()
        cloud_row.setSpacing(8)
        self.cloud_saves_edit = QLineEdit(str(self.store.settings.get("cloud_saves_dir", "")))
        self.cloud_saves_edit.setPlaceholderText("Carpeta de sincronización en la nube (opcional)")
        self.cloud_saves_edit.editingFinished.connect(self._save_cloud_dir)
        cloud_btn = QPushButton("Elegir carpeta…")
        cloud_btn.setObjectName("ghost")
        cloud_btn.setCursor(Qt.PointingHandCursor)
        cloud_btn.clicked.connect(self._browse_cloud_dir)
        cloud_row.addWidget(self.cloud_saves_edit, 1)
        cloud_row.addWidget(cloud_btn)
        layout.addLayout(cloud_row)

        layout.addStretch(1)
        return container

    def _build_appearance_tab(self) -> QWidget:
        from .style import STYLES
        from .widgets import StylePreview

        container, layout = self._make_tab_container()
        layout.addWidget(SectionHeader("Estilo visual"))
        current_style = active_style().key
        styles_grid = QGridLayout()
        styles_grid.setSpacing(12)
        for index, style in enumerate(STYLES):
            card = StylePreview(style, selected=(style.key == current_style))
            card.clicked.connect(self.style_changed.emit)
            styles_grid.addWidget(card, index // 2, index % 2)
        layout.addLayout(styles_grid)

        layout.addWidget(SectionHeader("Carátulas"))
        covers_text = QLabel(
            "Umbral descarga la carátula oficial de cada juego desde IGDB, Steam o itch.io. "
            "Si un juego aparece con un monograma, aún no tiene carátula."
        )
        covers_text.setObjectName("muted")
        covers_text.setWordWrap(True)
        layout.addWidget(covers_text)
        covers_button = QPushButton("Buscar carátulas de nuevo")
        covers_button.setObjectName("ghost")
        covers_button.setCursor(Qt.PointingHandCursor)
        covers_button.clicked.connect(self.covers_requested)
        layout.addWidget(covers_button, 0, Qt.AlignLeft)

        layout.addWidget(SectionHeader("Estantería 3D"))
        halo_check = QCheckBox("Mostrar halo de color alrededor de los juegos en la Estantería 3D")
        halo_check.setChecked(bool(self.store.settings.get("shelf_halo", True)))
        halo_check.toggled.connect(self._toggle_halo)
        self.halo_check = halo_check
        layout.addWidget(halo_check)

        sounds_check = QCheckBox("Sonidos sutiles en la estantería (navegación, giro y lanzamiento)")
        sounds_check.setChecked(bool(self.store.settings.get("ui_sounds", True)))
        sounds_check.toggled.connect(self._toggle_ui_sounds)
        self.sounds_check = sounds_check
        layout.addWidget(sounds_check)

        stage_row = QHBoxLayout()
        stage_row.setSpacing(10)
        stage_lbl = QLabel("Escenario / suelo 3D:")
        stage_row.addWidget(stage_lbl)
        stage_combo = QComboBox()
        stage_options = [
            ("default", "Cristal esmerilado (Tema)"),
            ("studio", "Estudio oscuro"),
            ("wood", "Madera oscura cálida"),
            ("synthwave", "Neón Synthwave"),
            ("dark_glass", "Obsidiana / Cristal negro"),
            ("led_showcase", "Vitrina LED"),
            ("minimal", "Minimalista mate"),
        ]
        for key, label in stage_options:
            stage_combo.addItem(label, key)
        cur_stage = str(self.store.settings.get("shelf_stage", "default"))
        idx = stage_combo.findData(cur_stage)
        stage_combo.setCurrentIndex(idx if idx >= 0 else 0)
        stage_combo.currentIndexChanged.connect(self._change_stage)
        self.stage_combo = stage_combo
        stage_row.addWidget(stage_combo)
        stage_row.addStretch(1)
        layout.addLayout(stage_row)

        layout.addWidget(SectionHeader("Animaciones"))
        reduce_anim_check = QCheckBox("Reducir animaciones (transiciones instantáneas)")
        reduce_anim_check.setChecked(bool(self.store.settings.get("reduce_animations", False)))
        reduce_anim_check.toggled.connect(self._toggle_reduce_animations)
        self.reduce_anim_check = reduce_anim_check
        layout.addWidget(reduce_anim_check)

        launch_anim_check = QCheckBox("Animación 3D al iniciar juego (abrir caja y girar disco)")
        launch_anim_check.setChecked(bool(self.store.settings.get("launch_animation", True)))
        launch_anim_check.toggled.connect(self._toggle_launch_animation)
        self.launch_anim_check = launch_anim_check
        layout.addWidget(launch_anim_check)

        fullscreen_check = QCheckBox("Iniciar Umbral en modo Consola / TV (pantalla completa)")
        fullscreen_check.setChecked(bool(self.store.settings.get("start_fullscreen", False)))
        fullscreen_check.toggled.connect(self._toggle_start_fullscreen)
        self.fullscreen_check = fullscreen_check
        layout.addWidget(fullscreen_check)
        layout.addStretch(1)
        return container

    def _build_maintenance_tab(self) -> QWidget:
        container, layout = self._make_tab_container()
        layout.addWidget(SectionHeader("Juegos ocultos"))
        hidden_ids = [str(item) for item in self.store.settings.get("hidden_games", []) if str(item)]
        hidden_paths = [str(item) for item in self.store.settings.get("hidden_paths", []) if str(item)]
        if not hidden_ids and not hidden_paths:
            empty_hidden = QLabel("No hay juegos ocultos.")
            empty_hidden.setObjectName("tiny")
            layout.addWidget(empty_hidden)
        else:
            for game_id in hidden_ids:
                frame = QFrame()
                frame.setObjectName("tile")
                row = QHBoxLayout(frame)
                row.setContentsMargins(16, 10, 16, 10)
                row.setSpacing(12)
                label = QLabel(game_id)
                label.setObjectName("muted")
                label.setWordWrap(True)
                row.addWidget(label, 1)
                restore = QPushButton("Restaurar")
                restore.setObjectName("icon")
                restore.setCursor(Qt.PointingHandCursor)
                restore.clicked.connect(
                    lambda _checked=False, value=game_id: self.unhide_game_requested.emit(value)
                )
                row.addWidget(restore)
                layout.addWidget(frame)
            for path_value in hidden_paths:
                frame = QFrame()
                frame.setObjectName("tile")
                row = QHBoxLayout(frame)
                row.setContentsMargins(16, 10, 16, 10)
                row.setSpacing(12)
                label = QLabel(f"{Path(path_value).name}  ·  {path_value}")
                label.setObjectName("muted")
                label.setWordWrap(True)
                row.addWidget(label, 1)
                restore = QPushButton("Restaurar")
                restore.setObjectName("icon")
                restore.setCursor(Qt.PointingHandCursor)
                restore.clicked.connect(
                    lambda _checked=False, value=path_value: self.unhide_path_requested.emit(value)
                )
                row.addWidget(restore)
                layout.addWidget(frame)

        layout.addWidget(SectionHeader("Datos y mantenimiento"))
        data_row = QHBoxLayout()
        data_row.setSpacing(10)
        open_data = QPushButton("Abrir carpeta de datos")
        open_data.setObjectName("ghost")
        open_data.setCursor(Qt.PointingHandCursor)
        open_data.clicked.connect(self.open_data)
        rescan = UmbralButton("Volver a detectar", icon_name="refresh", icon_size=14)
        rescan.setObjectName("ghost")
        rescan.setCursor(Qt.PointingHandCursor)
        rescan.refresh_icon()
        rescan.clicked.connect(self.rescan_requested)
        export = QPushButton("Exportar diagnóstico")
        export.setObjectName("ghost")
        export.setCursor(Qt.PointingHandCursor)
        export.clicked.connect(self.export_diagnostics)
        export_lib = QPushButton("Exportar biblioteca")
        export_lib.setObjectName("ghost")
        export_lib.setCursor(Qt.PointingHandCursor)
        export_lib.clicked.connect(self.export_library)
        import_lib = QPushButton("Importar biblioteca")
        import_lib.setObjectName("ghost")
        import_lib.setCursor(Qt.PointingHandCursor)
        import_lib.clicked.connect(self.import_library)
        export_zip_btn = QPushButton("Exportar copia (.zip)")
        export_zip_btn.setObjectName("ghost")
        export_zip_btn.setCursor(Qt.PointingHandCursor)
        export_zip_btn.clicked.connect(self.export_zip)
        import_zip_btn = QPushButton("Importar copia (.zip)")
        import_zip_btn.setObjectName("ghost")
        import_zip_btn.setCursor(Qt.PointingHandCursor)
        import_zip_btn.clicked.connect(self.import_zip)
        data_row.addWidget(open_data)
        data_row.addWidget(rescan)
        data_row.addWidget(export)
        data_row.addWidget(export_lib)
        data_row.addWidget(import_lib)
        data_row.addWidget(export_zip_btn)
        data_row.addWidget(import_zip_btn)
        data_row.addStretch(1)
        layout.addLayout(data_row)
        note = QLabel(
            "Umbral no mueve tus ROMs ni tus partidas. Solo guarda rutas, tiempos de juego y preferencias."
        )
        note.setObjectName("tiny")
        note.setWordWrap(True)
        layout.addWidget(note)
        layout.addStretch(1)
        return container

    def _open_release_page(self) -> None:
        if (
            self.available_update is not None
            and self.available_update.page_url.startswith("https://github.com/")
        ):
            QDesktopServices.openUrl(QUrl(self.available_update.page_url))

    def set_update_checking(self, checking: bool) -> None:
        self.update_checking = checking
        if checking:
            self.update_message = "Comprobando en GitHub…"
        self.refresh()

    def set_update_available(self, info: UpdateInfo) -> None:
        self.available_update = info
        self.update_checking = False
        self.update_downloading = False
        self.update_installing = False
        self.update_done_bytes = 0
        self.update_total_bytes = 0
        self.update_download_text = ""
        self.update_error = ""
        self.update_message = ""
        self.refresh()

    def set_update_downloading(self, done: int, total: int) -> None:
        self.update_downloading = True
        self.update_installing = False
        self.update_done_bytes = done
        self.update_total_bytes = total
        self.update_error = ""
        if self._update_progress_bar is not None:
            progress_text = apply_download_progress(self._update_progress_bar, done, total)
            self._update_progress_bar.setVisible(True)
        elif total > 0:
            from ..updater import format_download_progress

            progress_text = format_download_progress(done, total)
        elif done > 0:
            from ..updater import format_download_progress

            progress_text = format_download_progress(done, total)
        else:
            progress_text = "Solicitud recibida · conectando con GitHub…"
        if total > 0:
            percent = min(100, int(done * 100 / total))
            self.update_download_text = f"Descargando actualización: {progress_text}"
            btn_label = f"Descargando {percent} %…"
        elif done > 0:
            self.update_download_text = f"Descargando actualización: {progress_text}"
            btn_label = "Descargando…"
        else:
            self.update_download_text = progress_text
            btn_label = "Conectando…"
        if self._update_install_btn is not None:
            self._update_install_btn.setText(btn_label)
            self._update_install_btn.setEnabled(False)
        if self._update_later_btn is not None:
            self._update_later_btn.setEnabled(False)
        if self._update_status_note is not None:
            self._update_status_note.setText(self.update_download_text)
            self._update_status_note.setVisible(True)

    def set_update_installing(self) -> None:
        self.update_downloading = False
        self.update_installing = True
        self.update_error = ""
        self.update_download_text = (
            "Descarga completada · cerrando Umbral para instalar y reiniciar…"
        )
        if self._update_progress_bar is not None:
            self._update_progress_bar.setRange(0, 100)
            self._update_progress_bar.setValue(100)
            self._update_progress_bar.setVisible(True)
        if self._update_install_btn is not None:
            self._update_install_btn.setText("Instalando…")
            self._update_install_btn.setEnabled(False)
        if self._update_later_btn is not None:
            self._update_later_btn.setEnabled(False)
        if self._update_status_note is not None:
            self._update_status_note.setText(self.update_download_text)
            self._update_status_note.setVisible(True)

    def set_update_error(self, message: str) -> None:
        self.update_downloading = False
        self.update_installing = False
        self.update_done_bytes = 0
        self.update_total_bytes = 0
        self.update_download_text = ""
        self.update_error = message
        if self._update_progress_bar is not None:
            self._update_progress_bar.setVisible(False)
        if self._update_install_btn is not None:
            self._update_install_btn.setText("Reintentar")
            self._update_install_btn.setEnabled(True)
        if self._update_later_btn is not None:
            self._update_later_btn.setEnabled(True)
        if self._update_status_note is not None:
            self._update_status_note.setText(message)
            self._update_status_note.setVisible(True)

    def set_update_result(self, message: str) -> None:
        self.update_checking = False
        self.update_message = message
        self.refresh()

    def dismiss_update(self) -> None:
        version = self.available_update.version if self.available_update is not None else ""
        self.available_update = None
        self.update_downloading = False
        self.update_installing = False
        self.update_done_bytes = 0
        self.update_total_bytes = 0
        self.update_download_text = ""
        self.update_error = ""
        if version:
            self.update_message = (
                f"Versión {version} aplazada. Puedes comprobarla de nuevo cuando quieras."
            )
        else:
            self.update_message = (
                "Actualización aplazada. Puedes comprobarla de nuevo cuando quieras."
            )
        self.refresh()

    def _browse_executable(self, key: str) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Selecciona el ejecutable", "", executable_file_filter()
        )
        if path:
            self.store.settings.setdefault("emulator_paths", {})[key] = path
            self.store.save_settings()
            self.rescan_requested.emit()

    def _toggle_steam(self, checked: bool) -> None:
        self.store.settings["steam_scrape"] = bool(checked)
        self.store.save_settings()

    def _toggle_halo(self, checked: bool) -> None:
        self.store.settings["shelf_halo"] = bool(checked)
        self.store.save_settings()
        self.halo_changed.emit(bool(checked))

    def _toggle_ui_sounds(self, checked: bool) -> None:
        from .sfx import set_sounds_enabled

        self.store.settings["ui_sounds"] = bool(checked)
        self.store.save_settings()
        set_sounds_enabled(bool(checked))

    def _toggle_reduce_animations(self, checked: bool) -> None:
        self.store.settings["reduce_animations"] = bool(checked)
        self.store.save_settings()
        self.reduce_animations_changed.emit(bool(checked))

    def _toggle_launch_animation(self, checked: bool) -> None:
        self.store.settings["launch_animation"] = bool(checked)
        self.store.save_settings()

    def _toggle_start_fullscreen(self, checked: bool) -> None:
        self.store.settings["start_fullscreen"] = bool(checked)
        self.store.save_settings()

    def _save_ra_credentials(self) -> None:
        self.store.settings["ra_user"] = self.ra_user_edit.text().strip()
        self.store.settings["ra_key"] = self.ra_key_edit.text().strip()
        self.store.save_settings()
        self.sync_achievements_requested.emit()

    def _browse_cloud_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecciona carpeta de sincronización en la nube")
        if folder:
            self.cloud_saves_edit.setText(folder)
            self._save_cloud_dir()

    def _save_cloud_dir(self) -> None:
        self.store.settings["cloud_saves_dir"] = self.cloud_saves_edit.text().strip()
        self.store.save_settings()

    def _change_stage(self) -> None:
        stage = str(self.stage_combo.currentData() or "default")
        self.store.settings["shelf_stage"] = stage
        self.store.save_settings()
        self.stage_changed.emit(stage)

    def _add_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Selecciona una carpeta de juegos")
        if folder:
            folders = self.store.settings.setdefault("scan_folders", [])
            if folder not in folders:
                folders.append(folder)
                self.store.save_settings()
                self.rescan_requested.emit()

    def _remove_folder(self, folder: str) -> None:
        folders = self.store.settings.setdefault("scan_folders", [])
        if folder in folders:
            folders.remove(folder)
            self.store.save_settings()
            self.rescan_requested.emit()
