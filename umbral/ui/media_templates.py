from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)

from .cases import CaseProfile

_CARTRIDGE_PROFILES = frozenset({
    "switch2",
    "switch",
    "3ds",
    "nds",
    "psvita",
    "n64",
    "snes",
    "nes",
    "gba",
    "gbc",
    "gb",
    "genesis",
    "mastersystem",
    "gamegear",
    "neogeo",
    "atari2600",
    "msx",
    "pce",
    "amiga",
    "c64",
})

_ASSETS_MEDIA_DIR = Path(__file__).resolve().parents[1] / "assets" / "media_templates"


def media_kind_for_profile(profile_key: str) -> str:
    """Return physical media type ('disc', 'umd', or 'cartridge') for a case profile."""
    key = (profile_key or "").strip().lower()
    if key == "psp":
        return "umd"
    if key in _CARTRIDGE_PROFILES:
        return "cartridge"
    return "disc"


def media_depth_for_profile(profile_key: str) -> float:
    """Return realistic 3D thickness in normalized box_h=1.0 units (disc < mini-cart < retro-cart)."""
    key = (profile_key or "").strip().lower()
    kind = media_kind_for_profile(key)
    if kind == "disc":
        return 0.010
    if kind == "umd":
        return 0.032
    if key in {"switch", "switch2", "psvita"}:
        return 0.024
    if key in {"3ds", "nds"}:
        return 0.032
    if key in {"pce", "amiga", "c64"}:
        return 0.022
    if key in {"gb", "gbc", "gba", "gamegear"}:
        return 0.052
    return 0.078


def cartridge_shape_info(profile_key: str) -> tuple[str, str]:
    """Return (shape_style, shell_hex) for a cartridge profile."""
    key = (profile_key or "").strip().lower()
    shell_hex, _, _, _, shape = _CART_SPECS.get(
        key, ("#2a2f3a", "#111827", "", "", "switch")
    )
    return shape, shell_hex


def _load_custom_media_template(profile_key: str) -> Optional[QImage]:
    path = _ASSETS_MEDIA_DIR / f"{(profile_key or '').strip().lower()}.png"
    if not path.is_file():
        return None
    img = QImage(str(path))
    if img.isNull():
        return None
    return img.convertToFormat(QImage.Format_RGBA8888)


def _draw_cover_fit(p: QPainter, rect: QRectF, cover_img: QImage) -> None:
    if cover_img.isNull():
        return
    cw, ch = max(1, cover_img.width()), max(1, cover_img.height())
    scale = max(rect.width() / cw, rect.height() / ch)
    dw, dh = cw * scale, ch * scale
    dx = rect.center().x() - dw * 0.5
    dy = rect.center().y() - dh * 0.5
    p.drawImage(QRectF(dx, dy, dw, dh), cover_img)


# Per-console disc styling: (accent_hex, band_bg_hex, brand_text, is_black_bottom, is_mini)
_DISC_SPECS: dict[str, tuple[str, str, str, bool, bool]] = {
    "ps1": ("#94a3b8", "#0b0d12", "PlayStation", True, False),
    "ps2": ("#2563eb", "#0f172a", "PlayStation 2", False, False),
    "ps3": ("#60a5fa", "#111827", "PS3  Blu-ray", False, False),
    "psp": ("#e2e8f0", "#1e293b", "PSP  UMD", False, True),
    "gamecube": ("#7c3aed", "#1e1b4b", "GAMECUBE", False, True),
    "wii": ("#e2e8f0", "#f8fafc", "Wii", False, False),
    "wiiu": ("#009ac7", "#0c4a6e", "Wii U", False, False),
    "xbox": ("#22c55e", "#052e16", "XBOX", False, False),
    "xbox360": ("#4ade80", "#14532d", "XBOX 360", False, False),
    "dreamcast": ("#f97316", "#f8fafc", "Dreamcast", False, False),
    "saturn": ("#38bdf8", "#0f172a", "SEGA SATURN", False, False),
}


