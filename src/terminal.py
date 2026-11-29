import sys
import os
import re
import unicodedata
import config

ANSI_ESCAPE_RE = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')

def is_tty() -> bool:
    return sys.stdout.isatty()

def is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()

def get_terminal_width() -> int:
    try:
        return os.get_terminal_size().columns
    except OSError:
        return 80

def strip_ansi(text: str) -> str:
    return ANSI_ESCAPE_RE.sub('', text)

def visual_width(text: str) -> int:
    """Accounts for double-width East Asian chars and emojis."""
    w = 0
    for c in text:
        if unicodedata.east_asian_width(c) in ('W', 'F'):
            w += 2
        else:
            w += 1
    return w

def sanitize_terminal_text(text: str) -> str:
    """Replaces tabs with 4 spaces and strips dangerous terminal control chars (\x00-\x1f, \x7f)."""
    out = []
    for c in text:
        if c == '\t':
            out.append('    ')
        elif c < ' ' or c == '\x7f':
            out.append('.')
        else:
            out.append(c)
    return "".join(out)

def colorize(text: str, color_code: str, force_color: bool = False, no_color: bool = False) -> str:
    if no_color:
        return text
    if force_color or is_tty():
        return f"{color_code}{text}{config.RESET_COLOR}"
    return text

def truncate_line_with_match(line: str, match_start: int, match_end: int, max_cols: int) -> tuple[str, int, int]:
    """Centers long lines around the match window, accounting for wide Unicode columns."""
    if visual_width(line) <= max_cols:
        return line, match_start, match_end

    match_len = match_end - match_start
    match_vlen = visual_width(line[match_start:match_end])
    available_cols = max(6, max_cols - match_vlen - 4)
    half_cols = available_cols // 2

    # Expand left
    start_idx = match_start
    cols_left = 0
    while start_idx > 0 and cols_left < half_cols:
        start_idx -= 1
        cols_left += 2 if unicodedata.east_asian_width(line[start_idx]) in ('W', 'F') else 1

    # Expand right
    end_idx = match_end
    cols_right = 0
    while end_idx < len(line) and cols_right < half_cols:
        cols_right += 2 if unicodedata.east_asian_width(line[end_idx]) in ('W', 'F') else 1
        end_idx += 1

    prefix = "…" if start_idx > 0 else ""
    suffix = "…" if end_idx < len(line) else ""

    truncated = f"{prefix}{line[start_idx:end_idx]}{suffix}"
    new_match_start = (match_start - start_idx) + len(prefix)
    new_match_end = new_match_start + match_len

    return truncated, new_match_start, new_match_end

def format_text_match(path: str, line_no: int, line_text: str, match_start: int, match_end: int,
                      force_color: bool = False, no_color: bool = False, is_offset: bool = False,
                      quiet: bool = False) -> str:
    line_clean = line_text.rstrip("\r\n")
    tag = f"0x{line_no:x}" if is_offset else str(line_no)

    if quiet:
        return f"{path}:{tag}"

    if not is_tty() and not force_color:
        return f"{path}:{tag}:{line_clean}"

    # Sanitize before calculating offsets so tab expansion and control bytes stay aligned
    p_before = sanitize_terminal_text(line_clean[:match_start])
    p_match_raw = sanitize_terminal_text(line_clean[match_start:match_end])
    p_after = sanitize_terminal_text(line_clean[match_end:])

    full_expanded = p_before + p_match_raw + p_after
    new_m_start = len(p_before)
    new_m_end = new_m_start + len(p_match_raw)

    width = get_terminal_width()

    # If the file path itself consumes almost the entire terminal width, truncate path from the left
    display_path = path
    max_path_cols = max(20, width - len(tag) - 35)
    if len(display_path) > max_path_cols:
        display_path = "…" + display_path[-(max_path_cols - 1):]

    prefix_str = f"{display_path}:{tag}: "
    available_width = max(15, width - len(prefix_str) - 3)

    truncated, m_start, m_end = truncate_line_with_match(full_expanded, new_m_start, new_m_end, available_width)

    p1 = truncated[:m_start]
    p_match = colorize(truncated[m_start:m_end], config.MATCH_COLOR, force_color, no_color)
    p2 = truncated[m_end:]

    c_path = colorize(display_path, config.PATH_COLOR, force_color, no_color)
    c_tag = colorize(tag, config.LINE_COLOR, force_color, no_color)

    return f"{c_path}:{c_tag}: {p1}{p_match}{p2}"

def format_hex_match(path: str, offset: int, hex_repr: str, force_color: bool = False, no_color: bool = False, quiet: bool = False) -> str:
    if quiet:
        return f"{path}:0x{offset:x}"

    c_path = colorize(path, config.PATH_COLOR, force_color, no_color)
    c_off = colorize(f"0x{offset:08x}", config.LINE_COLOR, force_color, no_color)
    c_hex = colorize(hex_repr, config.MATCH_COLOR, force_color, no_color)

    if not is_tty() and not force_color:
        return f"{path}:0x{offset:x}:{hex_repr}"
    return f"{c_path}:{c_off}: {c_hex}"
