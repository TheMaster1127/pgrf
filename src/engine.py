import os
import sys
import time
import json
import signal
import fnmatch
from concurrent.futures import ProcessPoolExecutor, as_completed
from src.scanner import scan_target, open_file_safely
from src.stream import search_stream
from src.terminal import is_interactive, format_text_match, format_hex_match, colorize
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
    path, mode, compiled, raw_bytes, overlap_len, binary, heuristic, min_h_len, case_sensitive, invert, context_lines = task
    fd = open_file_safely(path)
    if fd is None:
        return path, []

    hits = []
    try:
        for offset, matched_data, ctx_info in search_stream(
            fd, mode, compiled, raw_bytes, overlap_len, binary, heuristic, min_h_len, case_sensitive, context_lines
        ):
            hits.append((offset, matched_data, ctx_info))
            if invert:
                break
    finally:
        os.close(fd)

    if invert:
        if len(hits) == 0:
            return path, [(0, b"", (0, "", 0, 0, [], []))]
        return path, []

    return path, hits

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
                        min_size, max_size, dot_files, is_name_search_only):
    start_time = time.time()
    last_log_time = start_time
    matches_found = 0
    total_files_scanned = 0
    matched_dirs = set()

    def emit_file_results(f_path: str, hits: list, pending_futures=None) -> bool:
        """Unified output handler for ALL execution paths (parallel, serial, and tail batches).
        Returns True to continue, False to halt execution immediately."""
        nonlocal matches_found

        if not hits:
            return True

        # Directory-as-match (-d without -f)
        if args.dirs and not args.files:
            parent_dir = os.path.dirname(f_path)
            if parent_dir not in matched_dirs:
                matched_dirs.add(parent_dir)
                matches_found += 1
                if not args.count:
                    if args.json:
                        sys.stdout.write(json.dumps({"type": "dir", "path": parent_dir}) + "\n")
                    else:
                        sys.stdout.write(f"{parent_dir}/\n")
                    sys.stdout.flush()
                if args.slow and matches_found % args.max_matches == 0:
                    rem = len(pending_futures) if (pending_futures is not None and all(f.done() for f in pending_futures)) else None
                    if not prompt_slow_step(matches_found, args.max_matches, rem):
                        return False
                elif not args.all and not args.slow and matches_found >= args.max_matches:
                    return False
            return True

        # Inverted Match (-V)
        if args.invert:
            matches_found += 1
            if not args.count:
                if args.json:
                    sys.stdout.write(json.dumps({"type": "file", "path": f_path}) + "\n")
                else:
                    sys.stdout.write(f"{f_path}\n")
                sys.stdout.flush()
            if args.slow and matches_found % args.max_matches == 0:
                rem = len(pending_futures) if (pending_futures is not None and all(f.done() for f in pending_futures)) else None
                if not prompt_slow_step(matches_found, args.max_matches, rem):
                    return False
            elif not args.all and not args.slow and matches_found >= args.max_matches:
                return False
            return True

        # Union Mode (-f -d)
        if args.dirs and args.files:
            parent_dir = os.path.dirname(f_path)
            if parent_dir not in matched_dirs:
                matched_dirs.add(parent_dir)
                if not args.count and not args.json and not args.quiet:
                    sys.stdout.write(colorize(f"[DIR]  {parent_dir}/\n", config.HINT_COLOR, args.color, args.no_color))

        last_line = -1
        last_offset = -1000

        for idx, (offset, matched_data, ctx_info) in enumerate(hits):
            line_no, line_text, col_s, col_e, ctx_b, ctx_a = ctx_info

            # Smart Proximity Deduplication:
            # Skip duplicate prints on normal short lines, but allow distant hits on 1-line huge JSON files!
            if mode != "hex" and not args.offset and line_no > 0:
                if line_no == last_line and (offset - last_offset) < 120:
                    continue
                last_line = line_no
                last_offset = offset

            matches_found += 1
            if not args.count:
                if args.json:
                    rec = {
                        "path": f_path,
                        "line": line_no,
                        "offset": offset,
                        "match": matched_data.hex() if mode == "hex" else matched_data.decode('utf-8', errors='replace')
                    }
                    sys.stdout.write(json.dumps(rec) + "\n")
                elif mode == "hex":
                    sys.stdout.write(format_hex_match(f_path, offset, matched_data.hex(), args.color, args.no_color, quiet=args.quiet) + "\n")
                else:
                    if not args.quiet:
                        for pl in ctx_b:
                            sys.stdout.write(colorize(f"  | {pl}\n", config.RESET_COLOR, args.color, args.no_color))
                    tag = offset if args.offset else line_no
                    sys.stdout.write(format_text_match(f_path, tag, line_text, col_s, col_e, args.color, args.no_color, is_offset=args.offset, quiet=args.quiet) + "\n")
                    if not args.quiet:
                        for nl in ctx_a:
                            sys.stdout.write(colorize(f"  | {nl}\n", config.RESET_COLOR, args.color, args.no_color))
                sys.stdout.flush()

            if args.slow and matches_found % args.max_matches == 0:
                rem = None
                if pending_futures is not None and all(f.done() for f in pending_futures):
                    rem = sum(len(f.result()[1]) for f in pending_futures) + (len(hits) - (idx + 1))
                if not prompt_slow_step(matches_found, args.max_matches, rem):
                    return False

            if not args.all and not args.slow and matches_found >= args.max_matches:
                return False

        return True

    # Standard Input (-)
    if root_dir == "-":
        if args.verbose:
            log_verbose("Reading payload from standard input (<stdin>)...")
        hits = list(search_stream(
            sys.stdin.fileno(), mode, compiled, raw_bytes, overlap_len,
            True, args.heuristic, args.heuristic_min_len, args.case_sensitive, args.context
        ))
        emit_file_results("<stdin>", hits)
        return matches_found, 1

    threads = args.threads
    if threads == 'auto':
        worker_count = os.cpu_count() or 4
    else:
        try:
            worker_count = max(1, int(threads))
        except ValueError:
            worker_count = 1

    if args.verbose:
        log_verbose(f"Scanning target: {os.path.abspath(root_dir)} (Workers: {worker_count}, Mode: {'name' if is_name_search_only else mode})")

    batch_size = 64
    batch_tasks = []
    executor = None

    try:
        for entry_type, path, name, fsize in scan_target(
            root_dir, args.recursive, args.nest, dot_files,
            inc_files, exc_files, inc_dirs, exc_dirs,
            extensions, min_size, max_size, args.one_file_system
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
                            sys.stdout.write(f"{path}/\n")
                            sys.stdout.flush()
                        if args.slow and matches_found % args.max_matches == 0:
                            if not prompt_slow_step(matches_found, args.max_matches):
                                return matches_found, total_files_scanned
                        elif not args.all and not args.slow and matches_found >= args.max_matches:
                            return matches_found, total_files_scanned
                continue

            total_files_scanned += 1

            if is_name_search_only:
                if (args.files or not args.dirs) and matches_filename(name, args.pattern):
                    matches_found += 1
                    if not args.count:
                        sys.stdout.write(f"{path}\n")
                        sys.stdout.flush()
                    if args.slow and matches_found % args.max_matches == 0:
                        if not prompt_slow_step(matches_found, args.max_matches):
                            return matches_found, total_files_scanned
                    elif not args.all and not args.slow and matches_found >= args.max_matches:
                        return matches_found, total_files_scanned
                continue

            batch_tasks.append((
                path, mode, compiled, raw_bytes, overlap_len,
                args.binary or args.hex, args.heuristic, args.heuristic_min_len,
                args.case_sensitive, args.invert, args.context
            ))

            if len(batch_tasks) >= batch_size:
                if worker_count > 1 and executor is None:
                    # Lazy initialize pool ONLY when we actually have a multi-file workload
                    executor = ProcessPoolExecutor(max_workers=worker_count, initializer=worker_init)

                if executor:
                    futures = [executor.submit(scan_file_worker, t) for t in batch_tasks]
                    pending = set(futures)
                    for fut in as_completed(futures):
                        pending.remove(fut)
                        f_path, hits = fut.result()
                        if not emit_file_results(f_path, hits, pending):
                            kill_executor_cleanly(executor)
                            return matches_found, total_files_scanned
                else:
                    for t in batch_tasks:
                        f_path, hits = scan_file_worker(t)
                        if not emit_file_results(f_path, hits):
                            return matches_found, total_files_scanned

                batch_tasks = []

        # Process final batch (works identically for 1 file or 50 leftover files!)
        if batch_tasks:
            if executor:
                futures = [executor.submit(scan_file_worker, t) for t in batch_tasks]
                pending = set(futures)
                for fut in as_completed(futures):
                    pending.remove(fut)
                    f_path, hits = fut.result()
                    if not emit_file_results(f_path, hits, pending):
                        kill_executor_cleanly(executor)
                        return matches_found, total_files_scanned
            else:
                for t in batch_tasks:
                    f_path, hits = scan_file_worker(t)
                    if not emit_file_results(f_path, hits):
                        return matches_found, total_files_scanned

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

    return matches_found, total_files_scanned
