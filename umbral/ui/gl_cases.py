from __future__ import annotations

import math
import os
from functools import lru_cache
from typing import Optional

import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QLinearGradient,
    QMatrix3x3,
    QMatrix4x4,
    QOffscreenSurface,
    QOpenGLContext,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
    QSurfaceFormat,
)
from PySide6.QtOpenGL import (
    QOpenGLBuffer,
    QOpenGLFramebufferObject,
    QOpenGLFramebufferObjectFormat,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLTexture,
)

from .cases import CaseProfile, load_case_overlay, load_spine_texture
from .media_templates import (
    build_cartridge_back_image,
    build_cartridge_image,
    build_disc_back_image,
    build_disc_image,
    build_interior_lid_image,
    build_manual_cover_image,
    build_tray_image,
    cartridge_box_layout,
    cartridge_shape_info,
    media_depth_for_profile,
    media_kind_for_profile,
)

_VERT_SRC = """
#version 120
attribute vec3 aPos;
attribute vec3 aNormal;
attribute vec2 aTex;
uniform mat4 uMVP;
uniform mat3 uNormalMat;
varying vec3 vNormal;
varying vec2 vTex;
void main() {
    gl_Position = uMVP * vec4(aPos, 1.0);
    vNormal = normalize(uNormalMat * aNormal);
    vTex = aTex;
}
"""

_FRAG_SRC = """
#version 120
uniform sampler2D uTex;
uniform float uShininess;
uniform float uSpecStrength;
uniform float uFresnelStrength;
uniform float uMetallic;
uniform float uIridescence;
uniform vec3 uLightDir;
uniform vec3 uRimColor;
varying vec3 vNormal;
varying vec2 vTex;
void main() {
    vec4 tex = texture2D(uTex, vTex);
    if (tex.a < 0.05) discard;
    vec3 N = normalize(vNormal);
    vec3 L = normalize(uLightDir);
    vec3 V = normalize(vec3(0.0, 0.06, 1.0));
    vec3 H = normalize(L + V);

    float diff = max(dot(N, L), 0.0);
    float bounce = max(dot(N, normalize(vec3(0.0, -1.0, 0.35))), 0.0) * 0.34;
    float ambient = 0.64;
    float ndoth = dot(N, H);
    float spec = (ndoth > 0.0 ? pow(ndoth, uShininess) : 0.0) * uSpecStrength;
    float fbase = max(1.0 - max(dot(N, V), 0.0), 0.0);
    float fresnel = (fbase > 0.0 ? pow(fbase, 3.0) : 0.0) * uFresnelStrength;
    float rim = (fbase > 0.0 ? pow(fbase, 2.4) : 0.0) * (0.14 + 0.16 * max(dot(N, L), 0.0));
    float brushed = uMetallic > 0.01 ? (0.94 + 0.06 * sin(vTex.y * 180.0)) : 1.0;

    vec3 irid = vec3(0.0);
    if (uIridescence > 0.01) {
        vec2 dv = vTex - vec2(0.5);
        float ang = atan(dv.y, dv.x);
        float phase = ang * 2.0 + dot(N, L) * 3.2 + dot(dv, L.xy) * 4.5;
        vec3 rainbow = 0.5 + 0.5 * cos(phase + vec3(0.0, 2.094, 4.188));
        irid = rainbow * uIridescence * (0.35 + 0.65 * abs(ndoth));
    }

    vec3 spec_tint = mix(vec3(1.0, 0.98, 0.95), tex.rgb * 1.15 + vec3(0.18), uMetallic);
    vec3 color = tex.rgb * (ambient + 0.44 * diff + bounce) * brushed
        + spec_tint * (spec + fresnel)
        + uRimColor * rim
        + irid;
    gl_FragColor = vec4(clamp(color, 0.0, 1.0), tex.a);
}
"""


def material_params(shell_kind: str) -> tuple[float, float, float]:
    """Return (shininess, spec_strength, fresnel_strength) for a case material."""
    if shell_kind == "cardboard":
        return (14.0, 0.07, 0.04)
    if shell_kind == "steelbook":
        return (110.0, 0.68, 0.36)
    if shell_kind == "jewel_clear":
        return (92.0, 0.52, 0.28)
    return (54.0, 0.34, 0.18)


def material_metallic(shell_kind: str) -> float:
    return 0.65 if shell_kind == "steelbook" else 0.0


def _mat4_perspective(fov_deg: float, aspect: float, near: float, far: float) -> np.ndarray:
    f = 1.0 / math.tan(math.radians(fov_deg) / 2.0)
    m = np.zeros((4, 4), dtype=np.float32)
    m[0, 0] = f / max(0.05, aspect)
    m[1, 1] = f
    m[2, 2] = (far + near) / (near - far)
    m[2, 3] = (2.0 * far * near) / (near - far)
    m[3, 2] = -1.0
    return m


def _mat4_translate(x: float, y: float, z: float) -> np.ndarray:
    m = np.eye(4, dtype=np.float32)
    m[0, 3], m[1, 3], m[2, 3] = x, y, z
    return m


