import os
import sys
import time
import json
import signal
import fnmatch
from concurrent.futures import ProcessPoolExecutor, as_completed
from src.scanner import scan_target, open_file_safely
from src.ignore import find_git_root
from src.stream import search_stream
from src.terminal import is_interactive, is_tty, sanitize_terminal_text, format_text_match, format_hex_match, colorize
import config

def worker_init():
    signal.signal(signal.SIGINT, signal.SIG_IGN)

def log_verbose(msg: str):
    ts = time.strftime(config.DATE_FORMAT)
    sys.stderr.write(f"[{ts}] {msg}\n")
    sys.stderr.flush()

def matches_filename(name: str, pattern: str) -> bool:
    if not pattern:
        return True
    if any(c in pattern for c in "*?[]"):
        return fnmatch.fnmatch(name, pattern)
    return pattern.lower() in name.lower()

def scan_file_worker(task):
    path, mode, compiled, raw_bytes, overlap_len, binary, heuristic, min_h_len, case_sensitive, invert, context_lines, early_break = task
    fd = open_file_safely(path)
    if fd is None:
        return path, []

    hits = []
    try:
        for offset, matched_data, ctx_info in search_stream(
            fd, mode, compiled, raw_bytes, overlap_len, binary, heuristic, min_h_len, case_sensitive, context_lines
        ):
            hits.append((offset, matched_data, ctx_info))
            # Note: For -V (invert), breaking on hit #1 fails fast; non-matching files still scan to EOF.
            # For -l (files-with-matches) and -d (dir-as-match), breaking on hit #1 succeeds fast.
            if early_break:
                break
    finally:
        os.close(fd)

    if invert:
        if len(hits) == 0:
            return path, [(0, b"", (0, "", 0, 0, [], [], None))]
        return path, []

    return path, hits

def count_emittable_hits(hits: list, mode: str, is_offset: bool, start_idx: int = 0) -> int:
    if mode == "hex" or is_offset:
        return len(hits) - start_idx
    count = 0
    last_line = -1
    last_offset = -1000
    for offset, _, ctx_info in hits[start_idx:]:
        line_no = ctx_info[0]
        if line_no > 0:
            if line_no == last_line and (offset - last_offset) < 120:
                continue
            last_line = line_no
            last_offset = offset
        count += 1
    return count

def prompt_slow_step(matches_found: int, chunk_limit: int, remaining_known: int = None) -> bool:
    if not is_interactive():
        return True

    if remaining_known is not None:
        if remaining_known <= chunk_limit:
            count_msg = f"for the last {remaining_known} matches"
        else:
            count_msg = f"for next {chunk_limit} ({remaining_known} remaining)"
    else:
        count_msg = f"to continue (up to {chunk_limit})"

    prompt = f"\n{colorize('[--slow]', config.HINT_COLOR)} {matches_found} matches shown. Press Enter {count_msg}, or 'q' to stop: "
    sys.stdout.write(prompt)
    sys.stdout.flush()
    try:
        ans = sys.stdin.readline().strip().lower()
        return ans not in ("q", "quit", "n")
    except (KeyboardInterrupt, EOFError):
        os._exit(130)

def kill_executor_cleanly(executor):
    if not executor:
        return
    try:
        executor.shutdown(wait=False, cancel_futures=True)
    except Exception:
        pass
    procs = getattr(executor, '_processes', None) or {}
    for p in procs.values():
        try:
            p.kill()
        except Exception:
            pass

