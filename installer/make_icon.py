"""Generate multi-resolution assets/WarrantyChecker.ico using stdlib only."""

from __future__ import annotations

import math
from pathlib import Path
import struct
import zlib


def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def _encode_png_rgba(size: int, pixels: bytearray) -> bytes:
    raw = bytearray()
    stride = size * 4
    for y in range(size):
        raw.append(0)
        raw.extend(pixels[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )


def _encode_bmp_ico_image(size: int, rgba_pixels: bytearray) -> bytes:
    """Encode uncompressed 32bpp BI_RGB DIB + 1bpp AND mask for Vista/XP ICO."""
    header = struct.pack(
        "<IiiHHIIiiII",
        40,              # biSize
        size,            # biWidth
        size * 2,        # biHeight (XOR + AND)
        1,               # biPlanes
        32,              # biBitCount
        0,               # biCompression = BI_RGB
        size * size * 4, # biSizeImage
        0,
        0,
        0,
        0,
    )
    xor_rows = bytearray()
    and_rows = bytearray()
    and_stride = ((size + 31) // 32) * 4

    # ICO DIB rows are stored bottom-up.
    for y in range(size - 1, -1, -1):
        and_row = bytearray(and_stride)
        for x in range(size):
            idx = (y * size + x) * 4
            r, g, b, a = (
                rgba_pixels[idx],
                rgba_pixels[idx + 1],
                rgba_pixels[idx + 2],
                rgba_pixels[idx + 3],
            )
            xor_rows.extend((b, g, r, a))
            if a < 128:
                and_row[x // 8] |= 1 << (7 - (x % 8))
        and_rows.extend(and_row)

    return header + bytes(xor_rows) + bytes(and_rows)


def _dist_to_segment(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    denom = dx * dx + dy * dy
    if denom == 0.0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / denom))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _render_shield_icon(size: int) -> bytearray:
    """Render an anti-aliased warranty shield with crisp white checkmark."""
    pixels = bytearray(size * size * 4)
    samples = 4
    inv_samples = 1.0 / (samples * samples)
    aa_px = 1.25 / size

    for y in range(size):
        for x in range(size):
            acc_r = acc_g = acc_b = acc_a = 0.0
            for sy in range(samples):
                for sx in range(samples):
                    u = (x + (sx + 0.5) / samples) / size
                    v = (y + (sy + 0.5) / samples) / size

                    # Rounded badge bounds with slight shield taper at bottom
                    cx = u - 0.5
                    # Shield width narrows smoothly below v=0.52
                    taper = max(0.0, (v - 0.50) / 0.44)
                    half_w = 0.42 - 0.22 * (taper ** 1.7)
                    # Top arch
                    top_y = 0.08 + 0.07 * (abs(cx) / 0.42) ** 2
                    bot_y = 0.93 - 0.06 * (abs(cx) / max(half_w, 0.08))

                    dx = abs(cx) - half_w
                    dy_top = top_y - v
                    dy_bot = v - bot_y
                    signed_dist = max(dx, dy_top, dy_bot)

                    # Rounded corner smoothing
                    cov = max(0.0, min(1.0, 0.5 - signed_dist / aa_px))
                    if cov <= 0.0:
                        continue

                    # Deep navy-to-teal gradient background
                    t_grad = max(0.0, min(1.0, (v - 0.08) / 0.85))
                    r = 15.0 + (13.0 - 15.0) * t_grad
                    g = 76.0 + (148.0 - 76.0) * t_grad
                    b = 129.0 + (136.0 - 129.0) * t_grad

                    # Subtle lighter inner rim highlight
                    rim_dist = abs(signed_dist + 0.035)
                    if rim_dist < 0.015:
                        rim_mix = (1.0 - rim_dist / 0.015) * 0.35
                        r = r * (1.0 - rim_mix) + 186.0 * rim_mix
                        g = g * (1.0 - rim_mix) + 230.0 * rim_mix
                        b = b * (1.0 - rim_mix) + 253.0 * rim_mix

                    # White checkmark strokes: (0.28,0.52)->(0.44,0.68)->(0.73,0.34)
                    d1 = _dist_to_segment(u, v, 0.28, 0.52, 0.44, 0.68)
                    d2 = _dist_to_segment(u, v, 0.44, 0.68, 0.73, 0.34)
                    d_chk = min(d1, d2) - 0.062
                    chk_cov = max(0.0, min(1.0, 0.5 - d_chk / aa_px))
                    if chk_cov > 0.0:
                        r = r * (1.0 - chk_cov) + 255.0 * chk_cov
                        g = g * (1.0 - chk_cov) + 255.0 * chk_cov
                        b = b * (1.0 - chk_cov) + 255.0 * chk_cov

                    acc_r += r * cov
                    acc_g += g * cov
                    acc_b += b * cov
                    acc_a += 255.0 * cov

            idx = (y * size + x) * 4
            a_avg = acc_a * inv_samples
            if a_avg > 0.5:
                pixels[idx] = max(0, min(255, int(round(acc_r / acc_a * 255.0))))
                pixels[idx + 1] = max(0, min(255, int(round(acc_g / acc_a * 255.0))))
                pixels[idx + 2] = max(0, min(255, int(round(acc_b / acc_a * 255.0))))
                pixels[idx + 3] = max(0, min(255, int(round(a_avg))))
    return pixels


def build_ico(output_path: Path) -> None:
    sizes = [16, 32, 48, 256]
    entries = []
    for sz in sizes:
        rgba = _render_shield_icon(sz)
        payload = _encode_png_rgba(sz, rgba) if sz == 256 else _encode_bmp_ico_image(sz, rgba)
        entries.append((sz, payload))

    header = struct.pack("<HHH", 0, 1, len(entries))
    dir_size = len(entries) * 16
    offset = len(header) + dir_size
    dir_bytes = bytearray()
    blob_bytes = bytearray()

    for sz, payload in entries:
        w = 0 if sz >= 256 else sz
        h = 0 if sz >= 256 else sz
        dir_bytes.extend(
            struct.pack(
                "<BBBBHHII",
                w,
                h,
                0,   # bColorCount
                0,   # bReserved
                1,   # wPlanes
                32,  # wBitCount
                len(payload),
                offset,
            )
        )
        blob_bytes.extend(payload)
        offset += len(payload)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_bytes(header + bytes(dir_bytes) + bytes(blob_bytes))


if __name__ == "__main__":
    target = Path(__file__).resolve().parent.parent / "assets" / "WarrantyChecker.ico"
    build_ico(target)
    print(f"Wrote {target} ({target.stat().st_size} bytes)")
