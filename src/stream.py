import os
from src.matcher import is_binary_buffer
from src.heuristic import find_heuristic_matches
import config

def snap_utf8_bounds(buf: bytes, win_start: int, win_end: int, line_start: int, line_end: int, idx: int, match_end: int):
    """Prevents ±512 window slicing from cutting mid-UTF-8 codepoint at outer edges."""
    if win_start > line_start:
        for _ in range(3):
            if win_start < idx and (buf[win_start] & 0xC0) == 0x80:
                win_start += 1
            else:
                break

    if win_end < line_end:
        pos = win_end - 1
        cont = 0
        while pos >= match_end and cont < 3 and (buf[pos] & 0xC0) == 0x80:
            pos -= 1
            cont += 1
        if pos >= match_end:
            lead = buf[pos]
            if (lead & 0x80) != 0:
                expected = 2 if (lead & 0xE0) == 0xC0 else (3 if (lead & 0xF0) == 0xE0 else (4 if (lead & 0xF8) == 0xF0 else 1))
                if (win_end - pos) < expected:
                    win_end = pos

    return win_start, win_end

def build_text_window(buf: bytes, idx: int, m_len: int, line_start: int, line_end: int):
    win_start = max(line_start, idx - 512)
    win_end = min(line_end, idx + m_len + 512)
    win_start, win_end = snap_utf8_bounds(buf, win_start, win_end, line_start, line_end, idx, idx + m_len)

    prefix_ellipsis = "…" if win_start > line_start else ""
    suffix_ellipsis = "…" if win_end < line_end else ""

    prefix_text = buf[win_start:idx].decode('utf-8', errors='replace')
    match_text = buf[idx : idx + m_len].decode('utf-8', errors='replace')
    suffix_text = buf[idx + m_len : win_end].decode('utf-8', errors='replace')

    full_window = f"{prefix_ellipsis}{prefix_text}{match_text}{suffix_text}{suffix_ellipsis}"
    col_s = len(prefix_ellipsis) + len(prefix_text)
    col_e = col_s + len(match_text)

    return full_window, col_s, col_e

def extract_context(buf: bytes, line_start: int, line_end: int, context_lines: int):
    ctx_before = []
    ctx_after = []
    if context_lines <= 0:
        return ctx_before, ctx_after

    cur = line_start - 1
    before = []
    for _ in range(context_lines):
        if cur < 0:
            break
        prev_nl = buf.rfind(b'\n', 0, cur)
        s = 0 if prev_nl == -1 else prev_nl + 1
        before.append(buf[s:cur].decode('utf-8', errors='replace').rstrip("\r")[:256])
        cur = prev_nl
    ctx_before = list(reversed(before))

    cur_after = line_end
    after = []
    for _ in range(context_lines):
        if cur_after >= len(buf):
            break
        s = cur_after + 1 if cur_after < len(buf) and buf[cur_after:cur_after+1] == b'\n' else cur_after
        if s >= len(buf):
            break
        next_nl = buf.find(b'\n', s)
        e = len(buf) if next_nl == -1 else next_nl
        after.append(buf[s:e].decode('utf-8', errors='replace').rstrip("\r")[:256])
        cur_after = e
    ctx_after = after

    return ctx_before, ctx_after