def execute_search_pass(args, root_dir, mode, compiled, raw_bytes, overlap_len,
                        extensions, inc_files, exc_files, inc_dirs, exc_dirs,
                        min_size, max_size, dot_files, is_name_search_only,
                        respect_ignore_files=True):
    start_time = time.time()
    last_log_time = start_time
    matches_found = 0
    total_files_scanned = 0
    matched_dirs = set()

    def emit_file_results(f_path: str, hits: list, pending_futures=None, is_final_batch: bool = False) -> tuple[bool, bool]:
        nonlocal matches_found

        if not hits:
            return True, False

        if args.dirs and not args.files:
            parent_dir = os.path.dirname(f_path)
            if parent_dir not in matched_dirs:
                matched_dirs.add(parent_dir)
                matches_found += 1
                if not args.count:
                    if args.json:
                        sys.stdout.write(json.dumps({"type": "dir", "match_type": "exact", "path": parent_dir, "triggered_by": f_path}) + "\n")
                    else:
                        sys.stdout.write(f"{parent_dir}/\n")
                    sys.stdout.flush()
                if args.slow and matches_found % args.max_matches == 0:
                    rem = None
                    if is_final_batch and pending_futures is not None and all(f.done() for f in pending_futures):
                        rem = len(set(os.path.dirname(f.result()[0]) for f in pending_futures if f.result()[1]) - matched_dirs)
                    if not prompt_slow_step(matches_found, args.max_matches, rem):
                        return False, False
                elif not args.all and not args.slow and matches_found >= args.max_matches:
                    return False, True
            return True, False

        if args.invert:
            matches_found += 1
            if not args.count:
                if args.json:
                    sys.stdout.write(json.dumps({"type": "file", "match_type": "invert", "path": f_path}) + "\n")
                else:
                    sys.stdout.write(f"{f_path}\n")
                sys.stdout.flush()
            if args.slow and matches_found % args.max_matches == 0:
                rem = None
                if is_final_batch and pending_futures is not None and all(f.done() for f in pending_futures):
                    rem = sum(1 for f in pending_futures if len(f.result()[1]) > 0)
                if not prompt_slow_step(matches_found, args.max_matches, rem):
                    return False, False
            elif not args.all and not args.slow and matches_found >= args.max_matches:
                return False, True
            return True, False

        if args.files_with_matches:
            if args.dirs and args.files:
                parent_dir = os.path.dirname(f_path)
                if parent_dir not in matched_dirs:
                    matched_dirs.add(parent_dir)
                    if not args.count and not args.quiet:
                        if args.json:
                            sys.stdout.write(json.dumps({"type": "dir", "match_type": "exact", "path": parent_dir, "triggered_by": f_path}) + "\n")
                        else:
                            sys.stdout.write(colorize(f"[DIR]  {parent_dir}/\n", config.HINT_COLOR, args.color, args.no_color))
            matches_found += 1
            if not args.count:
                if args.json:
                    h_meta = hits[0][2][6]
                    rec = {
                        "type": "file",
                        "match_type": "heuristic" if h_meta else "content",
                        "path": f_path
                    }
                    if h_meta:
                        rec["heuristic_matched_bytes"] = h_meta["matched"]
                        rec["heuristic_total_bytes"] = h_meta["total"]
                    sys.stdout.write(json.dumps(rec) + "\n")
                else:
                    sys.stdout.write(f"{f_path}\n")
                sys.stdout.flush()
            if args.slow and matches_found % args.max_matches == 0:
                rem = None
                if is_final_batch and pending_futures is not None and all(f.done() for f in pending_futures):
                    rem = sum(1 for f in pending_futures if len(f.result()[1]) > 0)
                if not prompt_slow_step(matches_found, args.max_matches, rem):
                    return False, False
            elif not args.all and not args.slow and matches_found >= args.max_matches:
                return False, True
            return True, False

        if args.dirs and args.files:
            parent_dir = os.path.dirname(f_path)
            if parent_dir not in matched_dirs:
                matched_dirs.add(parent_dir)
                if not args.count and not args.quiet:
                    if args.json:
                        sys.stdout.write(json.dumps({"type": "dir", "match_type": "exact", "path": parent_dir, "triggered_by": f_path}) + "\n")
                    else:
                        sys.stdout.write(colorize(f"[DIR]  {parent_dir}/\n", config.HINT_COLOR, args.color, args.no_color))

        last_line = -1
        last_offset = -1000

        for idx, (offset, matched_data, ctx_info) in enumerate(hits):
            line_no, line_text, col_s, col_e, ctx_b, ctx_a, h_meta = ctx_info

            if mode != "hex" and not args.offset and line_no > 0:
                if line_no == last_line and (offset - last_offset) < 120:
                    continue
                last_line = line_no
                last_offset = offset

            matches_found += 1
            if not args.count:
                if args.json:
                    rec = {
                        "type": "match",
                        "match_type": "heuristic" if h_meta else "exact",
                        "path": f_path,
                        "line": line_no if mode != "hex" else None,
                        "offset": offset,
                        "match": matched_data.hex() if mode == "hex" else matched_data.decode('utf-8', errors='replace')
                    }
                    if h_meta:
                        rec["heuristic_matched_bytes"] = h_meta["matched"]
                        rec["heuristic_total_bytes"] = h_meta["total"]
                    if args.context > 0 and mode != "hex":
                        rec["context_before"] = ctx_b
                        rec["context_after"] = ctx_a
                    sys.stdout.write(json.dumps(rec) + "\n")
                elif mode == "hex":
                    sys.stdout.write(format_hex_match(f_path, offset, matched_data.hex(), args.color, args.no_color, quiet=args.quiet) + "\n")
                else:
                    if not args.quiet:
                        for pl in ctx_b:
                            safe_pl = sanitize_terminal_text(pl) if is_tty() else pl
                            sys.stdout.write(colorize(f"  | {safe_pl}\n", config.RESET_COLOR, args.color, args.no_color))
                    tag = offset if args.offset else line_no
                    sys.stdout.write(format_text_match(f_path, tag, line_text, col_s, col_e, args.color, args.no_color, is_offset=args.offset, quiet=args.quiet) + "\n")
                    if not args.quiet:
                        for nl in ctx_a:
                            safe_nl = sanitize_terminal_text(nl) if is_tty() else nl
                            sys.stdout.write(colorize(f"  | {safe_nl}\n", config.RESET_COLOR, args.color, args.no_color))
                sys.stdout.flush()

            if args.slow and matches_found % args.max_matches == 0:
                rem = None
                if is_final_batch and pending_futures is not None and all(f.done() for f in pending_futures):
                    rem_queue = sum(count_emittable_hits(f.result()[1], mode, args.offset) for f in pending_futures)
                    rem_cur = count_emittable_hits(hits, mode, args.offset, idx + 1)
                    rem = rem_queue + rem_cur
                if not prompt_slow_step(matches_found, args.max_matches, rem):
                    return False, False

            if not args.all and not args.slow and matches_found >= args.max_matches:
                return False, True

        return True, False

    early_break = args.invert or args.files_with_matches or (args.dirs and not args.files)

    if root_dir == "-":
        if args.verbose:
            log_verbose("Reading payload from standard input (<stdin>)...")
        hits = []
        for item in search_stream(
            sys.stdin.fileno(), mode, compiled, raw_bytes, overlap_len,
            True, args.heuristic, args.heuristic_min_len, args.case_sensitive, args.context
        ):
            hits.append(item)
            if early_break:
                break
        if args.invert:
            hits = [(0, b"", (0, "", 0, 0, [], [], None))] if len(hits) == 0 else []
        _, halted_by_cap = emit_file_results("<stdin>", hits, is_final_batch=True)
        return matches_found, 1, halted_by_cap

    threads = args.threads
    if threads == 'auto':
        worker_count = os.cpu_count() or 4
    else:
        try:
            worker_count = max(1, int(threads))
        except ValueError:
            worker_count = 1

    if args.verbose:
        git_info = ""
        if respect_ignore_files:
            g_root = find_git_root(root_dir)
            git_info = f", Gitignore: {g_root}" if g_root else ", Gitignore: off (no .git)"
        else:
            git_info = ", Gitignore: disabled"
        log_verbose(f"Scanning target: {os.path.abspath(root_dir)} (Workers: {worker_count}, Mode: {'name' if is_name_search_only else mode}{git_info})")

    batch_size = 64
    batch_tasks = []
    executor = None

    try:
        for entry_type, path, name, fsize in scan_target(
            root_dir, args.recursive, args.nest, dot_files,
            inc_files, exc_files, inc_dirs, exc_dirs,
            extensions, min_size, max_size, args.one_file_system,
            respect_ignore_files=respect_ignore_files
        ):
            now = time.time()
            if args.verbose and (now - last_log_time >= 1.0):
                last_log_time = now
                curr_folder = os.path.dirname(path) if entry_type == "file" else path
                if len(curr_folder) > 45:
                    curr_folder = "..." + curr_folder[-42:]
                log_verbose(f"[{total_files_scanned:,} files] In: {curr_folder} (Hits: {matches_found})")

            if entry_type == "dir":
                if args.dirs and is_name_search_only:
                    if matches_filename(name, args.pattern):
                        matches_found += 1
                        if not args.count:
                            if args.json:
                                sys.stdout.write(json.dumps({"type": "dir", "match_type": "name", "path": path}) + "\n")
                            else:
                                sys.stdout.write(f"{path}/\n")
                            sys.stdout.flush()
                        if args.slow and matches_found % args.max_matches == 0:
                            if not prompt_slow_step(matches_found, args.max_matches):
                                return matches_found, total_files_scanned, False
                        elif not args.all and not args.slow and matches_found >= args.max_matches:
                            return matches_found, total_files_scanned, True
                continue

            total_files_scanned += 1

            if is_name_search_only:
                if (args.files or not args.dirs) and matches_filename(name, args.pattern):
                    matches_found += 1
                    if not args.count:
                        if args.json:
                            sys.stdout.write(json.dumps({"type": "file", "match_type": "name", "path": path}) + "\n")
                        else:
                            sys.stdout.write(f"{path}\n")
                        sys.stdout.flush()
                    if args.slow and matches_found % args.max_matches == 0:
                        if not prompt_slow_step(matches_found, args.max_matches):
                            return matches_found, total_files_scanned, False
                    elif not args.all and not args.slow and matches_found >= args.max_matches:
                        return matches_found, total_files_scanned, True
                continue

            batch_tasks.append((
                path, mode, compiled, raw_bytes, overlap_len,
                args.binary or args.hex, args.heuristic, args.heuristic_min_len,
                args.case_sensitive, args.invert, args.context, early_break
            ))

            if len(batch_tasks) >= batch_size:
                if worker_count > 1 and executor is None:
                    executor = ProcessPoolExecutor(max_workers=worker_count, initializer=worker_init)

                if executor:
                    futures = [executor.submit(scan_file_worker, t) for t in batch_tasks]
                    pending = set(futures)
                    for fut in as_completed(futures):
                        pending.remove(fut)
                        f_path, hits = fut.result()
                        cont, halted_by_cap = emit_file_results(f_path, hits, pending, is_final_batch=False)
                        if not cont:
                            kill_executor_cleanly(executor)
                            return matches_found, total_files_scanned, halted_by_cap
                else:
                    for t in batch_tasks:
                        f_path, hits = scan_file_worker(t)
                        cont, halted_by_cap = emit_file_results(f_path, hits, is_final_batch=False)
                        if not cont:
                            return matches_found, total_files_scanned, halted_by_cap

                batch_tasks = []

        if batch_tasks:
            if worker_count > 1 and len(batch_tasks) > 5 and executor is None:
                executor = ProcessPoolExecutor(max_workers=worker_count, initializer=worker_init)

            if executor:
                futures = [executor.submit(scan_file_worker, t) for t in batch_tasks]
                pending = set(futures)
                for fut in as_completed(futures):
                    pending.remove(fut)
                    f_path, hits = fut.result()
                    cont, halted_by_cap = emit_file_results(f_path, hits, pending, is_final_batch=True)
                    if not cont:
                        kill_executor_cleanly(executor)
                        return matches_found, total_files_scanned, halted_by_cap
            else:
                for t in batch_tasks:
                    f_path, hits = scan_file_worker(t)
                    cont, halted_by_cap = emit_file_results(f_path, hits, is_final_batch=True)
                    if not cont:
                        return matches_found, total_files_scanned, halted_by_cap

    except KeyboardInterrupt:
        kill_executor_cleanly(executor)
        os._exit(130)

    finally:
        kill_executor_cleanly(executor)

    elapsed = time.time() - start_time
    if args.verbose:
        log_verbose(f"Done in {elapsed:.3f}s. Scanned {total_files_scanned:,} files, found {matches_found} hits.")

    if args.slow and is_interactive() and matches_found > 0:
        sys.stdout.write(f"\n{colorize('[--slow]', config.HINT_COLOR)} All {matches_found} matches shown. Done!\n")

    return matches_found, total_files_scanned, False
