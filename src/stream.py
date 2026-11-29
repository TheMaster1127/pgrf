import os
from src.matcher import is_binary_buffer
from src.heuristic import find_heuristic_matches
import config

def build_text_window(buf: bytes, idx: int, m_len: int, line_start: int, line_end: int):
    """
    Decodes a bounded ±512 byte window around the match (so 50MB 1-line JSON files don't
    decode 1MB per hit) and computes exact UTF-8 character coordinates for highlighting.
    """
    win_start = max(line_start, idx - 512)
    win_end = min(line_end, idx + m_len + 512)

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
        before.append(buf[s:cur].decode('utf-8', errors='replace')[:256])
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
        after.append(buf[s:e].decode('utf-8', errors='replace')[:256])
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
                        yield match_offset, buf[idx : idx + pat_len], (0, "", 0, 0, [], [])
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
                        yield match_offset, buf[idx : idx + pat_len], (line_no, full_line, col_s, col_e, ctx_before, ctx_after)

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
                    yield match_offset, m.group(0), (line_no, full_line, col_s, col_e, ctx_before, ctx_after)

        # Heuristic Fallback when no exact match found
        if is_heuristic and not exact_hit_found:
            h_matches = find_heuristic_matches(buf, raw_bytes, min_h_len, case_sensitive)
            for h_off, h_bytes, tot_len, sur_len in h_matches:
                match_offset = buf_base_offset + h_off
                if match_offset > last_emitted_offset:
                    last_emitted_offset = match_offset
                    if mode == "hex":
                        yield match_offset, h_bytes, (0, f"[Heuristic {sur_len}/{tot_len} bytes]", 0, 0, [], [])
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
                        yield match_offset, h_bytes, (line_no, f"[Heuristic {sur_len}/{tot_len}] {full_line}", col_s + len(f"[Heuristic {sur_len}/{tot_len}] "), col_e + len(f"[Heuristic {sur_len}/{tot_len}] "), [], [])

        total_newlines_before += chunk.count(b'\n')
        if len(buf) >= overlap_size:
            overlap = buf[-overlap_size:] if overlap_size > 0 else b""
        else:
            overlap = buf

        file_offset += len(chunk)
        chunk = os.read(fd, chunk_size)