def build_disc_image(cover_img: QImage, profile: CaseProfile, title: str = "") -> QImage:
    """Render an authentic optical disc or UMD texture with pure cover art (no text)."""
    del title
    key = (profile.key or "").strip().lower()
    is_umd = key == "psp"
    accent_hex, _, _, is_black, is_mini = _DISC_SPECS.get(
        key, (profile.shell_color, "#111827", "", False, False)
    )
    size = 256
    img = QImage(size, size, QImage.Format_RGBA8888)
    img.fill(Qt.transparent)

    custom = _load_custom_media_template(key)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    cx = cy = size * 0.5
    outer_r = size * 0.48
    hole_r = size * (0.085 if is_umd else (0.105 if is_mini else 0.074))
    hub_r = size * (0.165 if is_umd else (0.215 if is_mini else 0.155))

    disc_path = QPainterPath()
    disc_path.addEllipse(QRectF(cx - outer_r, cy - outer_r, outer_r * 2.0, outer_r * 2.0))
    hole_path = QPainterPath()
    hole_path.addEllipse(QRectF(cx - hole_r, cy - hole_r, hole_r * 2.0, hole_r * 2.0))
    ring_path = disc_path.subtracted(hole_path)

    p.save()
    p.setClipPath(ring_path)
    p.fillRect(0, 0, size, size, QColor("#090b10" if is_black else "#1e293b"))
    if not cover_img.isNull():
        _draw_cover_fit(p, QRectF(0, 0, size, size), cover_img)

    # Subtle optical iridescent sheen across the disc face
    sheen = QLinearGradient(0, 0, size, size)
    sheen.setColorAt(0.0, QColor(255, 255, 255, 44))
    sheen.setColorAt(0.45, QColor(255, 255, 255, 0))
    sheen.setColorAt(0.75, QColor(148, 197, 255, 36))
    sheen.setColorAt(1.0, QColor(10, 14, 22, 48))
    p.fillRect(0, 0, size, size, sheen)
    if custom is not None:
        p.drawImage(QRectF(0, 0, size, size), custom)
    p.restore()

    # Outer polycarbonate/silver rim & center clamping ring (no text)
    rim_col = QColor(accent_hex)
    rim_col.setAlpha(190)
    p.setPen(QPen(rim_col, 2.5))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(cx - outer_r + 1.5, cy - outer_r + 1.5, (outer_r - 1.5) * 2.0, (outer_r - 1.5) * 2.0))

    hub_grad = QRadialGradient(cx, cy, hub_r)
    hub_grad.setColorAt(0.42, QColor(210, 224, 240, 205))
    hub_grad.setColorAt(0.76, QColor(248, 250, 252, 150))
    hub_grad.setColorAt(1.0, QColor(148, 163, 184, 225))
    p.setPen(QPen(QColor(255, 255, 255, 195), 1.5))
    p.setBrush(QBrush(hub_grad))
    p.drawEllipse(QRectF(cx - hub_r, cy - hub_r, hub_r * 2.0, hub_r * 2.0))

    p.setCompositionMode(QPainter.CompositionMode_Clear)
    p.setBrush(Qt.black)
    p.setPen(Qt.NoPen)
    p.drawEllipse(QRectF(cx - hole_r, cy - hole_r, hole_r * 2.0, hole_r * 2.0))
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)


