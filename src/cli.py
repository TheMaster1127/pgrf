import sys
import argparse
from src.terminal import colorize
import config

def print_quick_help():
    help_text = f"""
{colorize("pgrf", config.MATCH_COLOR)} — pretty grep, reliable find

{colorize("Usage:", config.HINT_COLOR)}
  pgrf [OPTIONS] <PATTERN> [PATH...]
  pgrf -f|-d [OPTIONS] [PATTERN] [PATH...]

{colorize("Search & Payload Layer:", config.HINT_COLOR)}
  -s, --string                Literal text search (default, case-insensitive)
  -S, --case-sensitive        Force strict case-sensitive matching
  -I, --ignore-case           Force case-insensitive matching (overrides config.py)
  -h, --hex                   Search raw hex bytes (e.g. "0x7F 45", "DEADBEEF")
  -re, -e, -E                 Python regular expression search (multiline by default)
  --dotall                    Allow '.' in regex to match newlines (4096B chunk overlap)
  -H, -fh                     Heuristic search (recovers partial surviving bytes)

{colorize("Target Layer (What to emit):", config.HINT_COLOR)}
  -f, --files                 Match regular files (default)
  -d, --dirs                  Match directories (or dirs containing hits with -s/-h)
  -f -d                       Match both files and directories
  -l, --files-with-matches    Print only paths of files containing matches

{colorize("Scope & Traversal Layer:", config.HINT_COLOR)}
  -r, --recursive             Traverse subdirectories recursively
  --nest <INT>                Max recursion depth (e.g. --nest 2)
  --dot                       Include hidden files & directories
  --no-dot                    Ignore hidden files & directories (default)
  --gitignore                 Respect .gitignore & .git/info/exclude (default inside git repos)
  --no-gitignore              Ignore .gitignore rules and scan repo files raw
  -xdev                       Do not cross filesystem mount boundaries

{colorize("Filtering & Pruning Layer:", config.HINT_COLOR)}
  -ext <ext,ext>              Filter by extension (e.g. -ext py,rs or -ext "png jpg")
  -x <pattern>                Exclude files matching wildcard (e.g. -x "*.log")
  -i <pattern>                Include only files matching wildcard (e.g. -i "*.py")
  -xd <pattern>               Exclude directories (e.g. -xd "__pycache__, .git")
  -id <pattern>               Include only directories matching pattern
  -b, --binary                Search binary files too (skipped by default)
  --min-size <SIZE>           Skip files smaller than SIZE (e.g. 10k, 1.5mb, 2g)
  --max-size <SIZE>           Skip files larger than SIZE
  -V, --invert                Invert match (find files that do NOT contain pattern)

{colorize("Limit & Paging Layer:", config.HINT_COLOR)}
  -m, --max <INT>             Stop after INT matches (default: 20 in terminal; unlimited in pipes)
  -a, --all                   Show all matches (no limit)
  --slow                      Step through matches 20-by-20 interactively
  -j, --threads <INT>         Set worker threads (default: auto)

{colorize("Output & Presentation:", config.HINT_COLOR)}
  -v, --verbose               Real-time diagnostic logs to stderr
  -q, --quiet                 Scripting mode (raw paths/offsets, no color)
  -c, --color                 Force color output even when piping
  --no-color                  Disable color completely
  --offset                    Show byte offset instead of line number
  -C, --context <INT>         Show context lines before and after matches
  --count                     Output total match count only
  --json                      Emit newline-delimited JSON (NDJSON)
  --help                      Show this manual
"""
    sys.stdout.write(help_text)
    sys.stdout.flush()

class PGRFParser(argparse.ArgumentParser):
    def error(self, message):
        sys.stderr.write(f"pgrf error: {message}\n")
        sys.exit(2)

def build_parser():
    parser = PGRFParser(add_help=False)

    parser.add_argument("pattern", nargs="?", default=None)
    parser.add_argument("paths", nargs="*", default=[])

    # Payload & Case Sensitivity
    parser.add_argument("-S", "--case-sensitive", action="store_true", dest="case_sensitive")
    parser.add_argument("-I", "--ignore-case", action="store_true", dest="ignore_case")
    parser.add_argument("-s", "--string", action="store_true")
    parser.add_argument("-h", "--hex", action="store_true")
    parser.add_argument("-re", "--re", "-e", "-E", "--regex", action="store_true", dest="regex")
    parser.add_argument("--dotall", action="store_true")
    parser.add_argument("-H", "-fh", "--heuristic", action="store_true")
    parser.add_argument("--heuristic-min-len", type=int, default=config.DEFAULT_HEURISTIC_MIN_LEN)

    # Target Selection
    parser.add_argument("-f", "--files", action="store_true")
    parser.add_argument("-d", "--dirs", "--directories", action="store_true", dest="dirs")
    parser.add_argument("-l", "--files-with-matches", action="store_true", dest="files_with_matches")

    # Scope & Traversal
    parser.add_argument("-r", "--recursive", action="store_true")
    parser.add_argument("--nest", "--max-depth", type=int, default=0, dest="nest")
    parser.add_argument("--dot", action="store_true")
    parser.add_argument("--no-dot", action="store_true")
    parser.add_argument("--gitignore", action="store_true", dest="opt_gitignore")
    parser.add_argument("--no-gitignore", action="store_true", dest="opt_no_gitignore")
    parser.add_argument("-xdev", "--one-file-system", action="store_true")

    # Filters
    parser.add_argument("-ext", "--ext", dest="ext", default=None)
    parser.add_argument("-x", "--exclude", action="append", default=[])
    parser.add_argument("-i", "--include", action="append", default=[])
    parser.add_argument("-xd", "--exclude-dir", action="append", default=[])
    parser.add_argument("-id", "--include-dir", action="append", default=[])
    parser.add_argument("-b", "--binary", action="store_true")
    parser.add_argument("--min-size", default=None)
    parser.add_argument("--max-size", default=None)
    parser.add_argument("-V", "--invert", action="store_true")

    # Flow & Limits
    parser.add_argument("-m", "--max", type=int, default=None, dest="max_matches")
    parser.add_argument("-a", "--all", action="store_true")
    parser.add_argument("--slow", action="store_true")
    parser.add_argument("-j", "--threads", default=config.THREADS)

    # Output
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("-q", "--quiet", action="store_true")
    parser.add_argument("-c", "--color", action="store_true")
    parser.add_argument("--no-color", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--offset", action="store_true")
    parser.add_argument("--line", action="store_true")
    parser.add_argument("-C", "--context", type=int, default=0)
    parser.add_argument("--count", action="store_true")
    parser.add_argument("--help", action="store_true")

    return parser
