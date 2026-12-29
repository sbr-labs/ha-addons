"""Pure-Python QR Code (Version 1-10, Byte mode, ECC Level M) SVG renderer.

Zero external dependencies so the Home Assistant add-on can render crisp,
offline QR codes inside Ingress without third-party packages or CDNs.
"""

from __future__ import annotations

# Version 1..10 specs for Error Correction Level M:
# (total_codewords, ec_per_block, group1_blocks, group1_data, group2_blocks, group2_data, alignment_centers)
_VERSION_M = {
    1:  (26,  10, 1, 16, 0,  0, []),
    2:  (44,  16, 1, 28, 0,  0, [6, 18]),
    3:  (70,  26, 1, 44, 0,  0, [6, 22]),
    4:  (100, 18, 2, 32, 0,  0, [6, 26]),
    5:  (134, 24, 2, 43, 0,  0, [6, 30]),
    6:  (172, 16, 4, 27, 0,  0, [6, 34]),
    7:  (196, 18, 4, 31, 0,  0, [6, 22, 38]),
    8:  (242, 22, 2, 38, 2, 39, [6, 24, 42]),
    9:  (292, 22, 3, 36, 2, 37, [6, 26, 46]),
    10: (346, 26, 4, 43, 1, 44, [6, 28, 50]),
}

# Precomputed 15-bit format info strings for ECC Level M (00) and masks 0..7
# (BCH(15,5) + XOR 0x5412)
_FORMAT_M = [
    0x5412, 0x5125, 0x5E7C, 0x5B4B,
    0x45F9, 0x40CE, 0x4F97, 0x4AA0,
]

# Precomputed 18-bit version info strings for Versions 7..10
_VERSION_INFO = {
    7:  0x07C94,
    8:  0x085BC,
    9:  0x09A99,
    10: 0x0A4D3,
}

# GF(256) tables with primitive polynomial 0x11D
_GF_EXP = [0] * 512
_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    _GF_EXP[_i] = _x
    _GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    _GF_EXP[_i] = _GF_EXP[_i - 255]


def _gf_mul(a: int, b: int) -> int:
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree: int) -> list[int]:
    poly = [1]
    for i in range(degree):
        root = _GF_EXP[i]
        nxt = [0] * (len(poly) + 1)
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, root)
        poly = nxt
    return poly


def _rs_encode(data: list[int], ec_len: int) -> list[int]:
    gen = _rs_generator(ec_len)
    rem = list(data) + [0] * ec_len
    for i in range(len(data)):
        factor = rem[i]
        if factor != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], factor)
    return rem[len(data):]


def _choose_version(byte_len: int) -> int:
    for ver, spec in _VERSION_M.items():
        _, _, g1b, g1d, g2b, g2d, _ = spec
        data_cap = g1b * g1d + g2b * g2d
        count_bits = 8 if ver <= 9 else 16
        # 4 mode bits + count_bits + 8*byte_len bits
        if 4 + count_bits + 8 * byte_len <= data_cap * 8:
            return ver
    raise ValueError(f"QR payload too long ({byte_len} bytes, max 213)")


def _encode_data(payload: bytes, ver: int) -> list[int]:
    _, ec_len, g1b, g1d, g2b, g2d, _ = _VERSION_M[ver]
    data_cap = g1b * g1d + g2b * g2d
    bits: list[int] = []

    def push(val: int, width: int) -> None:
        for shift in range(width - 1, -1, -1):
            bits.append((val >> shift) & 1)

    push(0b0100, 4)  # Byte mode
    push(len(payload), 8 if ver <= 9 else 16)
    for b in payload:
        push(b, 8)

    # Terminator (up to 4 zero bits)
    rem = data_cap * 8 - len(bits)
    push(0, min(4, rem))
    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    codewords = []
    for i in range(0, len(bits), 8):
        byte = 0
        for j in range(8):
            byte = (byte << 1) | bits[i + j]
        codewords.append(byte)

    pad_bytes = (0xEC, 0x11)
    idx = 0
    while len(codewords) < data_cap:
        codewords.append(pad_bytes[idx & 1])
        idx += 1

    # Split into blocks and compute RS ECC
    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    pos = 0
    for _ in range(g1b):
        blk = codewords[pos:pos + g1d]
        pos += g1d
        blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_len))
    for _ in range(g2b):
        blk = codewords[pos:pos + g2d]
        pos += g2d
        blocks.append(blk)
        ec_blocks.append(_rs_encode(blk, ec_len))

    # Interleave data codewords, then EC codewords
    out: list[int] = []
    max_d = max(len(b) for b in blocks)
    for i in range(max_d):
        for b in blocks:
            if i < len(b):
                out.append(b[i])
    for i in range(ec_len):
        for eb in ec_blocks:
            out.append(eb[i])
    return out