# Per-console cartridge styling: (shell_hex, header_bg_hex, header_text, code_footer, shape_style)
_CART_SPECS: dict[str, tuple[str, str, str, str, str]] = {
    "3ds": ("#e5e7eb", "#ffffff", "NINTENDO 3DS", "LNA-CTR-XXXX-EUR", "3ds_tab"),
    "nds": ("#4b5563", "#ffffff", "NINTENDO DS", "NTR-XXXX-EUR", "nds"),
    "switch2": ("#e60012", "#e60012", "SWITCH 2", "LB-XXXXX-XXX-0", "switch2"),
    "switch": ("#1f242d", "#e60012", "NINTENDO SWITCH", "LA-H-XXXXX-EUR", "switch"),
    "psvita": ("#181c24", "#0055d4", "PS VITA", "PCSB-XXXXX", "vita"),
    "n64": ("#3f444e", "#1e293b", "NINTENDO 64", "NUS-XXXX-EUR", "n64"),
    "snes": ("#9ca3af", "#4b5563", "SUPER NINTENDO", "SNSP-XX-EUR", "snes"),
    "nes": ("#7c828d", "#111827", "NINTENDO", "NES-XX-EUR", "nes"),
    "gba": ("#373a47", "#1e2230", "GAME BOY ADVANCE", "AGB-XXXX-EUR", "gba"),
    "gbc": ("#6366f1", "#1e1b4b", "GAME BOY COLOR", "DMG-XXXX", "gb"),
    "gb": ("#9ca3af", "#4b5563", "GAME BOY", "DMG-XXXX", "gb"),
    "genesis": ("#181a20", "#111827", "MEGA DRIVE", "MK-XXXX-50", "n64"),
    "mastersystem": ("#1f2937", "#b91c1c", "MASTER SYSTEM", "MK-XXXX", "snes"),
    "gamegear": ("#1e1b2e", "#312e81", "GAME GEAR", "T-XXXX", "gba"),
    "neogeo": ("#1c1917", "#b45309", "NEO GEO", "NGH-XXX", "nes"),
    "atari2600": ("#27272a", "#dc2626", "ATARI 2600", "CX26XX", "snes"),
    "msx": ("#1e293b", "#0f172a", "MSX", "MSX-ROM", "snes"),
    "pce": ("#f8fafc", "#e11d48", "PC ENGINE", "HuCARD", "vita"),
    "amiga": ("#2563eb", "#0f172a", "AMIGA 3.5\"", "ADF-DISK", "floppy"),
    "c64": ("#3f3a34", "#1c1917", "COMMODORE 64", "C64-DISK", "floppy"),
}


