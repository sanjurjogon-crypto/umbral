from __future__ import annotations

import math
import os
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageFilter, ImageOps
from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRect,
    QRectF,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import QWidget

from ..backdrops import game_backdrop
from ..covers import game_cover
from ..icons import exe_pixmap
from ..models import Game
from .cases import (
    CASE_PROFILES,
    EMULATOR_BY_NAME,
    EMULATOR_COLORS,
    EMULATOR_NAMES,
    PC_BAND,
    PC_BAND_LIGHT,
    CaseProfile,
    _band_color,
    _band_text,
    _emulator_key,
    case_profile,
    is_pc_case,
    load_back_overlay,
    paint_console_case,
    paint_console_spine,
)
from .gl_cases import get_case_3d_renderer
from .sfx import play_ui_sound
from .style import active as active_style, is_reduced_motion

CASE_W = 222.0
CASE_H = 300.0
CASE_DEPTH = 26.0
TITLE_BAND_RATIO = 0.112

TRI = "#8b9a72"
SQUARE = "#b07a4a"
CROSS = "#8c99a6"
CIRCLE = "#a64036"
SELECT_GLOW = QColor(201, 164, 95, 130)

UI_FONT = "Cinzel"

CANVAS_BG = "#070604"
WASH_TOP = "#0c0a07"
WASH_MID = "#090705"
WASH_BOTTOM = "#050403"
HALO_MAIN = QColor(201, 164, 95, 34)
HALO_SOFT = QColor(140, 100, 50, 12)
SPINE_COLOR = QColor(201, 164, 95)
ACCENT_TEXT = "#e7d6ad"

_RAW_COVER_CACHE: OrderedDict[str, tuple[float, QPixmap, QColor]] = OrderedDict()
_ICON_CACHE: dict[str, Optional[QPixmap]] = {}
_SYNTH_ICON_CACHE: dict[tuple[str, str, int], QPixmap] = {}
_is_pc_case = is_pc_case


def _dominant_color(pixmap: Optional[QPixmap], fallback: QColor) -> QColor:
    """Extract a vivid accent color from a game's cover artwork."""
    if pixmap is None or pixmap.isNull():
        return QColor(fallback)
    tiny = pixmap.scaled(12, 12, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).toImage()
    if tiny.isNull():
        return QColor(fallback)
    best: Optional[QColor] = None
    best_score = -1.0
    red_sum = 0.0
    green_sum = 0.0
    blue_sum = 0.0
    count = 0
    for y in range(tiny.height()):
        for x in range(tiny.width()):
            color = tiny.pixelColor(x, y)
            if color.alpha() < 128:
                continue
            r, g, b = color.red(), color.green(), color.blue()
            red_sum += r
            green_sum += g
            blue_sum += b
            count += 1
            max_c = max(r, g, b)
            min_c = min(r, g, b)
            sat = (max_c - min_c) / max(1, max_c)
            lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
            mid_weight = 1.0 - abs(lum - 0.55) * 1.1
            score = sat * max(0.25, mid_weight) * (max_c / 255.0)
            if score > best_score:
                best_score = score
                best = color
    if best is not None and best_score > 0.18:
        h, s, v, _ = best.getHsvF()
        return QColor.fromHsvF(max(0.0, h), max(0.55, min(0.95, s)), max(0.65, min(0.95, v)))
    if count > 0:
        avg = QColor(int(red_sum / count), int(green_sum / count), int(blue_sum / count))
        return _mix(avg, QColor(fallback), 0.35)
    return QColor(fallback)


def _cached_cover_data(
    game: Game, fallback: QColor
) -> tuple[Optional[QPixmap], str, QColor]:
    path = game_cover(game)
    if path is None:
        return None, "", QColor(fallback)
    key = str(path)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None, "", QColor(fallback)
    entry = _RAW_COVER_CACHE.get(key)
    if entry is not None and entry[0] == mtime:
        _RAW_COVER_CACHE.move_to_end(key)
        return entry[1], key, QColor(entry[2])
    pixmap = QPixmap(key)
    if pixmap.isNull():
        return None, "", QColor(fallback)
    dom = _dominant_color(pixmap, fallback)
    _RAW_COVER_CACHE[key] = (mtime, pixmap, dom)
    if len(_RAW_COVER_CACHE) > 48:
        _RAW_COVER_CACHE.popitem(last=False)
    return pixmap, key, dom


def apply_style(style_key: str) -> None:
    global TRI, SQUARE, CROSS, CIRCLE, SELECT_GLOW, UI_FONT
    global PC_BAND, PC_BAND_LIGHT, CANVAS_BG, WASH_TOP, WASH_MID, WASH_BOTTOM
    global HALO_MAIN, HALO_SOFT, SPINE_COLOR, ACCENT_TEXT
    from .style import style_for

    style = style_for(style_key)
    UI_FONT = style.heading_font
    SELECT_GLOW = QColor(style.accent)
    SELECT_GLOW.setAlpha(130)
    TRI = style.success
    SQUARE = style.accent
    CROSS = style.muted
    CIRCLE = style.danger
    PC_BAND = _mix(QColor(style.surface_2), QColor(style.bg), 0.25).name()
    PC_BAND_LIGHT = _mix(QColor(style.surface_3), QColor(style.bg), 0.1).name()
    CANVAS_BG = style.canvas
    WASH_TOP = _mix(QColor(style.bg), QColor(style.surface_2), 0.35).name()
    WASH_MID = style.bg
    WASH_BOTTOM = _mix(QColor(style.bg), QColor("#000000"), 0.35).name()
    accent = QColor(style.accent)
    HALO_MAIN = QColor(accent)
    HALO_MAIN.setAlpha(34)
    HALO_SOFT = QColor(accent)
    HALO_SOFT.setAlpha(12)
    SPINE_COLOR = accent
    ACCENT_TEXT = style.accent_2


def _exe_badge(executable: str) -> Optional[QPixmap]:
    key = executable or ""
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    pixmap = exe_pixmap(key) if key else None
    if pixmap is None and key:
        pixmap = _launcher_badge(key)
    _ICON_CACHE[key] = pixmap
    return pixmap


def _launcher_badge(executable: str) -> Optional[QPixmap]:
    path = Path(executable)
    if path.name.lower() != "longshot.exe":
        return None
    local_env = os.environ.get("LOCALAPPDATA", "").strip()
    candidates = [
        path.parent / "LongshotLauncher.exe",
        path.parent.parent / "LongshotLauncher.exe",
    ]
    if local_env:
        candidates.insert(
            0, Path(local_env) / "Programs" / "LongshotLauncher" / "LongshotLauncher.exe"
        )
    for candidate in candidates:
        if candidate.is_file():
            return exe_pixmap(str(candidate))
    return None


def emulator_badge_pixmap(game: Game, size: int = 24) -> Optional[QPixmap]:
    """Return the emulator icon pixmap for display beside the game title below the shelf."""
    sys_key = (game.system_key or "").strip().lower()
    if is_pc_case(game) and sys_key != "ports":
        return None
    pixmap = _exe_badge(game.executable)
    if pixmap is not None and not pixmap.isNull():
        return pixmap
    emu_name = (game.emulator or "").strip()
    if not emu_name:
        return None
    emu_key = _emulator_key(game)
    accent = EMULATOR_COLORS.get(emu_key, game.accent or "#d4af37")
    cache_key = (emu_name.lower(), accent, max(16, size))
    cached = _SYNTH_ICON_CACHE.get(cache_key)
    if cached is not None:
        return cached

    dim = max(16, size)
    badge = QPixmap(dim, dim)
    badge.fill(Qt.transparent)
    painter = QPainter(badge)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setRenderHint(QPainter.TextAntialiasing)

    color = QColor(accent)
    if not color.isValid():
        color = QColor("#d4af37")
    rect = QRectF(1.0, 1.0, dim - 2.0, dim - 2.0)
    fill = QLinearGradient(rect.topLeft(), rect.bottomRight())
    fill.setColorAt(0.0, color.lighter(115))
    fill.setColorAt(1.0, color.darker(145))
    painter.setPen(QPen(color.lighter(150), 1.0))
    painter.setBrush(QBrush(fill))
    painter.drawRoundedRect(rect, dim * 0.28, dim * 0.28)

    words = [w for w in emu_name.replace("-", " ").split() if w]
    monogram = "".join(w[0] for w in words[:2]).upper() if len(words) >= 2 else emu_name[:2].upper()
    font = QFont("Segoe UI")
    font.setPixelSize(max(8, int(dim * 0.44)))
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(_readable_on(color))
    painter.drawText(rect, Qt.AlignCenter, monogram or "E")
    painter.end()

    _SYNTH_ICON_CACHE[cache_key] = badge
    return badge


def _readable_on(color: QColor) -> QColor:
    luminance = 0.299 * color.red() + 0.587 * color.green() + 0.114 * color.blue()
    return QColor("#0c0e13") if luminance > 150 else QColor("#f5f7fb")


def _smooth(value: float) -> float:
    value = max(0.0, min(1.0, value))
    return value * value * (3.0 - 2.0 * value)


def _mix(a: QColor, b: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        int(a.red() + (b.red() - a.red()) * t),
        int(a.green() + (b.green() - a.green()) * t),
        int(a.blue() + (b.blue() - a.blue()) * t),
        int(a.alpha() + (b.alpha() - a.alpha()) * t),
    )


def _perspective_quad(
    width: float,
    height: float,
    tilt: float,
    turn: float,
    hover_x: float = 0.0,
    hover_y: float = 0.0,
) -> list[QPointF]:
    """Compute a clean 3D-rotated rectangular box quad with smooth continuous turn interpolation."""
    half_w = width / 2.0
    half_h = height / 2.0
    foreshorten = half_w * 0.135 * tilt
    taper = half_h * 0.048 * tilt
    clamped_turn = max(-1.0, min(1.0, float(turn)))
    left_dy = -clamped_turn * taper
    right_dy = clamped_turn * taper
    yaw = hover_x * half_h * 0.030
    pitch = hover_y * half_w * 0.026
    return [
        QPointF(-half_w + foreshorten + pitch, -half_h + left_dy - yaw),
        QPointF(half_w - foreshorten - pitch, -half_h + right_dy + yaw),
        QPointF(half_w - foreshorten + pitch, half_h - right_dy - yaw),
        QPointF(-half_w + foreshorten - pitch, half_h - left_dy + yaw),
    ]


def _quad_transform(source: list[QPointF], quad: list[QPointF]) -> QTransform:
    rows: list[list[float]] = []
    for point, unit in zip(quad, source):
        rows.append(
            [unit.x(), unit.y(), 1.0, 0.0, 0.0, 0.0, -point.x() * unit.x(), -point.x() * unit.y(), point.x()]
        )
        rows.append(
            [0.0, 0.0, 0.0, unit.x(), unit.y(), 1.0, -point.y() * unit.x(), -point.y() * unit.y(), point.y()]
        )

    size = 8
    for col in range(size):
        pivot = max(range(col, size), key=lambda r: abs(rows[r][col]))
        if pivot != col:
            rows[col], rows[pivot] = rows[pivot], rows[col]
        diagonal = rows[col][col]
        if abs(diagonal) < 1e-12:
            return QTransform()
        for col2 in range(col, size + 1):
            rows[col][col2] /= diagonal
        for row in range(size):
            if row == col:
                continue
            factor = rows[row][col]
            if factor == 0:
                continue
            for col2 in range(col, size + 1):
                rows[row][col2] -= factor * rows[col][col2]

    h11, h12, h13, h21, h22, h23, h31, h32 = (rows[i][size] for i in range(size))
    return QTransform(h11, h21, h31, h12, h22, h32, h13, h23, 1.0)


