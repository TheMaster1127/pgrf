import re
import config

class MatcherError(Exception):
    pass

def parse_hex_string(hex_input: str) -> bytes:
    cleaned = hex_input.replace("0x", "").replace("0X", "").replace("\\x", "")
    for char in (" ", ",", "\t", "\n", "\r", ":"):
        cleaned = cleaned.replace(char, "")

    if not cleaned:
        raise MatcherError("Empty hex pattern provided. (Use --help for manual)")

    if len(cleaned) % 2 != 0:
        raise MatcherError(f"Hex sequence has an odd length ({len(cleaned)} chars). Each byte requires two hex digits.")

    invalid_chars = set(c for c in cleaned if c not in "0123456789abcdefABCDEF")
    if invalid_chars:
        bad = "".join(sorted(invalid_chars))
        raise MatcherError(f"Invalid hex token '{bad}'. Hex characters must strictly be 0-9 and A-F.")

    try:
        return bytes.fromhex(cleaned)
    except ValueError as e:
        raise MatcherError(f"Failed to parse hex: {e}")

def compile_pattern(pattern_str: str, is_hex: bool, is_regex: bool, case_sensitive: bool, dotall: bool = False):
    """Returns (mode, compiled_matcher, raw_bytes, overlap_size)."""
    if is_hex:
        raw_bytes = parse_hex_string(pattern_str)
        return "hex", raw_bytes, raw_bytes, len(raw_bytes)

    raw_bytes = pattern_str.encode('utf-8', errors='surrogateescape')

    if is_regex:
        flags = re.MULTILINE
        if dotall:
            flags |= re.DOTALL
        if not case_sensitive:
            flags |= re.IGNORECASE
        try:
            rx = re.compile(raw_bytes, flags)
            return "regex", rx, raw_bytes, 4096
        except re.error as e:
            raise MatcherError(f"Invalid regular expression: {e}")

    if case_sensitive:
        return "bytes", raw_bytes, raw_bytes, len(raw_bytes)

    # Case-insensitive literal match
    rx = re.compile(re.escape(raw_bytes), re.IGNORECASE)
    return "regex", rx, raw_bytes, len(raw_bytes)

def is_binary_buffer(buf: bytes) -> bool:
    probe = buf[:config.BINARY_PROBE_SIZE]
    return b'\x00' in probe