def build_cartridge_image(cover_img: QImage, profile: CaseProfile, title: str) -> QImage:
    """Render an authentic platform-specific cartridge or floppy texture with raw cover art."""
    key = (profile.key or "").strip().lower()
    shell_hex, hdr_hex, hdr_text, footer_code, shape = _CART_SPECS.get(
        key, ("#2a2f3a", "#111827", (key or "CART").upper(), "UMBRAL-ROM", "switch")
    )
    w, h = (256, 266) if shape in {"3ds_tab", "nds"} else (256, 320)
    img = QImage(w, h, QImage.Format_RGBA8888)
    img.fill(QColor(shell_hex))

    custom = _load_custom_media_template(key)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    shell = QColor(shell_hex)
    shell_path = QPainterPath()

    if shape == "3ds_tab":
        # Authentic Nintendo 3DS cartridge silhouette (~33x35mm square + top-right tab)
        poly = QPolygonF([
            QPointF(16, 12), QPointF(240, 12), QPointF(240, 62),
            QPointF(224, 70), QPointF(224, h - 22), QPointF(210, h - 10),
            QPointF(30, h - 10), QPointF(16, h - 22),
        ])
        shell_path.addPolygon(poly)
        shell_path.closeSubpath()
    elif shape == "gb":
        # Classic GB/GBC cartridge with top-right power-switch notch
        poly = QPolygonF([
            QPointF(16, 16), QPointF(204, 16), QPointF(204, 48),
            QPointF(240, 48), QPointF(240, h - 16), QPointF(16, h - 16),
        ])
        shell_path.addPolygon(poly)
        shell_path.closeSubpath()
    else:
        shell_path.addRoundedRect(QRectF(14, 12, w - 28, h - 24), 16, 16)

    p.setPen(QPen(shell.darker(145), 3.0))
    p.setBrush(shell)
    p.drawPath(shell_path)

    # Subtle molded top grip notch / shutter depending on hardware shape
    if shape in {"switch", "switch2"}:
        p.fillRect(QRectF(w * 0.34, 18, w * 0.32, 10), shell.darker(135))
        # Bottom downward triangle
        tri = QPolygonF([
            QPointF(w * 0.43, h - 36), QPointF(w * 0.57, h - 36), QPointF(w * 0.50, h - 20)
        ])
        p.setPen(Qt.NoPen)
        p.setBrush(shell.darker(135))
        p.drawPolygon(tri)
    elif shape == "floppy":
        # Metallic 3.5" floppy shutter at top
        p.fillRect(QRectF(64, 14, w - 128, 72), QColor("#cbd5e1"))
        p.fillRect(QRectF(88, 22, 34, 54), QColor("#334155"))
    elif shape in {"snes", "gba", "n64"}:
        for i in range(3):
            y = 20 + i * 7
            p.fillRect(QRectF(36, y, w - 72, 3), shell.darker(135))

    # Sticker inset window
    if shape == "3ds_tab":
        sticker = QRectF(32, 30, w - 78, h - 54)
    elif shape == "floppy":
        sticker = QRectF(36, 104, w - 72, h - 128)
    else:
        sticker = QRectF(34, 34, w - 68, h - 76)

    p.setPen(QPen(shell.darker(155), 2.0))
    p.setBrush(QColor("#ffffff" if shape in {"3ds_tab", "switch2"} else "#111827"))
    p.drawRoundedRect(sticker, 10, 10)

    clip = QPainterPath()
    clip.addRoundedRect(sticker.adjusted(1.5, 1.5, -1.5, -1.5), 9, 9)
    p.save()
    p.setClipPath(clip)

    hdr_h = max(36.0, sticker.height() * 0.20)
    ftr_h = max(28.0, sticker.height() * 0.15)
    art_rect = QRectF(
        sticker.left(),
        sticker.top() + hdr_h,
        sticker.width(),
        sticker.height() - hdr_h - ftr_h,
    )

    # Top brand header
    hdr_col = QColor(hdr_hex)
    p.fillRect(QRectF(sticker.left(), sticker.top(), sticker.width(), hdr_h), hdr_col)
    p.setFont(QFont("Segoe UI", 12, QFont.Bold))
    if key == "3ds":
        p.setPen(QColor("#111827"))
        p.drawText(
            QRectF(sticker.left() + 6, sticker.top(), sticker.width() - 52, hdr_h),
            Qt.AlignRight | Qt.AlignVCenter,
            "NINTENDO",
        )
        p.setPen(QColor("#e60012"))
        p.drawText(
            QRectF(sticker.right() - 44, sticker.top(), 38, hdr_h),
            Qt.AlignLeft | Qt.AlignVCenter,
            "3DS",
        )
    else:
        p.setPen(QColor("#0f172a" if hdr_col.lightness() > 175 else "#ffffff"))
        p.drawText(
            QRectF(sticker.left() + 6, sticker.top(), sticker.width() - 12, hdr_h),
            Qt.AlignCenter,
            hdr_text,
        )

    # Raw game cover inside center window
    p.fillRect(art_rect, QColor("#0f172a"))
    _draw_cover_fit(p, art_rect, cover_img)

    # Bottom serial / code strip
    ftr_bg = QColor("#0b0d12" if shape in {"switch2", "switch"} else ("#ffffff" if shape == "3ds_tab" else "#111827"))
    p.fillRect(QRectF(sticker.left(), art_rect.bottom(), sticker.width(), ftr_h), ftr_bg)
    p.setPen(QColor("#111827" if ftr_bg.lightness() > 175 else "#f8fafc"))
    p.setFont(QFont("Consolas", 7, QFont.Bold))
    p.drawText(
        QRectF(sticker.left() + 6, art_rect.bottom(), sticker.width() - 12, ftr_h),
        Qt.AlignCenter,
        footer_code,
    )
    if custom is not None:
        p.drawImage(sticker, custom)
    p.restore()
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)