def _pillow_sharp_cover(
    cover_path: str, pixmap: Optional[QPixmap], target_w: int, target_h: int, center_x: float
) -> Optional[np.ndarray]:
    """Scale the full cover artwork comfortably without over-zooming, feathered over a subtle wide wash."""
    img: Optional[Image.Image] = None
    try:
        if cover_path:
            with Image.open(cover_path) as loaded:
                img = loaded.convert("RGB")
        elif pixmap is not None and not pixmap.isNull():
            qimg = pixmap.toImage().convertToFormat(QImage.Format_RGB888)
            stride = qimg.bytesPerLine()
            raw = bytes(qimg.constBits())
            arr = np.frombuffer(raw, dtype=np.uint8).reshape((qimg.height(), stride))[:, : qimg.width() * 3]
            img = Image.fromarray(arr.reshape((qimg.height(), qimg.width(), 3)), mode="RGB")
    except OSError:
        img = None
    if img is None:
        return None

    src_w, src_h = img.size
    if src_w <= 0 or src_h <= 0:
        return None

    # Soft wide ambient fill underneath so widescreen margins harmonize smoothly
    amb_scale = max(target_w / src_w, target_h / src_h)
    amb_w = max(target_w, int(round(src_w * amb_scale)))
    amb_h = max(target_h, int(round(src_h * amb_scale)))
    amb = img.resize((max(200, amb_w // 4), max(120, amb_h // 4)), Image.Resampling.LANCZOS)
    amb = amb.filter(ImageFilter.GaussianBlur(radius=18)).resize((amb_w, amb_h), Image.Resampling.BILINEAR)
    ax0 = max(0, (amb_w - target_w) // 2)
    ay0 = max(0, (amb_h - target_h) // 3)
    ambient_arr = np.asarray(amb.crop((ax0, ay0, ax0 + target_w, ay0 + target_h)), dtype=np.float32) * 0.45

    # Fit the entire cover artwork comfortably inside the stage so the whole illustration stays visible
    avail_w = max(320.0, float(target_w) * 0.72)
    avail_h = max(240.0, float(target_h) * 0.90)
    fit_scale = min(avail_w / src_w, avail_h / src_h)
    fit_w = max(16, min(target_w, int(round(src_w * fit_scale))))
    fit_h = max(16, min(target_h, int(round(src_h * fit_scale))))
    sharp = img.resize((fit_w, fit_h), Image.Resampling.LANCZOS)
    if fit_scale > 1.04:
        sharp = sharp.filter(ImageFilter.UnsharpMask(radius=1.0, percent=45, threshold=3))
    sharp_arr = np.asarray(sharp, dtype=np.float32)

    cx = int(round(max(fit_w / 2.0, min(target_w - fit_w / 2.0, center_x))))
    cy = int(round(target_h * 0.45))
    x0 = max(0, cx - fit_w // 2)
    y0 = max(0, min(target_h - fit_h, cy - fit_h // 2))
    x1 = min(target_w, x0 + fit_w)
    y1 = min(target_h, y0 + fit_h)
    pw, ph = x1 - x0, y1 - y0
    if pw > 0 and ph > 0:
        ux = np.linspace(0.0, 1.0, pw, dtype=np.float32)[None, :]
        uy = np.linspace(0.0, 1.0, ph, dtype=np.float32)[:, None]
        fx = np.clip(np.minimum(ux, 1.0 - ux) / 0.22, 0.0, 1.0)
        fy = np.clip(np.minimum(uy, 1.0 - uy) / 0.16, 0.0, 1.0)
        # Hermite smoothstep feathering on all 4 sides
        fx = fx * fx * (3.0 - 2.0 * fx)
        fy = fy * fy * (3.0 - 2.0 * fy)
        alpha = (fx * fy)[:, :, None]
        ambient_arr[y0:y1, x0:x1] = (
            ambient_arr[y0:y1, x0:x1] * (1.0 - alpha) + sharp_arr[:ph, :pw] * alpha
        )
    return ambient_arr


def _shelf_horizon_y(center_y: float, cover_h: float) -> float:
    return center_y + cover_h * 0.385


def _apply_frosted_floor(
    arr: np.ndarray, floor_y: Optional[float], blur: int = 0
) -> np.ndarray:
    """Apply subtle, realistic frosted-glass Gaussian blur with low opacity so background stays visible."""
    if floor_y is None:
        return arr
    h, w = arr.shape[:2]
    fy = max(8, min(h - 8, int(round(floor_y))))
    lower_h = h - fy
    if lower_h < 8:
        return arr
    lower_u8 = np.clip(arr[fy:, :, :], 0.0, 255.0).astype(np.uint8)
    pil_low = Image.fromarray(lower_u8, "RGB")
    floor_radius = max(4.0, min(80.0, float(max(0, int(blur))) * 2.5))
    blurred = pil_low.filter(ImageFilter.GaussianBlur(radius=floor_radius))
    frost_arr = np.asarray(blurred, dtype=np.float32)

    y_rel = np.linspace(0.0, 1.0, lower_h, dtype=np.float32)[:, None, None]
    frost_base = np.array([210.0, 220.0, 234.0], dtype=np.float32)[None, None, :]
    deep_glass = np.array([10.0, 12.0, 16.0], dtype=np.float32)[None, None, :]
    milky_w = 0.06 * np.exp(-y_rel * 3.5) + 0.02
    dark_w = 0.04 + 0.14 * (y_rel ** 1.1)
    out_low = frost_arr * (1.0 - milky_w) + frost_base * milky_w
    out_low = out_low * (1.0 - dark_w) + deep_glass * dark_w

    rng = np.random.default_rng(2027)
    u1 = rng.random((lower_h, w), dtype=np.float32)
    u2 = rng.random((lower_h, w), dtype=np.float32)
    out_low += ((u1 + u2 - 1.0) * 1.8)[:, :, None]

    res = arr.copy()
    res[fy:, :, :] = np.clip(out_low, 0.0, 255.0)
    return res


def render_debanded_backdrop(
    width: int,
    height: int,
    center_x: float,
    center_y: float,
    cover_w: float,
    cover_h: float,
    cover_path: str,
    pixmap: Optional[QPixmap],
    dominant: QColor,
    halo_enabled: bool,
    dim: float = 0.0,
    blur: int = 0,
    floor_y: Optional[float] = None,
) -> QPixmap:
    """Render a crisp full-res backdrop with triangular-PDF debanding and subtle film grain."""
    w = max(16, int(width))
    h = max(16, int(height))

    y_norm = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    x_norm = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]

    top_c = QColor(WASH_TOP)
    bottom_c = QColor(WASH_BOTTOM)
    base = np.empty((h, w, 3), dtype=np.float32)
    for ch, (t_v, b_v) in enumerate(
        (
            (top_c.red(), bottom_c.red()),
            (top_c.green(), bottom_c.green()),
            (top_c.blue(), bottom_c.blue()),
        )
    ):
        base[:, :, ch] = t_v + (b_v - t_v) * y_norm[:, 0][:, None]

    cover_arr = _pillow_sharp_cover(cover_path, pixmap, w, h, center_x)
    if cover_arr is not None:
        # Smooth atmospheric blend keeping sharp background artwork clearly visible behind cases
        veil = 0.24 + 0.34 * np.exp(-((y_norm - 0.44) / 0.36) ** 2)
        base = base * (1.0 - veil[:, :, None]) + cover_arr * veil[:, :, None]

    if halo_enabled:
        dom = np.array([dominant.red(), dominant.green(), dominant.blue()], dtype=np.float32)
        cx_n = center_x / w
        cy_n = center_y / h
        rx = max(0.28, (cover_w * 2.15) / w)
        ry = max(0.32, (cover_h * 1.45) / h)
        r2 = ((x_norm - cx_n) / rx) ** 2 + ((y_norm - cy_n) / ry) ** 2
        glow = 0.28 * np.exp(-r2 * 1.35)

        spot_ry = max(0.45, (cover_h * 1.75) / h)
        spot_r2 = ((x_norm - cx_n) / (rx * 0.85)) ** 2 + ((y_norm - 0.14) / spot_ry) ** 2
        spotlight = 0.14 * np.exp(-spot_r2 * 1.55)

        halo_w = np.clip(glow + spotlight, 0.0, 0.45)[:, :, None]
        spot_tint = np.clip(dom * 1.25 + 24.0, 0.0, 255.0)
        base = base * (1.0 - halo_w) + spot_tint[None, None, :] * halo_w

    # Gentle cinematic edge vignette
    vx = (x_norm - 0.5) / 0.56
    vy = (y_norm - 0.46) / 0.58
    vig = 1.0 - 0.42 * np.clip((vx * vx + vy * vy) * 0.55, 0.0, 1.0)
    base *= vig[:, :, None]

    if int(blur) > 0:
        pil_base = Image.fromarray(np.clip(base, 0.0, 255.0).astype(np.uint8), "RGB")
        pil_base = pil_base.filter(ImageFilter.GaussianBlur(radius=min(32, int(blur))))
        base = np.asarray(pil_base, dtype=np.float32)
    dim_factor = max(0.25, min(1.0, 1.0 - float(dim)))
    base *= dim_factor

    # Triangular-PDF deband dither + subtle monochrome film grain prevents 8-bit color banding rings
    rng = np.random.default_rng(2026)
    u1 = rng.random((h, w), dtype=np.float32)
    u2 = rng.random((h, w), dtype=np.float32)
    grain = (u1 + u2 - 1.0) * 3.1
    base = np.clip(base + grain[:, :, None], 0.0, 255.0)
    base = _apply_frosted_floor(base, floor_y, blur=blur).astype(np.uint8)

    qimg = QImage(base.data, w, h, w * 3, QImage.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


_ALIGN_CENTERING = {
    "top": (0.5, 0.15),
    "center": (0.5, 0.45),
    "bottom": (0.5, 0.80),
}


def render_custom_backdrop(
    width: int,
    height: int,
    left: int,
    backdrop_path: str,
    dim: float = 0.0,
    blur: int = 0,
    align: str = "center",
    floor_y: Optional[float] = None,
) -> Optional[QPixmap]:
    """Render a custom backdrop centered in the visible shelf area with per-game dim/blur/align."""
    w = max(16, int(width))
    h = max(16, int(height))
    left_px = max(0, min(w - 16, int(left)))
    vis_w = max(16, w - left_px)
    centering = _ALIGN_CENTERING.get(align, (0.5, 0.45))
    try:
        with Image.open(backdrop_path) as loaded:
            rgb = loaded.convert("RGB")
            max_side = int(max(w, h) * 1.45)
            if rgb.width > max_side or rgb.height > max_side:
                rgb.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)
            fitted = ImageOps.fit(
                rgb,
                (vis_w, h),
                method=Image.Resampling.LANCZOS,
                centering=centering,
            )
            if int(blur) > 0:
                fitted = fitted.filter(ImageFilter.GaussianBlur(radius=min(32, int(blur))))
            vis_arr = np.asarray(fitted, dtype=np.float32)
    except OSError:
        return None
    if left_px > 0:
        arr = np.zeros((h, w, 3), dtype=np.float32)
        # Mirror left edge cleanly so hiding the sidebar never reveals black bars
        chunk = vis_arr[:, :min(vis_arr.shape[1], left_px), :][:, ::-1, :]
        arr[:, left_px - chunk.shape[1]:left_px, :] = chunk
        if left_px > chunk.shape[1]:
            arr[:, :left_px - chunk.shape[1], :] = vis_arr[:, :1, :]
        arr[:, left_px:, :] = vis_arr
    else:
        arr = vis_arr
    dim_factor = max(0.25, min(1.0, 1.0 - float(dim)))
    y_norm = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    bottom_fade = np.where(y_norm > 0.68, np.clip((y_norm - 0.68) / 0.32, 0.0, 1.0), 0.0)
    shade = (dim_factor * (1.0 - 0.42 * (bottom_fade ** 1.25)))[:, :, None]
    arr = np.clip(arr * shade, 0.0, 255.0)
    arr = _apply_frosted_floor(arr, floor_y, blur=blur).astype(np.uint8)
    qimg = QImage(arr.data, w, h, w * 3, QImage.Format_RGB888).copy()
    return QPixmap.fromImage(qimg)


@dataclass
class ShelfItem:
    game: Game
    pixmap: Optional[QPixmap]
    cover_path: str
    profile: CaseProfile
    dominant: QColor
    front_cache: Optional[QPixmap] = None
    front_cache_key: tuple = ()
    back_cache: Optional[QPixmap] = None
    back_cache_key: tuple = ()
    refl_cache: Optional[QPixmap] = None
    refl_cache_key: tuple = ()
    gl_cache: Optional[QPixmap] = None
    gl_cache_key: tuple = ()
    gl_refl_cache: Optional[QPixmap] = None
    gl_refl_cache_key: tuple = ()
    back_max_scroll: float = 0.0


class ShelfCanvas(QWidget):
    activated = Signal(object)
    details_requested = Signal(object)
    selection_changed = Signal(object)
    context_requested = Signal(object, object)
    flipped_changed = Signal(bool)
    back_zoom_changed = Signal(bool)
    case_open_changed = Signal(bool)
    media_pulled_changed = Signal(bool)
    manual_requested = Signal(object)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("shelfCanvas")
        self.setMinimumHeight(360)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WA_OpaquePaintEvent, True)

        self.items: list[ShelfItem] = []
        self.index = 0
        self._float = 0.0
        self._target = 0.0
        self._hover_index = -1
        self._hover_lift = 0.0
        self._tilt_x = 0.0
        self._tilt_y = 0.0
        self._tilt_target_x = 0.0
        self._tilt_target_y = 0.0
        self._inset_left = 0
        self._inset_top = 0
        self._inset_bottom = 0
        self._inset_header = 0
        self._halo_enabled = True
        self._backdrop_mix = 1.0
        self._prev_backdrop_item: Optional[ShelfItem] = None
        self._active_backdrop_id: str = ""
        self._backdrop_cache: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._chrome_animating = False
        self._chrome_anim_start_left = 0
        self._chrome_anim_target_left = 0
        self._chrome_anim_start_bg: Optional[QPixmap] = None
        self._chrome_anim_target_bg: Optional[QPixmap] = None
        self._last_backdrop_by_id: OrderedDict[str, QPixmap] = OrderedDict()
        self._inspect_yaw = 0.0
        self._inspect_pitch = 0.0
        self._left_press_pos: Optional[QPointF] = None
        self._left_last_x = 0.0
        self._left_drag_accum = 0.0
        self._left_dragging = False
        self._right_press_pos: Optional[QPointF] = None
        self._right_last_pos: Optional[QPointF] = None
        self._right_dragging = False
        self._suppress_context_menu = False
        self._stage_style = "default"
        self._display_mode = "shelf"

        import random as _rnd

        rng_p = _rnd.Random(2027)
        self._particles: list[list[float]] = [
            [
                rng_p.random(),
                rng_p.random(),
                rng_p.uniform(-0.0005, 0.0005),
                -rng_p.uniform(0.0007, 0.0020),
                rng_p.uniform(1.1, 2.6),
                rng_p.uniform(0.18, 0.55),
                rng_p.uniform(0.0, math.tau),
            ]
            for _ in range(24)
        ]
        self._particle_phase = 0.0
        self._particle_timer = QTimer(self)
        self._particle_timer.setInterval(33)
        self._particle_timer.timeout.connect(self._step_particles)
        if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            self._particle_timer.start()

        self._anim = QPropertyAnimation(self, b"position", self)
        self._anim.setDuration(380)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

        self._hover_anim = QPropertyAnimation(self, b"hover_lift", self)
        self._hover_anim.setDuration(200)
        self._hover_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._bg_anim = QPropertyAnimation(self, b"backdrop_mix", self)
        self._bg_anim.setDuration(360)
        self._bg_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._flip_angle = 0.0
        self._flip_target = 0.0
        self._back_scroll = 0.0
        self._back_max_scroll = 0.0
        self._flip_anim = QPropertyAnimation(self, b"flip_angle", self)
        self._flip_anim.setDuration(320)
        self._flip_anim.setEasingCurve(QEasingCurve.InOutCubic)

        self._back_zoom = 0.0
        self._back_zoom_target = 0.0
        self._back_zoom_anim = QPropertyAnimation(self, b"back_zoom", self)
        self._back_zoom_anim.setDuration(250)
        self._back_zoom_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._case_open = 0.0
        self._case_open_target = 0.0
        self._case_open_anim = QPropertyAnimation(self, b"case_open", self)
        self._case_open_anim.setDuration(340)
        self._case_open_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._media_pull = 0.0
        self._media_pull_target = 0.0
        self._media_pull_anim = QPropertyAnimation(self, b"media_pull", self)
        self._media_pull_anim.setDuration(320)
        self._media_pull_anim.setEasingCurve(QEasingCurve.OutCubic)

        self._media_spin = 0.0
        self._media_spin_anim = QPropertyAnimation(self, b"media_spin", self)
        self._media_spin_anim.setDuration(1100)
        self._media_spin_anim.setEasingCurve(QEasingCurve.InCubic)
        self._launch_timers: list[QTimer] = []
        self._launching_anim = False
        self._launch_open_deg = 174.0
        self._launch_on_ready = None

        self._tilt_timer = QTimer(self)
        self._tilt_timer.setInterval(16)
        self._tilt_timer.timeout.connect(self._step_tilt)

    def prepare_chrome_transition(self, target_left: int) -> None:
        """Pre-render source and target backdrops once so sidebar slides at 60fps with zero black gaps."""
        self._chrome_anim_start_left = self._inset_left
        self._chrome_anim_target_left = max(0, int(target_left))
        center_x, center_y, cover_w, cover_h, _ = self._layout()
        current_item = self._current_item()
        self._chrome_anim_start_bg = self._backdrop_for(
            current_item, center_x, center_y, cover_w, cover_h
        )
        saved_left = self._inset_left
        self._inset_left = self._chrome_anim_target_left
        usable_w = max(320.0, float(self.width() - self._inset_left))
        target_cx = self._inset_left + usable_w / 2.0
        self._chrome_anim_target_bg = self._backdrop_for(
            current_item, target_cx, center_y, cover_w, cover_h
        )
        self._inset_left = saved_left
        self._chrome_animating = True

    def set_chrome_animating(self, active: bool) -> None:
        if active and not self._chrome_animating:
            self._chrome_anim_start_left = self._inset_left
        self._chrome_animating = bool(active)
        if not self._chrome_animating:
            self._chrome_anim_start_bg = None
            self._chrome_anim_target_bg = None
            self.update()

    def set_chrome_insets(self, left: int, top: int, bottom: int = 0, header: int = 0) -> None:
        left_val = max(0, int(left))
        top_val = max(0, int(top))
        bottom_val = max(0, int(bottom))
        header_val = max(0, int(header))
        if (left_val, top_val, bottom_val, header_val) == (
            self._inset_left,
            self._inset_top,
            self._inset_bottom,
            self._inset_header,
        ):
            return
        self._inset_left = left_val
        self._inset_top = top_val
        self._inset_bottom = bottom_val
        self._inset_header = header_val
        self._backdrop_cache.clear()
        self._last_backdrop_by_id.clear()
        self.update()

    def set_halo_enabled(self, enabled: bool) -> None:
        flag = bool(enabled)
        if flag == self._halo_enabled:
            return
        self._halo_enabled = flag
        self._backdrop_cache.clear()
        self._last_backdrop_by_id.clear()
        self.update()

    def get_float(self) -> float:
        return self._float

    def set_float(self, value: float) -> None:
        self._float = float(value)
        self.update()

    position = Property(float, get_float, set_float)

    def get_hover_lift(self) -> float:
        return self._hover_lift

    def set_hover_lift(self, value: float) -> None:
        self._hover_lift = float(value)
        self.update()

    hover_lift = Property(float, get_hover_lift, set_hover_lift)

    def get_backdrop_mix(self) -> float:
        return self._backdrop_mix

    def set_backdrop_mix(self, value: float) -> None:
        self._backdrop_mix = float(value)
        if self._backdrop_mix >= 0.99:
            self._prev_backdrop_item = None
        self.update()

    backdrop_mix = Property(float, get_backdrop_mix, set_backdrop_mix)

    def _step_particles(self) -> None:
        if is_reduced_motion() or not self.isVisible() or not self._halo_enabled:
            return
        win = self.window()
        if win is not None and hasattr(win, "isActiveWindow") and not win.isActiveWindow():
            return
        self._particle_phase += 0.04
        for p in self._particles:
            p[0] = (p[0] + p[2]) % 1.0
            p[1] = p[1] + p[3]
            if p[1] < 0.04:
                p[1] = 0.96
        self.update()

    def _paint_spotlight(
        self,
        painter: QPainter,
        current_item: Optional[ShelfItem],
        center_x: float,
        center_y: float,
        cover_w: float,
        cover_h: float,
        horizon_y: float,
    ) -> None:
        if not self._halo_enabled:
            return
        dom = self._blended_dominant(current_item)
        accent = QColor(active_style().accent)
        tint = _mix(dom, accent, 0.35)
        sway_x = center_x + self._tilt_x * 20.0
        cone_top_w = max(44.0, cover_w * 0.42)
        cone_bot_w = max(180.0, cover_w * 2.15)
        cone_path = QPainterPath()
        cone_path.moveTo(sway_x - cone_top_w * 0.5, 0.0)
        cone_path.lineTo(sway_x + cone_top_w * 0.5, 0.0)
        cone_path.lineTo(sway_x + cone_bot_w * 0.5, horizon_y + cover_h * 0.14)
        cone_path.lineTo(sway_x - cone_bot_w * 0.5, horizon_y + cover_h * 0.14)
        cone_path.closeSubpath()

        beam = QLinearGradient(sway_x, 0.0, sway_x, horizon_y + cover_h * 0.14)
        beam.setColorAt(0.0, QColor(tint.red(), tint.green(), tint.blue(), 34))
        beam.setColorAt(0.45, QColor(tint.red(), tint.green(), tint.blue(), 18))
        beam.setColorAt(1.0, QColor(tint.red(), tint.green(), tint.blue(), 0))
        painter.save()
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(beam))
        painter.drawPath(cone_path)

        pool = QRadialGradient(sway_x, horizon_y + 12.0, cone_bot_w * 0.48)
        pool.setColorAt(0.0, QColor(tint.red(), tint.green(), tint.blue(), 38))
        pool.setColorAt(0.6, QColor(tint.red(), tint.green(), tint.blue(), 12))
        pool.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(QBrush(pool))
        painter.drawEllipse(QPointF(sway_x, horizon_y + 12.0), cone_bot_w * 0.48, max(24.0, cover_h * 0.13))
        painter.restore()

    def _paint_particles(
        self,
        painter: QPainter,
        current_item: Optional[ShelfItem],
        center_x: float,
        cover_w: float,
        horizon_y: float,
    ) -> None:
        if not self._halo_enabled or is_reduced_motion():
            return
        dom = self._blended_dominant(current_item)
        accent = QColor(active_style().accent_2)
        tint = _mix(dom, accent, 0.45)
        w = float(self.width())
        h = max(1.0, horizon_y + 18.0)
        painter.save()
        painter.setPen(Qt.NoPen)
        for px, py, _vx, _vy, rad, base_a, phase in self._particles:
            x = px * w
            y = py * h
            dist_c = abs(x - center_x) / max(180.0, cover_w * 2.2)
            spot_boost = max(0.25, 1.0 - min(1.0, dist_c * 0.75))
            twinkle = 0.6 + 0.4 * math.sin(self._particle_phase + phase)
            alpha = int(255 * base_a * spot_boost * twinkle)
            if alpha < 8:
                continue
            painter.setBrush(QColor(tint.red(), tint.green(), tint.blue(), alpha))
            painter.drawEllipse(QPointF(x, y), rad, rad)
        painter.restore()

    def _step_tilt(self) -> None:
        if is_reduced_motion():
            self._tilt_x = 0.0
            self._tilt_y = 0.0
            self._tilt_target_x = 0.0
            self._tilt_target_y = 0.0
            self._tilt_timer.stop()
            self.update()
            return
        dx = self._tilt_target_x - self._tilt_x
        dy = self._tilt_target_y - self._tilt_y
        if abs(dx) < 0.008 and abs(dy) < 0.008:
            self._tilt_x = self._tilt_target_x
            self._tilt_y = self._tilt_target_y
            self._tilt_timer.stop()
        else:
            self._tilt_x += dx * 0.24
            self._tilt_y += dy * 0.24
        self.update()

    def set_games(self, games: list[Game]) -> None:
        previous = self.current_game()
        fallback = QColor(active_style().accent)
        items: list[ShelfItem] = []
        for game in games:
            profile = case_profile(game)
            item_fallback = QColor(profile.header_accent or fallback.name())
            pixmap, cover_path, dominant = _cached_cover_data(game, item_fallback)
            items.append(ShelfItem(game, pixmap, cover_path, profile, dominant))
        self.items = items
        self.index = 0
        if previous is not None:
            for position, item in enumerate(self.items):
                if item.game.id == previous.id:
                    self.index = position
                    break
        self.index = max(0, min(self.index, len(self.items) - 1))
        self._float = float(self.index)
        self._target = self._float
        current_item = self._current_item()
        self._active_backdrop_id = current_item.game.id if current_item else ""
        self._prev_backdrop_item = None
        self._backdrop_mix = 1.0
        self._last_backdrop_by_id.clear()
        self._trim_item_caches()
        self._sync()
        self._emit_selection()

    def _load(self, game: Game) -> Optional[QPixmap]:
        path = game_cover(game)
        if path is None:
            return None
        pixmap = QPixmap(str(path))
        return None if pixmap.isNull() else pixmap

    def reset_position(self) -> None:
        self._anim.stop()
        self.index = 0
        self._float = 0.0
        self._target = 0.0
        self._emit_selection()
        self.update()

    def current_game(self) -> Optional[Game]:
        if not self.items:
            return None
        if 0 <= self.index < len(self.items):
            return self.items[self.index].game
        return None

    def select_game_by_id(self, game_id: str) -> bool:
        for idx, item in enumerate(self.items):
            if item.game.id == game_id:
                self.index = idx
                self._sync()
                self._emit_selection()
                return True
        return False

    def _current_item(self) -> Optional[ShelfItem]:
        if 0 <= self.index < len(self.items):
            return self.items[self.index]
        return None

    def _sync(self) -> None:
        self._reset_flip()
        self._anim.stop()
        target = float(self.index)
        if is_reduced_motion():
            self._float = target
        else:
            self._anim.setStartValue(self._float)
            self._anim.setEndValue(target)
            self._anim.start()
        self.update()

    def _start_backdrop_transition(
        self, previous: Optional[ShelfItem], current: Optional[ShelfItem]
    ) -> None:
        cur_id = current.game.id if current is not None else ""
        if cur_id == self._active_backdrop_id:
            return
        self._prev_backdrop_item = previous
        self._active_backdrop_id = cur_id
        self._bg_anim.stop()
        if is_reduced_motion():
            self._backdrop_mix = 1.0
            self.update()
            return
        self._backdrop_mix = 0.0
        self._bg_anim.setStartValue(0.0)
        self._bg_anim.setEndValue(1.0)
        self._bg_anim.start()

    def _emit_selection(self) -> None:
        game = self.current_game()
        if game is not None:
            self.selection_changed.emit(game)
        self.update()

    def prewarm_nearby(self, radius: int = 4) -> None:
        """Pre-render 3D GL cases around current index so early shelf scrolling is instant."""
        if not self.items or os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            return
        center_x, center_y, cover_w, cover_h, gap = self._layout()
        start = max(0, self.index - radius)
        end = min(len(self.items) - 1, self.index + radius)
        for pos in range(start, end + 1):
            geometry = self._slot_geometry(pos, gap, cover_w)
            if geometry is None:
                continue
            self._render_gl_case(
                self.items[pos],
                geometry,
                center_x,
                center_y,
                cover_w,
                cover_h,
                selected=(pos == self.index),
            )

    def display_mode(self) -> str:
        return self._display_mode

    def set_display_mode(self, mode: str) -> None:
        clean = (mode or "shelf").strip().lower()
        if clean not in {"shelf", "showcase", "wall", "carousel"}:
            clean = "shelf"
        if self._display_mode != clean:
            self._display_mode = clean
            self.update()

    def set_stage_style(self, stage: str) -> None:
        clean = (stage or "default").strip().lower()
        if clean not in {"default", "wood", "dark_glass", "led_showcase", "minimal"}:
            clean = "default"
        if self._stage_style != clean:
            self._stage_style = clean
            self.update()

    def _trim_item_caches(self) -> None:
        large_lib = len(self.items) > 24
        for idx, item in enumerate(self.items):
            dist = abs(idx - self.index)
            if dist > 4:
                item.gl_cache = None
                item.gl_cache_key = ()
                item.gl_refl_cache = None
                item.gl_refl_cache_key = ()
                item.back_cache = None
                item.back_cache_key = ()
                item.refl_cache = None
                item.refl_cache_key = ()
                item.front_cache = None
                item.front_cache_key = ()
            if large_lib and dist > 10:
                item.pixmap = None

    def step(self, delta: int) -> None:
        if not self.items:
            return
        if self._launching_anim:
            self._cancel_launch_animation()
        previous_item = self._current_item()
        old_index = self.index
        new_index = max(0, min(self.index + delta, len(self.items) - 1))
        self.index = new_index
        current_item = self._current_item()
        if new_index != old_index:
            self._back_scroll = 0.0
            self._back_max_scroll = 0.0
            self._trim_item_caches()
            self._start_backdrop_transition(previous_item, current_item)
            play_ui_sound("step")
        self._sync()
        self._emit_selection()

    def showEvent(self, event) -> None:  # noqa: N802 - API de Qt
        super().showEvent(event)
        if os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen":
            if not self._particle_timer.isActive():
                self._particle_timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802 - API de Qt
        self._particle_timer.stop()
        super().hideEvent(event)

    def moveEvent(self, event) -> None:  # noqa: N802 - API de Qt
        super().moveEvent(event)
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802 - API de Qt
        super().resizeEvent(event)
        self._backdrop_cache.clear()
        self._last_backdrop_by_id.clear()
        self.update()

    def wheelEvent(self, event) -> None:  # noqa: N802 - API de Qt
        if not self.items:
            return
        if self.is_flipped():
            item = self._current_item()
            max_scroll = max(self._back_max_scroll, item.back_max_scroll if item else 0.0)
            if max_scroll > 0.0:
                dy = event.angleDelta().y()
                if dy == 0:
                    dy = event.pixelDelta().y()
                if dy != 0:
                    step_px = 32.0
                    self._back_scroll = max(
                        0.0,
                        min(
                            max_scroll,
                            self._back_scroll + (-step_px if dy > 0 else step_px),
                        ),
                    )
                    self._back_max_scroll = max_scroll
                    self.update()
        event.accept()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - API de Qt
        key = event.key()
        if key in (Qt.Key_Left, Qt.Key_A):
            self.step(-1)
            event.accept()
            return
        if key in (Qt.Key_Right, Qt.Key_D):
            self.step(1)
            event.accept()
            return
        if key == Qt.Key_Home and self.items:
            self.step(-self.index)
            event.accept()
            return
        if key == Qt.Key_End and self.items:
            self.step(len(self.items) - 1 - self.index)
            event.accept()
            return
        if key == Qt.Key_PageUp:
            self.step(-5)
            event.accept()
            return
        if key == Qt.Key_PageDown:
            self.step(5)
            event.accept()
            return
        if key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            game = self.current_game()
            if game is not None:
                self.activated.emit(game)
            event.accept()
            return
        if key == Qt.Key_Escape:
            if self.is_media_pulled():
                self.set_media_pulled(False)
                event.accept()
                return
            if self.is_case_open():
                self.set_case_open(False)
                event.accept()
                return
            if self.is_back_zoomed():
                self.set_back_zoom(False)
                event.accept()
                return
        if key == Qt.Key_E and event.modifiers() == Qt.NoModifier:
            if self.items:
                self.toggle_back_zoom()
            event.accept()
            return
        if key == Qt.Key_G and event.modifiers() == Qt.NoModifier:
            if self.items:
                self.toggle_flip()
            event.accept()
            return
        if key == Qt.Key_O and event.modifiers() == Qt.NoModifier:
            if self.items:
                self.toggle_case_open()
            event.accept()
            return
        if key in (Qt.Key_I, Qt.Key_Up):
            game = self.current_game()
            if game is not None:
                self.details_requested.emit(game)
            event.accept()
            return
        if key == Qt.Key_Down:
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802 - API de Qt
        point = event.position()
        if (
            (event.buttons() & Qt.RightButton)
            and self._right_press_pos is not None
            and self.is_back_zoomed()
        ):
            if (
                not self._right_dragging
                and (point - self._right_press_pos).manhattanLength() > 4.0
            ):
                self._right_dragging = True
            if self._right_dragging and self._right_last_pos is not None:
                dx = point.x() - self._right_last_pos.x()
                dy = point.y() - self._right_last_pos.y()
                self._inspect_yaw = (self._inspect_yaw + dx * 0.55) % 360.0
                self._inspect_pitch = max(
                    -65.0, min(65.0, self._inspect_pitch + dy * 0.45)
                )
                self._right_last_pos = point
                self.setCursor(Qt.SizeAllCursor)
                self.update()
                event.accept()
                return

        if (event.buttons() & Qt.LeftButton) and self._left_press_pos is not None:
            if (
                not self._left_dragging
                and abs(point.x() - self._left_press_pos.x()) > 6.0
            ):
                self._left_dragging = True
            if self._left_dragging and self.items:
                dx = point.x() - self._left_last_x
                self._left_last_x = point.x()
                self._anim.stop()
                _cx, _cy, cover_w, _ch, gap = self._layout()
                stride = max(110.0, (cover_w + gap * 0.72) * 0.55)
                self._float = max(
                    0.0, min(float(len(self.items) - 1), self._float - dx / stride)
                )
                new_index = max(0, min(len(self.items) - 1, int(round(self._float))))
                if new_index != self.index:
                    prev_item = self._current_item()
                    self.index = new_index
                    self._reset_flip()
                    self._trim_item_caches()
                    self._start_backdrop_transition(prev_item, self._current_item())
                    self._emit_selection()
                else:
                    self.update()
                self.setCursor(Qt.ClosedHandCursor)
                event.accept()
                return

        position = self._hit_test(point)
        if position != self._hover_index:
            self._hover_index = position
            lift = 0.0 if position < 0 else 1.0
            self._hover_anim.stop()
            if is_reduced_motion():
                self._hover_lift = lift
                self.update()
            else:
                self._hover_anim.setStartValue(self._hover_lift)
                self._hover_anim.setEndValue(lift)
                self._hover_anim.start()
        self._tilt_target_x = 0.0
        self._tilt_target_y = 0.0
        self._tilt_x = 0.0
        self._tilt_y = 0.0
        if self._tilt_timer.isActive():
            self._tilt_timer.stop()
        self.setCursor(Qt.PointingHandCursor if position >= 0 else Qt.ArrowCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802 - API de Qt
        self._hover_index = -1
        self._hover_anim.stop()
        if is_reduced_motion():
            self._hover_lift = 0.0
            self._tilt_target_x = 0.0
            self._tilt_target_y = 0.0
            self._tilt_x = 0.0
            self._tilt_y = 0.0
            if self._tilt_timer.isActive():
                self._tilt_timer.stop()
            self.update()
        else:
            self._hover_anim.setStartValue(self._hover_lift)
            self._hover_anim.setEndValue(0.0)
            self._hover_anim.start()
            self._tilt_target_x = 0.0
            self._tilt_target_y = 0.0
            if not self._tilt_timer.isActive() and (
                abs(self._tilt_x) > 0.008 or abs(self._tilt_y) > 0.008
            ):
                self._tilt_timer.start()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - API de Qt
        if event.button() == Qt.LeftButton:
            self._left_press_pos = event.position()
            self._left_last_x = event.position().x()
            self._left_drag_accum = 0.0
            self._left_dragging = False
            event.accept()
            return
        if event.button() == Qt.RightButton and self.is_back_zoomed():
            self._right_press_pos = event.position()
            self._right_last_pos = event.position()
            self._right_dragging = False
            self._suppress_context_menu = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 - API de Qt
        if event.button() == Qt.RightButton and self._right_press_pos is not None:
            was_drag = self._right_dragging
            self._right_press_pos = None
            self._right_last_pos = None
            self._right_dragging = False
            self.setCursor(Qt.ArrowCursor)
            if was_drag:
                self._suppress_context_menu = True
                event.accept()
                return
        if event.button() == Qt.LeftButton and self._left_press_pos is not None:
            was_drag = self._left_dragging
            self._left_press_pos = None
            self._left_dragging = False
            self._left_drag_accum = 0.0
            if was_drag:
                self._sync()
                position = self._hit_test(event.position())
                self.setCursor(Qt.PointingHandCursor if position >= 0 else Qt.ArrowCursor)
                event.accept()
                return
            position = self._hit_test(event.position())
            if position == self.index and position >= 0:
                if self.is_case_open():
                    if self.is_media_pulled() or event.position().x() >= self.width() * 0.5:
                        self.toggle_media_pulled()
                    else:
                        game = self.current_game()
                        if game is not None:
                            self.manual_requested.emit(game)
                else:
                    game = self.current_game()
                    if game is not None:
                        self.activated.emit(game)
            elif position >= 0:
                self.step(position - self.index)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802 - API de Qt
        if event.button() == Qt.LeftButton:
            position = self._hit_test(event.position())
            if position == self.index and position >= 0:
                game = self.current_game()
                if game is not None:
                    self.activated.emit(game)
        event.accept()

    def contextMenuEvent(self, event) -> None:  # noqa: N802 - API de Qt
        if self._right_dragging or self._suppress_context_menu:
            self._suppress_context_menu = False
            event.accept()
            return
        position = self._hit_test(QPointF(event.pos()))
        if position >= 0 and position != self.index:
            self.step(position - self.index)
        game = self.items[position].game if position >= 0 else self.current_game()
        if game is not None:
            self.context_requested.emit(game, event.globalPos())
            event.accept()

    def _layout(self):
        usable_w = max(320.0, float(self.width() - self._inset_left))
        carousel_top = float(self._inset_top + self._inset_header)
        bottom_pad = float(self._inset_bottom) if self._inset_bottom > 0 else 140.0
        carousel_bottom = max(carousel_top + 220.0, float(self.height()) - bottom_pad)
        carousel_h = carousel_bottom - carousel_top
        center_x = self._inset_left + usable_w / 2.0
        scale = min(usable_w / 1240.0, (carousel_h - 18.0) / CASE_H, 1.18)
        cover_w = CASE_W * max(0.64, scale)
        cover_h = CASE_H * max(0.64, scale)
        center_y = min(carousel_top + carousel_h * 0.53, carousel_bottom - cover_h * 0.50 - 14.0)
        gap = cover_w * 0.86
        return center_x, center_y, cover_w, cover_h, gap

    def _slot_geometry(self, position: float, gap: float, cover_w: float):
        offset = position - self._float
        distance = abs(offset)
        mode = getattr(self, "_display_mode", "shelf")
        if mode == "wall":
            if distance > 5.2:
                return None
            lateral = gap * 0.92 * offset
            depth = 1.0 / (1.0 + distance * 0.14)
            focus = max(0.0, 1.0 - min(1.0, distance))
            lift = _smooth(focus) * (cover_w * 0.024) + focus * self._hover_lift * (cover_w * 0.016)
            return {
                "x": lateral,
                "scale": 0.72 + 0.24 * depth,
                "dim": min(0.45, distance * 0.12),
                "lift": lift,
                "focus": focus,
                "distance": distance,
                "turn": max(-0.35, min(0.35, offset * 0.12)),
            }
        if mode == "showcase":
            if distance > 2.4:
                return None
            lateral = gap * 1.25 * offset
            depth = 1.0 / (1.0 + distance * 0.78)
            focus = max(0.0, 1.0 - min(1.0, distance))
            lift = _smooth(focus) * (cover_w * 0.05) + focus * self._hover_lift * (cover_w * 0.02)
            return {
                "x": lateral,
                "scale": (0.44 + 0.68 * depth),
                "dim": min(0.78, distance * 0.42),
                "lift": lift,
                "focus": focus,
                "distance": distance,
                "turn": 0.0,
            }
        if mode == "carousel":
            if distance > 3.6:
                return None
            lateral = gap * 0.76 * offset
            depth = 1.0 / (1.0 + distance * 0.62)
            focus = max(0.0, 1.0 - min(1.0, distance))
            lift = _smooth(focus) * (cover_w * 0.036) + focus * self._hover_lift * (cover_w * 0.016)
            return {
                "x": lateral,
                "scale": 0.48 + 0.54 * depth,
                "dim": min(0.68, distance * 0.26),
                "lift": lift,
                "focus": focus,
                "distance": distance,
                "turn": max(-1.0, min(1.0, offset * 1.45)),
            }
        if distance > 3.2:
            return None
        lateral = gap * offset * (1.0 + distance * 0.04) + math.copysign(1.0, offset) * distance * distance * gap * 0.06
        depth = 1.0 / (1.0 + distance * 0.52)
        focus = max(0.0, 1.0 - min(1.0, distance))
        lift = _smooth(1.0 - min(1.0, distance)) * (cover_w * 0.032)
        lift += focus * self._hover_lift * (cover_w * 0.016)
        return {
            "x": lateral,
            "scale": 0.52 + 0.48 * depth,
            "dim": min(0.7, distance * 0.28),
            "lift": lift,
            "focus": focus,
            "distance": distance,
            "turn": max(-1.0, min(1.0, offset)),
        }

    def _case_rect(
        self,
        item: ShelfItem,
        geometry: dict,
        center_x: float,
        center_y: float,
        cover_w: float,
        cover_h: float,
    ) -> QRectF:
        width = cover_w * item.profile.w_scale * geometry["scale"]
        height = cover_h * item.profile.h_scale * geometry["scale"]
        shelf_floor = center_y + cover_h * 0.50
        bottom = shelf_floor - geometry["lift"] - (cover_h * 0.50 * (1.0 - geometry["scale"]))
        top = bottom - height
        left = center_x + geometry["x"] - width / 2.0
        return QRectF(left, top, width, height)

    def _hit_test(self, point: QPointF) -> int:
        if not self.items:
            return -1
        center_x, center_y, cover_w, cover_h, gap = self._layout()
        if 0 <= self.index < len(self.items) and self._back_zoom > 0.005:
            sel_geo = self._slot_geometry(self.index, gap, cover_w)
            if sel_geo is not None:
                sel_rect = self._case_rect(
                    self.items[self.index], sel_geo, center_x, center_y, cover_w, cover_h
                )
                scale_boost = 1.0 + 0.44 * self._back_zoom
                width_mult = 1.65 if self.is_case_open() else 1.0
                zoom_rect = QRectF(
                    sel_rect.center().x() - (sel_rect.width() * scale_boost * width_mult) / 2.0,
                    sel_rect.center().y()
                    - (sel_rect.height() * scale_boost) / 2.0
                    - cover_h * 0.04 * self._back_zoom,
                    sel_rect.width() * scale_boost * width_mult,
                    sel_rect.height() * scale_boost,
                )
                if zoom_rect.contains(point):
                    return self.index
        best = -1
        best_distance = 1e9
        for position in range(len(self.items)):
            geometry = self._slot_geometry(position, gap, cover_w)
            if geometry is None:
                continue
            rect = self._case_rect(
                self.items[position], geometry, center_x, center_y, cover_w, cover_h
            )
            if rect.contains(point):
                distance = abs(point.x() - rect.center().x())
                if distance < best_distance:
                    best_distance = distance
                    best = position
        return best

    def _backdrop_for(
        self,
        item: Optional[ShelfItem],
        center_x: float,
        center_y: float,
        cover_w: float,
        cover_h: float,
    ) -> QPixmap:
        key_id = item.game.id if item is not None else "__none__"
        if self._chrome_animating and key_id in self._last_backdrop_by_id:
            return self._last_backdrop_by_id[key_id]
        cov_key = item.cover_path if item is not None else ""
        custom_path = str(game_backdrop(item.game) or "") if item is not None else ""
        bg_dim = float(getattr(item.game, "backdrop_dim", 0.0) or 0.0) if item is not None else 0.0
        bg_blur = int(getattr(item.game, "backdrop_blur", 0) or 0) if item is not None else 0
        bg_align = str(getattr(item.game, "backdrop_align", "center") or "center") if item is not None else "center"
        cache_key = (
            key_id,
            cov_key,
            custom_path,
            bg_dim,
            bg_blur,
            bg_align,
            self.width(),
            self.height(),
            self._inset_left,
            int(center_x),
            int(center_y),
            self._halo_enabled,
        )
        cached = self._backdrop_cache.get(cache_key)
        if cached is not None:
            self._backdrop_cache.move_to_end(cache_key)
            self._last_backdrop_by_id[key_id] = cached
            return cached
        horizon_y = _shelf_horizon_y(center_y, cover_h)
        rendered = (
            render_custom_backdrop(
                self.width(),
                self.height(),
                self._inset_left,
                custom_path,
                dim=bg_dim,
                blur=bg_blur,
                align=bg_align,
                floor_y=horizon_y,
            )
            if custom_path
            else None
        )
        if rendered is None:
            fallback = QColor(active_style().accent)
            rendered = render_debanded_backdrop(
                self.width(),
                self.height(),
                center_x,
                center_y,
                cover_w,
                cover_h,
                cov_key,
                item.pixmap if item is not None else None,
                item.dominant if item is not None else fallback,
                self._halo_enabled,
                dim=bg_dim,
                blur=bg_blur,
                floor_y=horizon_y,
            )
        self._backdrop_cache[cache_key] = rendered
        self._last_backdrop_by_id[key_id] = rendered
        self._last_backdrop_by_id.move_to_end(key_id)
        while len(self._last_backdrop_by_id) > 3:
            self._last_backdrop_by_id.popitem(last=False)
        if len(self._backdrop_cache) > 5:
            self._backdrop_cache.popitem(last=False)
        return rendered

    def paintEvent(self, event) -> None:  # noqa: N802 - API de Qt
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.fillRect(self.rect(), QColor(CANVAS_BG))

        center_x, center_y, cover_w, cover_h, gap = self._layout()
        current_item = self._current_item()

        self._paint_backdrop(painter, current_item, center_x, center_y, cover_w, cover_h)
        self._paint_floor(painter, current_item, center_x, center_y, cover_w, cover_h)

        order: list[tuple[int, float, dict]] = []
        for position in range(len(self.items)):
            geometry = self._slot_geometry(position, gap, cover_w)
            if geometry is None:
                continue
            order.append((position, position - self._float, geometry))
        order.sort(key=lambda entry: -abs(entry[1]))

        horizon_y = _shelf_horizon_y(center_y, cover_h)
        self._paint_spotlight(painter, current_item, center_x, center_y, cover_w, cover_h, horizon_y)
        self._paint_particles(painter, current_item, center_x, cover_w, horizon_y)
        painter.save()
        painter.setClipRect(QRectF(0.0, horizon_y, float(self.width()), max(0.0, float(self.height()) - horizon_y)))
        for position, _, geometry in order:
            self._paint_reflection(
                painter,
                self.items[position],
                geometry,
                center_x,
                center_y,
                cover_w,
                cover_h,
                selected=(position == self.index),
            )
        painter.restore()

        for position, _, geometry in order:
            self._paint_case(
                painter,
                self.items[position],
                geometry,
                center_x,
                center_y,
                cover_w,
                cover_h,
                selected=(position == self.index),
            )

        painter.end()

    def _blended_dominant(self, current_item: Optional[ShelfItem]) -> QColor:
        fallback = QColor(active_style().accent)
        target_color = current_item.dominant if current_item is not None else fallback
        if self._prev_backdrop_item is not None and self._backdrop_mix < 1.0:
            return _mix(self._prev_backdrop_item.dominant, target_color, self._backdrop_mix)
        return target_color

    def _paint_backdrop(
        self,
        painter: QPainter,
        current_item: Optional[ShelfItem],
        center_x: float,
        center_y: float,
        cover_w: float,
        cover_h: float,
    ) -> None:
        mix = _smooth(self._backdrop_mix)
        if self._prev_backdrop_item is not None and mix < 0.99:
            prev_bg = self._backdrop_for(
                self._prev_backdrop_item, center_x, center_y, cover_w, cover_h
            )
            painter.drawPixmap(0, 0, prev_bg)
            cur_bg = self._backdrop_for(current_item, center_x, center_y, cover_w, cover_h)
            painter.save()
            painter.setOpacity(mix)
            painter.drawPixmap(0, 0, cur_bg)
            painter.restore()
            return
        if (
            self._chrome_animating
            and self._chrome_anim_start_bg is not None
            and self._chrome_anim_target_bg is not None
        ):
            painter.drawPixmap(0, 0, self._chrome_anim_start_bg)
            span = max(1, abs(self._chrome_anim_target_left - self._chrome_anim_start_left))
            progress = max(0.0, min(1.0, abs(self._inset_left - self._chrome_anim_start_left) / span))
            painter.save()
            painter.setOpacity(_smooth(progress))
            painter.drawPixmap(0, 0, self._chrome_anim_target_bg)
            painter.restore()
            return
        cur_bg = self._backdrop_for(current_item, center_x, center_y, cover_w, cover_h)
        painter.drawPixmap(0, 0, cur_bg)

    def _paint_floor(
        self,
        painter: QPainter,
        current_item: Optional[ShelfItem],
        center_x: float,
        center_y: float,
        cover_w: float,
        cover_h: float,
    ) -> None:
        rect = QRectF(self.rect())
        floor_y = _shelf_horizon_y(center_y, cover_h)
        dominant = self._blended_dominant(current_item) if self._halo_enabled else QColor(active_style().accent)

        floor_rect = QRectF(0, floor_y, rect.width(), max(0.0, rect.bottom() - floor_y))
        stage = getattr(self, "_stage_style", "default")
        if stage == "wood":
            wood = QLinearGradient(0, floor_y, 0, rect.bottom())
            wood.setColorAt(0.0, QColor(58, 36, 22, 215))
            wood.setColorAt(0.35, QColor(42, 25, 15, 235))
            wood.setColorAt(1.0, QColor(20, 12, 8, 250))
            painter.fillRect(floor_rect, QBrush(wood))
            painter.save()
            painter.setPen(QPen(QColor(92, 58, 34, 42), 1.0))
            step_y = max(6.0, floor_rect.height() / 10.0)
            y = floor_y + 4.0
            while y < rect.bottom():
                painter.drawLine(QPointF(0, y), QPointF(rect.width(), y))
                y += step_y
            painter.restore()
            painter.setPen(QPen(QColor(180, 130, 82, 110), 1.5))
            painter.drawLine(QPointF(0, floor_y), QPointF(rect.width(), floor_y))
            return
        if stage == "dark_glass":
            glass = QLinearGradient(0, floor_y, 0, rect.bottom())
            glass.setColorAt(0.0, QColor(12, 16, 24, 215))
            glass.setColorAt(0.25, QColor(7, 9, 14, 235))
            glass.setColorAt(1.0, QColor(2, 3, 5, 252))
            painter.fillRect(floor_rect, QBrush(glass))
            painter.setPen(QPen(QColor(210, 225, 255, 95), 1.4))
            painter.drawLine(QPointF(0, floor_y), QPointF(rect.width(), floor_y))
            return
        if stage == "led_showcase":
            led_bg = QLinearGradient(0, floor_y, 0, rect.bottom())
            led_bg.setColorAt(0.0, QColor(dominant.red(), dominant.green(), dominant.blue(), 48))
            led_bg.setColorAt(0.22, QColor(12, 15, 24, 215))
            led_bg.setColorAt(1.0, QColor(4, 5, 10, 248))
            painter.fillRect(floor_rect, QBrush(led_bg))
            glow_h = min(28.0, max(10.0, floor_rect.height() * 0.16))
            led_glow = QLinearGradient(0, floor_y, 0, floor_y + glow_h)
            led_glow.setColorAt(0.0, QColor(dominant.red(), dominant.green(), dominant.blue(), 130))
            led_glow.setColorAt(1.0, QColor(dominant.red(), dominant.green(), dominant.blue(), 0))
            painter.fillRect(QRectF(0, floor_y, rect.width(), glow_h), QBrush(led_glow))
            painter.setPen(QPen(QColor(dominant.red(), dominant.green(), dominant.blue(), 220), 2.0))
            painter.drawLine(QPointF(0, floor_y), QPointF(rect.width(), floor_y))
            return
        if stage == "synthwave":
            syn = QLinearGradient(0, floor_y, 0, rect.bottom())
            syn.setColorAt(0.0, QColor(88, 28, 135, 165))
            syn.setColorAt(0.35, QColor(24, 12, 48, 225))
            syn.setColorAt(1.0, QColor(8, 4, 18, 250))
            painter.fillRect(floor_rect, QBrush(syn))
            painter.save()
            painter.setPen(QPen(QColor(236, 72, 153, 68), 1.0))
            step_y = max(8.0, floor_rect.height() / 7.0)
            y = floor_y + 4.0
            while y < rect.bottom():
                painter.drawLine(QPointF(0, y), QPointF(rect.width(), y))
                y += step_y
            cx_grid = rect.center().x()
            for col in range(-8, 9):
                x_top = cx_grid + col * 65.0
                x_bot = cx_grid + col * 190.0
                painter.drawLine(QPointF(x_top, floor_y), QPointF(x_bot, rect.bottom()))
            painter.restore()
            painter.setPen(QPen(QColor(34, 211, 238, 195), 2.0))
            painter.drawLine(QPointF(0, floor_y), QPointF(rect.width(), floor_y))
            return
        if stage == "studio":
            studio = QLinearGradient(0, floor_y, 0, rect.bottom())
            studio.setColorAt(0.0, QColor(dominant.red(), dominant.green(), dominant.blue(), 34))
            studio.setColorAt(0.35, QColor(14, 15, 20, 235))
            studio.setColorAt(1.0, QColor(6, 7, 10, 252))
            painter.fillRect(floor_rect, QBrush(studio))
            painter.setPen(QPen(QColor(dominant.red(), dominant.green(), dominant.blue(), 120), 1.4))
            painter.drawLine(QPointF(0, floor_y), QPointF(rect.width(), floor_y))
            return
        if stage == "minimal":
            minimal = QLinearGradient(0, floor_y, 0, rect.bottom())
            minimal.setColorAt(0.0, QColor(18, 20, 26, 175))
            minimal.setColorAt(1.0, QColor(10, 11, 15, 230))
            painter.fillRect(floor_rect, QBrush(minimal))
            painter.setPen(QPen(QColor(255, 255, 255, 34), 1.0))
            painter.drawLine(QPointF(0, floor_y), QPointF(rect.width(), floor_y))
            return

        frost_glass = QLinearGradient(0, floor_y, 0, rect.bottom())
        tint_alpha = 12 if self._halo_enabled else 6
        frost_glass.setColorAt(0.0, QColor(dominant.red(), dominant.green(), dominant.blue(), tint_alpha))
        frost_glass.setColorAt(0.08, QColor(225, 232, 245, 14))
        frost_glass.setColorAt(0.45, QColor(14, 16, 20, 26))
        frost_glass.setColorAt(1.0, QColor(5, 6, 8, 64))
        painter.fillRect(floor_rect, QBrush(frost_glass))

        # Subtle frosted-glass highlight right below the horizon line
        frost_h = min(22.0, max(8.0, floor_rect.height() * 0.12))
        frost = QLinearGradient(0, floor_y, 0, floor_y + frost_h)
        frost.setColorAt(0.0, QColor(240, 245, 255, 18))
        frost.setColorAt(1.0, QColor(240, 245, 255, 0))
        painter.fillRect(QRectF(0, floor_y, rect.width(), frost_h), QBrush(frost))

        sheen = QLinearGradient(0, floor_y, rect.width(), floor_y)
        sheen.setColorAt(0.0, QColor(0, 0, 0, 0))
        sheen.setColorAt(
            0.30,
            QColor(dominant.red(), dominant.green(), dominant.blue(), 46 if self._halo_enabled else 22),
        )
        sheen.setColorAt(0.55, QColor(255, 252, 244, 96))
        sheen.setColorAt(
            0.78,
            QColor(dominant.red(), dominant.green(), dominant.blue(), 46 if self._halo_enabled else 22),
        )
        sheen.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(QPen(QBrush(sheen), 1.3))
        painter.drawLine(QPointF(0, floor_y), QPointF(rect.width(), floor_y))

    def _front_pixmap_for(
        self, item: ShelfItem, base_w: int, base_h: int
    ) -> QPixmap:
        """Render and cache the complete 3D box front design (title, art, console band, badge, border)."""
        if item.pixmap is None and item.cover_path:
            item.pixmap = self._load(item.game)
        style = active_style()
        dpr = min(2.0, max(1.0, float(self.devicePixelRatioF())))
        key = (
            max(48, base_w),
            max(48, base_h),
            item.game.title,
            item.game.favorite,
            item.game.state,
            item.cover_path,
            item.profile.key,
            style.key,
            round(dpr, 2),
        )
        if item.front_cache is not None and item.front_cache_key == key:
            return item.front_cache

        width = float(key[0])
        height = float(key[1])
        pix = QPixmap(max(48, int(round(width * dpr))), max(48, int(round(height * dpr))))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)
        buf = QPainter(pix)
        buf.setRenderHint(QPainter.Antialiasing)
        buf.setRenderHint(QPainter.SmoothPixmapTransform)
        buf.setRenderHint(QPainter.TextAntialiasing)

        frame = QRectF(0.0, 0.0, width, height)
        profile = item.profile
        radius = profile.radius

        if profile.shell_kind != "template":
            outer = QPainterPath()
            outer.addRoundedRect(frame, radius, radius)
            buf.setClipPath(outer)

        if profile.shell_kind == "pc_keepcase":
            band_h = height * 0.115
            art = QRectF(0.0, 0.0, width, height - band_h)
            band = QRectF(0.0, height - band_h, width, band_h)

            if item.pixmap is not None and not item.pixmap.isNull():
                src_size = art.size().toSize()
                ratio = item.pixmap.width() / max(1, item.pixmap.height())
                target_ratio = art.width() / max(1.0, art.height())
                if ratio > target_ratio * 1.25:
                    buf.fillRect(art, QColor("#080705"))
                    small = QSize(max(1, int(src_size.width() * 0.14)), max(1, int(src_size.height() * 0.14)))
                    backdrop = item.pixmap.scaled(
                        small, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
                    ).scaled(src_size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                    buf.setOpacity(0.42)
                    buf.drawPixmap(
                        QPointF(art.center().x() - backdrop.width() / 2.0, art.center().y() - backdrop.height() / 2.0),
                        backdrop,
                    )
                    buf.setOpacity(1.0)
                    scaled = item.pixmap.scaled(src_size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    buf.drawPixmap(
                        QPointF(art.center().x() - scaled.width() / 2.0, art.center().y() - scaled.height() / 2.0),
                        scaled,
                    )
                else:
                    src = item.pixmap.scaled(src_size, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                    sx = max(0, (src.width() - src_size.width()) // 2)
                    sy = max(0, (src.height() - src_size.height()) // 2)
                    buf.drawPixmap(art.topLeft(), src.copy(sx, sy, src_size.width(), src_size.height()))
            else:
                self._paint_placeholder(buf, art, item)

            self._paint_pc_band(buf, band, item)
            self._paint_status_badges(buf, art, item)

            sheen = QLinearGradient(frame.topLeft(), QPointF(width * 0.6, height * 0.55))
            sheen.setColorAt(0.0, QColor(255, 255, 255, 24))
            sheen.setColorAt(0.45, QColor(255, 255, 255, 8))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            buf.setPen(Qt.NoPen)
            buf.setBrush(QBrush(sheen))
            buf.drawRoundedRect(frame, radius, radius)

            frame_line = QColor(255, 255, 255, 58)
            buf.setPen(QPen(frame_line, 1.2))
            buf.setBrush(Qt.NoBrush)
            buf.drawRoundedRect(frame.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
        else:
            art = paint_console_case(
                buf,
                frame,
                profile,
                item.pixmap,
                lambda painter, rect: self._paint_placeholder(painter, rect, item),
            )
            self._paint_status_badges(buf, art, item)

        buf.end()

        item.front_cache = pix
        item.front_cache_key = key
        return pix

    def _get_flip_angle(self) -> float:
        return self._flip_angle

    def _set_flip_angle(self, value: float) -> None:
        self._flip_angle = max(0.0, min(1.0, float(value)))
        self.update()

    flip_angle = Property(float, _get_flip_angle, _set_flip_angle)

    def is_flipped(self) -> bool:
        return self._flip_target >= 0.5

    def _get_back_zoom(self) -> float:
        return self._back_zoom

    def _set_back_zoom(self, value: float) -> None:
        self._back_zoom = max(0.0, min(1.0, float(value)))
        self.update()

    back_zoom = Property(float, _get_back_zoom, _set_back_zoom)

    def is_back_zoomed(self) -> bool:
        return self._back_zoom_target >= 0.5

    def set_back_zoom(self, zoomed: bool) -> None:
        if zoomed and not self.items:
            return
        target = 1.0 if zoomed else 0.0
        changed = abs(target - self._back_zoom_target) > 0.01
        self._back_zoom_target = target
        if target < 0.5:
            self._inspect_yaw = 0.0
            self._inspect_pitch = 0.0
            if self.is_case_open():
                self.set_case_open(False)
        self._back_zoom_anim.stop()
        if is_reduced_motion():
            self._back_zoom = target
            self.update()
        else:
            self._back_zoom_anim.setStartValue(self._back_zoom)
            self._back_zoom_anim.setEndValue(target)
            self._back_zoom_anim.start()
        if changed:
            self.back_zoom_changed.emit(target >= 0.5)

    def toggle_back_zoom(self) -> None:
        self.set_back_zoom(not self.is_back_zoomed())

    def _get_case_open(self) -> float:
        return self._case_open

    def _set_case_open(self, value: float) -> None:
        self._case_open = max(0.0, min(1.0, float(value)))
        self.update()

    case_open = Property(float, _get_case_open, _set_case_open)

    def is_case_open(self) -> bool:
        return self._case_open_target >= 0.5

    def set_case_open(self, opened: bool) -> None:
        if opened and not self.items:
            return
        target = 1.0 if opened else 0.0
        changed = abs(target - self._case_open_target) > 0.01
        self._case_open_target = target
        if target >= 0.5:
            if not self.is_back_zoomed():
                self.set_back_zoom(True)
            if self.is_flipped():
                self.toggle_flip()
            self._inspect_yaw = 0.0
            self._inspect_pitch = 0.0
        elif self.is_media_pulled():
            self.set_media_pulled(False)
        if changed:
            item = self._current_item()
            if item is not None:
                sk = getattr(item.profile, "shell_kind", "")
                mk = getattr(item.profile, "media_kind", "")
                if sk == "steelbook":
                    play_ui_sound("open_steelbook")
                elif sk == "cardboard":
                    play_ui_sound("open_cardboard")
                elif mk == "cartridge":
                    play_ui_sound("open_cartridge")
                else:
                    play_ui_sound("open_case")
            else:
                play_ui_sound("open_case")
        self._case_open_anim.stop()
        if is_reduced_motion():
            self._case_open = target
            self.update()
        else:
            self._case_open_anim.setStartValue(self._case_open)
            self._case_open_anim.setEndValue(target)
            self._case_open_anim.start()
        if changed:
            self.case_open_changed.emit(target >= 0.5)

    def toggle_case_open(self) -> None:
        self.set_case_open(not self.is_case_open())

    def _get_media_pull(self) -> float:
        return self._media_pull

    def _set_media_pull(self, value: float) -> None:
        self._media_pull = max(0.0, min(1.0, float(value)))
        self.update()

    media_pull = Property(float, _get_media_pull, _set_media_pull)

    def is_media_pulled(self) -> bool:
        return self._media_pull_target >= 0.5

    def set_media_pulled(self, pulled: bool) -> None:
        if pulled and not self.items:
            return
        target = 1.0 if pulled else 0.0
        changed = abs(target - self._media_pull_target) > 0.01
        self._media_pull_target = target
        if target >= 0.5:
            if not self.is_case_open():
                self.set_case_open(True)
            self._inspect_yaw = 0.0
            self._inspect_pitch = 0.0
        if changed:
            play_ui_sound("eject_media" if target >= 0.5 else "insert_media")
            if target >= 0.5:
                item = self._current_item()
                if item is not None and getattr(item.profile, "media_kind", "") == "disc":
                    QTimer.singleShot(140, lambda: play_ui_sound("disc_spin"))
        self._media_pull_anim.stop()
        if is_reduced_motion():
            self._media_pull = target
            self.update()
        else:
            self._media_pull_anim.setStartValue(self._media_pull)
            self._media_pull_anim.setEndValue(target)
            self._media_pull_anim.start()
        if changed:
            self.media_pulled_changed.emit(target >= 0.5)

    def toggle_media_pulled(self) -> None:
        self.set_media_pulled(not self.is_media_pulled())

    def pulled_media_screen_rect(self) -> QRectF:
        """Return the exact screen QRectF (in ShelfCanvas coords) of the pulled disc/cartridge."""
        item = self._current_item()
        if item is None:
            return QRectF()
        from .media_templates import cartridge_box_layout, media_kind_for_profile

        center_x, center_y, cover_w, cover_h, gap = self._layout()
        geometry = self._slot_geometry(self.index, gap, cover_w)
        if geometry is None:
            return QRectF()
        target = self._case_rect(item, geometry, center_x, center_y, cover_w, cover_h)
        scale_boost = 1.0 + 0.44 + 0.16
        target = QRectF(
            target.center().x() - (target.width() * scale_boost) / 2.0,
            target.center().y() - (target.height() * scale_boost) / 2.0 - cover_h * 0.04,
            target.width() * scale_boost,
            target.height() * scale_boost,
        )
        out_h = max(64, int(round(target.height() * 1.90)))
        aspect_box = max(0.25, float(target.width()) / max(1.0, float(target.height())))
        box_h = 1.0
        box_w = box_h * aspect_box
        box_d = 0.115 * max(0.65, min(1.25, item.profile.depth_scale))
        view_h = box_h * (float(out_h) / max(1.0, float(target.height())))
        tan_half = math.tan(math.radians(13.0))
        cam_z = ((view_h * 0.5) / tan_half + box_d * 0.5) * 1.14
        z_dist = max(0.2, cam_z - 0.44)
        world_to_px = float(out_h) / (2.0 * z_dist * tan_half)

        media_kind = media_kind_for_profile(item.profile.key)
        if item.profile.shell_kind == "cardboard" or media_kind == "cartridge":
            cw_layout, ch_layout, _ = cartridge_box_layout(item.profile.key, box_w, box_h)
            c_scale = max(1.35, min(1.05 / max(0.05, cw_layout), 0.78 / max(0.05, ch_layout)))
            px_w = cw_layout * c_scale * world_to_px
            px_h = ch_layout * c_scale * world_to_px
        else:
            disc_r = min(box_w, box_h) * 0.39 * 1.35
            px_w = (2.0 * disc_r) * world_to_px
            px_h = px_w
        c = target.center()
        return QRectF(c.x() - px_w * 0.5, c.y() - px_h * 0.5, px_w, px_h)

    def _get_media_spin(self) -> float:
        return self._media_spin

    def _set_media_spin(self, value: float) -> None:
        self._media_spin = float(value) % 360.0
        self.update()

    media_spin = Property(float, _get_media_spin, _set_media_spin)

    def _cancel_launch_animation(self) -> None:
        for t in self._launch_timers:
            t.stop()
            t.deleteLater()
        self._launch_timers.clear()
        self._media_spin_anim.stop()
        self._media_spin = 0.0
        self._launching_anim = False
        self._launch_open_deg = 174.0
        self._launch_on_ready = None

    def skip_launch_animation(self) -> None:
        cb = self._launch_on_ready
        self._cancel_launch_animation()
        if cb is not None:
            cb()
        QTimer.singleShot(1400, self._reset_after_launch)

    def _reset_after_launch(self) -> None:
        self._media_spin_anim.stop()
        self._media_spin = 0.0
        self._launch_open_deg = 174.0
        if self.is_media_pulled():
            self.set_media_pulled(False)
        if self.is_case_open():
            self.set_case_open(False)
        if self.is_back_zoomed():
            self.set_back_zoom(False)

    def play_launch_animation(self, on_ready, enabled: bool = True, on_expand=None) -> None:
        self._cancel_launch_animation()
        if not enabled or is_reduced_motion() or not self.items:
            on_ready()
            return
        from .media_templates import media_kind_for_profile

        item = self._current_item()
        is_disc = (
            item is not None
            and item.profile.shell_kind != "cardboard"
            and media_kind_for_profile(item.profile.key) != "cartridge"
        )
        self._launching_anim = True
        self._launch_open_deg = 115.0
        self._launch_on_ready = on_ready

        # Step 1 (0ms): Bring case closer, Step 2 (150ms): Open case almost simultaneously
        if not self.is_back_zoomed():
            self.set_back_zoom(True)

        def _schedule(delay_ms: int, fn) -> None:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(fn)
            self._launch_timers.append(timer)
            timer.start(delay_ms)

        _schedule(150, lambda: self.set_case_open(True))
        # Step 3 (~700ms): Extract disc or cartridge
        _schedule(700, lambda: self.set_media_pulled(True))

        if is_disc:
            # Step 4 (~1150ms): Spin disc briefly (<2s), then expand fullscreen at ~1950ms
            def _start_spin() -> None:
                self._media_spin_anim.stop()
                self._media_spin_anim.setLoopCount(-1)
                self._media_spin_anim.setStartValue(0.0)
                self._media_spin_anim.setEndValue(1080.0)
                self._media_spin_anim.start()
            _schedule(1150, _start_spin)
            expand_delay = 1950
        else:
            # Cartridges do not spin; show briefly then expand at ~1650ms
            expand_delay = 1650

        def _trigger_expand() -> None:
            cb = self._launch_on_ready
            self._launch_on_ready = None
            self._launching_anim = False
            if on_expand is not None and cb is not None:
                on_expand(is_disc, cb)
            elif cb is not None:
                cb()

        _schedule(expand_delay, _trigger_expand)
        _schedule(expand_delay + 1600, self._reset_after_launch)

    def inspect_by(self, dx_deg: float, dy_deg: float) -> None:
        if not self.is_back_zoomed():
            return
        self._inspect_yaw = (self._inspect_yaw + float(dx_deg)) % 360.0
        self._inspect_pitch = max(-65.0, min(65.0, self._inspect_pitch + float(dy_deg)))
        self.update()

    def scroll_synopsis(self, delta_px: float) -> None:
        if not self.is_flipped() or not self.items:
            return
        item = self._current_item()
        max_scroll = max(self._back_max_scroll, item.back_max_scroll if item else 0.0)
        if max_scroll <= 0.0:
            return
        self._back_scroll = max(0.0, min(max_scroll, self._back_scroll + float(delta_px)))
        self._back_max_scroll = max_scroll
        self.update()

    def _reset_flip(self) -> None:
        self._flip_anim.stop()
        self._back_zoom_anim.stop()
        self._case_open_anim.stop()
        self._media_pull_anim.stop()
        was_flipped = self._flip_target >= 0.5 or self._flip_angle != 0.0
        was_zoomed = self._back_zoom_target >= 0.5 or self._back_zoom != 0.0
        was_open = self._case_open_target >= 0.5 or self._case_open != 0.0
        was_pulled = self._media_pull_target >= 0.5 or self._media_pull != 0.0
        self._flip_target = 0.0
        self._flip_angle = 0.0
        self._back_zoom_target = 0.0
        self._back_zoom = 0.0
        self._case_open_target = 0.0
        self._case_open = 0.0
        self._media_pull_target = 0.0
        self._media_pull = 0.0
        self._inspect_yaw = 0.0
        self._inspect_pitch = 0.0
        self._back_scroll = 0.0
        self._back_max_scroll = 0.0
        if was_flipped:
            self.flipped_changed.emit(False)
        if was_zoomed:
            self.back_zoom_changed.emit(False)
        if was_open:
            self.case_open_changed.emit(False)
        if was_pulled:
            self.media_pulled_changed.emit(False)

    def toggle_flip(self) -> None:
        if not self.items:
            return
        target = 0.0 if self._flip_target >= 0.5 else 1.0
        if target >= 0.5:
            if self.is_media_pulled():
                self.set_media_pulled(False)
            if self.is_case_open():
                self.set_case_open(False)
        self._flip_target = target
        self._inspect_yaw = 0.0
        self._inspect_pitch = 0.0
        if target < 0.5:
            self._back_scroll = 0.0
            self._back_max_scroll = 0.0
        play_ui_sound("flip")
        self._flip_anim.stop()
        if is_reduced_motion():
            self._flip_angle = target
            self.update()
        else:
            self._flip_anim.setStartValue(self._flip_angle)
            self._flip_anim.setEndValue(target)
            self._flip_anim.start()
        self.flipped_changed.emit(target >= 0.5)

    def _back_pixmap_for(
        self, item: ShelfItem, base_w: int, base_h: int
    ) -> QPixmap:
        """Render either a custom back-cover image or a console-styled back cover with synopsis and stats."""
        style = active_style()
        profile = item.profile
        game = item.game
        back_path = (game.back_cover or "").strip()
        is_current = item is self._current_item()
        scroll_px = int(round(self._back_scroll)) if is_current else 0
        dpr = min(2.0, max(1.0, float(self.devicePixelRatioF())))
        key = (
            base_w,
            base_h,
            profile.key,
            back_path,
            game.title,
            game.description,
            game.genre,
            game.year,
            game.playtime_seconds,
            game.sessions,
            game.state,
            tuple(game.tags),
            tuple(game.collections),
            style.key,
            scroll_px,
            round(dpr, 2),
        )
        if item.back_cache is not None and item.back_cache_key == key:
            if is_current:
                self._back_max_scroll = item.back_max_scroll
            return item.back_cache

        pix = QPixmap(max(48, int(round(base_w * dpr))), max(48, int(round(base_h * dpr))))
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)
        buf = QPainter(pix)
        buf.setRenderHint(QPainter.Antialiasing, True)
        buf.setRenderHint(QPainter.SmoothPixmapTransform, True)

        frame = QRectF(0, 0, float(base_w), float(base_h))
        radius = profile.radius
        outer = QPainterPath()
        outer.addRoundedRect(frame, radius, radius)
        buf.setClipPath(outer)

        base_col = QColor(profile.header_bg or profile.spine_color)
        spine_col = QColor(profile.spine_color)
        bg_grad = QLinearGradient(0, 0, 0, float(base_h))
        bg_grad.setColorAt(0.0, base_col.lighter(115))
        bg_grad.setColorAt(0.55, spine_col.darker(145))
        bg_grad.setColorAt(1.0, base_col.darker(175))
        buf.fillRect(frame, QBrush(bg_grad))

        # Custom back cover image if provided
        custom_pix = QPixmap(back_path) if back_path and Path(back_path).is_file() else QPixmap()
        if not custom_pix.isNull():
            scaled = custom_pix.scaled(
                pix.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
            )
            sx = max(0, (scaled.width() - pix.width()) // 2)
            sy = max(0, (scaled.height() - pix.height()) // 2)
            buf.drawPixmap(0, 0, scaled.copy(sx, sy, pix.width(), pix.height()))
        else:
            back_tmpl = load_back_overlay(profile.key)
            if back_tmpl is not None:
                tmpl_pix, win_norm = back_tmpl
                win_rect = QRectF(
                    frame.left() + win_norm.x() * frame.width(),
                    frame.top() + win_norm.y() * frame.height(),
                    win_norm.width() * frame.width(),
                    win_norm.height() * frame.height(),
                )
                # Fill the cutout window with a 100% opaque dark background so cover art never bleeds behind text
                buf.save()
                buf.setClipRect(win_rect)
                top_bg = QColor(profile.header_bg or "#0e1118").darker(150)
                top_bg.setAlpha(255)
                mid_bg = QColor(9, 11, 16, 255)
                bot_bg = QColor(profile.spine_color or "#111622").darker(185)
                bot_bg.setAlpha(255)
                win_bg = QLinearGradient(win_rect.topLeft(), win_rect.bottomRight())
                win_bg.setColorAt(0.0, top_bg)
                win_bg.setColorAt(0.5, mid_bg)
                win_bg.setColorAt(1.0, bot_bg)
                buf.fillRect(win_rect, QBrush(win_bg))

                accent_col = QColor(profile.header_accent or "#f59e0b")
                pad = max(10.0, win_rect.width() * 0.065)
                inner_w = max(40.0, win_rect.width() - pad * 2.0)
                cur_y = win_rect.top() + pad * 0.75

                title_font = QFont(style.heading_font or UI_FONT)
                title_font.setPixelSize(max(11, int(win_rect.height() * 0.095)))
                title_font.setWeight(QFont.Bold)
                buf.setFont(title_font)
                buf.setPen(QColor("#ffffff"))
                title_fm = QFontMetrics(title_font)
                title_bounds = title_fm.boundingRect(
                    QRect(0, 0, int(inner_w), int(max(24.0, win_rect.height() * 0.40))),
                    Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                    game.title,
                )
                title_h = max(18.0, float(title_bounds.height()) + 2.0)
                buf.drawText(
                    QRectF(win_rect.left() + pad, cur_y, inner_w, title_h),
                    Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                    game.title,
                )
                cur_y += title_h + 4.0

                meta_bits = [part for part in (game.system, str(game.year) if game.year else "", game.genre) if part]
                if meta_bits:
                    meta_font = QFont(style.body_font or UI_FONT)
                    meta_font.setPixelSize(max(8, int(win_rect.height() * 0.055)))
                    meta_font.setWeight(QFont.DemiBold)
                    buf.setFont(meta_font)
                    buf.setPen(accent_col)
                    buf.drawText(
                        QRectF(win_rect.left() + pad, cur_y, inner_w, 16.0),
                        Qt.AlignLeft | Qt.AlignVCenter,
                        " · ".join(meta_bits),
                    )
                    cur_y += 18.0

                foot_h = max(18.0, win_rect.height() * 0.11)
                syn_h = max(32.0, win_rect.bottom() - pad * 0.6 - foot_h - cur_y)
                syn_rect = QRectF(win_rect.left() + pad, cur_y, inner_w, syn_h)
                syn_font = QFont(style.body_font or UI_FONT)
                syn_font.setPixelSize(max(9, int(win_rect.height() * 0.064)))
                buf.setFont(syn_font)
                synopsis = (game.description or "").strip()
                syn_fm = QFontMetrics(syn_font)
                syn_text_w = max(20.0, syn_rect.width() - 8.0)
                full_syn = syn_fm.boundingRect(
                    QRect(0, 0, int(syn_text_w), 4000),
                    Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                    synopsis,
                )
                max_scroll = max(0.0, float(full_syn.height()) - syn_rect.height() + 4.0)
                item.back_max_scroll = max_scroll
                if is_current:
                    self._back_max_scroll = max_scroll
                    if self._back_scroll > max_scroll:
                        self._back_scroll = max_scroll
                scroll_y = min(float(scroll_px), max_scroll)
                text_draw_w = syn_text_w if max_scroll > 1.0 else syn_rect.width()
                draw_rect = QRectF(
                    syn_rect.left(),
                    syn_rect.top() - scroll_y,
                    text_draw_w,
                    max(syn_rect.height(), float(full_syn.height()) + 6.0),
                )
                buf.save()
                buf.setClipRect(syn_rect)
                buf.setPen(QColor(0, 0, 0, 210))
                buf.drawText(
                    draw_rect.translated(1.0, 1.0),
                    Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                    synopsis,
                )
                buf.setPen(QColor("#f5f3ed"))
                buf.drawText(
                    draw_rect,
                    Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                    synopsis,
                )
                buf.restore()
                if max_scroll > 1.0:
                    track_x = syn_rect.right() - 3.0
                    track_h = syn_rect.height()
                    buf.setPen(Qt.NoPen)
                    buf.setBrush(QColor(255, 255, 255, 28))
                    buf.drawRoundedRect(QRectF(track_x, syn_rect.top(), 2.5, track_h), 1.25, 1.25)
                    thumb_ratio = min(1.0, track_h / max(track_h + 1.0, float(full_syn.height())))
                    thumb_h = max(14.0, track_h * thumb_ratio)
                    thumb_y = syn_rect.top() + (track_h - thumb_h) * (scroll_y / max_scroll)
                    buf.setBrush(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 190))
                    buf.drawRoundedRect(QRectF(track_x, thumb_y, 2.5, thumb_h), 1.25, 1.25)

                state_lbl = {"finished": "Terminado", "playing": "En curso"}.get(game.state, "Sin jugar")
                foot_font = QFont(style.body_font or UI_FONT)
                foot_font.setPixelSize(max(8, int(win_rect.height() * 0.052)))
                buf.setFont(foot_font)
                buf.setPen(QColor("#cbd5e1"))
                buf.drawText(
                    QRectF(win_rect.left() + pad, win_rect.bottom() - pad * 0.5 - foot_h, inner_w, foot_h),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    f"{state_lbl} · {game.playtime_text}",
                )
                buf.restore()
                buf.drawPixmap(frame, tmpl_pix, QRectF(tmpl_pix.rect()))
            else:
                # Fallback generated console back cover when no PNG template exists
                if item.pixmap is not None and not item.pixmap.isNull():
                    banner_h = float(base_h) * 0.30
                    buf.save()
                    buf.setOpacity(0.24)
                    scaled_art = item.pixmap.scaled(
                        base_w, int(banner_h), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation
                    )
                    buf.drawPixmap(0, 0, scaled_art)
                    buf.restore()
                    fade_banner = QLinearGradient(0, banner_h * 0.3, 0, banner_h)
                    fade_banner.setColorAt(0.0, QColor(0, 0, 0, 0))
                    fade_banner.setColorAt(1.0, spine_col.darker(145))
                    buf.fillRect(QRectF(0, 0, float(base_w), banner_h), QBrush(fade_banner))

                # Top console band
                band_h = max(20.0, float(base_h) * 0.09)
                buf.fillRect(QRectF(0, 0, float(base_w), band_h), QColor(profile.header_bg))
                accent_col = QColor(profile.header_accent)
                buf.fillRect(QRectF(0, band_h - 1.5, float(base_w), 1.5), accent_col)
                band_font = QFont(style.heading_font or UI_FONT)
                band_font.setPixelSize(max(8, int(band_h * 0.46)))
                band_font.setWeight(QFont.DemiBold)
                buf.setFont(band_font)
                buf.setPen(QColor(profile.header_text))
                pad = max(10.0, float(base_w) * 0.065)
                buf.drawText(
                    QRectF(pad, 0, float(base_w) - pad * 2, band_h),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    (profile.band_label or game.system).upper(),
                )

                # Title & meta
                y = band_h + pad * 0.9
                title_font = QFont(style.heading_font or UI_FONT)
                title_font.setPixelSize(max(11, int(float(base_w) * 0.072)))
                title_font.setWeight(QFont.Bold)
                buf.setFont(title_font)
                buf.setPen(QColor("#f5f0e4"))
                inner_w_fb = float(base_w) - pad * 2
                title_bounds_fb = QFontMetrics(title_font).boundingRect(
                    QRect(0, 0, int(inner_w_fb), int(float(base_h) * 0.28)),
                    Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                    game.title,
                )
                title_h_fb = max(18.0, float(title_bounds_fb.height()) + 2.0)
                title_rect = QRectF(pad, y, inner_w_fb, title_h_fb)
                buf.drawText(title_rect, Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap, game.title)
                y += title_h_fb + 4.0

                meta_bits = [part for part in (game.system, str(game.year) if game.year else "", game.genre) if part]
                if meta_bits:
                    meta_font = QFont(style.body_font or UI_FONT)
                    meta_font.setPixelSize(max(8, int(float(base_w) * 0.044)))
                    buf.setFont(meta_font)
                    buf.setPen(accent_col)
                    buf.drawText(
                        QRectF(pad, y, inner_w_fb, 18.0),
                        Qt.AlignLeft | Qt.AlignVCenter,
                        " · ".join(meta_bits),
                    )
                    y += 20.0

                # Synopsis card (opaque background + scrollable)
                foot_y = float(base_h) - pad - 34.0
                desc_h = max(48.0, foot_y - 10.0 - y)
                desc_rect = QRectF(pad, y, inner_w_fb, desc_h)
                panel = QColor(10, 12, 18, 240)
                buf.setPen(QPen(QColor(255, 255, 255, 28), 0.9))
                buf.setBrush(panel)
                buf.drawRoundedRect(desc_rect, 6.0, 6.0)
                body_font = QFont(style.body_font or UI_FONT)
                body_font.setPixelSize(max(8, int(float(base_w) * 0.045)))
                buf.setFont(body_font)
                buf.setPen(QColor("#ded8c8"))
                synopsis = (game.description or "").strip()
                syn_inner = desc_rect.adjusted(8.0, 8.0, -8.0, -8.0)
                full_fb = QFontMetrics(body_font).boundingRect(
                    QRect(0, 0, int(max(20.0, syn_inner.width() - 6.0)), 4000),
                    Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                    synopsis,
                )
                max_scroll_fb = max(0.0, float(full_fb.height()) - syn_inner.height() + 4.0)
                item.back_max_scroll = max_scroll_fb
                if is_current:
                    self._back_max_scroll = max_scroll_fb
                    if self._back_scroll > max_scroll_fb:
                        self._back_scroll = max_scroll_fb
                scroll_y_fb = min(float(scroll_px), max_scroll_fb)
                buf.save()
                buf.setClipRect(syn_inner)
                buf.drawText(
                    QRectF(
                        syn_inner.left(),
                        syn_inner.top() - scroll_y_fb,
                        syn_inner.width() - (6.0 if max_scroll_fb > 1.0 else 0.0),
                        max(syn_inner.height(), float(full_fb.height()) + 6.0),
                    ),
                    Qt.AlignLeft | Qt.AlignTop | Qt.TextWordWrap,
                    synopsis,
                )
                buf.restore()
                if max_scroll_fb > 1.0:
                    tx = syn_inner.right() - 2.5
                    th = syn_inner.height()
                    buf.setPen(Qt.NoPen)
                    buf.setBrush(QColor(255, 255, 255, 28))
                    buf.drawRoundedRect(QRectF(tx, syn_inner.top(), 2.5, th), 1.25, 1.25)
                    tr = min(1.0, th / max(th + 1.0, float(full_fb.height())))
                    tbh = max(14.0, th * tr)
                    tby = syn_inner.top() + (th - tbh) * (scroll_y_fb / max_scroll_fb)
                    buf.setBrush(QColor(accent_col.red(), accent_col.green(), accent_col.blue(), 190))
                    buf.drawRoundedRect(QRectF(tx, tby, 2.5, tbh), 1.25, 1.25)

                # Footer stats + barcode accent
                foot_y = float(base_h) - pad - 34.0
                foot_font = QFont(style.body_font or UI_FONT)
                foot_font.setPixelSize(max(8, int(float(base_w) * 0.042)))
                buf.setFont(foot_font)
                buf.setPen(QColor("#b8b2a2"))
                state_lbl = {"finished": "Terminado", "playing": "En curso"}.get(game.state, "Sin jugar")
                buf.drawText(
                    QRectF(pad, foot_y, float(base_w) - pad * 2 - 44.0, 16.0),
                    Qt.AlignLeft | Qt.AlignVCenter,
                    f"{state_lbl} · {game.playtime_text}",
                )
                if game.tags or game.collections:
                    extra_txt = ", ".join([*game.collections, *game.tags][:4])
                    buf.setPen(accent_col)
                    buf.drawText(
                        QRectF(pad, foot_y + 16.0, float(base_w) - pad * 2 - 44.0, 16.0),
                        Qt.AlignLeft | Qt.AlignVCenter,
                        extra_txt,
                    )
                # Small physical barcode box on bottom right
                bc_rect = QRectF(float(base_w) - pad - 38.0, foot_y + 2.0, 38.0, 26.0)
                buf.setPen(Qt.NoPen)
                buf.setBrush(QColor(245, 245, 245, 215))
                buf.drawRoundedRect(bc_rect, 2.0, 2.0)
                buf.setBrush(QColor(20, 20, 20))
                for bx in range(4, 34, 3):
                    bar_w = 1.8 if bx % 2 == 0 else 1.0
                    buf.drawRect(QRectF(bc_rect.left() + bx, bc_rect.top() + 4.0, bar_w, 18.0))

        # Case plastic rim & sheen
        buf.setPen(QPen(QColor(255, 255, 255, 58), 1.2))
        buf.setBrush(Qt.NoBrush)
        buf.drawRoundedRect(frame.adjusted(0.6, 0.6, -0.6, -0.6), radius, radius)
        buf.end()

        item.back_cache = pix
        item.back_cache_key = key
        return pix

    def _refl_pixmap_for(
        self, item: ShelfItem, base_w: int, base_h: int, show_back: bool = False
    ) -> QPixmap:
        """Build a flipped, softly alpha-faded copy of the complete 3D box front/back."""
        face = (
            self._back_pixmap_for(item, base_w, base_h)
            if show_back
            else self._front_pixmap_for(item, base_w, base_h)
        )
        face_key = item.back_cache_key if show_back else item.front_cache_key
        refl_h = max(32, int(round(face.height() * 0.68)))
        key = (show_back, *face_key, refl_h)
        if item.refl_cache is not None and item.refl_cache_key == key:
            return item.refl_cache

        flipped_full = face.transformed(QTransform().scale(1.0, -1.0))
        cropped = flipped_full.copy(0, 0, face.width(), min(refl_h, flipped_full.height()))
        frost_blur = cropped.scaled(
            max(8, int(round(cropped.width() * 0.22))),
            max(8, int(round(cropped.height() * 0.22))),
            Qt.IgnoreAspectRatio,
            Qt.SmoothTransformation,
        ).scaled(cropped.size(), Qt.IgnoreAspectRatio, Qt.SmoothTransformation)

        out = QPixmap(face.width(), refl_h)
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.SmoothPixmapTransform, True)
        # Soft diffused reflection on glass rather than a crisp mirror duplicate
        p.setOpacity(0.25)
        p.drawPixmap(0, 0, cropped)
        p.setOpacity(0.85)
        p.drawPixmap(0, 0, frost_blur)
        p.setOpacity(1.0)
        # Smooth continuous alpha mask fading cleanly into the frosted tabletop
        mask = QLinearGradient(0, 0, 0, refl_h)
        mask.setColorAt(0.0, QColor(0, 0, 0, 155))
        mask.setColorAt(0.30, QColor(0, 0, 0, 82))
        mask.setColorAt(0.68, QColor(0, 0, 0, 22))
        mask.setColorAt(0.88, QColor(0, 0, 0, 0))
        mask.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.fillRect(0, 0, out.width(), refl_h, QBrush(mask))
        p.end()

        item.refl_cache = out
        item.refl_cache_key = key
        return out

    def _render_gl_case(
        self,
        item: ShelfItem,
        geometry: dict,
        center_x: float,
        center_y: float,
        cover_w: float,
        cover_h: float,
        selected: bool,
    ) -> tuple[Optional[QPixmap], QRectF, int, int, float, float, float, float, float]:
        target = self._case_rect(item, geometry, center_x, center_y, cover_w, cover_h)
        flip = self._flip_angle if selected else 0.0
        cos_scale = max(0.06, abs(math.cos(flip * math.pi)))
        turn = float(geometry.get("turn", 0.0))
        if flip > 0.005:
            turn = max(-1.0, min(1.0, turn + math.sin(flip * math.pi) * 0.85))
        tilt_amount = (1.0 - geometry["focus"]) * 0.85 + 0.12
        hover_x = self._tilt_x * geometry["focus"] if selected else 0.0
        hover_y = self._tilt_y * geometry["focus"] if selected else 0.0
        zoom = self._back_zoom if selected else 0.0
        inspect_yaw = self._inspect_yaw * zoom if selected else 0.0
        inspect_pitch = self._inspect_pitch * zoom if selected else 0.0
        open_t = self._case_open if selected else 0.0
        if zoom > 0.005 or open_t > 0.005:
            scale_boost = 1.0 + 0.44 * zoom + 0.16 * open_t
            target = QRectF(
                target.center().x() - (target.width() * scale_boost) / 2.0,
                target.center().y() - (target.height() * scale_boost) / 2.0 - cover_h * 0.04 * zoom,
                target.width() * scale_boost,
                target.height() * scale_boost,
            )
            turn = turn * (1.0 - max(zoom, open_t))
            tilt_amount = tilt_amount * (1.0 - max(zoom, open_t))
            hover_x = hover_x * (1.0 - max(zoom, open_t))
            hover_y = hover_y * (1.0 - max(zoom, open_t))

        renderer = get_case_3d_renderer()
        base_w = max(48, int(round(cover_w * item.profile.w_scale)))
        base_h = max(48, int(round(cover_h * item.profile.h_scale)))
        dpr = min(2.0, max(1.0, float(self.devicePixelRatioF())))
        pull_t = self._media_pull if (selected and open_t > 0.005) else 0.0
        needs_margin = selected and (
            open_t > 0.005
            or zoom > 0.005
            or abs(inspect_yaw) > 0.5
            or abs(inspect_pitch) > 0.5
        )
        if needs_margin:
            out_w = max(64, int(round(target.width() * 3.2)))
            out_h = max(64, int(round(target.height() * 1.90)))
            render_w = out_w
            render_h = out_h
            render_tw = target.width()
            render_th = target.height()
            ry_step = 0.25
        else:
            out_w = max(64, int(round(target.width() * 1.55)))
            out_h = max(64, int(round(target.height() * 1.35)))
            render_w = max(64, int(round(base_w * 1.55)))
            render_h = max(64, int(round(base_h * 1.35)))
            render_tw = float(base_w)
            render_th = float(base_h)
            ry_step = 2.5
        ry = -(turn * 34.0) + (flip * 180.0) + hover_x * 18.0 + inspect_yaw
        rx = -hover_y * 14.0 + inspect_pitch
        light_dir = (
            round(0.45 + hover_x * 0.55, 1),
            round(0.72 - hover_y * 0.40, 1),
            0.90,
        )
        rim_col = item.dominant if self._halo_enabled else QColor(active_style().accent)
        box_rx = rx * (1.0 - pull_t) + 5.0 * pull_t
        box_ry = ry * (1.0 - pull_t) - 18.0 * pull_t
        q_rx = round(box_rx / ry_step) * ry_step
        q_ry = round(box_ry / ry_step) * ry_step
        media_rx = inspect_pitch if pull_t > 0.005 else 0.0
        media_ry = inspect_yaw if pull_t > 0.005 else 0.0
        media_spin = self._media_spin if (selected and pull_t > 0.005) else 0.0
        open_max_deg = self._launch_open_deg if (selected and self._launching_anim) else 174.0
        scroll_k = int(round(self._back_scroll)) if selected else 0
        gl_key = (
            base_w,
            base_h,
            render_w,
            render_h,
            round(q_rx, 2),
            round(q_ry, 2),
            round(open_t, 2),
            round(open_max_deg, 1),
            round(pull_t, 2),
            round(media_rx, 1),
            round(media_ry, 1),
            round(media_spin, 1),
            light_dir,
            rim_col.name(),
            round(dpr, 2),
            item.game.title,
            item.game.favorite,
            item.game.state,
            item.cover_path,
            (item.game.back_cover or "").strip(),
            item.game.description,
            item.game.genre,
            item.game.year,
            item.game.playtime_seconds,
            item.game.sessions,
            tuple(item.game.tags),
            tuple(item.game.collections),
            item.profile.key,
            (getattr(item.game, "case_color", "") or "").strip(),
            tuple(getattr(item.game, "stickers", []) or []),
            active_style().key,
            scroll_k,
        )
        if item.gl_cache is not None and item.gl_cache_key == gl_key:
            if selected:
                self._back_max_scroll = item.back_max_scroll
            gl_pix: Optional[QPixmap] = item.gl_cache
        else:
            tex_scale = max(2.0, dpr)
            front_pix = self._front_pixmap_for(
                item, max(128, int(round(base_w * tex_scale))), max(128, int(round(base_h * tex_scale)))
            )
            back_pix = self._back_pixmap_for(
                item, max(128, int(round(base_w * tex_scale))), max(128, int(round(base_h * tex_scale)))
            )
            profile = item.profile
            custom_color = (getattr(item.game, "case_color", "") or "").strip()
            if custom_color:
                from dataclasses import replace as _dc_replace
                try:
                    profile = _dc_replace(profile, shell_color=custom_color)
                except Exception:
                    pass
            gl_pix = renderer.render_case(
                profile,
                front_pix,
                back_pix,
                render_tw,
                render_th,
                render_w,
                render_h,
                dpr,
                q_rx,
                q_ry,
                light_dir=light_dir,
                rim_color=rim_col,
                open_angle=open_t,
                game_title=item.game.title,
                cover_pix=item.pixmap,
                media_pull=pull_t,
                media_rx=media_rx,
                media_ry=media_ry,
                media_spin=media_spin,
                open_max_deg=open_max_deg,
            )
            if gl_pix is not None and not gl_pix.isNull():
                item.gl_cache = gl_pix
                item.gl_cache_key = gl_key
        return gl_pix, target, out_w, out_h, cos_scale, turn, tilt_amount, hover_x, hover_y

    def _paint_reflection(
        self,
        painter: QPainter,
        item: ShelfItem,
        geometry: dict,
        center_x: float,
        center_y: float,
        cover_w: float,
        cover_h: float,
        selected: bool,
    ) -> None:
        focus = geometry["focus"]
        dist = float(geometry.get("distance", 0.0))
        strength = max(0.50, 0.68 + 0.32 * focus) * (1.0 - min(0.45, dist * 0.14))
        if strength <= 0.08:
            return
        gl_pix, target, out_w, out_h, _cos_scale, turn, tilt_amount, hover_x, hover_y = (
            self._render_gl_case(item, geometry, center_x, center_y, cover_w, cover_h, selected)
        )
        if gl_pix is not None and not gl_pix.isNull():
            if item.gl_refl_cache is not None and item.gl_refl_cache_key == item.gl_cache_key:
                mirrored = item.gl_refl_cache
            else:
                # Mirror the actual 3D-rendered case so silhouette & rotation match 1:1
                mirrored = QPixmap(gl_pix.size())
                mirrored.fill(Qt.transparent)
                mp = QPainter(mirrored)
                mp.setRenderHint(QPainter.SmoothPixmapTransform)
                mp.translate(0.0, float(gl_pix.height()))
                mp.scale(1.0, -1.0)
                mp.drawPixmap(
                    QRectF(0.0, 0.0, float(gl_pix.width()), float(gl_pix.height())),
                    gl_pix,
                    QRectF(gl_pix.rect()),
                )
                mp.resetTransform()
                mp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
                fade_grad = QLinearGradient(0.0, 0.0, 0.0, float(gl_pix.height()))
                fade_grad.setColorAt(0.0, QColor(0, 0, 0, 225))
                fade_grad.setColorAt(0.42, QColor(0, 0, 0, 95))
                fade_grad.setColorAt(0.82, QColor(0, 0, 0, 14))
                fade_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
                mp.fillRect(mirrored.rect(), QBrush(fade_grad))
                mp.end()
                item.gl_refl_cache = mirrored
                item.gl_refl_cache_key = item.gl_cache_key

            open_t = self._case_open if selected else 0.0
            pull_t = self._media_pull if selected else 0.0
            pad_y = (out_h - target.height()) * 0.5
            gap = max(4.0, target.height() * 0.025)
            horizon_y = _shelf_horizon_y(center_y, cover_h)
            base_bottom = max(target.bottom(), horizon_y) if (selected and open_t > 0.01) else target.bottom()
            refl_y = base_bottom + gap - pad_y
            draw_rect = QRectF(
                target.center().x() - out_w / 2.0,
                refl_y,
                float(out_w),
                float(out_h),
            )
            painter.save()
            # Subtle elliptical contact shadow grounding the 3D case on the glass floor
            shadow_w = target.width() * (0.92 + 0.95 * open_t)
            shadow_h = max(8.0, target.height() * 0.055)
            shadow_cy = base_bottom + gap * 0.65
            shadow_grad = QRadialGradient(target.center().x(), shadow_cy, shadow_w * 0.55)
            shadow_grad.setColorAt(0.0, QColor(0, 0, 0, int(115 * strength)))
            shadow_grad.setColorAt(0.65, QColor(0, 0, 0, int(42 * strength)))
            shadow_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(shadow_grad))
            painter.drawEllipse(QPointF(target.center().x(), shadow_cy), shadow_w * 0.52, shadow_h)

            open_fade = max(0.18, 1.0 - 0.72 * max(open_t, pull_t))
            painter.setOpacity((0.50 if selected else 0.40) * strength * open_fade)
            painter.drawPixmap(draw_rect, mirrored, QRectF(mirrored.rect()))
            painter.restore()
            return

        quad = _perspective_quad(
            target.width() * _cos_scale, target.height(), tilt_amount, turn, hover_x=hover_x, hover_y=hover_y
        )

        max_depth = CASE_DEPTH * (target.width() / CASE_W) * 0.55 * item.profile.depth_scale
        bottom_h = max(3.5, max_depth * 0.44)
        # Case hovers slightly above the glass tabletop, so offset the reflection downward below bottom cap
        hover_gap = max(5.0, target.height() * 0.025) + bottom_h
        bl_base = QPointF(target.center().x() + quad[3].x(), target.center().y() + quad[3].y())
        br_base = QPointF(target.center().x() + quad[2].x(), target.center().y() + quad[2].y())
        bl = QPointF(bl_base.x(), bl_base.y() + hover_gap)
        br = QPointF(br_base.x(), br_base.y() + hover_gap)

        refl_h = target.height() * 0.56
        l_drop = refl_h + (quad[3].y() - quad[2].y()) * 0.35
        r_drop = refl_h + (quad[2].y() - quad[3].y()) * 0.35
        refl_quad = [
            bl,
            br,
            QPointF(br.x(), br.y() + r_drop),
            QPointF(bl.x(), bl.y() + l_drop),
        ]
        refl_rect = QRectF(target.left(), target.bottom() + hover_gap, target.width(), refl_h)
        source = [
            QPointF(refl_rect.left(), refl_rect.top()),
            QPointF(refl_rect.right(), refl_rect.top()),
            QPointF(refl_rect.right(), refl_rect.bottom()),
            QPointF(refl_rect.left(), refl_rect.bottom()),
        ]
        trans = _quad_transform(source, refl_quad)

        base_w = max(48, int(round(cover_w * item.profile.w_scale)))
        base_h = max(48, int(round(cover_h * item.profile.h_scale)))
        show_back = (self._flip_angle if selected else 0.0) >= 0.5
        refl_pix = self._refl_pixmap_for(item, base_w, base_h, show_back=show_back)

        painter.save()
        painter.setTransform(trans, False)
        painter.setOpacity((0.52 if selected else 0.42) * strength)
        # Mirror bottom face and both left & right 3D spines continuously into floor
        left_depth = max_depth * (0.28 + 0.72 * max(0.0, turn))
        right_depth = max_depth * (0.28 + 0.72 * max(0.0, -turn))
        spine_grad = QLinearGradient(0, refl_rect.top(), 0, refl_rect.bottom())
        spine_base = QColor(item.profile.spine_color)
        spine_grad.setColorAt(0.0, QColor(spine_base.red(), spine_base.green(), spine_base.blue(), 170))
        spine_grad.setColorAt(0.7, QColor(spine_base.red(), spine_base.green(), spine_base.blue(), 35))
        spine_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.NoPen)

        bottom_refl = QRectF(refl_rect.left(), refl_rect.top(), refl_rect.width(), bottom_h)
        bottom_refl_grad = QLinearGradient(0, bottom_refl.top(), 0, bottom_refl.bottom())
        bottom_refl_grad.setColorAt(0.0, QColor(spine_base.red(), spine_base.green(), spine_base.blue(), 200))
        bottom_refl_grad.setColorAt(1.0, QColor(spine_base.red(), spine_base.green(), spine_base.blue(), 145))
        painter.fillRect(bottom_refl, QBrush(bottom_refl_grad))

        y_spine_top = refl_rect.top() + bottom_h * 0.85
        left_spine = QPainterPath()
        left_spine.moveTo(refl_rect.left(), y_spine_top)
        left_spine.lineTo(refl_rect.left() - left_depth, y_spine_top - left_depth * 0.32)
        left_spine.lineTo(refl_rect.left() - left_depth, refl_rect.bottom())
        left_spine.lineTo(refl_rect.left(), refl_rect.bottom())
        left_spine.closeSubpath()
        painter.fillPath(left_spine, QBrush(spine_grad))

        right_spine = QPainterPath()
        right_spine.moveTo(refl_rect.right(), y_spine_top)
        right_spine.lineTo(refl_rect.right() + right_depth, y_spine_top - right_depth * 0.32)
        right_spine.lineTo(refl_rect.right() + right_depth, refl_rect.bottom())
        right_spine.lineTo(refl_rect.right(), refl_rect.bottom())
        right_spine.closeSubpath()
        painter.fillPath(right_spine, QBrush(spine_grad))

        cover_refl = QRectF(
            refl_rect.left(),
            refl_rect.top() + bottom_h,
            refl_rect.width(),
            max(1.0, refl_rect.height() - bottom_h),
        )
        painter.drawPixmap(cover_refl, refl_pix, QRectF(refl_pix.rect()))
        painter.restore()

    def _paint_case(
        self,
        painter: QPainter,
        item: ShelfItem,
        geometry: dict,
        center_x: float,
        center_y: float,
        cover_w: float,
        cover_h: float,
        selected: bool,
    ) -> None:
        gl_pix, target, out_w, out_h, cos_scale, turn, tilt_amount, hover_x, hover_y = (
            self._render_gl_case(item, geometry, center_x, center_y, cover_w, cover_h, selected)
        )

        if gl_pix is not None and not gl_pix.isNull():
            draw_rect = QRectF(
                target.center().x() - out_w / 2.0,
                target.center().y() - out_h / 2.0,
                float(out_w),
                float(out_h),
            )
            fade = min(0.74, geometry["dim"] * 0.92)
            painter.save()
            opacity = max(0.28, 1.0 - fade * 0.85) if fade > 0.01 else 1.0
            if not selected and self._case_open > 0.01:
                opacity *= max(0.30, 1.0 - 0.55 * self._case_open)
            if opacity < 0.999:
                painter.setOpacity(opacity)
            painter.drawPixmap(draw_rect, gl_pix, QRectF(gl_pix.rect()))
            stickers = list(getattr(item.game, "stickers", []) or [])
            if stickers and selected and self._case_open < 0.15 and self._flip_angle < 0.15:
                badge_y = target.top() + 10.0
                for sticker in stickers[:3]:
                    lbl_txt = str(sticker).strip().upper()
                    if not lbl_txt:
                        continue
                    badge_w = max(46.0, len(lbl_txt) * 7.5 + 14.0)
                    badge_rect = QRectF(target.right() - badge_w - 8.0, badge_y, badge_w, 20.0)
                    painter.setBrush(QColor(245, 158, 11, 230))
                    painter.setPen(QPen(QColor(255, 255, 255, 180), 1.0))
                    painter.drawRoundedRect(badge_rect, 6.0, 6.0)
                    painter.setPen(QColor(15, 18, 25))
                    b_font = QFont("Segoe UI", 8, QFont.Bold)
                    painter.setFont(b_font)
                    painter.drawText(badge_rect, Qt.AlignCenter, lbl_txt)
                    badge_y += 24.0
            painter.restore()
            return

        quad = _perspective_quad(
            target.width() * cos_scale,
            target.height(),
            tilt_amount,
            turn,
            hover_x=hover_x,
            hover_y=hover_y,
        )
        absolute = [
            QPointF(target.center().x() + point.x(), target.center().y() + point.y())
            for point in quad
        ]
        source = [
            QPointF(target.left(), target.top()),
            QPointF(target.right(), target.top()),
            QPointF(target.right(), target.bottom()),
            QPointF(target.left(), target.bottom()),
        ]
        trans = _quad_transform(source, absolute)

        painter.save()
        painter.setTransform(trans, False)
        self._paint_spine(painter, target, item, turn)
        self._paint_front(
            painter,
            target,
            item,
            selected,
            geometry["focus"],
            cover_w,
            cover_h,
            show_back=((self._flip_angle if selected else 0.0) >= 0.5),
        )
        painter.restore()

        fade = min(0.74, geometry["dim"] * 0.92)
        if fade > 0.01:
            painter.save()
            painter.setTransform(trans, False)
            self._paint_fade(painter, target, fade)
            painter.restore()

    def _paint_fade(self, painter: QPainter, target: QRectF, fade: float) -> None:
        shade = QColor(6, 5, 3, int(255 * fade))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(shade))
        painter.drawRect(target)

    def _paint_spine(
        self, painter: QPainter, target: QRectF, item: ShelfItem, turn: float = 0.0
    ) -> None:
        """Paint 3D side spines on both edges continuously matching real shell physics."""
        paint_console_spine(painter, target, item.profile, turn)

    def _paint_front(
        self,
        painter: QPainter,
        target: QRectF,
        item: ShelfItem,
        selected: bool,
        focus: float,
        cover_w: float,
        cover_h: float,
        show_back: bool = False,
    ) -> None:
        frame = QRectF(target)
        width = frame.width()
        profile = item.profile
        radius = profile.radius

        base_w = max(48, int(round(cover_w * profile.w_scale)))
        base_h = max(48, int(round(cover_h * profile.h_scale)))
        front = (
            self._back_pixmap_for(item, base_w, base_h)
            if show_back
            else self._front_pixmap_for(item, base_w, base_h)
        )

        painter.save()
        outer = QPainterPath()
        outer.addRoundedRect(frame, radius, radius)
        painter.setClipPath(outer)
        painter.drawPixmap(frame, front, QRectF(front.rect()))

        # Subtle interactive specular highlight shifting with cursor tilt (softer on matte cardboard)
        sheen_shift = (self._tilt_x * 0.32 if selected else 0.0) * focus
        sheen = QLinearGradient(
            QPointF(frame.left() + width * (0.15 + sheen_shift), frame.top()),
            QPointF(frame.left() + width * (0.75 + sheen_shift), frame.bottom()),
        )
        base_sheen = (38 if selected else 18) + abs(self._tilt_x) * 24 * focus
        if profile.shell_kind == "cardboard":
            base_sheen *= 0.30
        elif profile.shell_kind in {"translucent_clear", "jewel_clear"}:
            base_sheen *= 1.15
        peak_alpha = int(min(90.0, base_sheen))
        sheen.setColorAt(0.0, QColor(255, 248, 232, 0))
        sheen.setColorAt(0.32, QColor(255, 248, 232, peak_alpha))
        sheen.setColorAt(0.50, QColor(255, 255, 255, int(peak_alpha * 0.42)))
        sheen.setColorAt(0.75, QColor(0, 0, 0, 10))
        sheen.setColorAt(1.0, QColor(0, 0, 0, 34))
        painter.fillRect(frame, QBrush(sheen))
        painter.restore()

        if selected:
            glow = QColor(item.dominant) if self._halo_enabled else QColor(active_style().accent)
            glow.setAlpha(155 if self._halo_enabled else 105)
            painter.setPen(QPen(glow, 1.6))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(frame.adjusted(-1.2, -1.2, 1.2, 1.2), radius + 1.0, radius + 1.0)

    def _paint_status_badges(self, painter: QPainter, art: QRectF, item: ShelfItem) -> None:
        badges: list[tuple[str, QColor, QColor]] = []
        if item.game.favorite:
            badges.append(("star", QColor("#14120d"), QColor("#e8c45e")))
        if item.game.state == "finished":
            badges.append(("check", QColor("#101712"), QColor("#8bc382")))
        elif item.game.state == "playing":
            badges.append(("dot", QColor("#0d151d"), QColor("#38bdf8")))
        if not badges:
            return
        pill_size = max(14.0, min(22.0, art.width() * 0.115))
        pad = max(5.0, art.width() * 0.04)
        gap = max(4.0, pill_size * 0.25)
        painter.save()
        x = art.right() - pad - pill_size
        y = art.top() + pad
        for kind, bg, fg in badges:
            pill = QRectF(x, y, pill_size, pill_size)
            bg_c = QColor(bg)
            bg_c.setAlpha(218)
            border_c = QColor(fg)
            border_c.setAlpha(195)
            painter.setPen(QPen(border_c, 1.1))
            painter.setBrush(bg_c)
            painter.drawRoundedRect(pill, pill_size * 0.3, pill_size * 0.3)

            cx, cy = pill.center().x(), pill.center().y()
            if kind == "star":
                outer_r = pill_size * 0.30
                inner_r = outer_r * 0.44
                star = QPainterPath()
                for idx in range(10):
                    angle = math.radians(-90 + idx * 36)
                    radius = outer_r if idx % 2 == 0 else inner_r
                    pt = QPointF(cx + math.cos(angle) * radius, cy + math.sin(angle) * radius)
                    if idx == 0:
                        star.moveTo(pt)
                    else:
                        star.lineTo(pt)
                star.closeSubpath()
                painter.setPen(Qt.NoPen)
                painter.setBrush(fg)
                painter.drawPath(star)
            elif kind == "dot":
                r = pill_size * 0.22
                painter.setPen(Qt.NoPen)
                painter.setBrush(fg)
                painter.drawEllipse(QPointF(cx, cy), r, r)
            else:
                check = QPainterPath()
                r = pill_size * 0.25
                check.moveTo(cx - r * 0.95, cy + r * 0.05)
                check.lineTo(cx - r * 0.2, cy + r * 0.8)
                check.lineTo(cx + r * 1.0, cy - r * 0.7)
                pen = QPen(fg, max(1.6, pill_size * 0.12), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.NoBrush)
                painter.drawPath(check)

            x -= pill_size + gap
        painter.restore()

    def _paint_title_band(
        self, painter: QPainter, rect: QRectF, item: ShelfItem
    ) -> None:
        style = active_style()
        profile = item.profile
        base = QColor(profile.header_bg)
        accent = QColor(profile.header_accent)
        shade = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        shade.setColorAt(0.0, base.lighter(114))
        shade.setColorAt(1.0, base.darker(118))
        painter.fillRect(rect, QBrush(shade))

        line = QColor(accent)
        line.setAlpha(180)
        painter.setPen(QPen(line, 1.1))
        painter.drawLine(
            QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom())
        )

        if profile.key in {"switch", "switch2", "3ds", "ps3", "ps2", "xbox", "xbox360"}:
            strip_w = max(3.0, rect.height() * 0.16)
            painter.fillRect(QRectF(rect.left(), rect.top(), strip_w, rect.height()), accent)

        font = QFont(style.heading_font or UI_FONT)
        font.setPixelSize(max(8, int(rect.height() * 0.42)))
        font.setWeight(QFont.DemiBold)
        font.setLetterSpacing(QFont.AbsoluteSpacing, rect.height() * 0.04)
        painter.setFont(font)
        painter.setPen(QColor(profile.header_text))

        pad = rect.height() * 0.28
        text_rect = QRectF(
            rect.left() + pad, rect.top(), rect.width() - pad * 1.8, rect.height()
        )
        title_text = (
            item.game.title.upper() if style.uppercase_headings else item.game.title
        )
        metrics = QFontMetrics(font)
        shown = metrics.elidedText(title_text, Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, shown)

    def _paint_color_band(
        self, painter: QPainter, band: QRectF, item: ShelfItem, width: float
    ) -> None:
        profile = item.profile
        color = QColor(profile.header_bg) if profile.key in CASE_PROFILES else _band_color(item.game)
        shade = QLinearGradient(band.topLeft(), band.bottomLeft())
        shade.setColorAt(0.0, color.lighter(110))
        shade.setColorAt(1.0, color.darker(122))
        painter.fillRect(band, QBrush(shade))

        top_line = QColor(profile.header_accent)
        top_line.setAlpha(150)
        painter.setPen(QPen(top_line, 1.0))
        painter.drawLine(QPointF(band.left(), band.top()), QPointF(band.right(), band.top()))

        text = profile.band_label or _band_text(item.game)
        ink = QColor(profile.header_text) if profile.key in CASE_PROFILES else _readable_on(color)
        font = QFont(UI_FONT)
        font.setPixelSize(max(7, int(band.height() * 0.38)))
        font.setWeight(QFont.Medium)
        font.setLetterSpacing(QFont.AbsoluteSpacing, band.height() * 0.09)
        painter.setFont(font)
        painter.setPen(ink)

        badge_size = band.height() * 0.66
        margin = band.height() * 0.19
        text_rect = QRectF(
            band.left() + margin,
            band.top(),
            band.width() - badge_size - margin * 2.4,
            band.height(),
        )
        metrics = QFontMetrics(font)
        clipped = metrics.elidedText(text.upper(), Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, clipped)

        self._paint_badge(painter, band, item, badge_size, margin)

    def _paint_pc_band(
        self, painter: QPainter, band: QRectF, item: ShelfItem
    ) -> None:
        profile = item.profile
        base_color = QColor(profile.header_bg)
        accent = QColor(profile.header_accent)
        base = QLinearGradient(band.topLeft(), band.bottomLeft())
        base.setColorAt(0.0, _mix(base_color, accent, 0.14))
        base.setColorAt(1.0, _mix(base_color, QColor(active_style().bg), 0.35))
        painter.fillRect(band, QBrush(base))

        hairline = QColor(accent)
        hairline.setAlpha(135)
        painter.setPen(QPen(hairline, 1))
        painter.drawLine(
            QPointF(band.left(), band.top()), QPointF(band.right(), band.top())
        )

        ink = QColor(profile.header_text)
        badge_size = band.height() * 0.62
        margin = band.height() * 0.22
        available = band.width() - badge_size - margin * 3.4

        source = (item.game.source or "").lower()
        sys_key = (item.game.system_key or "").lower()
        if sys_key == "ports":
            name = (item.game.emulator or "PORT").upper()
        elif source == "steam":
            name = "STEAM"
        elif source == "epic":
            name = "EPIC GAMES"
        elif source == "gog":
            name = "GOG"
        elif item.game.emulator and not _is_pc_case(item.game):
            name = item.game.emulator
        else:
            name = "PC"

        font = QFont(UI_FONT)
        font.setPixelSize(max(7, int(band.height() * 0.34)))
        font.setWeight(QFont.Medium)
        font.setLetterSpacing(QFont.AbsoluteSpacing, band.height() * 0.09)
        painter.setFont(font)
        painter.setPen(ink)

        text_rect = QRectF(
            band.left() + margin + band.height() * 0.26,
            band.top(),
            available - band.height() * 0.26,
            band.height(),
        )
        metrics = QFontMetrics(font)
        shown = metrics.elidedText(name.upper(), Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, shown)

        diamond = band.height() * 0.075
        center = QPointF(band.left() + margin + diamond, band.center().y())
        painter.setPen(Qt.NoPen)
        marker = QColor(accent)
        marker.setAlpha(190)
        painter.setBrush(marker)
        path = QPainterPath()
        path.moveTo(center.x(), center.y() - diamond)
        path.lineTo(center.x() + diamond, center.y())
        path.lineTo(center.x(), center.y() + diamond)
        path.lineTo(center.x() - diamond, center.y())
        path.closeSubpath()
        painter.drawPath(path)

        self._paint_badge(painter, band, item, badge_size, margin)

    def _paint_badge(
        self, painter: QPainter, band: QRectF, item: ShelfItem, size: float, margin: float
    ) -> None:
        pixmap = _exe_badge(item.game.executable)
        plate = QRectF(
            band.right() - margin - size,
            band.top() + (band.height() - size) / 2.0,
            size,
            size,
        )
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, 52))
        painter.drawRoundedRect(plate, size * 0.22, size * 0.22)
        if pixmap is not None and not pixmap.isNull():
            painter.drawPixmap(plate, pixmap, QRectF(pixmap.rect()))

    def _paint_placeholder(self, painter: QPainter, frame: QRectF, item: ShelfItem) -> None:
        style = active_style()
        accent = QColor(item.profile.header_accent or style.accent)
        base = QLinearGradient(frame.topLeft(), frame.bottomRight())
        base.setColorAt(0.0, QColor(style.surface_2))
        base.setColorAt(0.55, _mix(accent, QColor(style.bg), 0.84))
        base.setColorAt(1.0, _mix(accent, QColor(style.bg), 0.66))
        painter.fillRect(frame, QBrush(base))

        line = QColor(accent)
        line.setAlpha(36)
        painter.setPen(QPen(line, 1))
        painter.setBrush(Qt.NoBrush)
        inset = frame.adjusted(9, 9, -9, -9)
        painter.drawRect(inset)

        initials = "".join(word[0] for word in item.game.title.split()[:2]).upper() or "?"
        font = QFont(UI_FONT)
        font.setPixelSize(int(frame.height() * 0.3))
        font.setWeight(QFont.Medium)
        font.setLetterSpacing(QFont.AbsoluteSpacing, frame.width() * 0.03)
        painter.setFont(font)
        text_color = QColor(style.text)
        text_color.setAlpha(75)
        painter.setPen(text_color)
        painter.drawText(frame, Qt.AlignCenter, initials)

        painter.setPen(QPen(accent, 1))
        painter.setOpacity(0.45)
        line_y = frame.center().y() + frame.height() * 0.14
        painter.drawLine(
            QPointF(frame.center().x() - frame.width() * 0.16, line_y),
            QPointF(frame.center().x() + frame.width() * 0.16, line_y),
        )
        painter.setOpacity(1.0)

    def _paint_stand(
        self,
        painter: QPainter,
        target: QRectF,
        item: ShelfItem,
        geometry: dict,
        selected: bool,
    ) -> None:
        focus = geometry["focus"]
        strength = focus if selected else focus * 0.45
        if strength <= 0.02:
            return
        base_y = target.bottom() + 2
        width = target.width()
        height = target.height()

        if self._halo_enabled:
            accent = item.dominant if selected else QColor(active_style().accent)
            pool = QRadialGradient(target.center().x(), base_y + 4, width * 0.68)
            center = QColor(accent)
            center.setAlpha(int(58 * strength))
            edge = QColor(accent)
            edge.setAlpha(int(16 * strength))
            pool.setColorAt(0.0, center)
            pool.setColorAt(0.55, edge)
            pool.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QBrush(pool))
            painter.drawEllipse(
                QPointF(target.center().x(), base_y + 4), width * 0.68, height * 0.036
            )

        shadow = QRadialGradient(target.center().x(), base_y, width * 0.52)
        shadow.setColorAt(0.0, QColor(0, 0, 0, int(175 * max(0.35, strength))))
        shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(shadow))
        painter.drawEllipse(
            QPointF(target.center().x(), base_y), width * 0.44, height * 0.024
        )