def _mat4_rotate_y(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    m = np.eye(4, dtype=np.float32)
    m[0, 0], m[0, 2] = c, s
    m[2, 0], m[2, 2] = -s, c
    return m


def _mat4_rotate_x(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    m = np.eye(4, dtype=np.float32)
    m[1, 1], m[1, 2] = c, -s
    m[2, 1], m[2, 2] = s, c
    return m


def _mat4_rotate_z(deg: float) -> np.ndarray:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    m = np.eye(4, dtype=np.float32)
    m[0, 0], m[0, 1] = c, -s
    m[1, 0], m[1, 1] = s, c
    return m


def _build_hinge_cylinder(h: float, radius: float, segments: int = 12) -> np.ndarray:
    """Vertical living-hinge bridge cylinder along the spine axis to seal open-case seams."""
    hh = h * 0.5
    verts: list[tuple[float, ...]] = []
    for i in range(segments):
        a0 = 2.0 * math.pi * i / segments
        a1 = 2.0 * math.pi * (i + 1) / segments
        x0, z0 = radius * math.cos(a0), radius * math.sin(a0)
        x1, z1 = radius * math.cos(a1), radius * math.sin(a1)
        nx0, nz0 = math.cos(a0), math.sin(a0)
        nx1, nz1 = math.cos(a1), math.sin(a1)
        u0, u1 = i / segments, (i + 1) / segments
        verts.extend([
            (x0, -hh, z0, nx0, 0.0, nz0, u0, 1.0),
            (x1, -hh, z1, nx1, 0.0, nz1, u1, 1.0),
            (x1, hh, z1, nx1, 0.0, nz1, u1, 0.0),
            (x0, -hh, z0, nx0, 0.0, nz0, u0, 1.0),
            (x1, hh, z1, nx1, 0.0, nz1, u1, 0.0),
            (x0, hh, z0, nx0, 0.0, nz0, u0, 0.0),
        ])
    return np.array(verts, dtype=np.float32)


def _rounded_rect_loop(w: float, h: float, radius: float, arc_steps: int) -> list[tuple[float, float, float, float]]:
    hw, hh = w / 2.0, h / 2.0
    r = max(0.002, min(radius, hw * 0.4, hh * 0.4))
    corners = [
        (hw - r, hh - r, 0.0, math.pi / 2.0),
        (-hw + r, hh - r, math.pi / 2.0, math.pi),
        (-hw + r, -hh + r, math.pi, 1.5 * math.pi),
        (hw - r, -hh + r, 1.5 * math.pi, 2.0 * math.pi),
    ]
    pts: list[tuple[float, float, float, float]] = []
    for cx, cy, a0, a1 in corners:
        for i in range(arc_steps + 1):
            a = a0 + (a1 - a0) * (i / arc_steps)
            ca, sa = math.cos(a), math.sin(a)
            pts.append((cx + r * ca, cy + r * sa, ca, sa))
    return pts


@lru_cache(maxsize=64)
def _build_rounded_case_mesh(
    w: float,
    h: float,
    d: float,
    corner_radius: float,
    bevel: float = 0.006,
    front_uv: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
    back_uv: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
) -> dict[str, np.ndarray]:
    """Build a watertight 3D rounded-corner case mesh with continuous bevels and caps."""
    hw, hh, hd = w / 2.0, h / 2.0, d / 2.0
    b = min(bevel, corner_radius * 0.65, hd * 0.38)
    arc_steps = 8 if corner_radius >= 0.02 else 2

    outer = _rounded_rect_loop(w, h, corner_radius, arc_steps=arc_steps)
    inner = _rounded_rect_loop(
        w - 2.0 * b,
        h - 2.0 * b,
        max(0.002, corner_radius - b),
        arc_steps=arc_steps,
    )
    z_in = hd - b
    z_out = hd

    def norm3(v: tuple[float, float, float]) -> tuple[float, float, float]:
        ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2]) or 1.0
        return (v[0] / ln, v[1] / ln, v[2] / ln)

    fu0, fv0, fu1, fv1 = front_uv
    bu_a, bv_a, bu_b, bv_b = back_uv

    def uv_front(x: float, y: float) -> tuple[float, float]:
        tx = x / w + 0.5
        ty = 0.5 - y / h
        return (fu0 + tx * (fu1 - fu0), fv0 + ty * (fv1 - fv0))

    def uv_back(x: float, y: float) -> tuple[float, float]:
        tx = 0.5 - x / w
        ty = 0.5 - y / h
        return (bu_a + tx * (bu_b - bu_a), bv_a + ty * (bv_b - bv_a))

    front: list[tuple[float, ...]] = []
    back: list[tuple[float, ...]] = []
    spine: list[tuple[float, ...]] = []
    right: list[tuple[float, ...]] = []
    top_cap: list[tuple[float, ...]] = []
    bottom_cap: list[tuple[float, ...]] = []

    n_pts = len(outer)
    cf_u, cf_v = uv_front(0.0, 0.0)
    cb_u, cb_v = uv_back(0.0, 0.0)
    for i in range(n_pts):
        j = (i + 1) % n_pts
        ox0, oy0, nx0, ny0 = outer[i]
        ox1, oy1, nx1, ny1 = outer[j]
        ix0, iy0, _, _ = inner[i]
        ix1, iy1, _, _ = inner[j]

        u0, v0 = uv_front(ix0, iy0)
        u1, v1 = uv_front(ix1, iy1)
        front.extend([
            (0.0, 0.0, z_out, 0.0, 0.0, 1.0, cf_u, cf_v),
            (ix0, iy0, z_out, 0.0, 0.0, 1.0, u0, v0),
            (ix1, iy1, z_out, 0.0, 0.0, 1.0, u1, v1),
        ])
        bo_u0, bo_v0 = uv_front(ox0, oy0)
        bo_u1, bo_v1 = uv_front(ox1, oy1)
        fn0 = norm3((nx0, ny0, 1.0))
        fn1 = norm3((nx1, ny1, 1.0))
        front.extend([
            (ix0, iy0, z_out, *fn0, u0, v0),
            (ox0, oy0, z_in, *fn0, bo_u0, bo_v0),
            (ox1, oy1, z_in, *fn1, bo_u1, bo_v1),
            (ix0, iy0, z_out, *fn0, u0, v0),
            (ox1, oy1, z_in, *fn1, bo_u1, bo_v1),
            (ix1, iy1, z_out, *fn1, u1, v1),
        ])

        bu0, bv0 = uv_back(ix0, iy0)
        bu1, bv1 = uv_back(ix1, iy1)
        back.extend([
            (0.0, 0.0, -z_out, 0.0, 0.0, -1.0, cb_u, cb_v),
            (ix1, iy1, -z_out, 0.0, 0.0, -1.0, bu1, bv1),
            (ix0, iy0, -z_out, 0.0, 0.0, -1.0, bu0, bv0),
        ])
        bbo_u0, bbo_v0 = uv_back(ox0, oy0)
        bbo_u1, bbo_v1 = uv_back(ox1, oy1)
        bn0 = norm3((nx0, ny0, -1.0))
        bn1 = norm3((nx1, ny1, -1.0))
        back.extend([
            (ix0, iy0, -z_out, *bn0, bu0, bv0),
            (ox1, oy1, -z_in, *bn1, bbo_u1, bbo_v1),
            (ox0, oy0, -z_in, *bn0, bbo_u0, bbo_v0),
            (ix0, iy0, -z_out, *bn0, bu0, bv0),
            (ix1, iy1, -z_out, *bn1, bu1, bv1),
            (ox1, oy1, -z_in, *bn1, bbo_u1, bbo_v1),
        ])

        mx = 0.5 * (ox0 + ox1)
        my = 0.5 * (oy0 + oy1)
        if mx < -hw + corner_radius * 0.45 and abs(my) <= hh - corner_radius * 0.65:
            sv0 = 0.5 - oy0 / h
            sv1 = 0.5 - oy1 / h
            spine.extend([
                (ox0, oy0, -z_in, nx0, ny0, 0.0, 0.0, sv0),
                (ox0, oy0, z_in, nx0, ny0, 0.0, 1.0, sv0),
                (ox1, oy1, z_in, nx1, ny1, 0.0, 1.0, sv1),
                (ox0, oy0, -z_in, nx0, ny0, 0.0, 0.0, sv0),
                (ox1, oy1, z_in, nx1, ny1, 0.0, 1.0, sv1),
                (ox1, oy1, -z_in, nx1, ny1, 0.0, 0.0, sv1),
            ])
        elif mx > hw - corner_radius * 0.45 and abs(my) <= hh - corner_radius * 0.65:
            rv0 = 0.5 - oy0 / h
            rv1 = 0.5 - oy1 / h
            right.extend([
                (ox0, oy0, z_in, nx0, ny0, 0.0, 0.0, rv0),
                (ox0, oy0, -z_in, nx0, ny0, 0.0, 1.0, rv0),
                (ox1, oy1, -z_in, nx1, ny1, 0.0, 1.0, rv1),
                (ox0, oy0, z_in, nx0, ny0, 0.0, 0.0, rv0),
                (ox1, oy1, -z_in, nx1, ny1, 0.0, 1.0, rv1),
                (ox1, oy1, z_in, nx1, ny1, 0.0, 0.0, rv1),
            ])
        else:
            target_cap = bottom_cap if my < 0.0 else top_cap
            target_cap.extend([
                (ox0, oy0, z_in, nx0, ny0, 0.0, 0.5, 0.5),
                (ox0, oy0, -z_in, nx0, ny0, 0.0, 0.5, 0.5),
                (ox1, oy1, -z_in, nx1, ny1, 0.0, 0.5, 0.5),
                (ox0, oy0, z_in, nx0, ny0, 0.0, 0.5, 0.5),
                (ox1, oy1, -z_in, nx1, ny1, 0.0, 0.5, 0.5),
                (ox1, oy1, z_in, nx1, ny1, 0.0, 0.5, 0.5),
            ])

    return {
        "front": np.array(front, dtype=np.float32),
        "back": np.array(back, dtype=np.float32),
        "spine": np.array(spine, dtype=np.float32),
        "right": np.array(right, dtype=np.float32),
        "top_cap": np.array(top_cap, dtype=np.float32),
        "bottom_cap": np.array(bottom_cap, dtype=np.float32),
    }


