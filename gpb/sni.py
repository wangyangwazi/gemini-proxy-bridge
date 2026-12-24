from __future__ import annotations

from typing import Optional, Tuple


def extract_sni(data: bytes) -> Tuple[Optional[str], bool]:
    """Extract SNI hostname from a TLS ClientHello record.

    Returns (hostname, need_more_bytes).
    """
    if len(data) < 5:
        return None, True

    if data[0] != 0x16:  # TLS Handshake
        return None, False

    record_len = int.from_bytes(data[3:5], "big")
    if record_len == 0 or record_len > 16384:
        return None, False

    record_end = 5 + record_len
    if len(data) < record_end:
        return None, True

    pos = 5
    if pos + 4 > record_end or data[pos] != 0x01:  # ClientHello
        return None, False

    hs_len = int.from_bytes(data[pos + 1 : pos + 4], "big")
    pos += 4
    hs_end = min(record_end, pos + hs_len)

    # client_version (2) + random (32)
    pos += 34
    if pos + 1 > hs_end:
        return None, False

    # session_id
    pos += 1 + data[pos]
    if pos + 2 > hs_end:
        return None, False

    # cipher_suites
    pos += 2 + int.from_bytes(data[pos : pos + 2], "big")
    if pos + 1 > hs_end:
        return None, False

    # compression_methods
    pos += 1 + data[pos]
    if pos + 2 > hs_end:
        return None, False

    # extensions
    ext_len = int.from_bytes(data[pos : pos + 2], "big")
    pos += 2
    ext_end = min(hs_end, pos + ext_len)

    while pos + 4 <= ext_end:
        ext_type = int.from_bytes(data[pos : pos + 2], "big")
        length = int.from_bytes(data[pos + 2 : pos + 4], "big")
        pos += 4
        if pos + length > ext_end:
            return None, False

        if ext_type == 0x0000:  # server_name
            sni_pos = pos
            sni_end = pos + length
            if sni_pos + 2 > sni_end:
                return None, False
            list_len = int.from_bytes(data[sni_pos : sni_pos + 2], "big")
            sni_pos += 2
            list_end = min(sni_end, sni_pos + list_len)
            while sni_pos + 3 <= list_end:
                name_type = data[sni_pos]
                name_len = int.from_bytes(data[sni_pos + 1 : sni_pos + 3], "big")
                sni_pos += 3
                if sni_pos + name_len > list_end:
                    return None, False
                if name_type == 0x00:
                    try:
                        host = data[sni_pos : sni_pos + name_len].decode("ascii").strip().lower()
                    except UnicodeDecodeError:
                        return None, False
                    return (host or None), False
                sni_pos += name_len
            return None, False

        pos += length

    return None, False