def _mask_bit(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty(mat: list[list[int]]) -> int:
    n = len(mat)
    score = 0
    # Rule 1: runs of 5+ same color in rows and cols
    for r in range(n):
        run = 1
        for c in range(1, n):
            if mat[r][c] == mat[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(n):
        run = 1
        for r in range(1, n):
            if mat[r][c] == mat[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = mat[r][c]
            if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                score += 3
    # Rule 4: dark ratio balance
    dark = sum(sum(row) for row in mat)
    pct = abs(dark * 100 // (n * n) - 50) // 5
    score += pct * 10
    return score


def _place_format(mat: list[list[int]], mask: int) -> None:
    n = len(mat)
    fmt = _FORMAT_M[mask]
    # Bits 14 down to 0
    coords1 = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    coords2 = [
        (n - 1, 8), (n - 2, 8), (n - 3, 8), (n - 4, 8), (n - 5, 8), (n - 6, 8), (n - 7, 8),
        (8, n - 8), (8, n - 7), (8, n - 6), (8, n - 5), (8, n - 4), (8, n - 3), (8, n - 2), (8, n - 1),
    ]
    for i in range(15):
        bit = (fmt >> (14 - i)) & 1
        r1, c1 = coords1[i]
        r2, c2 = coords2[i]
        mat[r1][c1] = bit
        mat[r2][c2] = bit


def encode_matrix(text: str) -> list[list[int]]:
    payload = text.encode("utf-8")
    ver = _choose_version(len(payload))
    n = 17 + 4 * ver
    codewords = _encode_data(payload, ver)

    base = [[0] * n for _ in range(n)]
    reserved = [[False] * n for _ in range(n)]

    def set_fn(r: int, c: int, val: int) -> None:
        if 0 <= r < n and 0 <= c < n:
            base[r][c] = val
            reserved[r][c] = True

    # Finder patterns + separators
    for fr, fc in ((0, 0), (0, n - 7), (n - 7, 0)):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = fr + dr, fc + dc
                if 0 <= r < n and 0 <= c < n:
                    if 0 <= dr <= 6 and 0 <= dc <= 6:
                        dark = (
                            dr in (0, 6) or dc in (0, 6)
                            or (2 <= dr <= 4 and 2 <= dc <= 4)
                        )
                        set_fn(r, c, 1 if dark else 0)
                    else:
                        set_fn(r, c, 0)

    # Alignment patterns
    centers = _VERSION_M[ver][6]
    for ar in centers:
        for ac in centers:
            if reserved[ar][ac]:
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    dark = max(abs(dr), abs(dc)) in (0, 2)
                    set_fn(ar + dr, ac + dc, 1 if dark else 0)

    # Timing patterns
    for i in range(8, n - 8):
        if not reserved[6][i]:
            set_fn(6, i, 1 if i % 2 == 0 else 0)
        if not reserved[i][6]:
            set_fn(i, 6, 1 if i % 2 == 0 else 0)

    # Dark module + reserve format areas
    set_fn(n - 8, 8, 1)
    for i in range(9):
        if not reserved[8][i]:
            reserved[8][i] = True
        if not reserved[i][8]:
            reserved[i][8] = True
    for i in range(8):
        reserved[8][n - 1 - i] = True
        reserved[n - 1 - i][8] = True

    # Version info for v >= 7
    if ver in _VERSION_INFO:
        vinfo = _VERSION_INFO[ver]
        for i in range(18):
            bit = (vinfo >> i) & 1
            r = i // 3
            c = n - 11 + (i % 3)
            set_fn(r, c, bit)
            set_fn(c, r, bit)

    # Place data bits in upward/downward 2-column zigzag
    bit_stream: list[int] = []
    for cw in codewords:
        for shift in range(7, -1, -1):
            bit_stream.append((cw >> shift) & 1)

    bi = 0
    col = n - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(n - 1, -1, -1) if upward else range(n)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    base[r][c] = bit_stream[bi] if bi < len(bit_stream) else 0
                    bi += 1
        upward = not upward
        col -= 2

    # Try all 8 masks and pick lowest penalty
    best_mat = None
    best_score = 10**9
    for mask in range(8):
        cand = [row[:] for row in base]
        for r in range(n):
            for c in range(n):
                if not reserved[r][c] and _mask_bit(mask, r, c):
                    cand[r][c] ^= 1
        _place_format(cand, mask)
        sc = _penalty(cand)
        if sc < best_score:
            best_score = sc
            best_mat = cand

    return best_mat or base


def render_svg(text: str, quiet: int = 4, dark: str = "#000000", light: str = "#ffffff") -> str:
    mat = encode_matrix(text)
    n = len(mat)
    size = n + quiet * 2
    rects = []
    for r, row in enumerate(mat):
        c = 0
        while c < n:
            if row[c]:
                start = c
                while c < n and row[c]:
                    c += 1
                rects.append(f'M{start + quiet} {r + quiet}h{c - start}v1h-{c - start}z')
            else:
                c += 1
    path_d = "".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" '
        f'shape-rendering="crispEdges" role="img" aria-label="Pairing QR code">'
        f'<rect width="{size}" height="{size}" fill="{light}"/>'
        f'<path d="{path_d}" fill="{dark}"/>'
        f'</svg>'
    )
