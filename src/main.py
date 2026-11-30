import os
import sys
import json
from src.cli import build_parser, print_quick_help
from src.matcher import compile_pattern, MatcherError
from src.scanner import parse_size_string, parse_extensions
from src.engine import execute_search_pass
from src.terminal import colorize, is_tty
from src.outward import (
    prompt_file_to_folder, prompt_inward_step, prompt_outward_step, has_subdirectories
)
import config

def main():
    if len(sys.argv) == 1:
        print_quick_help()
        return 0

    if len(sys.argv) == 2 and sys.argv[1] == "-h":
        print_quick_help()
        return 0

    parser = build_parser()
    args = parser.parse_args()

    if args.help:
        print_quick_help()
        return 0

    payload_modes = sum([bool(args.string), bool(args.hex), bool(args.regex)])
    if payload_modes > 1:
        sys.stderr.write("pgrf error: Cannot combine -s (string), -h (hex), and -re (regex). Pick one mode.\n")
        return 2

    if args.regex and args.heuristic:
        sys.stderr.write("pgrf error: Cannot combine -re (regex) with -H (heuristic).\n")
        return 2

    if args.case_sensitive and args.ignore_case:
        sys.stderr.write("pgrf error: Cannot combine -S (case-sensitive) and -I (ignore-case).\n")
        return 2

    if args.opt_gitignore and args.opt_no_gitignore:
        sys.stderr.write("pgrf error: Cannot combine --gitignore and --no-gitignore.\n")
        return 2

    if args.files_with_matches and args.dirs and not args.files:
        sys.stderr.write("pgrf error: Cannot combine -l (--files-with-matches) with -d (directory-only mode).\n")
        return 2

    if args.opt_no_gitignore:
        respect_ignore_files = False
    elif args.opt_gitignore:
        respect_ignore_files = True
    else:
        respect_ignore_files = config.RESPECT_IGNORE_FILES

    if args.ignore_case:
        args.case_sensitive = False
    elif not args.case_sensitive and config.CASE_SENSITIVE:
        args.case_sensitive = True

    explicit_max = args.max_matches is not None
    if args.count:
        if explicit_max:
            sys.stderr.write("pgrf: --count ignores -m/--max; counting all matches\n")
        args.all = True
        args.max_matches = 0
    elif args.max_matches is None:
        if not is_tty() and not args.slow:
            args.all = True
            args.max_matches = 0
        else:
            args.max_matches = config.DEFAULT_MAX_MATCHES

    # Recognize -S, -I, and -l as content indicators so `pgrf -S -d "ALPHA"` searches content!
    has_content_flag = (
        args.string or args.hex or args.regex or args.heuristic or
        args.files_with_matches or args.case_sensitive or args.ignore_case
    )

    if not has_content_flag and args.pattern and (args.files or args.dirs):
        if not args.paths:
            if os.path.isdir(args.pattern) or "/" in args.pattern:
                args.paths = [args.pattern]
                args.pattern = None
        elif os.path.isdir(args.pattern) and all(os.path.isdir(p) for p in args.paths):
            args.paths = [args.pattern] + args.paths
            args.pattern = None

    is_name_search_only = False
    if not has_content_flag:
        if args.files or args.dirs:
            is_name_search_only = True
        elif not args.pattern:
            if args.ext or args.min_size or args.max_size or args.include or args.exclude:
                is_name_search_only = True
                args.files = True
            else:
                print_quick_help()
                return 0

    if not is_name_search_only and not args.pattern:
        sys.stderr.write("pgrf error: Missing search pattern. (Use --help for usage)\n")
        return 2

    mode, compiled, raw_bytes, overlap_len = ("name", b"", b"", 0)
    if not is_name_search_only:
        try:
            mode, compiled, raw_bytes, overlap_len = compile_pattern(
                args.pattern, args.hex, args.regex, args.case_sensitive, args.dotall
            )
        except MatcherError as e:
            sys.stderr.write(f"pgrf error: {e}\n")
            return 2

    extensions = parse_extensions(args.ext)
    inc_files = [p for item in args.include for p in item.split(",") if p.strip()]
    exc_files = [p for item in args.exclude for p in item.split(",") if p.strip()]
    inc_dirs = [p for item in args.include_dir for p in item.split(",") if p.strip()]
    exc_dirs = [p for item in args.exclude_dir for p in item.split(",") if p.strip()]

    min_size = parse_size_string(args.min_size)
    max_size = parse_size_string(args.max_size)
    dot_files = args.dot if args.dot else (False if args.no_dot else not config.IGNORE_HIDDEN)

    current_paths = args.paths if args.paths else ["."]

    if args.dirs and "-" in current_paths:
        sys.stderr.write("pgrf error: Cannot use -d (directory mode) with standard input (-).\n")
        return 2

    while True:
        total_global_hits = 0
        any_truncated = False

        for root_path in current_paths:
            hits, scanned, truncated = execute_search_pass(
                args, root_path, mode, compiled, raw_bytes, overlap_len,
                extensions, inc_files, exc_files, inc_dirs, exc_dirs,
                min_size, max_size, dot_files, is_name_search_only,
                respect_ignore_files=respect_ignore_files
            )
            total_global_hits += hits
            if truncated:
                any_truncated = True
            if not args.all and not args.slow and total_global_hits >= args.max_matches:
                break

        if total_global_hits > 0:
            if args.count:
                if args.json:
                    sys.stdout.write(json.dumps({"count": total_global_hits}) + "\n")
                else:
                    sys.stdout.write(f"{total_global_hits}\n")
                return 0

            if any_truncated:
                if explicit_max:
                    sys.stderr.write(f"pgrf: stopped at {total_global_hits} matches; results incomplete\n")
                elif is_tty() and not args.quiet and not args.slow:
                    hint = f"\n{colorize('[--max reached]', config.HINT_COLOR)} Showing {total_global_hits} matches. Use --all, or --max {args.max_matches + 5} to expand.\n"
                    sys.stdout.write(hint)
            return 0

        if not args.quiet and len(current_paths) == 1 and current_paths[0] != "-":
            target = current_paths[0]

            if os.path.isfile(target):
                parent_folder = prompt_file_to_folder(target)
                if parent_folder:
                    current_paths = [parent_folder]
                    args.recursive = True
                    continue

            elif not args.recursive and has_subdirectories(target, dot_files):
                if prompt_inward_step(target):
                    args.recursive = True
                    continue

            next_parent = prompt_outward_step(target)
            if next_parent:
                current_paths = [next_parent]
                args.recursive = True
                continue

        if args.count:
            if args.json:
                sys.stdout.write(json.dumps({"count": 0}) + "\n")
            else:
                sys.stdout.write("0\n")
            return 0
        return 1

if __name__ == "__main__":
    sys.exit(main())