def cartridge_box_layout(
    profile_key: str, box_w: float, box_h: float
) -> tuple[float, float, float]:
    """Return real-world (cart_w, cart_h, y_offset) in 3D case units."""
    key = (profile_key or "").strip().lower()
    if key in {"switch", "switch2"}:
        # 31x21mm tall & narrow game card anchored near bottom-center, independent of case aspect
        cart_h = box_h * 0.22
        return (cart_h * (21.0 / 31.0), cart_h, -box_h * 0.22)
    if key == "psvita":
        # 30x22mm Vita card
        cart_h = box_h * 0.22
        return (cart_h * (22.0 / 30.0), cart_h, -box_h * 0.08)
    if key in {"3ds", "nds"}:
        # 35x33mm square DS/3DS card
        side = min(box_w, box_h) * 0.31
        return (side, side, -box_h * 0.04)
    if key in {"amiga", "c64"}:
        # 3.5" floppy diskette (256x320 texture)
        cart_h = min(box_w * 0.68, box_h * 0.56)
        return (cart_h * 0.80, cart_h, 0.0)
    # Retro cartridges (256x320 texture, 0.80 portrait aspect, unstretched)
    cart_h = box_h * 0.58
    cart_w = cart_h * 0.80
    if cart_w > box_w * 0.72:
        cart_w = box_w * 0.72
        cart_h = cart_w / 0.80
    return (cart_w, cart_h, 0.0)


def build_tray_image(profile: CaseProfile, box_w: float = 1.0, box_h: float = 1.0) -> QImage:
    """Render an opaque molded plastic tray with realistic hub rosette, finger cutouts, or fitted cart slot."""
    w, h = 256, 360
    img = QImage(w, h, QImage.Format_RGBA8888)
    shell = QColor(profile.shell_color)
    tray = shell.darker(210) if shell.lightness() > 80 else QColor("#1a1e28")
    tray.setAlpha(255)
    img.fill(tray)

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    base_grad = QLinearGradient(0, 0, w, h)
    base_grad.setColorAt(0.0, tray.darker(115))
    base_grad.setColorAt(0.5, tray)
    base_grad.setColorAt(1.0, tray.darker(125))
    p.fillRect(0, 0, w, h, base_grad)

    # Molded perimeter rim & inner recess lip
    p.setPen(QPen(tray.darker(155), 3.0))
    p.setBrush(Qt.NoBrush)
    p.drawRoundedRect(QRectF(6, 6, w - 12, h - 12), 10, 10)
    p.setPen(QPen(tray.lighter(122), 1.4))
    p.drawRoundedRect(QRectF(12, 12, w - 24, h - 24), 8, 8)
    cx, cy = w * 0.5, h * 0.5
    kind = media_kind_for_profile(profile.key)

    if kind == "cartridge":
        key = (profile.key or "").strip().lower()
        shape = _CART_SPECS.get(key, ("", "", "", "", "switch"))[4]
        cw_3d, ch_3d, y_off_3d = cartridge_box_layout(key, box_w, box_h)
        cart_w = w * (cw_3d / max(0.01, box_w)) * 1.08
        cart_h = h * (ch_3d / max(0.01, box_h)) * 1.08
        slot_cy = cy - h * (y_off_3d / max(0.01, box_h))
        left = cx - cart_w * 0.5
        top = slot_cy - cart_h * 0.5
        right = left + cart_w
        bottom = top + cart_h

        well_path = QPainterPath()
        if shape == "3ds_tab":
            tab_w = cart_w * 0.08
            tab_y = top + cart_h * 0.24
            poly = QPolygonF([
                QPointF(left, top),
                QPointF(right, top),
                QPointF(right, tab_y),
                QPointF(right - tab_w, tab_y + 5),
                QPointF(right - tab_w, bottom - 7),
                QPointF(right - tab_w - 7, bottom),
                QPointF(left + 7, bottom),
                QPointF(left, bottom - 7),
            ])
            well_path.addPolygon(poly)
            well_path.closeSubpath()
        elif shape == "gb":
            notch_x = left + cart_w * 0.84
            notch_y = top + cart_h * 0.14
            poly = QPolygonF([
                QPointF(left, top), QPointF(notch_x, top), QPointF(notch_x, notch_y),
                QPointF(right, notch_y), QPointF(right, bottom), QPointF(left, bottom),
            ])
            well_path.addPolygon(poly)
            well_path.closeSubpath()
        else:
            well_path.addRoundedRect(QRectF(left, top, cart_w, cart_h), 8, 8)

        # Molded retention rails & finger-eject recess
        p.setPen(QPen(tray.lighter(135), 2.0))
        p.setBrush(tray.darker(165))
        p.drawPath(well_path)
        p.setPen(Qt.NoPen)
        p.setBrush(tray.darker(195))
        p.drawEllipse(QRectF(cx - 12, bottom - 5, 24, 10))
        if key in {"switch", "switch2"}:
            # Subtle weight-saving molded inner frame lines above the Switch card
            p.setPen(QPen(tray.darker(135), 1.5))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(w * 0.14, h * 0.10, w * 0.72, h * 0.42), 10, 10)
    else:
        is_umd = kind == "umd"
        is_mini = (profile.key or "").strip().lower() == "gamecube"
        r_ratio = 0.26 if is_umd else (0.29 if is_mini else 0.41)
        r = min(w, h) * r_ratio
        well_grad = QRadialGradient(cx, cy, r)
        well_grad.setColorAt(0.0, tray.darker(180))
        well_grad.setColorAt(0.82, tray.darker(145))
        well_grad.setColorAt(1.0, tray.lighter(125))
        p.setPen(QPen(tray.lighter(130), 2.0))
        p.setBrush(QBrush(well_grad))
        p.drawEllipse(QRectF(cx - r, cy - r, r * 2.0, r * 2.0))

        # Finger-eject thumb cutouts (left & right of the disc well)
        if not is_umd:
            p.setPen(Qt.NoPen)
            p.setBrush(tray.darker(175))
            p.drawEllipse(QRectF(cx - r - 12, cy - 16, 24, 32))
            p.drawEllipse(QRectF(cx + r - 12, cy - 16, 24, 32))

        # Center push-button rosette hub
        hub_r = r * 0.22
        p.setPen(QPen(tray.lighter(145), 1.5))
        p.setBrush(tray.darker(130))
        p.drawEllipse(QRectF(cx - hub_r, cy - hub_r, hub_r * 2.0, hub_r * 2.0))
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)


