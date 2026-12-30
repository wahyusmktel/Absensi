"""
Generator UUID versi 7 (RFC 9562) yang aman secara kriptografis (CSPRNG).
Menggabungkan Unix timestamp milidetik (48-bit) dengan 74-bit entropi acak dari os.urandom,
sehingga tahan terhadap serangan enumerasi ID sekaligus terurut (time-ordered) untuk indeks PostgreSQL.
"""

import os
import time
import uuid


def uuid7() -> uuid.UUID:
    """
    Menghasilkan UUIDv7 sesuai standar RFC 9562 menggunakan os.urandom (CSPRNG).
    """
    # 48-bit Unix timestamp dalam milidetik
    timestamp_ms = time.time_ns() // 1_000_000

    # 10 byte acak kriptografis (80 bit -> dipakai 74 bit untuk rand_a dan rand_b)
    rand_bytes = os.urandom(10)
    rand_a = int.from_bytes(rand_bytes[:2], "big") & 0x0FFF
    rand_b = int.from_bytes(rand_bytes[2:], "big") & 0x3FFFFFFFFFFFFFFF

    # Susun 128-bit integer sesuai RFC 9562:
    # [48-bit unix_ts_ms][4-bit ver=0111][12-bit rand_a][2-bit var=10][62-bit rand_b]
    value = (timestamp_ms & 0xFFFFFFFFFFFF) << 80
    value |= 0x7 << 76
    value |= rand_a << 64
    value |= 0x2 << 62
    value |= rand_b

    return uuid.UUID(int=value)
