from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, QUrl

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
    _HAS_MULTIMEDIA = True
except ImportError:  # pragma: no cover - optional QtMultimedia
    QAudioOutput = None  # type: ignore[assignment,misc]
    QMediaPlayer = None  # type: ignore[assignment,misc]
    _HAS_MULTIMEDIA = False


class OstPlayer(QObject):
    """Lightweight OST player with smooth fade-in/fade-out and quick mute."""

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._muted = False
        self._current_path = ""
        self._target_volume = 0.35
        self._player = None
        self._audio = None
        self._fade_anim: Optional[QPropertyAnimation] = None
        if _HAS_MULTIMEDIA:
            self._audio = QAudioOutput(self)
            self._audio.setVolume(0.0)
            self._player = QMediaPlayer(self)
            self._player.setAudioOutput(self._audio)
            if hasattr(QMediaPlayer, "Infinite"):
                self._player.setLoops(QMediaPlayer.Infinite)

    @property
    def is_muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        self._muted = bool(muted)
        if self._audio is not None:
            self._audio.setMuted(self._muted)

    def toggle_mute(self) -> bool:
        self.set_muted(not self._muted)
        return self._muted

    def play_file(self, path: str) -> None:
        clean = (path or "").strip()
        if not clean or not Path(clean).is_file():
            self.stop()
            return
        if clean == self._current_path:
            return
        self._current_path = clean
        if self._player is None or self._audio is None:
            return
        self._player.setSource(QUrl.fromLocalFile(clean))
        self._audio.setMuted(self._muted)
        self._player.play()
        self._fade_to(self._target_volume)

    def stop(self) -> None:
        self._current_path = ""
        if self._player is None or self._audio is None:
            return
        self._fade_to(0.0, stop_after=True)

    def _fade_to(self, volume: float, stop_after: bool = False) -> None:
        if self._audio is None:
            return
        if self._fade_anim is not None:
            self._fade_anim.stop()
        anim = QPropertyAnimation(self._audio, b"volume", self)
        anim.setDuration(420)
        anim.setStartValue(float(self._audio.volume()))
        anim.setEndValue(float(volume))
        anim.setEasingCurve(QEasingCurve.InOutQuad)
        if stop_after and self._player is not None:
            anim.finished.connect(self._player.stop)
        self._fade_anim = anim
        anim.start()