def build_interior_lid_image(profile: CaseProfile) -> QImage:
    """Render 100% solid opaque molded inner lid plastic (no title or emulator text)."""
    w, h = 256, 360
    img = QImage(w, h, QImage.Format_RGBA8888)
    shell = QColor(profile.shell_color)
    bg = shell.darker(230) if shell.lightness() > 80 else QColor("#161a23")
    bg.setAlpha(255)
    img.fill(bg)

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)

    grad = QLinearGradient(0, 0, w, 0)
    grad.setColorAt(0.0, bg.darker(135))
    grad.setColorAt(0.15, bg)
    grad.setColorAt(0.85, bg)
    grad.setColorAt(1.0, bg.darker(140))
    p.fillRect(0, 0, w, h, grad)

    key = (profile.key or "").strip().lower()
    if key in {"ps2", "gamecube"}:
        # Authentic molded Memory Card holder slot on top-left of inner lid
        mc_rect = QRectF(34, 34, 86, 62)
        p.setPen(QPen(bg.lighter(140), 2.0))
        p.setBrush(bg.darker(135))
        p.drawRoundedRect(mc_rect, 6, 6)
        p.fillRect(QRectF(mc_rect.left() + 12, mc_rect.bottom() - 8, mc_rect.width() - 24, 4), bg.darker(175))
        frame_rect = QRectF(22, 112, w - 44, h - 140)
    else:
        frame_rect = QRectF(22, 28, w - 44, h - 56)

    # Molded manual-holder inner frame (zero text)
    p.setPen(QPen(bg.lighter(135), 2.0))
    p.setBrush(bg.darker(115))
    p.drawRoundedRect(frame_rect, 8, 8)
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)


