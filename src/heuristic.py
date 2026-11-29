import math
import config

def calculate_entropy(data: bytes) -> float:
    """Calculates normalized Shannon entropy to filter out low-entropy garbage (repeated 0x00, spaces)."""
    if not data:
        return 0.0
    entropy = 0.0
    length = len(data)
    counts = {}
    for b in data:
        counts[b] = counts.get(b, 0) + 1

    for count in counts.values():
        p = count / length
        entropy -= p * math.log2(p)

    return entropy / 8.0

def find_heuristic_matches(buffer: bytes, pattern: bytes, min_len: int = None, case_sensitive: bool = False):
    """
    Sliding-window substring decay: shrinks from (len - 1) down to min_len,
    checking prefixes, internal windows, and suffixes cleanly with zero duplicate iterations.
    """
    if min_len is None:
        min_len = config.DEFAULT_HEURISTIC_MIN_LEN

    total_len = len(pattern)
    if total_len <= min_len:
        return []

    search_buf = buffer if case_sensitive else buffer.lower()
    search_pat = pattern if case_sensitive else pattern.lower()

    results = []
    seen_offsets = set()

    for window_len in range(total_len - 1, min_len - 1, -1):
        for i in range(0, total_len - window_len + 1):
            sub_needle = search_pat[i : i + window_len]
            if calculate_entropy(sub_needle) < 0.2:
                continue

            idx = search_buf.find(sub_needle)
            if idx != -1:
                # Avoid reporting overlapping sub-fragments at the exact same location
                if any(abs(idx - seen) < window_len // 2 for seen in seen_offsets):
                    continue
                seen_offsets.add(idx)
                results.append((idx, buffer[idx : idx + window_len], total_len, window_len))
                if len(results) >= 5:
                    return results

    return results
