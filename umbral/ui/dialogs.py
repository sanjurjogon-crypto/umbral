from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..covers import _request_bytes, cover_path as cover_file_path, fetch_cover, search_cover_candidates, upscale_cover_bytes
from ..detect import clean_title, profile_for_rom
from ..downloads import Download, describe as describe_download, emulator_for
from ..hltb import fetch_hltb
from ..models import Emulator, Game, slugify
from ..paths import executable_file_filter
from ..rom_rules import is_ambiguous, validate_rom
from ..consoles import CONSOLE_EXTENSIONS, CONSOLES
from ..profiles import EmulatorProfile, all_profiles, profile_from_dict
from ..standalone import StandaloneCandidate, open_url
from ..store import Store
from ..synopsis import fetch_synopsis
from .cases import CASE_STYLE_CHOICES
from .style import active as active_style
from .theme import ACCENTS
from .widgets import CoverArt

SYSTEMS = CONSOLES

PLACEHOLDER_COMPANY_TEXT = {
    "epic games, inc.",
    "epic games",
    "unity technologies",
    "defaultcompany",
    "default company",
    "your company",
}



class GameDetailDialog(QDialog):
    play_requested = Signal(object)
    edit_requested = Signal(object)
    delete_requested = Signal(object)
    changed = Signal()

    def __init__(self, game: Game, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.game = game
        self.setWindowTitle(game.title)
        self.setModal(True)
        self.setMinimumSize(1020, 520)
        self.resize(1240, 560)

        body = QHBoxLayout(self)
        body.setContentsMargins(26, 26, 26, 26)
        body.setSpacing(26)

        cover = CoverArt(game, 240, 344)
        body.addWidget(cover, 0, Qt.AlignTop)

        right = QVBoxLayout()
        right.setSpacing(8)

        kicker = QLabel(game.system.upper())
        kicker.setObjectName("kicker")
        right.addWidget(kicker)

        title = QLabel(game.title)
        title.setObjectName("h1")
        title.setWordWrap(True)
        right.addWidget(title)

        subtitle = QLabel(game.subtitle or game.system)
        subtitle.setObjectName("muted")
        subtitle.setWordWrap(True)
        right.addWidget(subtitle)

        bits = []
        if game.year:
            bits.append(str(game.year))
        if game.genre:
            bits.append(game.genre)
        if game.emulator:
            bits.append(game.emulator)
        meta = QLabel("   ·   ".join(bits))
        meta.setObjectName("muted")
        right.addWidget(meta)

        divider = QLabel("")
        divider.setFixedHeight(10)
        right.addWidget(divider)

        description = QLabel(game.description or "Sin descripción todavía.")
        description.setObjectName("muted")
        description.setWordWrap(True)
        right.addWidget(description)

        if game.collections or game.tags:
            meta_parts: list[str] = []
            if game.collections:
                meta_parts.append("Colecciones: " + ", ".join(game.collections))
            if game.tags:
                meta_parts.append("Etiquetas: " + ", ".join(game.tags))
            tags_lbl = QLabel("   ·   ".join(meta_parts))
            tags_lbl.setObjectName("muted")
            tags_lbl.setWordWrap(True)
            right.addWidget(tags_lbl)

        right.addSpacing(8)
        stats = QHBoxLayout()
        stats.setSpacing(30)
        stats.addLayout(self._stat_block("Tiempo jugado", game.playtime_text))
        stats.addLayout(self._stat_block("Última sesión", game.last_played_text))
        stats.addLayout(self._stat_block("Sesiones", str(game.sessions)))
        if getattr(game, "hltb_main_hours", 0.0) > 0:
            hltb_str = f"{game.hltb_main_hours:g} h"
            if getattr(game, "hltb_100_hours", 0.0) > 0:
                hltb_str += f" · 100%: {game.hltb_100_hours:g} h"
            stats.addLayout(self._stat_block("Duración (HLTB)", hltb_str))
        right.addLayout(stats)

        ach_total = int(getattr(game, "achievements_total", 0) or 0)
        ach_unlocked = int(getattr(game, "achievements_unlocked", 0) or 0)
        if ach_total > 0:
            ach_row = QHBoxLayout()
            ach_row.setSpacing(10)
            ach_lbl = QLabel(f"Logros: {ach_unlocked} / {ach_total}")
            ach_lbl.setObjectName("muted")
            ach_bar = QProgressBar()
            ach_bar.setRange(0, ach_total)
            ach_bar.setValue(min(ach_unlocked, ach_total))
            ach_bar.setTextVisible(False)
            ach_bar.setFixedHeight(6)
            ach_row.addWidget(ach_lbl)
            ach_row.addWidget(ach_bar, 1)
            right.addLayout(ach_row)

        right.addSpacing(8)
        self.recipe_toggle = QPushButton("Ver receta de lanzamiento")
        self.recipe_toggle.setObjectName("icon")
        self.recipe_toggle.setCursor(Qt.PointingHandCursor)
        self.recipe_toggle.clicked.connect(self._toggle_recipe)
        right.addWidget(self.recipe_toggle, 0, Qt.AlignLeft)

        self.recipe = QTextEdit()
        self.recipe.setReadOnly(True)
        self.recipe.setFont(QFont("Consolas", 9))
        self.recipe.setFixedHeight(116)
        self.recipe.setVisible(False)
        self.recipe.setPlainText(self._recipe_text())
        right.addWidget(self.recipe)

        right.addStretch(1)

        actions_box = QVBoxLayout()
        actions_box.setSpacing(10)

        primary_row = QHBoxLayout()
        primary_row.setSpacing(10)
        play = QPushButton("Jugar ahora")
        play.setObjectName("primary")
        play.setCursor(Qt.PointingHandCursor)
        self._fit_button(play, primary=True)
        play.clicked.connect(self._play)
        edit = QPushButton("Editar ficha")
        edit.setObjectName("ghost")
        edit.setCursor(Qt.PointingHandCursor)
        self._fit_button(edit)
        edit.clicked.connect(self._edit)
        self.favorite_button = QPushButton()
        self.favorite_button.setObjectName("ghost")
        self.favorite_button.setCursor(Qt.PointingHandCursor)
        self.favorite_button.clicked.connect(self._toggle_favorite)
        self._update_favorite_button()
        self.progress_button = QPushButton()
        self.progress_button.setObjectName("ghost")
        self.progress_button.setCursor(Qt.PointingHandCursor)
        self.progress_button.clicked.connect(self._toggle_progress)
        self._update_progress_button()

        primary_row.addWidget(play)
        primary_row.addWidget(edit)
        primary_row.addWidget(self.favorite_button)
        primary_row.addWidget(self.progress_button)
        primary_row.addStretch(1)

        secondary_row = QHBoxLayout()
        secondary_row.setSpacing(10)
        folder = QPushButton("Abrir carpeta")
        folder.setObjectName("ghost")
        folder.setCursor(Qt.PointingHandCursor)
        self._fit_button(folder)
        folder.clicked.connect(self._open_folder)
        manual_btn = None
        if game.manual_path and Path(game.manual_path).is_file():
            manual_btn = QPushButton("Manual (PDF)")
            manual_btn.setObjectName("ghost")
            manual_btn.setCursor(Qt.PointingHandCursor)
            self._fit_button(manual_btn)
            manual_btn.clicked.connect(self._open_manual)
        remove = QPushButton("Quitar de Umbral")
        remove.setObjectName("ghost")
        remove.setCursor(Qt.PointingHandCursor)
        self._fit_button(remove)
        remove.clicked.connect(self._remove)
        close = QPushButton("Cerrar")
        close.setObjectName("ghost")
        close.setCursor(Qt.PointingHandCursor)
        self._fit_button(close)
        close.clicked.connect(self.reject)

        secondary_row.addWidget(folder)
        if manual_btn is not None:
            secondary_row.addWidget(manual_btn)
        secondary_row.addWidget(remove)
        secondary_row.addStretch(1)
        secondary_row.addWidget(close)

        actions_box.addLayout(primary_row)
        actions_box.addLayout(secondary_row)
        right.addLayout(actions_box)

        body.addLayout(right, 1)

    @staticmethod
    def _fit_button(button: QPushButton, primary: bool = False) -> None:
        from PySide6.QtGui import QFontMetrics

        button.ensurePolished()
        style = active_style()
        font = QFont(style.heading_font or "Cinzel")
        font.setPixelSize(12)
        if primary:
            font.setWeight(QFont.DemiBold)
        font.setLetterSpacing(QFont.AbsoluteSpacing, 2.0 if primary else 1.5)
        text = button.text().upper()
        text_w = QFontMetrics(font).horizontalAdvance(text)
        padding = 54 if primary else 42
        width = max(button.sizeHint().width(), text_w + padding)
        button.setMinimumWidth(width)
        button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def _stat_block(self, label: str, value: str) -> QVBoxLayout:
        block = QVBoxLayout()
        block.setSpacing(2)
        value_label = QLabel(value)
        value_label.setStyleSheet("font-size: 15px; font-weight: 700;")
        label_widget = QLabel(label)
        label_widget.setObjectName("muted")
        label_widget.setStyleSheet("font-size: 11px;")
        block.addWidget(value_label)
        block.addWidget(label_widget)
        return block

    def _recipe_text(self) -> str:
        lines = [
            f"Comando: {self.game.command_preview}",
            f"Carpeta: {self.game.working_dir or '(sin carpeta)'}",
        ]
        if self.game.rom_path:
            lines.append(f"Juego: {self.game.rom_path}")
        if self.game.notes:
            lines.append(f"Notas: {self.game.notes}")
        return "\n".join(lines)

    def _toggle_recipe(self) -> None:
        visible = not self.recipe.isVisible()
        self.recipe.setVisible(visible)
        self.recipe_toggle.setText("Ocultar receta de lanzamiento" if visible else "Ver receta de lanzamiento")
        screen = self.screen()
        limit = screen.availableGeometry().height() - 80 if screen else 900
        target = self.height() + (124 if visible else -124)
        self.resize(self.width(), max(520, min(target, limit)))

    def _update_favorite_button(self) -> None:
        self.favorite_button.setText("★  En favoritos" if self.game.favorite else "☆  Favorito")
        self._fit_button(self.favorite_button)

    def _toggle_favorite(self) -> None:
        self.game.favorite = not self.game.favorite
        self._update_favorite_button()
        self.changed.emit()

    def _update_progress_button(self) -> None:
        text = "✓  Terminado" if self.game.progress == "finished" else "Marcar terminado"
        self.progress_button.setText(text)
        self._fit_button(self.progress_button)

    def _toggle_progress(self) -> None:
        self.game.progress = "" if self.game.progress == "finished" else "finished"
        self._update_progress_button()
        self.changed.emit()

    def _play(self) -> None:
        self.play_requested.emit(self.game)
        self.accept()

    def _edit(self) -> None:
        self.edit_requested.emit(self.game)
        self.accept()

    def _remove(self) -> None:
        answer = QMessageBox.question(
            self,
            "Quitar de Umbral",
            f"¿Quitar «{self.game.title}» de la biblioteca?\n\n"
            "No se borra ningún archivo del juego.",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        if answer != QMessageBox.Yes:
            return
        self.delete_requested.emit(self.game)
        self.accept()

    def _open_manual(self) -> None:
        if not self.game.manual_path or not Path(self.game.manual_path).is_file():
            return
        try:
            if hasattr(os, "startfile"):
                os.startfile(self.game.manual_path)
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(self.game.manual_path))
        except OSError:
            pass

    def _open_folder(self) -> None:
        candidates: list[str] = []
        if self.game.rom_path:
            rom = Path(self.game.rom_path)
            candidates.append(str(rom if rom.is_dir() else rom.parent))
        if self.game.working_dir:
            candidates.append(self.game.working_dir)
        if self.game.executable:
            candidates.append(str(Path(self.game.executable).parent))
        for folder in candidates:
            try:
                if folder and Path(folder).is_dir():
                    if hasattr(os, "startfile"):
                        os.startfile(folder)
                    else:
                        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
                    return
            except OSError:
                continue


class AddGameDialog(QDialog):
    def __init__(
        self,
        parent: Optional[QWidget] = None,
        game: Optional[Game] = None,
        store: Optional[Store] = None,
        emulators: Optional[list[Emulator]] = None,
    ) -> None:
        super().__init__(parent)
        self._existing = game
        self._game: Optional[Game] = None
        self._store = store
        self._emulators = list(emulators or [])
        self._filling = False
        self._auto_title = ""
        self._auto_arguments = ""
        self._auto_subtitle = ""
        self._initial_minutes = (game.playtime_seconds // 60) if game else 0
        self.setWindowTitle("Editar juego" if game else "Añadir juego")
        self.setModal(True)
        self.setMinimumWidth(690)

        body = QVBoxLayout(self)
        body.setContentsMargins(26, 24, 26, 22)
        body.setSpacing(12)

        title = QLabel("Editar juego" if game else "Añadir un juego")
        title.setObjectName("h2")
        body.addWidget(title)

        intro = QLabel(
            "Elige el archivo del juego o el ejecutable del port. Umbral rellena el sistema "
            "y busca el emulador instalado."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        body.addWidget(intro)

        basics = QGridLayout()
        basics.setHorizontalSpacing(14)
        basics.setVerticalSpacing(10)
        basics.setColumnStretch(1, 1)

        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText("Se rellena con el nombre del archivo")
        self.rom_edit = QLineEdit()
        self.rom_edit.setPlaceholderText("Archivo de ROM (.rvz, .3ds, .iso, .bin…) o el .exe de un port")
        self.rom_edit.editingFinished.connect(self._auto_fill)
        self.system_combo = QComboBox()
        for label, key in SYSTEMS:
            self.system_combo.addItem(label, key)
        self.system_combo.currentIndexChanged.connect(self._suggest_emulator)
        self.exe_edit = QLineEdit()
        self.exe_edit.setPlaceholderText("Ejecutable del emulador o del port")

        self._row(basics, 0, "Archivo del juego", self._rom_row())
        self._row(basics, 1, "Título", self.title_edit)
        self._row(basics, 2, "Sistema", self.system_combo)
        self._row(basics, 3, "Ejecutable", self._file_row(self.exe_edit, "exe"))
        body.addLayout(basics)

        self.status = QLabel("")
        self.status.setObjectName("tiny")
        self.status.setWordWrap(True)
        body.addWidget(self.status)

        self.advanced_button = QPushButton("Más opciones")
        self.advanced_button.setObjectName("ghost")
        self.advanced_button.setCheckable(True)
        self.advanced_button.setCursor(Qt.PointingHandCursor)
        self.advanced_button.toggled.connect(self._toggle_advanced)
        body.addWidget(self.advanced_button, 0, Qt.AlignLeft)

        self.advanced = QWidget()
        grid = QGridLayout(self.advanced)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        self.subtitle_edit = QLineEdit()
        self.subtitle_edit.setPlaceholderText("Se rellena con el sistema")
        self.working_edit = QLineEdit()
        self.arguments_edit = QPlainTextEdit()
        self.arguments_edit.setFixedHeight(68)
        self.arguments_edit.setPlaceholderText("Un argumento por línea. Usa {rom} para la ruta del juego.")
        self.genre_edit = QLineEdit()
        self.year_spin = QSpinBox()
        self.year_spin.setRange(0, 2100)
        self.year_spin.setSpecialValueText("Sin año")
        self.description_edit = QPlainTextEdit()
        self.description_edit.setFixedHeight(74)
        self.accent_combo = QComboBox()
        for name, color in ACCENTS:
            self.accent_combo.addItem(name, color)
        self.case_style_combo = QComboBox()
        for style_key, style_label in CASE_STYLE_CHOICES:
            self.case_style_combo.addItem(style_label, style_key)
        self.case_color_combo = QComboBox()
        for cname, chex in (
            ("Automático (por consola)", ""),
            ("Azul PS4 / Blu-ray", "#1d4ed8"),
            ("Negro mate", "#18181b"),
            ("Plateado Steelbook", "#64748b"),
            ("Rojo Nintendo Switch", "#dc2626"),
            ("Verde Xbox", "#15803d"),
            ("Dorado Edición Coleccionista", "#d97706"),
            ("Morado GameCube", "#6d28d9"),
            ("Transparente Cristal", "#94a3b8"),
        ):
            self.case_color_combo.addItem(cname, chex)
        self.disc_label_edit = QLineEdit()
        self.disc_label_edit.setPlaceholderText("Opcional · imagen para la etiqueta del disco/cartucho")
        self.stickers_edit = QLineEdit()
        self.stickers_edit.setPlaceholderText("Separadas por comas, ej: GOTY, Favorito, Coleccionista")
        self.ost_edit = QLineEdit()
        self.ost_edit.setPlaceholderText("Opcional · música MP3/OGG/WAV al seleccionar el juego")
        self.save_dir_edit = QLineEdit()
        self.save_dir_edit.setPlaceholderText("Opcional · carpeta de partidas guardadas para backup automático")
        self.cover_edit = QLineEdit()
        self.cover_edit.setPlaceholderText("Opcional · deja vacío para buscarla automáticamente")
        self.back_cover_edit = QLineEdit()
        self.back_cover_edit.setPlaceholderText("Opcional · imagen para la contracaratula 3D")
        self.manual_edit = QLineEdit()
        self.manual_edit.setPlaceholderText("Opcional · archivo PDF del manual")
        self.collections_edit = QLineEdit()
        self.collections_edit.setPlaceholderText("Separadas por comas, ej: Pendientes, Saga Zelda")
        self.tags_edit = QLineEdit()
        self.tags_edit.setPlaceholderText("Separadas por comas, ej: co-op, indie, favorito")
        self.progress_combo = QComboBox()
        self.progress_combo.addItem("Automático", "")
        self.progress_combo.addItem("En curso", "playing")
        self.progress_combo.addItem("Terminado", "finished")
        self.playtime_spin = QSpinBox()
        self.playtime_spin.setRange(0, 999_999)
        self.playtime_spin.setSuffix(" min")
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setFixedHeight(56)
        self.notes_edit.setPlaceholderText("Notas personales o detalles del juego")
        self._row(grid, 0, "Subtítulo", self.subtitle_edit)
        self._row(grid, 1, "Carpeta de trabajo", self._file_row(self.working_edit, "dir"))
        self._row(grid, 2, "Argumentos", self.arguments_edit)
        self._row(grid, 3, "Género", self.genre_edit)
        self._row(grid, 4, "Año", self.year_spin)
        self._row(grid, 5, "Descripción", self.description_edit)
        self._row(grid, 6, "Color", self.accent_combo)
        cover_row = QWidget()
        cover_row_lay = QHBoxLayout(cover_row)
        cover_row_lay.setContentsMargins(0, 0, 0, 0)
        cover_row_lay.setSpacing(6)
        cover_row_lay.addWidget(self._file_row(self.cover_edit, "image"), 1)
        pick_cover_btn = QPushButton("Elegir online…")
        pick_cover_btn.setCursor(Qt.PointingHandCursor)
        pick_cover_btn.clicked.connect(self._open_cover_picker)
        cover_row_lay.addWidget(pick_cover_btn)
        enrich_btn = QPushButton("Completar ficha online")
        enrich_btn.setCursor(Qt.PointingHandCursor)
        enrich_btn.clicked.connect(self._enrich_online)
        cover_row_lay.addWidget(enrich_btn)
        self._row(grid, 7, "Carátula", cover_row)
        self._row(grid, 8, "Estilo de carcasa", self.case_style_combo)
        self._row(grid, 9, "Color de carcasa", self.case_color_combo)
        self._row(grid, 10, "Etiqueta de disco", self._file_row(self.disc_label_edit, "image"))
        self._row(grid, 11, "Pegatinas 3D", self.stickers_edit)
        self._row(grid, 12, "Contracaratula", self._file_row(self.back_cover_edit, "image"))
        self._row(grid, 13, "Manual (PDF)", self._file_row(self.manual_edit, "pdf"))
        self._row(grid, 14, "Música (OST)", self._file_row(self.ost_edit, "audio"))
        self._row(grid, 15, "Carpeta de partidas", self._file_row(self.save_dir_edit, "dir"))
        self._row(grid, 16, "Colecciones", self.collections_edit)
        self._row(grid, 17, "Etiquetas", self.tags_edit)
        self._row(grid, 18, "Estado", self.progress_combo)
        self._row(grid, 19, "Tiempo jugado", self.playtime_spin)
        self._row(grid, 20, "Notas", self.notes_edit)

        self._adv_scroll = QScrollArea()
        self._adv_scroll.setWidgetResizable(True)
        self._adv_scroll.setFrameShape(QFrame.NoFrame)
        self._adv_scroll.setWidget(self.advanced)
        self._adv_scroll.setMaximumHeight(280)
        self._adv_scroll.hide()
        body.addWidget(self._adv_scroll)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.setObjectName("ghost")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        save = QPushButton("Guardar")
        save.setObjectName("primary")
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        body.addLayout(buttons)

        if game:
            self._fill(game)

    def _row(self, grid: QGridLayout, row: int, label: str, field: QWidget) -> None:
        label_widget = QLabel(label)
        label_widget.setObjectName("muted")
        label_widget.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        grid.addWidget(label_widget, row, 0)
        grid.addWidget(field, row, 1)

    def _file_row(self, line_edit: QLineEdit, mode: str) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(line_edit, 1)
        browse = QPushButton("Examinar")
        browse.setObjectName("icon")
        browse.setCursor(Qt.PointingHandCursor)
        if mode == "exe":
            browse.clicked.connect(lambda: self._browse_file(line_edit, executable_file_filter()))
        elif mode == "image":
            browse.clicked.connect(
                lambda: self._browse_file(
                    line_edit,
                    "Imágenes (*.png *.jpg *.jpeg *.webp *.bmp);;Todos los archivos (*)",
                )
            )
        elif mode == "pdf":
            browse.clicked.connect(
                lambda: self._browse_file(
                    line_edit,
                    "Documentos PDF (*.pdf);;Todos los archivos (*)",
                )
            )
        elif mode == "audio":
            browse.clicked.connect(
                lambda: self._browse_file(
                    line_edit,
                    "Audio (*.mp3 *.ogg *.wav *.flac);;Todos los archivos (*)",
                )
            )
        else:
            browse.clicked.connect(lambda: self._browse_dir(line_edit))
        row.addWidget(browse)
        return container

    def _rom_row(self) -> QWidget:
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        row.addWidget(self.rom_edit, 1)
        file_button = QPushButton("Archivo")
        file_button.setObjectName("icon")
        file_button.setCursor(Qt.PointingHandCursor)
        file_button.clicked.connect(self._browse_game_file)
        folder_button = QPushButton("Carpeta")
        folder_button.setObjectName("icon")
        folder_button.setCursor(Qt.PointingHandCursor)
        folder_button.clicked.connect(self._browse_game_folder)
        row.addWidget(file_button)
        row.addWidget(folder_button)
        return container

    def _game_file_filter(self) -> str:
        extensions = sorted(
            {extension.lstrip(".") for profile in self._profiles() for extension in profile.rom_extensions}
        )
        patterns = " ".join(f"*.{extension}" for extension in extensions)
        if os.name == "nt":
            return f"Juegos y ejecutables ({patterns} *.exe);;Todos los archivos (*)"
        return f"Todos los archivos (*);;Juegos y ROMs ({patterns} *.AppImage *.sh *.x86_64 *.exe)"

    def _browse_game_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Selecciona el juego", "", self._game_file_filter()
        )
        if path:
            self.rom_edit.setText(path)
            self._auto_fill()

    def _browse_game_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Selecciona la carpeta del juego")
        if path:
            self.rom_edit.setText(path)
            self._auto_fill()

    def _browse_file(self, line_edit: QLineEdit, file_filter: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Selecciona un archivo", "", file_filter)
        if path:
            line_edit.setText(path)

    def _browse_dir(self, line_edit: QLineEdit) -> None:
        path = QFileDialog.getExistingDirectory(self, "Selecciona una carpeta")
        if path:
            line_edit.setText(path)

    def _profiles(self):
        settings = self._store.settings if self._store is not None else {}
        return all_profiles(settings)

    def _auto_fill(self) -> None:
        if self._filling or self._existing is not None:
            return
        raw = self.rom_edit.text().strip()
        if not raw:
            return
        path = Path(raw)
        profiles = self._profiles()
        suffix = path.suffix.lower()
        profile = None
        if suffix == ".exe":
            name = path.name.lower()
            profile = next((item for item in profiles if name in item.wanted_names), None)
        else:
            profile = profile_for_rom(path, profiles)

        self._filling = True
        try:
            if profile is not None:
                index = self.system_combo.findData(profile.system_key)
                if index >= 0:
                    self.system_combo.setCurrentIndex(index)
            elif suffix != ".exe":
                keys = [key for key, exts in CONSOLE_EXTENSIONS.items() if suffix in exts]
                if len(keys) == 1:
                    index = self.system_combo.findData(keys[0])
                    if index >= 0:
                        self.system_combo.setCurrentIndex(index)

            if not self.title_edit.text().strip() or self.title_edit.text() == self._auto_title:
                title = self._title_for(path, profile)
                self.title_edit.setText(title)
                self._auto_title = title

            system_key = str(self.system_combo.currentData() or "otros")
            if suffix == ".exe":
                if profile is None:
                    pc_index = self.system_combo.findData("pc")
                    if pc_index >= 0:
                        self.system_combo.setCurrentIndex(pc_index)
                    system_key = "pc"
                self.exe_edit.setText(str(path))
                if not self.subtitle_edit.text().strip() and profile is not None:
                    self.subtitle_edit.setText(f"{profile.system} · {profile.name}")
                if profile is not None:
                    self.status.setText(f"Port detectado: {profile.name}.")
                else:
                    self.status.setText("Juego de PC: se lanzará este ejecutable.")
            else:
                emulator = self._detected_emulator(system_key)
                if emulator is not None:
                    self.exe_edit.setText(emulator.executable)
                    emulator_profile = next(
                        (item for item in profiles if item.key == emulator.key), None
                    )
                    cur_args = self.arguments_edit.toPlainText().strip()
                    if (
                        emulator_profile is not None
                        and (not cur_args or cur_args == self._auto_arguments)
                    ):
                        args_text = chr(10).join(emulator_profile.arguments)
                        self.arguments_edit.setPlainText(args_text)
                        self._auto_arguments = args_text.strip()
                    cur_sub = self.subtitle_edit.text().strip()
                    if (
                        emulator_profile is not None
                        and (not cur_sub or cur_sub == self._auto_subtitle)
                    ):
                        sub_text = f"{emulator_profile.system} · {emulator_profile.name}"
                        self.subtitle_edit.setText(sub_text)
                        self._auto_subtitle = sub_text
                    self.status.setText(
                        f"Sistema {self.system_combo.currentText()} · emulador {emulator.name}."
                    )
                else:
                    self.status.setText(
                        f"Sistema {self.system_combo.currentText()}. No hay emulador detectado; "
                        "indícalo tú si hace falta."
                    )
        finally:
            self._filling = False

    def _title_for(self, path: Path, profile) -> str:
        ports = {
            "hookshot": "The Legend of Zelda: Ocarina of Time",
            "dusklight": "The Legend of Zelda: Twilight Princess",
            "soh": "The Legend of Zelda: Ocarina of Time (Ship of Harkinian)",
        }
        if profile is not None and profile.key in ports:
            return ports[profile.key]
        return clean_title(path.name)

    def _detected_emulator(self, system_key: str):
        for emulator in self._emulators:
            if not emulator.found or emulator.system_key != system_key:
                continue
            if emulator.executable and Path(emulator.executable).is_file():
                return emulator
        return None

    def _suggest_emulator(self, _index: int = 0) -> None:
        if self._filling or self._existing is not None:
            return
        if self.exe_edit.text().strip():
            return
        system_key = str(self.system_combo.currentData() or "")
        emulator = self._detected_emulator(system_key)
        if emulator is not None:
            self.exe_edit.setText(emulator.executable)

    def _toggle_advanced(self, checked: bool) -> None:
        if hasattr(self, "_adv_scroll"):
            if checked:
                screen = self.screen() or (
                    self.parentWidget().screen() if self.parentWidget() else None
                )
                avail_h = screen.availableGeometry().height() if screen else 720
                self._adv_scroll.setFixedHeight(min(280, max(120, avail_h - 490)))
            self._adv_scroll.setVisible(checked)
        self.advanced.setVisible(checked)
        self.advanced_button.setText("Menos opciones" if checked else "Más opciones")
        if self.layout() is not None:
            self.layout().activate()
        self.adjustSize()
        screen = self.screen()
        max_h = (screen.availableGeometry().height() - 40) if screen else self.sizeHint().height()
        self.resize(max(self.minimumWidth(), self.width()), min(self.sizeHint().height(), max_h))

    def _fill(self, game: Game) -> None:
        self.title_edit.setText(game.title)
        index = self.system_combo.findData(game.system_key)
        self.system_combo.setCurrentIndex(index if index >= 0 else 0)
        self.rom_edit.setText(game.rom_path)
        self.subtitle_edit.setText(game.subtitle)
        self.exe_edit.setText(game.executable)
        self.working_edit.setText(game.working_dir)
        self.arguments_edit.setPlainText(chr(10).join(game.arguments))
        self.genre_edit.setText(game.genre)
        self.year_spin.setValue(game.year or 0)
        self.description_edit.setPlainText(game.description)
        accent_index = self.accent_combo.findData(game.accent)
        self.accent_combo.setCurrentIndex(accent_index if accent_index >= 0 else 0)
        style_index = self.case_style_combo.findData(getattr(game, "case_style", ""))
        self.case_style_combo.setCurrentIndex(style_index if style_index >= 0 else 0)
        cc_index = self.case_color_combo.findData(getattr(game, "case_color", ""))
        self.case_color_combo.setCurrentIndex(cc_index if cc_index >= 0 else 0)
        self.disc_label_edit.setText(getattr(game, "disc_label_path", ""))
        self.stickers_edit.setText(", ".join(getattr(game, "stickers", []) or []))
        self.ost_edit.setText(getattr(game, "ost_path", ""))
        self.save_dir_edit.setText(getattr(game, "save_dir", ""))
        self.cover_edit.setText(game.cover)
        self.back_cover_edit.setText(game.back_cover)
        self.manual_edit.setText(game.manual_path)
        self.collections_edit.setText(", ".join(game.collections))
        self.tags_edit.setText(", ".join(game.tags))
        progress_index = self.progress_combo.findData(game.progress)
        self.progress_combo.setCurrentIndex(progress_index if progress_index >= 0 else 0)
        self.playtime_spin.setValue(self._initial_minutes)
        self.notes_edit.setPlainText(game.notes)
        if (
            game.working_dir
            or game.arguments
            or game.genre
            or game.year
            or game.description
            or game.cover
            or game.back_cover
            or getattr(game, "case_style", "")
            or game.manual_path
            or game.collections
            or game.tags
            or game.progress
            or game.notes
            or game.playtime_seconds
        ):
            self.advanced_button.setChecked(True)

    def _save(self) -> None:
        title = self.title_edit.text().strip()
        executable = self.exe_edit.text().strip()
        rom = self.rom_edit.text().strip()
        if not title:
            QMessageBox.warning(self, "Falta el título", "Escribe un título para el juego.")
            return
        if not executable and not rom:
            QMessageBox.warning(
                self,
                "Falta el juego",
                "Indica el archivo del juego o el ejecutable del emulador o del port.",
            )
            return

        system_label = self.system_combo.currentText().strip() or "Otro"
        system_key = str(self.system_combo.currentData() or "otros")
        if rom and executable and rom == executable and system_key in {"pc", "ports"}:
            rom = ""
        if rom:
            rom_path = Path(rom)
            if rom_path.is_file():
                suffix = rom_path.suffix.lower()
                known = {
                    extension
                    for profile in self._profiles()
                    for extension in profile.rom_extensions
                }
                invalid_rom = (
                    suffix not in {".iso", ".chd"}
                    and is_ambiguous(rom_path)
                    and not validate_rom(
                        rom_path, "" if system_key == "otros" else system_key
                    )
                )
                unknown = suffix != ".exe" and suffix not in known
                if invalid_rom or unknown:
                    reason = (
                        "no parece una ROM válida para el sistema elegido"
                        if invalid_rom
                        else "no tiene una extensión de ROM conocida"
                    )
                    answer = QMessageBox.question(
                        self,
                        "Archivo poco habitual",
                        f"{rom_path.name} {reason}.\n\n"
                        "Puede ser un archivo de datos, un documento o una ROM dañada. "
                        "¿Añadirlo igualmente?",
                        QMessageBox.Yes | QMessageBox.No,
                        QMessageBox.No,
                    )
                    if answer != QMessageBox.Yes:
                        return
        arguments = [
            line.strip()
            for line in self.arguments_edit.toPlainText().splitlines()
            if line.strip()
        ]
        accent = str(self.accent_combo.currentData() or "#E9B949")
        subtitle = self.subtitle_edit.text().strip() or system_label
        genre = self.genre_edit.text().strip()
        year = self.year_spin.value() or None
        description = self.description_edit.toPlainText().strip()
        working_dir = self.working_edit.text().strip()
        if not working_dir and executable:
            working_dir = str(Path(executable).parent)
        cover = self.cover_edit.text().strip()
        if cover and not Path(cover).is_file():
            QMessageBox.warning(
                self, "Carátula no encontrada", f"No existe la imagen indicada:\n{cover}"
            )
            return
        back_cover = self.back_cover_edit.text().strip()
        if back_cover and not Path(back_cover).is_file():
            QMessageBox.warning(
                self, "Contracaratula no encontrada", f"No existe la imagen indicada:\n{back_cover}"
            )
            return
        manual_path = self.manual_edit.text().strip()
        if manual_path and not Path(manual_path).is_file():
            QMessageBox.warning(
                self, "Manual no encontrado", f"No existe el archivo indicado:\n{manual_path}"
            )
            return
        collections = [
            item.strip() for item in self.collections_edit.text().split(",") if item.strip()
        ]
        tags = [item.strip() for item in self.tags_edit.text().split(",") if item.strip()]
        progress = str(self.progress_combo.currentData() or "")
        minutes = int(self.playtime_spin.value())
        notes = self.notes_edit.toPlainText().strip()
        if self._existing:
            game = self._existing
            game.title = title
            game.system = system_label
            game.system_key = system_key
            game.subtitle = subtitle
            game.executable = executable
            game.rom_path = rom
            game.working_dir = working_dir
            game.arguments = arguments
            game.genre = genre
            game.year = year
            game.description = description
            game.accent = accent
            game.cover = cover
            game.back_cover = back_cover
            game.case_style = str(self.case_style_combo.currentData() or "")
            game.case_color = str(self.case_color_combo.currentData() or "")
            game.disc_label_path = self.disc_label_edit.text().strip()
            game.stickers = [s.strip() for s in self.stickers_edit.text().split(",") if s.strip()]
            game.ost_path = self.ost_edit.text().strip()
            game.save_dir = self.save_dir_edit.text().strip()
            game.manual_path = manual_path
            game.collections = list(dict.fromkeys(collections))
            game.tags = list(dict.fromkeys(tags))
            game.progress = progress
            game.notes = notes
            if minutes != self._initial_minutes:
                game.playtime_seconds = minutes * 60
        else:
            game = Game(
                id=slugify(f"{system_key}-{title}-manual-{time.time_ns() // 1_000_000}"),
                title=title,
                system=system_label,
                system_key=system_key,
                subtitle=subtitle,
                executable=executable,
                rom_path=rom,
                working_dir=working_dir,
                arguments=arguments,
                genre=genre,
                year=year,
                description=description,
                accent=accent,
                cover=cover,
                back_cover=back_cover,
                case_style=str(self.case_style_combo.currentData() or ""),
                case_color=str(self.case_color_combo.currentData() or ""),
                disc_label_path=self.disc_label_edit.text().strip(),
                stickers=[s.strip() for s in self.stickers_edit.text().split(",") if s.strip()],
                ost_path=self.ost_edit.text().strip(),
                save_dir=self.save_dir_edit.text().strip(),
                manual_path=manual_path,
                collections=list(dict.fromkeys(collections)),
                tags=list(dict.fromkeys(tags)),
                progress=progress,
                playtime_seconds=minutes * 60,
                source="manual",
                notes=notes,
            )
        self._game = game
        super().accept()

    def game(self) -> Optional[Game]:
        return self._game

    def _open_cover_picker(self) -> None:
        title = self.title_edit.text().strip() or (self._existing.title if self._existing else "")
        if not title:
            QMessageBox.information(self, "Falta título", "Escribe primero el título del juego.")
            return
        sys_key = str(self.system_combo.currentData() or "pc")
        temp_game = self._existing or Game(
            id=slugify(f"{sys_key}-{title}"),
            title=title,
            system=self.system_combo.currentText(),
            system_key=sys_key,
        )
        dlg = CoverPickerDialog(temp_game, query_override=title, parent=self)
        if dlg.exec() == QDialog.Accepted and dlg.selected_path:
            self.cover_edit.setText(dlg.selected_path)

    def _enrich_online(self) -> None:
        title = self.title_edit.text().strip() or (self._existing.title if self._existing else "")
        if not title:
            QMessageBox.information(self, "Falta título", "Escribe primero el título del juego.")
            return
        sys_key = str(self.system_combo.currentData() or "pc")
        temp_game = self._existing or Game(
            id=slugify(f"{sys_key}-{title}"),
            title=title,
            system=self.system_combo.currentText(),
            system_key=sys_key,
        )
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            updated = []
            if not self.cover_edit.text().strip():
                cover = fetch_cover(temp_game)
                if cover is not None:
                    self.cover_edit.setText(str(cover))
                    updated.append("carátula")
            if not self.description_edit.toPlainText().strip():
                synopsis = fetch_synopsis(temp_game)
                if synopsis:
                    self.description_edit.setPlainText(synopsis)
                    updated.append("sinopsis")
            hltb = fetch_hltb(title)
            if hltb and self._existing is not None:
                self._existing.hltb_main_hours, self._existing.hltb_extra_hours, self._existing.hltb_100_hours = hltb
                updated.append(f"HLTB ({hltb[0]:g} h)")
        finally:
            QApplication.restoreOverrideCursor()
        if updated:
            QMessageBox.information(self, "Ficha completada", "Datos obtenidos: " + ", ".join(updated) + ".")
        else:
            QMessageBox.information(self, "Sin cambios", "No se encontraron datos nuevos para este título.")


class CustomEmulatorDialog(QDialog):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.data: dict[str, object] = {}
        self.setWindowTitle("Añadir emulador propio")
        self.setModal(True)
        self.setMinimumWidth(560)
        body = QVBoxLayout(self)
        body.setContentsMargins(24, 22, 24, 20)
        body.setSpacing(12)

        title = QLabel("Añadir emulador propio")
        title.setObjectName("h2")
        body.addWidget(title)
        intro = QLabel(
            "Dinos qué consola emula y cómo se lanza. Aparecerá en los compatibles de esa consola."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        body.addWidget(intro)

        self.console_combo = QComboBox()
        for label, key in CONSOLES:
            self.console_combo.addItem(label, key)
        self.console_combo.currentIndexChanged.connect(self._fill_extensions)
        body.addWidget(self._field("Consola", self.console_combo))

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("Nombre del emulador")
        body.addWidget(self._field("Nombre", self.name_edit))

        self.exe_edit = QLineEdit()
        self.exe_edit.setPlaceholderText("Ruta del ejecutable del emulador")
        exe_row = QWidget()
        exe_layout = QHBoxLayout(exe_row)
        exe_layout.setContentsMargins(0, 0, 0, 0)
        exe_layout.setSpacing(8)
        exe_layout.addWidget(self.exe_edit, 1)
        browse = QPushButton("Examinar")
        browse.setObjectName("ghost")
        browse.setCursor(Qt.PointingHandCursor)
        browse.clicked.connect(self._browse)
        exe_layout.addWidget(browse)
        body.addWidget(self._field("Ejecutable", exe_row))

        self.args_edit = QLineEdit("{rom}")
        body.addWidget(self._field("Argumentos", self.args_edit))

        self.ext_edit = QLineEdit()
        self.ext_edit.setPlaceholderText(".gba .zip")
        body.addWidget(self._field("Extensiones de ROM", self.ext_edit))

        note = QLabel(
            "Usa {rom} donde quieras la ruta del juego. Las extensiones van separadas por espacios o comas."
        )
        note.setObjectName("tiny")
        note.setWordWrap(True)
        body.addWidget(note)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.setObjectName("ghost")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        save = QPushButton("Añadir")
        save.setObjectName("primary")
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._accept)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        body.addLayout(buttons)
        self._fill_extensions()

    def _field(self, label_text: str, widget: QWidget) -> QWidget:
        frame = QWidget()
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        label = QLabel(label_text)
        label.setObjectName("tiny")
        layout.addWidget(label)
        layout.addWidget(widget)
        return frame

    def _fill_extensions(self) -> None:
        key = str(self.console_combo.currentData() or "")
        self.ext_edit.setText(" ".join(CONSOLE_EXTENSIONS.get(key, ())))

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Selecciona el ejecutable del emulador",
            "",
            executable_file_filter(),
        )
        if path:
            self.exe_edit.setText(path)
            if not self.name_edit.text().strip():
                self.name_edit.setText(Path(path).stem)

    def _accept(self) -> None:
        name = self.name_edit.text().strip()
        executable = self.exe_edit.text().strip()
        if not name:
            QMessageBox.warning(self, "Umbral", "Pon un nombre al emulador.")
            return
        if not executable:
            QMessageBox.warning(self, "Umbral", "Indica el ejecutable del emulador.")
            return
        if not Path(executable).is_file():
            QMessageBox.warning(self, "Umbral", f"No existe el ejecutable:\n{executable}")
            return
        raw = self.ext_edit.text().replace(",", " ")
        extensions = [part.strip().lower() for part in raw.split() if part.strip()]
        self.data = {
            "name": name,
            "system": self.console_combo.currentText(),
            "system_key": str(self.console_combo.currentData() or "otros"),
            "executable": executable,
            "arguments": self.args_edit.text().strip() or "{rom}",
            "rom_extensions": extensions,
        }
        super().accept()


class EmulatorChoiceDialog(QDialog):
    def __init__(
        self,
        game: Game,
        emulators: list[Emulator],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.chosen: Optional[Emulator] = None
        self.setWindowTitle("Elegir emulador")
        self.setModal(True)
        self.setMinimumWidth(560)
        body = QVBoxLayout(self)
        body.setContentsMargins(24, 22, 24, 20)
        body.setSpacing(10)

        title = QLabel(f"¿Con qué emulador abrimos {game.title}?")
        title.setObjectName("h2")
        title.setWordWrap(True)
        body.addWidget(title)
        intro = QLabel(f"{game.system} · varios emuladores compatibles")
        intro.setObjectName("muted")
        body.addWidget(intro)
        for emulator in emulators:
            button = QPushButton(f"{emulator.name}\n{emulator.executable}")
            button.setObjectName("ghost")
            button.setCursor(Qt.PointingHandCursor)
            button.setStyleSheet("text-align: left; padding: 12px 16px;")
            button.clicked.connect(
                lambda _checked=False, item=emulator: self._choose(item)
            )
            body.addWidget(button)
        cancel = QPushButton("Cancelar")
        cancel.setObjectName("ghost")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        body.addWidget(cancel, 0, Qt.AlignRight)

    def _choose(self, emulator: Emulator) -> None:
        self.chosen = emulator
        super().accept()


class EmulatorSetupDialog(QDialog):
    def __init__(
        self,
        store: Store,
        emulators: list[Emulator],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.store = store
        self.emulators = {emulator.key: emulator for emulator in emulators}
        self._profiles = all_profiles(store.settings)
        self._profile_by_key = {profile.key: profile for profile in self._profiles}
        self._custom_widgets: dict[str, QWidget] = {}
        stored_paths = store.settings.get("emulator_paths", {})
        self._paths = dict(stored_paths) if isinstance(stored_paths, dict) else {}
        self._labels: dict[str, QLabel] = {}
        self._statuses: dict[str, QLabel] = {}

        self.setWindowTitle("Emuladores y ports")
        self.setModal(True)
        self.setMinimumSize(820, 600)
        self.resize(900, 700)

        body = QVBoxLayout(self)
        body.setContentsMargins(26, 24, 26, 22)
        body.setSpacing(14)

        title = QLabel("Emuladores y ports")
        title.setObjectName("h2")
        body.addWidget(title)

        intro = QLabel(
            "Umbral guarda solo la ruta del ejecutable. No lo abre ni lo ejecuta al detectar. "
            "Si un emulador no aparece, indícalo aquí."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        body.addWidget(intro)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 0, 8, 0)
        rows.setSpacing(8)
        self._rows = rows
        for profile in self._profiles:
            custom = profile.key.startswith("custom-")
            widget = self._profile_row(profile, custom=custom)
            if custom:
                self._custom_widgets[profile.key] = widget
            rows.addWidget(widget)
        rows.addStretch(1)
        scroll.setWidget(content)
        body.addWidget(scroll, 1)

        add_custom = QPushButton("Añadir emulador propio")
        add_custom.setObjectName("ghost")
        add_custom.setCursor(Qt.PointingHandCursor)
        add_custom.clicked.connect(self._add_custom)
        body.addWidget(add_custom, 0, Qt.AlignLeft)

        note = QLabel(
            "Al guardar, Umbral vuelve a detectar todos los emuladores y juegos. "
            "Tus ROMs y partidas no se tocan."
        )
        note.setObjectName("tiny")
        note.setWordWrap(True)
        body.addWidget(note)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        buttons.addStretch(1)
        cancel = QPushButton("Cancelar")
        cancel.setObjectName("ghost")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        save = QPushButton("Guardar y detectar")
        save.setObjectName("primary")
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        body.addLayout(buttons)

    def _profile_row(self, profile: EmulatorProfile, custom: bool = False) -> QWidget:
        found = self.emulators.get(profile.key)
        frame = QFrame()
        frame.setObjectName("tile")
        row = QHBoxLayout(frame)
        row.setContentsMargins(16, 12, 16, 12)
        row.setSpacing(12)

        status = QLabel("●")
        status.setStyleSheet("font-size: 12px;")
        row.addWidget(status, 0, Qt.AlignTop)
        self._statuses[profile.key] = status

        text = QVBoxLayout()
        text.setSpacing(2)
        heading = QLabel(f"{profile.name}  ·  {profile.system}")
        heading.setStyleSheet("font-weight: 700;")
        text.addWidget(heading)

        path_label = QLabel("")
        path_label.setObjectName("muted")
        path_label.setWordWrap(True)
        path_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        text.addWidget(path_label)
        self._labels[profile.key] = path_label

        detail = profile.note
        if found and found.found and found.note:
            detail = found.note if not detail else f"{detail} · {found.note}"
        if detail:
            hint = QLabel(detail)
            hint.setObjectName("tiny")
            hint.setWordWrap(True)
            hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            text.addWidget(hint)
        row.addLayout(text, 1)

        browse = QPushButton("Examinar")
        browse.setObjectName("icon")
        browse.setCursor(Qt.PointingHandCursor)
        browse.clicked.connect(lambda _checked=False, key=profile.key: self._browse(key))
        row.addWidget(browse)

        clear = QPushButton("Quitar")
        clear.setObjectName("icon")
        clear.setCursor(Qt.PointingHandCursor)
        clear.clicked.connect(lambda _checked=False, key=profile.key: self._clear(key))
        row.addWidget(clear)

        if custom:
            delete = QPushButton("Eliminar")
            delete.setObjectName("icon")
            delete.setCursor(Qt.PointingHandCursor)
            delete.clicked.connect(
                lambda _checked=False, key=profile.key: self._remove_custom(key)
            )
            row.addWidget(delete)

        self._update_status(profile.key)
        return frame

    def _browse(self, key: str) -> None:
        profile = self._profile_by_key.get(key)
        name = profile.name if profile else key
        path, _ = QFileDialog.getOpenFileName(
            self,
            f"Selecciona el ejecutable de {name}",
            "",
            executable_file_filter(),
        )
        if path:
            self._paths[key] = path
            self._update_status(key)

    def _clear(self, key: str) -> None:
        self._paths.pop(key, None)
        self._update_status(key)

    def _update_status(self, key: str) -> None:
        label = self._labels[key]
        status = self._statuses[key]
        path = self._paths.get(key, "").strip()
        found = self.emulators.get(key)
        color = active_style().accent
        text = ""

        if path:
            candidate = Path(path)
            if not candidate.is_file():
                text = f"La ruta configurada no existe: {path}"
            elif key == "hookshot" and candidate.name.lower() == "hookshot.exe" and self._is_builder(candidate):
                text = "Parece el instalador de Hookshot Builder, no el juego."
            else:
                text = path
                color = active_style().success
        elif found and found.found:
            text = found.executable
            color = active_style().success
        elif found and found.note:
            text = found.note
        else:
            text = "Sin ruta configurada"

        status.setStyleSheet(f"color: {color}; font-size: 12px;")
        label.setText(self._breakable(text))

    def _breakable(self, text: str) -> str:
        return text.replace("\\", "\\\u200b").replace("/", "/\u200b")

    def _is_builder(self, path: Path) -> bool:
        try:
            return path.stat().st_size < 5_000_000
        except OSError:
            return False

    def _add_custom(self) -> None:
        dialog = CustomEmulatorDialog(self)
        if dialog.exec() != QDialog.Accepted or not dialog.data:
            return
        data = dict(dialog.data)
        stored = self.store.settings.get("custom_emulators", [])
        items = [item for item in stored if isinstance(item, dict)] if isinstance(stored, list) else []
        keys = {str(item.get("key") or "") for item in items}
        base = f"custom-{slugify(str(data.get('name') or 'emulador'))}"
        key = base
        index = 2
        while key in keys:
            key = f"{base}-{index}"
            index += 1
        data["key"] = key
        items.append(data)
        self.store.settings["custom_emulators"] = items
        profile = profile_from_dict(data)
        if profile is None:
            return
        self._profiles.append(profile)
        self._profile_by_key[profile.key] = profile
        self._paths[key] = str(data.get("executable") or "")
        widget = self._profile_row(profile, custom=True)
        self._custom_widgets[key] = widget
        self._rows.insertWidget(self._rows.count() - 1, widget)
        self.store.save_settings()

    def _remove_custom(self, key: str) -> None:
        stored = self.store.settings.get("custom_emulators", [])
        items = [item for item in stored if isinstance(item, dict)] if isinstance(stored, list) else []
        items = [item for item in items if str(item.get("key") or "") != key]
        self.store.settings["custom_emulators"] = items
        self._paths.pop(key, None)
        self._profiles = [profile for profile in self._profiles if profile.key != key]
        self._profile_by_key.pop(key, None)
        self._labels.pop(key, None)
        self._statuses.pop(key, None)
        widget = self._custom_widgets.pop(key, None)
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        self.store.save_settings()

    def _save(self) -> None:
        stored = self.store.settings.get("emulator_paths", {})
        overrides = stored if isinstance(stored, dict) else {}
        self.store.settings["emulator_paths"] = overrides
        for profile in self._profiles:
            value = self._paths.get(profile.key, "").strip()
            if value:
                overrides[profile.key] = value
            else:
                overrides.pop(profile.key, None)
        self.store.save_settings()
        super().accept()

class GameScanDialog(QDialog):
    add_requested = Signal(object)
    ignore_requested = Signal(str)
    recheck_requested = Signal()

    def __init__(
        self,
        candidates: list[StandaloneCandidate],
        pending: list[Download],
        parent: Optional[QWidget] = None,
        emulated: Optional[list[object]] = None,
        stores: Optional[list[object]] = None,
        ambiguous_roms: Optional[list[tuple[Path, list[EmulatorProfile]]]] = None,
    ) -> None:
        super().__init__(parent)
        self.candidates = candidates
        self.pending = pending
        self.emulated = emulated or []
        self.stores = stores or []
        self.ambiguous_roms = ambiguous_roms or []
        self._boxes: dict[str, tuple[QCheckBox, object]] = {}
        self._ambiguous_combos: dict[str, QComboBox] = {}
        self.setWindowTitle("Juegos encontrados")
        self.setModal(True)
        self.setMinimumSize(860, 620)
        self.resize(940, 720)

        body = QVBoxLayout(self)
        body.setContentsMargins(26, 24, 26, 22)
        body.setSpacing(14)

        title = QLabel("Juegos encontrados")
        title.setObjectName("h2")
        body.addWidget(title)

        intro = QLabel(
            "Umbral ha buscado juegos de PC, de Steam, de Epic Games, de GOG, de emuladores y ports. "
            "Los ejecutables de PC se comprueban en Steam, itch.io y PCGamingWiki. "
            "Marca los que quieras añadir."
        )
        intro.setObjectName("muted")
        intro.setWordWrap(True)
        body.addWidget(intro)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        content = QWidget()
        rows = QVBoxLayout(content)
        rows.setContentsMargins(0, 0, 8, 0)
        rows.setSpacing(8)

        confirmed = [item for item in candidates if item.online_ok]
        doubtful = [item for item in candidates if not item.online_ok]

        if self.stores:
            rows.addWidget(self._section("Steam, Epic Games y GOG"))
            for game in self.stores:
                rows.addWidget(self._emulated_row(game))

        if self.emulated:
            rows.addWidget(self._section("Emuladores y ports"))
            for game in self.emulated:
                rows.addWidget(self._emulated_row(game))

        if confirmed:
            rows.addWidget(self._section("Confirmados en internet"))
            for candidate in confirmed:
                rows.addWidget(self._candidate_row(candidate))

        if doubtful:
            rows.addWidget(self._section("En duda (elige si añadir o ignorar siempre)"))
            for candidate in doubtful:
                rows.addWidget(self._candidate_row(candidate))

        if self.ambiguous_roms:
            rows.addWidget(self._section("ROMs ambiguas (elige consola/emulador)"))
            for rom_path, profiles in self.ambiguous_roms:
                rows.addWidget(self._ambiguous_rom_row(rom_path, profiles))

        if pending:
            rows.addWidget(self._section("Descargas y archivos sin juego"))
            for download in pending:
                rows.addWidget(self._download_row(download))

        if not confirmed and not doubtful and not self.ambiguous_roms and not pending and not self.emulated and not self.stores:
            empty = QLabel(
                "No se ha encontrado ningún juego nuevo compatible con tus emuladores o verificado en internet."
            )
            empty.setObjectName("muted")
            empty.setWordWrap(True)
            rows.addWidget(empty)

        rows.addStretch(1)
        scroll.setWidget(content)
        body.addWidget(scroll, 1)

        note = QLabel(
            "Umbral no mueve ni ejecuta nada al detectar: solo guarda la ruta del ejecutable."
        )
        note.setObjectName("tiny")
        note.setWordWrap(True)
        body.addWidget(note)

        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        recheck = QPushButton("Volver a comprobar")
        recheck.setObjectName("ghost")
        recheck.setCursor(Qt.PointingHandCursor)
        recheck.clicked.connect(self._recheck)
        cancel = QPushButton("Cancelar")
        cancel.setObjectName("ghost")
        cancel.setCursor(Qt.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        add = QPushButton("Añadir seleccionados")
        add.setObjectName("primary")
        add.setCursor(Qt.PointingHandCursor)
        add.clicked.connect(self._add)
        buttons.addWidget(recheck)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(add)
        body.addLayout(buttons)

    def _section(self, text: str) -> QWidget:
        from .widgets import SectionHeader

        return SectionHeader(text)

    def _recheck(self) -> None:
        self.recheck_requested.emit()
        self.accept()

    def _candidate_row(self, candidate: StandaloneCandidate) -> QWidget:
        frame = QFrame()
        frame.setObjectName("tile")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(12)

        box = QCheckBox()
        box.setChecked(candidate.online_ok)
        key = str(candidate.executable).lower()
        self._boxes[key] = (box, candidate)
        row.addWidget(box, 0, Qt.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(2)
        heading = QLabel(candidate.display_title)
        heading.setStyleSheet("font-weight: 700;")
        heading.setWordWrap(True)
        text.addWidget(heading)

        bits = [candidate.confidence_label]
        if candidate.engine:
            engine_name = candidate.engine.split(" · ")[0]
            bits.append(engine_name)
        if candidate.company and candidate.company.strip().lower() not in PLACEHOLDER_COMPANY_TEXT:
            bits.append(candidate.company)
        meta = QLabel("   ·   ".join(part for part in bits if part))
        meta.setObjectName("muted")
        meta.setWordWrap(True)
        text.addWidget(meta)


        source = QLabel(self._source_text(candidate))
        source.setObjectName("tiny")
        source.setWordWrap(True)
        text.addWidget(source)

        path_label = QLabel(str(candidate.executable))
        path_label.setObjectName("tiny")
        path_label.setWordWrap(True)
        text.addWidget(path_label)
        row.addLayout(text, 1)

        if candidate.online_url:
            open_button = QPushButton("Abrir ficha")
            open_button.setObjectName("icon")
            open_button.setCursor(Qt.PointingHandCursor)
            open_button.clicked.connect(
                lambda _checked=False, url=candidate.online_url: open_url(url)
            )
            row.addWidget(open_button, 0, Qt.AlignTop)

        ignore_btn = QPushButton("Ignorar siempre")
        ignore_btn.setObjectName("ghost")
        ignore_btn.setCursor(Qt.PointingHandCursor)
        ignore_btn.clicked.connect(
            lambda _checked=False, k=key, p=str(candidate.executable), f=frame: self._ignore_item(k, p, f)
        )
        row.addWidget(ignore_btn, 0, Qt.AlignTop)

        return frame

    def _ignore_item(self, box_key: str, file_path: str, frame: QFrame) -> None:
        entry = self._boxes.pop(box_key, None)
        if entry is not None:
            entry[0].setChecked(False)
        self._ambiguous_combos.pop(box_key, None)
        frame.hide()
        self.ignore_requested.emit(file_path)

    def _ambiguous_rom_row(self, rom_path: Path, profiles: list[EmulatorProfile]) -> QWidget:
        frame = QFrame()
        frame.setObjectName("tile")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(12)

        box = QCheckBox()
        box.setChecked(False)
        key = f"ambig::{str(rom_path).lower()}"
        self._boxes[key] = (box, ("ambiguous_rom", rom_path, key))
        row.addWidget(box, 0, Qt.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(2)
        heading = QLabel(clean_title(rom_path.name))
        heading.setStyleSheet("font-weight: 700;")
        heading.setWordWrap(True)
        text.addWidget(heading)

        meta = QLabel("Archivo ambiguo: elige con qué emulador compatible abrirlo")
        meta.setObjectName("muted")
        meta.setWordWrap(True)
        text.addWidget(meta)

        path_label = QLabel(str(rom_path))
        path_label.setObjectName("tiny")
        path_label.setWordWrap(True)
        text.addWidget(path_label)
        row.addLayout(text, 1)

        combo = QComboBox()
        for prof in profiles:
            combo.addItem(f"{prof.system} ({prof.name})", prof.key)
        self._ambiguous_combos[key] = combo
        row.addWidget(combo, 0, Qt.AlignTop)

        ignore_btn = QPushButton("Ignorar siempre")
        ignore_btn.setObjectName("ghost")
        ignore_btn.setCursor(Qt.PointingHandCursor)
        ignore_btn.clicked.connect(
            lambda _checked=False, k=key, p=str(rom_path), f=frame: self._ignore_item(k, p, f)
        )
        row.addWidget(ignore_btn, 0, Qt.AlignTop)
        return frame

    def _emulated_row(self, game: Game) -> QWidget:
        frame = QFrame()
        frame.setObjectName("tile")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(12)

        box = QCheckBox()
        box.setChecked(True)
        key = f"emulated::{game.id}"
        self._boxes[key] = (box, game)
        row.addWidget(box, 0, Qt.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(2)
        heading = QLabel(game.title)
        heading.setStyleSheet("font-weight: 700;")
        heading.setWordWrap(True)
        text.addWidget(heading)

        meta = QLabel(game.subtitle or game.system)
        meta.setObjectName("muted")
        meta.setWordWrap(True)
        text.addWidget(meta)

        if game.source in {"steam", "epic", "gog"}:
            origin = game.notes or game.executable
        else:
            origin = game.rom_path or game.executable or game.emulator
        path_label = QLabel(str(origin))
        path_label.setObjectName("tiny")
        path_label.setWordWrap(True)
        text.addWidget(path_label)
        row.addLayout(text, 1)
        return frame

    def _source_text(self, candidate: StandaloneCandidate) -> str:
        if candidate.online_status == "steam-local":
            return "Ya instalado en tu biblioteca de Steam"
        if candidate.online_status == "steam":
            return "Verificado en la tienda de Steam"
        if candidate.online_status == "itch":
            return "Verificado en itch.io"
        if candidate.online_status == "pcgamingwiki":
            return "Verificado en PCGamingWiki"
        if candidate.online_status == "offline":
            return "Sin conexión: no se pudo comprobar en internet"
        return "Sin coincidencia en Steam, itch.io ni PCGamingWiki"


    def _download_row(self, download: Download) -> QWidget:
        frame = QFrame()
        frame.setObjectName("tile")
        row = QHBoxLayout(frame)
        row.setContentsMargins(14, 11, 14, 11)
        row.setSpacing(12)

        profile = emulator_for(download.path)
        usable = not download.partial and profile is not None
        box = QCheckBox()
        box.setChecked(usable)
        box.setEnabled(usable)
        key = f"download::{str(download.path).lower()}"
        self._boxes[key] = (box, download)
        row.addWidget(box, 0, Qt.AlignTop)

        text = QVBoxLayout()
        text.setSpacing(2)
        heading = QLabel(clean_title(download.path.name))
        heading.setStyleSheet("font-weight: 700;")
        heading.setWordWrap(True)
        text.addWidget(heading)
        if profile is None and not download.partial:
            detail_text = "Sistema no identificado. Añádelo a mano desde «Añadir juego»."
        else:
            detail_text = describe_download(download)
        detail = QLabel(detail_text)
        detail.setObjectName("muted")
        detail.setWordWrap(True)
        text.addWidget(detail)
        path_label = QLabel(str(download.path))
        path_label.setObjectName("tiny")
        path_label.setWordWrap(True)
        text.addWidget(path_label)
        row.addLayout(text, 1)
        return frame

    def _add(self) -> None:
        selected: list[object] = []
        for box, item in self._boxes.values():
            if not box.isChecked():
                continue
            if isinstance(item, tuple) and len(item) == 3 and item[0] == "ambiguous_rom":
                _, rom_path, key = item
                combo = self._ambiguous_combos.get(key)
                prof_key = combo.currentData() if combo is not None else ""
                selected.append(("ambiguous_rom", rom_path, prof_key))
            else:
                selected.append(item)
        self.add_requested.emit(selected)
        super().accept()


class ManualBookletDialog(QDialog):
    """Interactive 3-page game manual / booklet viewer opened from the left half of an open 3D case."""

    notes_saved = Signal(str)

    def __init__(self, game: Game, store: Store, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.game = game
        self.store = store
        self.setWindowTitle(f"Libreto — {game.title}")
        self.resize(680, 500)

        root = QVBoxLayout(self)
        root.setContentsMargins(22, 20, 22, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(10)
        badge = QLabel("LIBRETO DEL JUEGO")
        badge.setObjectName("chip")
        header.addWidget(badge)
        title_lbl = QLabel(game.title)
        title_lbl.setObjectName("dialogTitle")
        header.addWidget(title_lbl, 1)
        root.addLayout(header)

        self.stack = QStackedWidget()
        self.stack.addWidget(self._build_cover_page())
        self.stack.addWidget(self._build_synopsis_page())
        self.stack.addWidget(self._build_notes_page())
        root.addWidget(self.stack, 1)

        footer = QHBoxLayout()
        footer.setSpacing(10)
        self.prev_btn = QPushButton("◀ Anterior")
        self.prev_btn.clicked.connect(lambda: self._go(-1))
        footer.addWidget(self.prev_btn)

        self.page_lbl = QLabel("Página 1 de 3 · Portada y ficha")
        self.page_lbl.setObjectName("muted")
        self.page_lbl.setAlignment(Qt.AlignCenter)
        footer.addWidget(self.page_lbl, 1)

        self.next_btn = QPushButton("Siguiente ▶")
        self.next_btn.clicked.connect(lambda: self._go(1))
        footer.addWidget(self.next_btn)

        close_btn = QPushButton("Cerrar")
        close_btn.clicked.connect(self.accept)
        footer.addWidget(close_btn)
        root.addLayout(footer)
        self._sync_nav()

    def _build_cover_page(self) -> QWidget:
        page = QFrame()
        page.setObjectName("panel")
        row = QHBoxLayout(page)
        row.setContentsMargins(20, 20, 20, 20)
        row.setSpacing(22)

        cover = CoverArt(self.game, width=185, height=255)
        row.addWidget(cover, 0, Qt.AlignTop)

        info = QVBoxLayout()
        info.setSpacing(8)
        name = QLabel(self.game.title)
        name.setWordWrap(True)
        name_font = QFont("Segoe UI", 16, QFont.Bold)
        name.setFont(name_font)
        info.addWidget(name)

        state_map = {"finished": "Completado", "playing": "Jugando", "unplayed": "Pendiente"}
        rows = [
            ("Plataforma", self.game.system or "PC"),
            ("Género", self.game.genre or "Sin especificar"),
            ("Año", str(self.game.year) if self.game.year else "—"),
            ("Estado", state_map.get(self.game.state, "Pendiente")),
            ("Tiempo jugado", self.game.playtime_text),
            ("Sesiones", str(self.game.sessions)),
            ("Última vez", self.game.last_played_text),
        ]
        if self.game.emulator:
            rows.append(("Emulador / Lanzador", self.game.emulator))
        if getattr(self.game, "hltb_main_hours", 0.0) > 0:
            hltb_parts = [f"Principal: {self.game.hltb_main_hours:g} h"]
            if getattr(self.game, "hltb_extra_hours", 0.0) > 0:
                hltb_parts.append(f"Extras: {self.game.hltb_extra_hours:g} h")
            if getattr(self.game, "hltb_100_hours", 0.0) > 0:
                hltb_parts.append(f"100%: {self.game.hltb_100_hours:g} h")
            rows.append(("Duración (HLTB)", " · ".join(hltb_parts)))
        ach_total = int(getattr(self.game, "achievements_total", 0) or 0)
        ach_unlocked = int(getattr(self.game, "achievements_unlocked", 0) or 0)
        if ach_total > 0:
            rows.append(("Logros", f"{ach_unlocked} / {ach_total}"))

        for label, value in rows:
            line = QHBoxLayout()
            k = QLabel(f"{label}:")
            k.setObjectName("muted")
            k.setMinimumWidth(145)
            v = QLabel(value)
            v.setWordWrap(True)
            line.addWidget(k)
            line.addWidget(v, 1)
            info.addLayout(line)

        if ach_total > 0:
            ach_bar = QProgressBar()
            ach_bar.setRange(0, ach_total)
            ach_bar.setValue(min(ach_unlocked, ach_total))
            ach_bar.setTextVisible(False)
            ach_bar.setFixedHeight(6)
            info.addWidget(ach_bar)

        history = list(reversed(getattr(self.game, "session_history", []) or []))[:4]
        if history:
            hist_hdr = QLabel("Últimas sesiones:")
            hist_hdr.setObjectName("muted")
            hist_hdr.setFont(QFont("Segoe UI", 9, QFont.Bold))
            info.addWidget(hist_hdr)
            for entry in history:
                dur = int(entry.get("duration", 0))
                mins = max(1, dur // 60)
                when = str(entry.get("ended_at", ""))[:16].replace("T", " ")
                lbl = QLabel(f"• {when} — {mins} min")
                lbl.setObjectName("tiny")
                info.addWidget(lbl)
        info.addStretch(1)
        row.addLayout(info, 1)
        return page

    def _build_synopsis_page(self) -> QWidget:
        page = QFrame()
        page.setObjectName("panel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        heading = QLabel("Sinopsis")
        heading.setFont(QFont("Segoe UI", 13, QFont.Bold))
        layout.addWidget(heading)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        body_wrap = QWidget()
        body_lay = QVBoxLayout(body_wrap)
        body_lay.setContentsMargins(0, 0, 8, 0)
        synopsis_text = (self.game.description or "").strip() or "Este juego aún no tiene sinopsis registrada."
        body = QLabel(synopsis_text)
        body.setWordWrap(True)
        body.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        body.setFont(QFont("Segoe UI", 10))
        body_lay.addWidget(body)
        body_lay.addStretch(1)
        scroll.setWidget(body_wrap)
        layout.addWidget(scroll, 1)
        return page

    def _build_notes_page(self) -> QWidget:
        page = QFrame()
        page.setObjectName("panel")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)

        heading = QLabel("Notas personales y controles")
        heading.setFont(QFont("Segoe UI", 13, QFont.Bold))
        layout.addWidget(heading)

        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setPlaceholderText("Apunta controles, trucos, contraseñas o progreso personal…")
        self.notes_edit.setPlainText(self.game.notes or "")
        layout.addWidget(self.notes_edit, 1)

        bar = QHBoxLayout()
        self.notes_status = QLabel("")
        self.notes_status.setObjectName("muted")
        bar.addWidget(self.notes_status, 1)
        save_btn = QPushButton("Guardar notas")
        save_btn.setObjectName("accentButton")
        save_btn.clicked.connect(self._save_notes)
        bar.addWidget(save_btn)
        layout.addLayout(bar)
        return page

    def _save_notes(self) -> None:
        self.game.notes = self.notes_edit.toPlainText().strip()
        self.store.save_library()
        self.notes_status.setText("Notas guardadas.")
        self.notes_saved.emit(self.game.id)

    def _go(self, delta: int) -> None:
        idx = max(0, min(self.stack.count() - 1, self.stack.currentIndex() + delta))
        self.stack.setCurrentIndex(idx)
        self._sync_nav()

    def _sync_nav(self) -> None:
        idx = self.stack.currentIndex()
        titles = ["Portada y ficha", "Sinopsis", "Notas personales"]
        self.page_lbl.setText(f"Página {idx + 1} de {self.stack.count()} · {titles[idx]}")
        self.prev_btn.setEnabled(idx > 0)
        self.next_btn.setEnabled(idx < self.stack.count() - 1)


class _CoverSearchWorker(QThread):
    ready = Signal(list)

    def __init__(self, title: str, system_key: str, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.title = title
        self.system_key = system_key

    def run(self) -> None:
        items = search_cover_candidates(self.title, self.system_key, limit=8)
        loaded: list[tuple[dict[str, str], bytes]] = []
        for entry in items:
            try:
                raw = _request_bytes(entry["url"])
                if raw:
                    loaded.append((entry, raw))
            except Exception:
                continue
        self.ready.emit(loaded)


class CoverPickerDialog(QDialog):
    """Visual picker for choosing among multiple online cover candidates."""

    def __init__(
        self,
        game: Game,
        query_override: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.game = game
        self.selected_path: str = ""
        self._worker: Optional[_CoverSearchWorker] = None
        self.setWindowTitle(f"Elegir portada — {query_override or game.title}")
        self.resize(740, 520)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        top = QHBoxLayout()
        self.query_edit = QLineEdit(query_override or game.title)
        self.query_edit.setPlaceholderText("Buscar carátula por título…")
        self.query_edit.returnPressed.connect(self._search)
        top.addWidget(self.query_edit, 1)
        search_btn = QPushButton("Buscar")
        search_btn.setObjectName("accentButton")
        search_btn.clicked.connect(self._search)
        top.addWidget(search_btn)
        root.addLayout(top)

        self.status_lbl = QLabel("Buscando portadas…")
        self.status_lbl.setObjectName("muted")
        root.addWidget(self.status_lbl)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self._grid_host = QWidget()
        self._grid = QGridLayout(self._grid_host)
        self._grid.setSpacing(12)
        scroll.setWidget(self._grid_host)
        root.addWidget(scroll, 1)

        close_row = QHBoxLayout()
        close_row.addStretch(1)
        cancel_btn = QPushButton("Cancelar")
        cancel_btn.clicked.connect(self.reject)
        close_row.addWidget(cancel_btn)
        root.addLayout(close_row)

        self.finished.connect(self._stop_worker)
        self._search()

    def _stop_worker(self) -> None:
        if self._worker is not None:
            try:
                self._worker.ready.disconnect(self._populate)
            except (RuntimeError, TypeError):
                pass
            if self._worker.isRunning():
                self._worker.wait(500)
            self._worker = None

    def _search(self) -> None:
        self._stop_worker()
        while self._grid.count():
            item = self._grid.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        query = self.query_edit.text().strip()
        if not query:
            self.status_lbl.setText("Escribe un título para buscar.")
            return
        self.status_lbl.setText(f"Buscando carátulas para «{query}»…")
        self._worker = _CoverSearchWorker(query, self.game.system_key, self)
        self._worker.ready.connect(self._populate)
        self._worker.start()

    def _populate(self, loaded: list) -> None:
        if not loaded:
            self.status_lbl.setText("No se encontraron portadas online para esa búsqueda.")
            return
        self.status_lbl.setText(f"{len(loaded)} opciones encontradas. Haz clic en una para aplicarla:")
        for idx, (entry, raw) in enumerate(loaded):
            pix = QPixmap()
            if not pix.loadFromData(raw):
                continue
            card = QFrame()
            card.setObjectName("panel")
            lay = QVBoxLayout(card)
            lay.setContentsMargins(8, 8, 8, 8)
            lay.setSpacing(6)
            thumb = QLabel()
            thumb.setAlignment(Qt.AlignCenter)
            thumb.setPixmap(pix.scaled(145, 200, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            lay.addWidget(thumb)
            src = QLabel(f"{entry.get('source', '')}")
            src.setObjectName("tiny")
            src.setAlignment(Qt.AlignCenter)
            lay.addWidget(src)
            use_btn = QPushButton("Usar esta")
            use_btn.setCursor(Qt.PointingHandCursor)
            use_btn.clicked.connect(lambda _chk=False, data=raw: self._choose(data))
            lay.addWidget(use_btn)
            self._grid.addWidget(card, idx // 4, idx % 4)

    def _choose(self, raw: bytes) -> None:
        target = cover_file_path(self.game)
        target.parent.mkdir(parents=True, exist_ok=True)
        upscaled = upscale_cover_bytes(raw)
        target.write_bytes(upscaled if upscaled else raw)
        self.selected_path = str(target)
        self.accept()

    def closeEvent(self, event) -> None:
        self._stop_worker()
        super().closeEvent(event)


class CommandPaletteDialog(QDialog):
    """Global Ctrl+K command palette to jump to games or run quick actions."""

    def __init__(
        self,
        games: list[Game],
        actions: list[tuple[str, str]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._games = games
        self._actions = actions
        self.selected_kind = ""
        self.selected_id = ""
        self.setWindowTitle("Paleta de comandos")
        self.setModal(True)
        self.resize(560, 420)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Buscar juego o acción (Ctrl+K)…")
        self.query_edit.textChanged.connect(self._populate)
        root.addWidget(self.query_edit)

        self.results = QListWidget()
        self.results.itemActivated.connect(self._accept_item)
        root.addWidget(self.results, 1)

        hint = QLabel("Enter para ejecutar · Esc para cerrar")
        hint.setObjectName("tiny")
        root.addWidget(hint)

        self._populate("")
        self.query_edit.setFocus()

    def _populate(self, text: str) -> None:
        query = text.strip().lower()
        self.results.clear()
        for action_id, label in self._actions:
            if not query or query in label.lower():
                item = QListWidgetItem(f"⚡  {label}")
                item.setData(Qt.UserRole, ("action", action_id))
                self.results.addItem(item)
        matched_games = [
            g for g in self._games
            if not query or query in g.title.lower() or query in (g.system or "").lower()
        ][:30]
        for game in matched_games:
            item = QListWidgetItem(f"🎮  {game.title}   ·   {game.system}")
            item.setData(Qt.UserRole, ("game", game.id))
            self.results.addItem(item)
        if self.results.count() > 0:
            self.results.setCurrentRow(0)

    def _accept_item(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.UserRole)
        if isinstance(data, tuple) and len(data) == 2:
            self.selected_kind, self.selected_id = data
            self.accept()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            current = self.results.currentItem()
            if current is not None:
                self._accept_item(current)
                return
        elif event.key() == Qt.Key_Down and self.query_edit.hasFocus() and self.results.count() > 0:
            self.results.setFocus()
            return
        super().keyPressEvent(event)