@lru_cache(maxsize=64)
def _template_3d_meta(profile_key: str, shell_color: str) -> tuple[
    tuple[float, float, float, float],
    QImage,
    QImage,
    Optional[QImage],
    Optional[QImage],
]:
    """Compute tight opaque UV bounds, top/bottom cap colors, and spine/right textures."""
    tmpl = load_case_overlay(profile_key)
    if tmpl is not None and not tmpl[0].isNull():
        img = tmpl[0].toImage().convertToFormat(QImage.Format_RGBA8888)
        if not img.isNull() and img.width() > 0 and img.height() > 0:
            arr = np.frombuffer(img.bits(), dtype=np.uint8).reshape((img.height(), img.width(), 4))
            h, w = arr.shape[:2]
            xs = np.where(arr[h // 2, :, 3] > 215)[0]
            ys = np.where(arr[:, w // 2, 3] > 215)[0]
            uv = (
                (int(xs[0]) + 3) / w if len(xs) else 0.01,
                (int(ys[0]) + 3) / h if len(ys) else 0.01,
                (int(xs[-1]) - 3) / w if len(xs) else 0.99,
                (int(ys[-1]) - 3) / h if len(ys) else 0.99,
            )
            top_cap = _sample_edge_cap(arr, "top", shell_color)
            bottom_cap = _sample_edge_cap(arr, "bottom", shell_color)
        else:
            uv = (0.006, 0.006, 0.994, 0.994)
            top_cap = QImage(16, 16, QImage.Format_RGBA8888)
            top_cap.fill(QColor(shell_color))
            bottom_cap = top_cap.copy()
    else:
        uv = (0.006, 0.006, 0.994, 0.994)
        top_cap = QImage(16, 16, QImage.Format_RGBA8888)
        top_cap.fill(QColor(shell_color))
        bottom_cap = top_cap.copy()

    sp_pix = load_spine_texture(profile_key, "left")
    spine_img = sp_pix.toImage().convertToFormat(QImage.Format_RGBA8888) if sp_pix is not None else None
    rt_pix = load_spine_texture(profile_key, "right")
    right_img = rt_pix.toImage().convertToFormat(QImage.Format_RGBA8888) if rt_pix is not None else None
    return uv, top_cap, bottom_cap, spine_img, right_img


def _sample_edge_cap(arr: np.ndarray, edge: str, fallback_hex: str) -> QImage:
    h, w = arr.shape[:2]
    strip = (
        arr[4:44, int(w * 0.12):int(w * 0.88)]
        if edge == "top"
        else arr[max(0, h - 18):max(1, h - 4), int(w * 0.12):int(w * 0.88)]
    )
    rgb = strip[:, :, :3]
    valid = rgb[(strip[:, :, 3] > 200) & (rgb.min(axis=2) < 245)]
    if len(valid) >= 12:
        med = np.median(valid, axis=0).astype(np.uint8)
        col = QColor(int(med[0]), int(med[1]), int(med[2]), 255)
    else:
        col = QColor(fallback_hex)
    cap = QImage(16, 16, QImage.Format_RGBA8888)
    cap.fill(col)
    return cap


def _procedural_spine_image(profile: CaseProfile) -> QImage:
    img = QImage(64, 512, QImage.Format_RGBA8888)
    img.fill(QColor(profile.spine_color))
    p = QPainter(img)
    p.fillRect(0, 0, 64, 56, QColor(profile.header_bg))
    p.setPen(QColor(profile.header_text))
    p.translate(32, 280)
    p.rotate(-90)
    p.drawText(-120, -12, 240, 24, Qt.AlignCenter, profile.band_label)
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)


def _procedural_right_image(cap_img: QImage) -> QImage:
    c = cap_img.pixelColor(8, 8)
    img = QImage(32, 256, QImage.Format_RGBA8888)
    img.fill(c)
    p = QPainter(img)
    p.fillRect(9, 10, 14, 236, c.darker(120))
    p.fillRect(13, 90, 6, 76, c.darker(145))
    p.end()
    return img.convertToFormat(QImage.Format_RGBA8888)


def _solid_rgba_image(color_hex: str, alpha: int = 255) -> QImage:
    img = QImage(32, 32, QImage.Format_RGBA8888)
    col = QColor(color_hex)
    col.setAlpha(max(0, min(255, alpha)))
    img.fill(col)
    return img


def _procedural_interior_art(
    cover_img: QImage, profile: CaseProfile, title: str
) -> QImage:
    """Render 100% solid opaque interior lid plastic (zero exterior bleed-through or text)."""
    del cover_img, title
    return build_interior_lid_image(profile)


def _procedural_tray_image(
    profile: CaseProfile, box_w: float = 1.0, box_h: float = 1.0
) -> QImage:
    return build_tray_image(profile, box_w, box_h)


def _build_flat_quad(w: float, h: float, z: float, facing: float = 1.0) -> np.ndarray:
    hw, hh = w * 0.5, h * 0.5
    nz = 1.0 if facing >= 0 else -1.0
    if nz > 0:
        verts = [
            (-hw, -hh, z, 0.0, 0.0, nz, 0.0, 1.0),
            (hw, -hh, z, 0.0, 0.0, nz, 1.0, 1.0),
            (hw, hh, z, 0.0, 0.0, nz, 1.0, 0.0),
            (-hw, -hh, z, 0.0, 0.0, nz, 0.0, 1.0),
            (hw, hh, z, 0.0, 0.0, nz, 1.0, 0.0),
            (-hw, hh, z, 0.0, 0.0, nz, 0.0, 0.0),
        ]
    else:
        verts = [
            (-hw, -hh, z, 0.0, 0.0, nz, 1.0, 1.0),
            (hw, hh, z, 0.0, 0.0, nz, 0.0, 0.0),
            (hw, -hh, z, 0.0, 0.0, nz, 0.0, 1.0),
            (-hw, -hh, z, 0.0, 0.0, nz, 1.0, 1.0),
            (-hw, hh, z, 0.0, 0.0, nz, 1.0, 0.0),
            (hw, hh, z, 0.0, 0.0, nz, 0.0, 0.0),
        ]
    return np.array(verts, dtype=np.float32)


def _build_simple_box(w: float, h: float, d: float) -> np.ndarray:
    hw, hh, hd = w * 0.5, h * 0.5, d * 0.5
    verts = [
        # Front (+z)
        (-hw, -hh, hd, 0, 0, 1, 0, 1), (hw, -hh, hd, 0, 0, 1, 1, 1), (hw, hh, hd, 0, 0, 1, 1, 0),
        (-hw, -hh, hd, 0, 0, 1, 0, 1), (hw, hh, hd, 0, 0, 1, 1, 0), (-hw, hh, hd, 0, 0, 1, 0, 0),
        # Back (-z)
        (-hw, -hh, -hd, 0, 0, -1, 1, 1), (hw, hh, -hd, 0, 0, -1, 0, 0), (hw, -hh, -hd, 0, 0, -1, 0, 1),
        (-hw, -hh, -hd, 0, 0, -1, 1, 1), (-hw, hh, -hd, 0, 0, -1, 1, 0), (hw, hh, -hd, 0, 0, -1, 0, 0),
        # Left (-x)
        (-hw, -hh, -hd, -1, 0, 0, 0, 1), (-hw, -hh, hd, -1, 0, 0, 1, 1), (-hw, hh, hd, -1, 0, 0, 1, 0),
        (-hw, -hh, -hd, -1, 0, 0, 0, 1), (-hw, hh, hd, -1, 0, 0, 1, 0), (-hw, hh, -hd, -1, 0, 0, 0, 0),
        # Right (+x)
        (hw, -hh, hd, 1, 0, 0, 0, 1), (hw, -hh, -hd, 1, 0, 0, 1, 1), (hw, hh, -hd, 1, 0, 0, 1, 0),
        (hw, -hh, hd, 1, 0, 0, 0, 1), (hw, hh, -hd, 1, 0, 0, 1, 0), (hw, hh, hd, 1, 0, 0, 0, 0),
        # Top (+y)
        (-hw, hh, hd, 0, 1, 0, 0, 1), (hw, hh, hd, 0, 1, 0, 1, 1), (hw, hh, -hd, 0, 1, 0, 1, 0),
        (-hw, hh, hd, 0, 1, 0, 0, 1), (hw, hh, -hd, 0, 1, 0, 1, 0), (-hw, hh, -hd, 0, 1, 0, 0, 0),
        # Bottom (-y)
        (-hw, -hh, -hd, 0, -1, 0, 0, 1), (hw, -hh, -hd, 0, -1, 0, 1, 1), (hw, -hh, hd, 0, -1, 0, 1, 0),
        (-hw, -hh, -hd, 0, -1, 0, 0, 1), (hw, -hh, hd, 0, -1, 0, 1, 0), (-hw, -hh, hd, 0, -1, 0, 0, 0),
    ]
    return np.array(verts, dtype=np.float32)


def _build_disc_mesh(
    outer_r: float, inner_r: float, z: float, segments: int = 44, facing: float = 1.0
) -> np.ndarray:
    verts: list[tuple[float, ...]] = []
    nz = 1.0 if facing >= 0.0 else -1.0
    for i in range(segments):
        a0 = (i / segments) * math.tau
        a1 = ((i + 1) / segments) * math.tau
        c0, s0 = math.cos(a0), math.sin(a0)
        c1, s1 = math.cos(a1), math.sin(a1)

        ox0, oy0 = outer_r * c0, outer_r * s0
        ox1, oy1 = outer_r * c1, outer_r * s1
        ix0, iy0 = inner_r * c0, inner_r * s0
        ix1, iy1 = inner_r * c1, inner_r * s1

        ou0, ov0 = 0.5 + 0.48 * c0, 0.5 - 0.48 * s0
        ou1, ov1 = 0.5 + 0.48 * c1, 0.5 - 0.48 * s1
        ir_ratio = 0.48 * (inner_r / max(1e-4, outer_r))
        iu0, iv0 = 0.5 + ir_ratio * c0, 0.5 - ir_ratio * s0
        iu1, iv1 = 0.5 + ir_ratio * c1, 0.5 - ir_ratio * s1

        if nz > 0.0:
            verts.extend([
                (ix0, iy0, z, 0.0, 0.0, nz, iu0, iv0),
                (ox0, oy0, z, 0.0, 0.0, nz, ou0, ov0),
                (ox1, oy1, z, 0.0, 0.0, nz, ou1, ov1),
                (ix0, iy0, z, 0.0, 0.0, nz, iu0, iv0),
                (ox1, oy1, z, 0.0, 0.0, nz, ou1, ov1),
                (ix1, iy1, z, 0.0, 0.0, nz, iu1, iv1),
            ])
        else:
            verts.extend([
                (ix0, iy0, z, 0.0, 0.0, nz, iu0, iv0),
                (ox1, oy1, z, 0.0, 0.0, nz, ou1, ov1),
                (ox0, oy0, z, 0.0, 0.0, nz, ou0, ov0),
                (ix0, iy0, z, 0.0, 0.0, nz, iu0, iv0),
                (ix1, iy1, z, 0.0, 0.0, nz, iu1, iv1),
                (ox1, oy1, z, 0.0, 0.0, nz, ou1, ov1),
            ])
    return np.array(verts, dtype=np.float32)


def _build_disc_edge_mesh(
    outer_r: float, inner_r: float, z_front: float, z_back: float, segments: int = 44
) -> np.ndarray:
    """Build solid cylindrical outer rim and inner hub wall for a 3D optical disc."""
    verts: list[tuple[float, ...]] = []
    for i in range(segments):
        a0 = (i / segments) * math.tau
        a1 = ((i + 1) / segments) * math.tau
        c0, s0 = math.cos(a0), math.sin(a0)
        c1, s1 = math.cos(a1), math.sin(a1)
        ox0, oy0 = outer_r * c0, outer_r * s0
        ox1, oy1 = outer_r * c1, outer_r * s1
        verts.extend([
            (ox0, oy0, z_back, c0, s0, 0.0, 0.0, 0.0),
            (ox0, oy0, z_front, c0, s0, 0.0, 1.0, 0.0),
            (ox1, oy1, z_front, c1, s1, 0.0, 1.0, 1.0),
            (ox0, oy0, z_back, c0, s0, 0.0, 0.0, 0.0),
            (ox1, oy1, z_front, c1, s1, 0.0, 1.0, 1.0),
            (ox1, oy1, z_back, c1, s1, 0.0, 0.0, 1.0),
        ])
        ix0, iy0 = inner_r * c0, inner_r * s0
        ix1, iy1 = inner_r * c1, inner_r * s1
        verts.extend([
            (ix0, iy0, z_front, -c0, -s0, 0.0, 0.0, 0.0),
            (ix0, iy0, z_back, -c0, -s0, 0.0, 1.0, 0.0),
            (ix1, iy1, z_back, -c1, -s1, 0.0, 1.0, 1.0),
            (ix0, iy0, z_front, -c0, -s0, 0.0, 0.0, 0.0),
            (ix1, iy1, z_back, -c1, -s1, 0.0, 1.0, 1.0),
            (ix1, iy1, z_front, -c1, -s1, 0.0, 0.0, 1.0),
        ])
    return np.array(verts, dtype=np.float32)


def _cartridge_pts_2d(shape: str) -> tuple[float, float, list[tuple[float, float]]]:
    tw = 256.0
    th = 266.0 if shape in {"3ds_tab", "nds"} else 320.0
    if shape == "3ds_tab":
        pts = [
            (16.0, 12.0), (240.0, 12.0), (240.0, 62.0), (224.0, 70.0),
            (224.0, th - 22.0), (210.0, th - 10.0), (30.0, th - 10.0), (16.0, th - 22.0),
        ]
    elif shape == "gb":
        pts = [
            (16.0, 16.0), (204.0, 16.0), (204.0, 48.0), (240.0, 48.0),
            (240.0, th - 16.0), (16.0, th - 16.0),
        ]
    else:
        pts = [
            (20.0, 12.0), (236.0, 12.0), (242.0, 18.0), (242.0, th - 18.0),
            (236.0, th - 12.0), (20.0, th - 12.0), (14.0, th - 18.0), (14.0, 18.0),
        ]
    return tw, th, pts


def _build_cartridge_cap_mesh(
    w: float, h: float, z: float, shape: str, facing: float = 1.0
) -> np.ndarray:
    """Build a watertight polygon cap mesh matching the exact cartridge silhouette."""
    tw, th, pts_2d = _cartridge_pts_2d(shape)
    nz = 1.0 if facing >= 0.0 else -1.0
    pts = [(((px / tw) - 0.5) * w, (0.5 - (py / th)) * h, px / tw, py / th) for px, py in pts_2d]
    verts: list[tuple[float, ...]] = []
    n = len(pts)
    for i in range(n):
        x0, y0, u0, v0 = pts[i]
        x1, y1, u1, v1 = pts[(i + 1) % n]
        if nz > 0.0:
            # pts_2d is clockwise in Y-down (CCW? No: Y-down CW becomes Y-up CCW? Let's check!)
            # (16,12)->(240,12) is +x; (240,12)->(240,62) is -y in Y-up => CW in Y-up!
            # So (0,0) -> p1 -> p0 is CCW (+z normal)!
            verts.extend([
                (0.0, 0.0, z, 0.0, 0.0, nz, 0.5, 0.5),
                (x1, y1, z, 0.0, 0.0, nz, u1, v1),
                (x0, y0, z, 0.0, 0.0, nz, u0, v0),
            ])
        else:
            verts.extend([
                (0.0, 0.0, z, 0.0, 0.0, nz, 0.5, 0.5),
                (x0, y0, z, 0.0, 0.0, nz, u0, v0),
                (x1, y1, z, 0.0, 0.0, nz, u1, v1),
            ])
    return np.array(verts, dtype=np.float32)


def _build_cartridge_side_walls(
    w: float, h: float, z_front: float, z_back: float, shape: str
) -> np.ndarray:
    """Extrude solid 3D plastic side walls matching the cartridge silhouette."""
    tw, th, pts_2d = _cartridge_pts_2d(shape)
    pts = [(((px / tw) - 0.5) * w, (0.5 - (py / th)) * h) for px, py in pts_2d]
    verts: list[tuple[float, ...]] = []
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        ln = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / ln, dx / ln
        verts.extend([
            (x0, y0, z_back, nx, ny, 0.0, 0.0, 0.0),
            (x0, y0, z_front, nx, ny, 0.0, 1.0, 0.0),
            (x1, y1, z_front, nx, ny, 0.0, 1.0, 1.0),
            (x0, y0, z_back, nx, ny, 0.0, 0.0, 0.0),
            (x1, y1, z_front, nx, ny, 0.0, 1.0, 1.0),
            (x1, y1, z_back, nx, ny, 0.0, 0.0, 1.0),
        ])
    return np.array(verts, dtype=np.float32)


class Case3DRenderer:
    """Offscreen MSAA OpenGL renderer for closed, beveled 3D game cases."""

    def __init__(self) -> None:
        self._available: Optional[bool] = None
        self._ctx: Optional[QOpenGLContext] = None
        self._surf: Optional[QOffscreenSurface] = None
        self._prog: Optional[QOpenGLShaderProgram] = None
        self._fbo_cache: dict[tuple[int, int], QOpenGLFramebufferObject] = {}

    def _ensure_gl(self) -> bool:
        if self._available is not None:
            return self._available
        if os.environ.get("QT_QPA_PLATFORM", "").lower() == "offscreen":
            self._available = False
            return False
        try:
            fmt = QSurfaceFormat()
            fmt.setSamples(4)
            fmt.setDepthBufferSize(24)
            fmt.setAlphaBufferSize(8)
            ctx = QOpenGLContext()
            ctx.setFormat(fmt)
            if not ctx.create():
                self._available = False
                return False
            surf = QOffscreenSurface()
            surf.setFormat(ctx.format())
            surf.create()
            if not surf.isValid() or not ctx.makeCurrent(surf):
                self._available = False
                return False
            prog = QOpenGLShaderProgram()
            if (
                not prog.addShaderFromSourceCode(QOpenGLShader.Vertex, _VERT_SRC)
                or not prog.addShaderFromSourceCode(QOpenGLShader.Fragment, _FRAG_SRC)
                or not prog.link()
            ):
                ctx.doneCurrent()
                self._available = False
                return False
            ctx.doneCurrent()
            self._ctx = ctx
            self._surf = surf
            self._prog = prog
            self._available = True
        except Exception:  # noqa: BLE001
            self._available = False
        return self._available

    def _draw_part(
        self,
        gl,
        verts: np.ndarray,
        img: QImage,
        mvp: np.ndarray,
        normal_mat: np.ndarray,
    ) -> None:
        if len(verts) == 0 or img.isNull() or self._prog is None:
            return
        self._prog.setUniformValue("uMVP", QMatrix4x4(*mvp.flatten().tolist()))
        self._prog.setUniformValue("uNormalMat", QMatrix3x3(normal_mat.flatten().tolist()))
        tex: Optional[QOpenGLTexture] = None
        vbo: Optional[QOpenGLBuffer] = None
        pos_loc = self._prog.attributeLocation("aPos")
        norm_loc = self._prog.attributeLocation("aNormal")
        tex_loc = self._prog.attributeLocation("aTex")
        try:
            tex = QOpenGLTexture(img, QOpenGLTexture.DontGenerateMipMaps)
            tex.setMinificationFilter(QOpenGLTexture.Linear)
            tex.setMagnificationFilter(QOpenGLTexture.Linear)
            tex.setWrapMode(QOpenGLTexture.ClampToEdge)
            tex.bind(0)

            vbo = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
            if not vbo.create() or not vbo.bind():
                return
            vbo.allocate(verts.tobytes(), verts.nbytes)

            stride = 8 * 4
            self._prog.enableAttributeArray(pos_loc)
            self._prog.enableAttributeArray(norm_loc)
            self._prog.enableAttributeArray(tex_loc)
            self._prog.setAttributeBuffer(pos_loc, 0x1406, 0, 3, stride)
            self._prog.setAttributeBuffer(norm_loc, 0x1406, 3 * 4, 3, stride)
            self._prog.setAttributeBuffer(tex_loc, 0x1406, 6 * 4, 2, stride)

            gl.glDrawArrays(0x0004, 0, int(verts.shape[0]))
        finally:
            self._prog.disableAttributeArray(pos_loc)
            self._prog.disableAttributeArray(norm_loc)
            self._prog.disableAttributeArray(tex_loc)
            if vbo is not None:
                vbo.release()
                vbo.destroy()
            if tex is not None:
                tex.destroy()

    def render_case(
        self,
        profile: CaseProfile,
        front_pix: QPixmap,
        back_pix: QPixmap,
        target_w: float,
        target_h: float,
        out_w: int,
        out_h: int,
        dpr: float,
        rx: float,
        ry: float,
        light_dir: tuple[float, float, float] = (0.45, 0.72, 0.90),
        rim_color: Optional[QColor] = None,
        open_angle: float = 0.0,
        game_title: str = "",
        cover_pix: Optional[QPixmap] = None,
        media_pull: float = 0.0,
        media_rx: float = 0.0,
        media_ry: float = 0.0,
        media_spin: float = 0.0,
        open_max_deg: float = 174.0,
    ) -> Optional[QPixmap]:
        if not self._ensure_gl() or self._ctx is None or self._surf is None or self._prog is None:
            return None
        if front_pix is None or front_pix.isNull() or back_pix is None or back_pix.isNull():
            return None
        if not self._ctx.makeCurrent(self._surf):
            return None
        fbo: Optional[QOpenGLFramebufferObject] = None
        try:
            pw = max(64, int(round(out_w * dpr)))
            ph = max(64, int(round(out_h * dpr)))
            fbo = self._fbo_cache.get((pw, ph))
            if fbo is None or not fbo.isValid():
                fbo_fmt = QOpenGLFramebufferObjectFormat()
                fbo_fmt.setAttachment(QOpenGLFramebufferObject.CombinedDepthStencil)
                fbo_fmt.setSamples(4)
                fbo = QOpenGLFramebufferObject(pw, ph, fbo_fmt)
                if not fbo.isValid():
                    return None
                if len(self._fbo_cache) >= 8:
                    oldest_key = next(iter(self._fbo_cache))
                    old_fbo = self._fbo_cache.pop(oldest_key)
                    old_fbo.release()
                self._fbo_cache[(pw, ph)] = fbo

            fbo.bind()
            gl = self._ctx.functions()
            gl.glViewport(0, 0, pw, ph)
            gl.glEnable(0x0B71)  # GL_DEPTH_TEST
            gl.glEnable(0x0BE2)  # GL_BLEND
            gl.glBlendFunc(0x0302, 0x0303)  # GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA
            gl.glClearColor(0.0, 0.0, 0.0, 0.0)
            gl.glClear(0x4000 | 0x0100)

            uv, top_cap, bottom_cap, spine_img, right_img = _template_3d_meta(
                profile.key, profile.shell_color
            )
            front_img = front_pix.toImage().convertToFormat(QImage.Format_RGBA8888)
            back_img = back_pix.toImage().convertToFormat(QImage.Format_RGBA8888)
            raw_cover_img = (
                cover_pix.toImage().convertToFormat(QImage.Format_RGBA8888)
                if cover_pix is not None and not cover_pix.isNull()
                else front_img
            )
            if spine_img is None:
                spine_img = _procedural_spine_image(profile)
            if right_img is None:
                right_img = _procedural_right_image(top_cap)

            aspect_box = max(0.25, float(target_w) / max(1.0, float(target_h)))
            box_h = 1.0
            box_w = box_h * aspect_box
            box_d = 0.115 * max(0.65, min(1.25, profile.depth_scale))
            corner_r = (
                0.008
                if profile.shell_kind in {"cardboard", "jewel_clear"} or profile.radius <= 3.5
                else 0.032
            )
            open_t = max(0.0, min(1.0, float(open_angle)))
            pull_t = max(0.0, min(1.0, float(media_pull))) if open_t > 0.005 else 0.0

            fov_deg = 26.0
            proj = _mat4_perspective(fov_deg, pw / max(1, ph), 0.1, 30.0)
            # Match front face height 1:1 with target_h inside out_h so case sits flush on the shelf floor
            view_h = box_h * (float(out_h) / max(1.0, float(target_h)))
            cam_z = (view_h * 0.5) / math.tan(math.radians(fov_deg * 0.5)) + box_d * 0.5

            spine_shift_x = (
                box_w * (0.34 if open_max_deg < 140.0 else 0.50) * open_t
                if (open_t > 0.005 and profile.shell_kind != "cardboard")
                else 0.0
            )
            if open_t > 0.005:
                cam_z *= 1.0 + 0.14 * pull_t

            box_tilt_x = rx + (14.0 * open_t if profile.shell_kind == "cardboard" else 0.0)
            model = (
                _mat4_translate(-0.14 * pull_t, 0.0, -cam_z - 0.18 * pull_t)
                @ _mat4_rotate_x(box_tilt_x)
                @ _mat4_rotate_y(ry)
                @ _mat4_translate(spine_shift_x, 0.0, 0.0)
            )

            shininess, spec_strength, fresnel_strength = material_params(profile.shell_kind)
            lx, ly, lz = light_dir
            norm_l = math.sqrt(lx * lx + ly * ly + lz * lz) or 1.0
            rim = rim_color if rim_color is not None else QColor("#C9A45F")
            self._prog.bind()
            self._prog.setUniformValue(self._prog.uniformLocation("uTex"), 0)
            self._prog.setUniformValue(self._prog.uniformLocation("uShininess"), shininess)
            self._prog.setUniformValue(self._prog.uniformLocation("uSpecStrength"), spec_strength)
            self._prog.setUniformValue(self._prog.uniformLocation("uFresnelStrength"), fresnel_strength)
            self._prog.setUniformValue(self._prog.uniformLocation("uMetallic"), material_metallic(profile.shell_kind))
            self._prog.setUniformValue(self._prog.uniformLocation("uIridescence"), 0.0)
            self._prog.setUniformValue(
                "uLightDir", float(lx / norm_l), float(ly / norm_l), float(lz / norm_l)
            )
            self._prog.setUniformValue(
                "uRimColor", float(rim.redF()), float(rim.greenF()), float(rim.blueF())
            )

            textures = {
                "front": front_img,
                "back": back_img,
                "spine": spine_img,
                "right": right_img,
                "top_cap": top_cap,
                "bottom_cap": bottom_cap,
            }

            if open_t <= 0.005:
                mesh = _build_rounded_case_mesh(
                    box_w, box_h, box_d, corner_radius=corner_r, bevel=0.006, front_uv=uv, back_uv=uv
                )
                mvp = proj @ model
                normal_mat = model[:3, :3]
                for face_name, verts in mesh.items():
                    self._draw_part(gl, verts, textures[face_name], mvp, normal_mat)
            elif profile.shell_kind == "cardboard":
                mesh = _build_rounded_case_mesh(
                    box_w, box_h, box_d, corner_radius=corner_r, bevel=0.006, front_uv=uv, back_uv=uv
                )
                mvp = proj @ model
                normal_mat = model[:3, :3]
                for face_name in ("front", "back", "spine", "right", "bottom_cap"):
                    self._draw_part(gl, mesh[face_name], textures[face_name], mvp, normal_mat)

                # Kraft cardboard interior cavity at the open top (recessed so emerging cart does not clip)
                dark_card = _solid_rgba_image("#8c6d4a")
                cavity_m = model @ _mat4_translate(0.0, box_h * 0.42, 0.0) @ _mat4_rotate_x(-90.0)
                self._draw_part(
                    gl,
                    _build_flat_quad(box_w * 0.92, box_d * 0.86, 0.0, facing=1.0),
                    dark_card,
                    proj @ cavity_m,
                    cavity_m[:3, :3],
                )

                # Cartridge rises UP out of the top opening first, then moves forward to the camera
                cart_img = build_cartridge_image(raw_cover_img, profile, game_title)
                rest_y = box_h * 0.16 + 0.12 * open_t
                cw_layout, ch_layout, _ = cartridge_box_layout(profile.key, box_w, box_h)
                target_cb_scale = max(1.35, min(1.05 / max(0.05, cw_layout), 0.78 / max(0.05, ch_layout)))
                c_scale = 1.0 + (target_cb_scale - 1.0) * pull_t
                c_depth = media_depth_for_profile(profile.key) * (1.0 + 0.35 * pull_t)
                c_zf, c_zb = c_depth * 0.5, -c_depth * 0.5
                c_shape, c_hex = cartridge_shape_info(profile.key)
                rise_arc = math.sin(min(1.0, pull_t) * math.pi * 0.72) * (box_h * 0.58)
                fwd_t = max(0.0, (pull_t - 0.30) / 0.70)
                cart_m = (
                    _mat4_translate(
                        0.0,
                        rise_arc * (1.0 - fwd_t),
                        -cam_z + 0.44 * fwd_t,
                    )
                    @ _mat4_rotate_x((box_tilt_x - 8.0 * open_t) * (1.0 - pull_t) + media_rx * pull_t)
                    @ _mat4_rotate_y(ry * (1.0 - pull_t) + media_ry * pull_t)
                    @ _mat4_translate(0.0, rest_y * (1.0 - pull_t), 0.01 * (1.0 - pull_t))
                )
                cart_mvp = proj @ cart_m
                cart_nmat = cart_m[:3, :3]
                cw_cb, ch_cb = cw_layout * c_scale, ch_layout * c_scale
                self._draw_part(gl, _build_cartridge_cap_mesh(cw_cb, ch_cb, c_zf, c_shape, facing=1.0), cart_img, cart_mvp, cart_nmat)
                self._draw_part(gl, _build_cartridge_side_walls(cw_cb, ch_cb, c_zf, c_zb, c_shape), _solid_rgba_image(c_hex), cart_mvp, cart_nmat)
                if pull_t > 0.05:
                    cart_back_img = build_cartridge_back_image(profile)
                    self._draw_part(gl, _build_cartridge_cap_mesh(cw_cb, ch_cb, c_zb, c_shape, facing=-1.0), cart_back_img, cart_mvp, cart_nmat)

                # Hinged top flap rotating around (0, +hh, -hd)
                flap_deg = -110.0 * open_t
                flap_m = (
                    model
                    @ _mat4_translate(0.0, box_h * 0.5, -box_d * 0.5)
                    @ _mat4_rotate_x(flap_deg)
                    @ _mat4_translate(0.0, 0.0, box_d * 0.5)
                )
                self._draw_part(
                    gl,
                    _build_simple_box(box_w, 0.012, box_d),
                    top_cap,
                    proj @ flap_m,
                    flap_m[:3, :3],
                )
            else:
                # Plastic / Jewel / Template side-hinged case sectioned cleanly in half (50% tray / 50% lid)
                half_d = box_d * 0.5
                tray_d = half_d
                tray_z = -half_d * 0.5
                tray_mesh = _build_rounded_case_mesh(
                    box_w, box_h, tray_d, corner_radius=corner_r, bevel=0.004,
                    front_uv=(0.0, 0.0, 1.0, 1.0), back_uv=uv,
                )
                tray_m = model @ _mat4_translate(0.0, 0.0, tray_z)
                tray_mvp = proj @ tray_m
                tray_nmat = tray_m[:3, :3]
                tray_img = _procedural_tray_image(profile, box_w, box_h)
                sw, sh = spine_img.width(), spine_img.height()
                rw, rh = right_img.width(), right_img.height()
                tray_spine = spine_img.copy(0, 0, max(1, sw // 2), sh)
                lid_spine = spine_img.copy(sw // 2, 0, max(1, sw - sw // 2), sh)
                lid_right = right_img.copy(0, 0, max(1, rw // 2), rh)
                tray_right = right_img.copy(rw // 2, 0, max(1, rw - rw // 2), rh)
                tray_tex = {**textures, "front": tray_img, "spine": tray_spine, "right": tray_right}
                for face_name, verts in tray_mesh.items():
                    self._draw_part(gl, verts, tray_tex[face_name], tray_mvp, tray_nmat)

                # Physical media inside the right tray or extracted forward for 360 inspection
                media_kind = media_kind_for_profile(profile.key)
                lid_d = half_d
                is_umd = media_kind == "umd"
                is_mini = (profile.key or "").strip().lower() == "gamecube"
                if media_kind == "cartridge":
                    cw_3d, ch_3d, y_off_3d = cartridge_box_layout(profile.key, box_w, box_h)
                    target_scale = max(1.35, min(1.05 / max(0.05, cw_3d), 0.78 / max(0.05, ch_3d)))
                else:
                    base_r = min(box_w, box_h) * (0.24 if is_umd else (0.27 if is_mini else 0.39))
                    target_scale = (min(box_w, box_h) * 0.39 * 1.35) / max(0.05, base_r)
                m_scale = 1.0 + (target_scale - 1.0) * pull_t
                raw_depth = media_depth_for_profile(profile.key) * (1.0 + 0.35 * pull_t)
                tray_front = tray_z + tray_d * 0.5
                tray_back = tray_z - tray_d * 0.5
                if media_kind == "cartridge":
                    # Recess thick retro carts into the tray and cap protrusion at low open_t to prevent lid clipping
                    max_front = tray_front + lid_d * min(1.0, open_t * 1.8)
                    in_tray_depth = min(raw_depth, max(0.010, max_front - (tray_back + 0.004)))
                    m_depth = in_tray_depth * (1.0 - pull_t) + raw_depth * pull_t
                    rest_z = min(
                        tray_front + in_tray_depth * 0.5 + 0.004,
                        max_front - in_tray_depth * 0.5,
                    )
                else:
                    m_depth = raw_depth
                    rest_z = tray_front + m_depth * 0.5 + 0.004
                m_zf, m_zb = m_depth * 0.5, -m_depth * 0.5
                if media_kind == "cartridge":
                    cw_3d, ch_3d, y_off_3d = cartridge_box_layout(profile.key, box_w, box_h)
                    c_shape, c_hex = cartridge_shape_info(profile.key)
                    cart_m = (
                        _mat4_translate(
                            0.0,
                            0.0,
                            -cam_z + 0.44 * pull_t,
                        )
                        @ _mat4_rotate_x(rx * (1.0 - pull_t) + media_rx * pull_t)
                        @ _mat4_rotate_y(ry * (1.0 - pull_t) + media_ry * pull_t)
                        @ _mat4_translate(
                            spine_shift_x * (1.0 - pull_t),
                            y_off_3d * (1.0 - pull_t),
                            rest_z * (1.0 - pull_t),
                        )
                    )
                    cart_mvp = proj @ cart_m
                    cart_nmat = cart_m[:3, :3]
                    cw_s, ch_s = cw_3d * m_scale, ch_3d * m_scale
                    cart_img = build_cartridge_image(raw_cover_img, profile, game_title)
                    self._draw_part(gl, _build_cartridge_cap_mesh(cw_s, ch_s, m_zf, c_shape, facing=1.0), cart_img, cart_mvp, cart_nmat)
                    self._draw_part(gl, _build_cartridge_side_walls(cw_s, ch_s, m_zf, m_zb, c_shape), _solid_rgba_image(c_hex), cart_mvp, cart_nmat)
                    if pull_t > 0.05:
                        cart_back_img = build_cartridge_back_image(profile)
                        self._draw_part(gl, _build_cartridge_cap_mesh(cw_s, ch_s, m_zb, c_shape, facing=-1.0), cart_back_img, cart_mvp, cart_nmat)
                else:
                    media_m = (
                        _mat4_translate(
                            0.0,
                            0.0,
                            -cam_z + 0.44 * pull_t,
                        )
                        @ _mat4_rotate_x(rx * (1.0 - pull_t) + media_rx * pull_t)
                        @ _mat4_rotate_y(ry * (1.0 - pull_t) + media_ry * pull_t)
                        @ _mat4_translate(
                            spine_shift_x * (1.0 - pull_t),
                            0.0,
                            rest_z * (1.0 - pull_t),
                        )
                        @ _mat4_rotate_z(media_spin)
                    )
                    media_mvp = proj @ media_m
                    media_nmat = media_m[:3, :3]
                    disc_r = min(box_w, box_h) * (0.24 if is_umd else (0.27 if is_mini else 0.39)) * m_scale
                    hole_r = disc_r * 0.16
                    disc_zf = m_zf - 0.002 if is_umd else m_zf
                    disc_zb = m_zb + 0.002 if is_umd else m_zb
                    disc_img = build_disc_image(raw_cover_img, profile, game_title)
                    self._prog.setUniformValue(self._prog.uniformLocation("uIridescence"), 0.16)
                    self._draw_part(
                        gl,
                        _build_disc_mesh(disc_r, hole_r, disc_zf, facing=1.0),
                        disc_img,
                        media_mvp,
                        media_nmat,
                    )
                    edge_hex = "#0b0d12" if (profile.key or "").strip().lower() == "ps1" else "#cbd5e1"
                    self._draw_part(
                        gl,
                        _build_disc_edge_mesh(disc_r, hole_r, disc_zf, disc_zb),
                        _solid_rgba_image(edge_hex),
                        media_mvp,
                        media_nmat,
                    )
                    if pull_t > 0.05:
                        disc_back_img = build_disc_back_image(profile)
                        self._prog.setUniformValue(self._prog.uniformLocation("uIridescence"), 0.55)
                        self._draw_part(
                            gl,
                            _build_disc_mesh(disc_r, hole_r, disc_zb, facing=-1.0),
                            disc_back_img,
                            media_mvp,
                            media_nmat,
                        )
                    self._prog.setUniformValue(self._prog.uniformLocation("uIridescence"), 0.0)
                    if is_umd:
                        umd_shell = _solid_rgba_image("#e2e8f0", alpha=165)
                        gl.glDepthMask(False)
                        self._draw_part(
                            gl,
                            _build_simple_box(box_w * 0.54 * m_scale, box_w * 0.54 * m_scale, m_depth),
                            umd_shell,
                            media_mvp,
                            media_nmat,
                        )
                        gl.glDepthMask(True)
                    # Raised center spindle hub anchored to the tray (stays in tray when disc lifts)
                    self._draw_part(
                        gl,
                        _build_disc_mesh(hole_r * 0.95, 0.004, tray_d * 0.5 + 0.004, segments=24),
                        _solid_rgba_image("#1e293b"),
                        tray_mvp,
                        tray_nmat,
                    )

                # Continuous living-hinge bridge at spine using solid interior plastic color (not exterior spine!)
                shell_col = QColor(profile.shell_color)
                interior_col = shell_col.darker(230) if shell_col.lightness() > 80 else QColor("#161a23")
                hinge_r = max(0.006, half_d * 0.40)
                hinge_m = model @ _mat4_translate(-box_w * 0.5 + hinge_r * 0.35, 0.0, 0.0)
                self._draw_part(
                    gl,
                    _build_hinge_cylinder(max(0.1, box_h - corner_r * 0.85), hinge_r),
                    _solid_rgba_image(interior_col.name()),
                    proj @ hinge_m,
                    hinge_m[:3, :3],
                )

                # Hinged front lid (half-thickness) opening around spine (-box_w * 0.5, 0, 0)
                lid_deg = -float(open_max_deg) * open_t
                lid_z = half_d * 0.5
                lid_mesh = _build_rounded_case_mesh(
                    box_w, box_h, lid_d, corner_radius=corner_r, bevel=0.004,
                    front_uv=uv, back_uv=(0.0, 0.0, 1.0, 1.0),
                )
                lid_pivot = (
                    model
                    @ _mat4_translate(-box_w * 0.5, 0.0, 0.0)
                    @ _mat4_rotate_y(lid_deg)
                    @ _mat4_translate(box_w * 0.5, 0.0, lid_z)
                )
                lid_mvp = proj @ lid_pivot
                lid_nmat = lid_pivot[:3, :3]
                interior_img = _procedural_interior_art(raw_cover_img, profile, game_title)
                lid_tex = {**textures, "back": interior_img, "spine": lid_spine, "right": lid_right}
                for face_name, verts in lid_mesh.items():
                    self._draw_part(gl, verts, lid_tex[face_name], lid_mvp, lid_nmat)

                # 3D printed manual / booklet tucked under the inner-left clips (leave room for PS2/GC memory card slot)
                manual_img = build_manual_cover_image(raw_cover_img, profile, game_title)
                has_mc_slot = (profile.key or "").strip().lower() in {"ps2", "gamecube"}
                manual_w = box_w * 0.76
                manual_h = box_h * (0.64 if has_mc_slot else 0.80)
                manual_y = -box_h * 0.11 if has_mc_slot else 0.0
                manual_d = 0.008
                manual_m = lid_pivot @ _mat4_translate(-box_w * 0.02, manual_y, -lid_d * 0.5 - manual_d * 0.5 - 0.002)
                self._draw_part(
                    gl,
                    _build_simple_box(manual_w * 0.94, manual_h * 0.94, manual_d * 0.75),
                    _solid_rgba_image("#d8dee9"),
                    proj @ manual_m,
                    manual_m[:3, :3],
                )
                self._draw_part(
                    gl,
                    _build_flat_quad(manual_w, manual_h, -manual_d * 0.5 - 0.0025, facing=-1.0),
                    manual_img,
                    proj @ manual_m,
                    manual_m[:3, :3],
                )

                # Two 3D manual clips anchored to the inner lid plastic gripping the manual's outer edge
                clip_col = interior_col.darker(140)
                clip_img = _solid_rgba_image(clip_col.name())
                clip_d = manual_d + 0.007
                clip_verts = _build_simple_box(box_w * 0.08, box_h * 0.032, clip_d)
                for cy in (manual_y + manual_h * 0.34, manual_y - manual_h * 0.34):
                    clip_m = lid_pivot @ _mat4_translate(box_w * 0.36, cy, -lid_d * 0.5 - clip_d * 0.5)
                    self._draw_part(gl, clip_verts, clip_img, proj @ clip_m, clip_m[:3, :3])

            self._prog.release()
            fbo.release()
            result_img = fbo.toImage()
            result_pix = QPixmap.fromImage(result_img)
            result_pix.setDevicePixelRatio(dpr)
            return result_pix
        finally:
            if fbo is not None:
                fbo.release()
            self._ctx.doneCurrent()


_RENDERER: Optional[Case3DRenderer] = None


def get_case_3d_renderer() -> Case3DRenderer:
    global _RENDERER
    if _RENDERER is None:
        _RENDERER = Case3DRenderer()
    return _RENDERER