def build_manual_cover_image(cover_img: QImage, profile: CaseProfile, title: str = "") -> QImage:
    """Render a crisp printed game manual / booklet cover tucked inside the left lid."""
    w, h = 256, 352
    img = QImage(w, h, QImage.Format_RGBA8888)
    img.fill(QColor("#111622"))

    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    if not cover_img.isNull():
        p.save()
        p.setOpacity(0.88)
        _draw_cover_fit(p, QRectF(0, 0, w, h), cover_img)
        p.restore()

    top_grad = QLinearGradient(0, 0, 0, 84)
    top_grad.setColorAt(0.0, QColor(10, 14, 22, 230))
    top_grad.setColorAt(1.0, QColor(10, 14, 22, 0))
    p.fillRect(0, 0, w, 84, top_grad)

    bot_grad = QLinearGradient(0, h - 108, 0, h)
    bot_grad.setColorAt(0.0, QColor(10, 14, 22, 0))
    bot_grad.setColorAt(0.45, QColor(10, 14, 22, 195))
    bot_grad.setColorAt(1.0, QColor(10, 14, 22, 242))
    p.fillRect(0, h - 108, w, 108, bot_grad)

    accent = QColor(profile.shell_color or "#3b82f6")
    p.fillRect(QRectF(0, 0, 8, h), accent)

    p.setPen(Qt.NoPen)
    p.setBrush(QColor(15, 23, 42, 220))
    p.drawRoundedRect(QRectF(18, 16, 118, 24), 6, 6)
    p.setPen(QColor("#f8fafc"))
    p.setFont(QFont("Segoe UI", 8, QFont.Bold))
    p.drawText(QRectF(18, 16, 118, 24), Qt.AlignCenter, "MANUAL")

    clean_title = (title or "").strip()
    if clean_title:
        p.setPen(QColor("#f8fafc"))
        p.setFont(QFont("Segoe UI", 11, QFont.Bold))
        p.drawText(
            QRectF(18, h - 78, w - 32, 46),
            Qt.AlignLeft | Qt.AlignBottom | Qt.TextWordWrap,
            clean_title,
        )

    p.setPen(QColor(203, 213, 225, 200))
    p.setFont(QFont("Segoe UI", 7, QFont.DemiBold))
    p.drawText(QRectF(18, h - 26, w - 32, 16), Qt.AlignLeft | Qt.AlignVCenter, "LIBRETO DE INSTRUCCIONES")

    p.setPen(QPen(QColor(255, 255, 255, 45), 2.0))
    p.setBrush(Qt.NoBrush)
    p.drawRect(QRectF(1, 1, w - 2, h - 2))
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)


def build_disc_back_image(profile: CaseProfile) -> QImage:
    """Render the authentic data-side underside of a disc (PS1 black, PS3 violet, DVD silver)."""
    key = (profile.key or "").strip().lower()
    is_umd = key == "psp"
    is_mini = key == "gamecube"
    is_black = key == "ps1"
    is_blu = key in {"ps3", "wiiu"}

    size = 256
    img = QImage(size, size, QImage.Format_RGBA8888)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)

    cx = cy = size * 0.5
    outer_r = size * 0.48
    hole_r = size * (0.085 if is_umd else (0.105 if is_mini else 0.074))
    hub_r = size * (0.165 if is_umd else (0.215 if is_mini else 0.155))

    disc_path = QPainterPath()
    disc_path.addEllipse(QRectF(cx - outer_r, cy - outer_r, outer_r * 2.0, outer_r * 2.0))
    hole_path = QPainterPath()
    hole_path.addEllipse(QRectF(cx - hole_r, cy - hole_r, hole_r * 2.0, hole_r * 2.0))
    ring_path = disc_path.subtracted(hole_path)

    p.save()
    p.setClipPath(ring_path)
    grad = QRadialGradient(cx, cy, outer_r)
    if is_black:
        grad.setColorAt(0.0, QColor("#07090e"))
        grad.setColorAt(0.7, QColor("#11141c"))
        grad.setColorAt(1.0, QColor("#050609"))
    elif is_blu:
        grad.setColorAt(0.0, QColor("#64748b"))
        grad.setColorAt(0.6, QColor("#4c568a"))
        grad.setColorAt(1.0, QColor("#818cf8"))
    else:
        grad.setColorAt(0.0, QColor("#e2e8f0"))
        grad.setColorAt(0.55, QColor("#94a3b8"))
        grad.setColorAt(1.0, QColor("#cbd5e1"))
    p.fillRect(0, 0, size, size, grad)

    # Subtle data-track & inner mastering ring
    p.setPen(QPen(QColor(255, 255, 255, 45 if is_black else 85), 1.5))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(cx - hub_r * 1.18, cy - hub_r * 1.18, hub_r * 2.36, hub_r * 2.36))
    p.restore()

    # Clear polycarbonate clamping ring
    p.setPen(QPen(QColor(200, 215, 235, 130), 1.5))
    p.setBrush(QColor(226, 232, 240, 85 if not is_black else 45))
    p.drawEllipse(QRectF(cx - hub_r, cy - hub_r, hub_r * 2.0, hub_r * 2.0))

    p.setCompositionMode(QPainter.CompositionMode_Clear)
    p.setBrush(Qt.black)
    p.setPen(Qt.NoPen)
    p.drawEllipse(QRectF(cx - hole_r, cy - hole_r, hole_r * 2.0, hole_r * 2.0))
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)