def search_stream(fd, mode, compiled, raw_bytes, overlap_len, is_binary, is_heuristic, min_h_len, case_sensitive, context_lines=0):
    chunk_size = config.CHUNK_SIZE
    overlap_size = max(0, overlap_len - 1)
    overlap = b""
    file_offset = 0
    total_newlines_before = 0
    last_emitted_offset = -1
    exact_hit_found = False

    if hasattr(os, 'posix_fadvise'):
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_SEQUENTIAL)
        except OSError:
            pass

    first_chunk = os.read(fd, chunk_size)
    if not first_chunk:
        return

    if not is_binary and is_binary_buffer(first_chunk):
        return

    chunk = first_chunk
    while chunk:
        buf = overlap + chunk
        buf_base_offset = file_offset - len(overlap)

        if mode == "hex" or mode == "bytes":
            pat_len = len(compiled)
            start = 0
            while True:
                idx = buf.find(compiled, start)
                if idx == -1:
                    break
                match_offset = buf_base_offset + idx

                if match_offset > last_emitted_offset:
                    last_emitted_offset = match_offset
                    exact_hit_found = True
                    if mode == "hex":
                        yield match_offset, buf[idx : idx + pat_len], (0, "", 0, 0, [], [], None)
                    else:
                        line_start = buf.rfind(b'\n', 0, idx)
                        line_start = 0 if line_start == -1 else line_start + 1
                        line_end = buf.find(b'\n', idx + pat_len)
                        if line_end == -1:
                            line_end = len(buf)

                        full_line, col_s, col_e = build_text_window(buf, idx, pat_len, line_start, line_end)
                        newlines_in_buf = buf[:idx].count(b'\n')
                        newlines_in_overlap = overlap.count(b'\n')
                        line_no = 1 + total_newlines_before + (newlines_in_buf - newlines_in_overlap)

                        ctx_before, ctx_after = extract_context(buf, line_start, line_end, context_lines)
                        yield match_offset, buf[idx : idx + pat_len], (line_no, full_line, col_s, col_e, ctx_before, ctx_after, None)

                start = idx + 1

        elif mode == "regex":
            for m in compiled.finditer(buf):
                match_offset = buf_base_offset + m.start()
                if match_offset > last_emitted_offset:
                    last_emitted_offset = match_offset
                    exact_hit_found = True
                    m_len = m.end() - m.start()

                    line_start = buf.rfind(b'\n', 0, m.start())
                    line_start = 0 if line_start == -1 else line_start + 1
                    line_end = buf.find(b'\n', m.end())
                    if line_end == -1:
                        line_end = len(buf)

                    full_line, col_s, col_e = build_text_window(buf, m.start(), m_len, line_start, line_end)
                    newlines_in_buf = buf[:m.start()].count(b'\n')
                    newlines_in_overlap = overlap.count(b'\n')
                    line_no = 1 + total_newlines_before + (newlines_in_buf - newlines_in_overlap)

                    ctx_before, ctx_after = extract_context(buf, line_start, line_end, context_lines)
                    yield match_offset, m.group(0), (line_no, full_line, col_s, col_e, ctx_before, ctx_after, None)

        if is_heuristic and not exact_hit_found:
            h_matches = find_heuristic_matches(buf, raw_bytes, min_h_len, case_sensitive)
            for h_off, h_bytes, tot_len, sur_len in h_matches:
                match_offset = buf_base_offset + h_off
                if match_offset > last_emitted_offset:
                    last_emitted_offset = match_offset
                    h_meta = {"matched": sur_len, "total": tot_len}
                    if mode == "hex":
                        yield match_offset, h_bytes, (0, f"[Heuristic {sur_len}/{tot_len}]", 0, 0, [], [], h_meta)
                    else:
                        line_start = buf.rfind(b'\n', 0, h_off)
                        line_start = 0 if line_start == -1 else line_start + 1
                        line_end = buf.find(b'\n', h_off + len(h_bytes))
                        if line_end == -1:
                            line_end = len(buf)

                        full_line, col_s, col_e = build_text_window(buf, h_off, len(h_bytes), line_start, line_end)
                        newlines_in_buf = buf[:h_off].count(b'\n')
                        newlines_in_overlap = overlap.count(b'\n')
                        line_no = 1 + total_newlines_before + (newlines_in_buf - newlines_in_overlap)
                        ctx_before, ctx_after = extract_context(buf, line_start, line_end, context_lines)
                        tag_prefix = f"[Heuristic {sur_len}/{tot_len}] "
                        yield match_offset, h_bytes, (line_no, f"{tag_prefix}{full_line}", col_s + len(tag_prefix), col_e + len(tag_prefix), ctx_before, ctx_after, h_meta)

        total_newlines_before += chunk.count(b'\n')
        if len(buf) >= overlap_size:
            overlap = buf[-overlap_size:] if overlap_size > 0 else b""
        else:
            overlap = buf

        file_offset += len(chunk)
        chunk = os.read(fd, chunk_size)