def build_cartridge_back_image(profile: CaseProfile) -> QImage:
    """Render the authentic rear shell of a cartridge with gold contact pins or floppy hub."""
    key = (profile.key or "").strip().lower()
    shell_hex, _, _, _, shape = _CART_SPECS.get(
        key, ("#2a2f3a", "#111827", "", "", "switch")
    )
    w, h = (256, 266) if shape in {"3ds_tab", "nds"} else (256, 320)
    img = QImage(w, h, QImage.Format_RGBA8888)
    img.fill(QColor(shell_hex))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)

    shell = QColor(shell_hex)
    shell_path = QPainterPath()
    if shape == "3ds_tab":
        poly = QPolygonF([
            QPointF(16, 12), QPointF(240, 12), QPointF(240, 62),
            QPointF(224, 70), QPointF(224, h - 22), QPointF(210, h - 10),
            QPointF(30, h - 10), QPointF(16, h - 22),
        ])
        shell_path.addPolygon(poly)
        shell_path.closeSubpath()
    elif shape == "gb":
        poly = QPolygonF([
            QPointF(16, 16), QPointF(204, 16), QPointF(204, 48),
            QPointF(240, 48), QPointF(240, h - 16), QPointF(16, h - 16),
        ])
        shell_path.addPolygon(poly)
        shell_path.closeSubpath()
    else:
        shell_path.addRoundedRect(QRectF(14, 12, w - 28, h - 24), 16, 16)

    p.setPen(QPen(shell.darker(145), 3.0))
    p.setBrush(shell.darker(108))
    p.drawPath(shell_path)

    if shape == "floppy":
        # 3.5" floppy rear metallic hub & shutter
        p.fillRect(QRectF(64, 14, w - 128, 72), QColor("#cbd5e1"))
        p.setPen(QPen(QColor("#64748b"), 2.0))
        p.setBrush(QColor("#94a3b8"))
        p.drawEllipse(QRectF(w * 0.5 - 36, h * 0.52 - 36, 72, 72))
        p.fillRect(QRectF(w * 0.5 - 8, h * 0.52 - 8, 16, 16), QColor("#334155"))
    else:
        # Molded rear grip recess & embossed serial area
        p.setPen(QPen(shell.darker(135), 2.0))
        p.setBrush(shell.darker(118))
        p.drawRoundedRect(QRectF(42, 42, w - 84, 118), 8, 8)
        # Screw recess
        p.setBrush(shell.darker(155))
        p.drawEllipse(QRectF(w * 0.5 - 7, 178, 14, 14))
        # Bottom gold contact pins inside recessed slot
        slot_rect = QRectF(38, h - 86, w - 76, 56)
        p.setPen(QPen(shell.darker(160), 2.0))
        p.setBrush(QColor("#0f172a"))
        p.drawRoundedRect(slot_rect, 6, 6)
        pin_count = 10
        pin_w = (slot_rect.width() - 24) / pin_count
        for i in range(pin_count):
            px = slot_rect.left() + 12 + i * pin_w + 2
            p.fillRect(
                QRectF(px, slot_rect.top() + 8, max(4.0, pin_w - 4), slot_rect.height() - 16),
                QColor("#eab308"),
            )
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)
