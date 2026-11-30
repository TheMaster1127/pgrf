# pgrf configuration file (config.py)
import os

# --- CONCURRENCY & THREADING ---
# 'auto' automatically uses all logical CPU cores (e.g. 12 on Ryzen 8400F)
# Or set an explicit integer (e.g. 1 for single-threaded debugging)
THREADS = 'auto'

# --- SEARCH DEFAULTS ---
CASE_SENSITIVE = False          # Case-insensitive by default (override with -S)
DEFAULT_MAX_MATCHES = 20        # Default cutoff before the dynamic footer is shown
DEFAULT_HEURISTIC_MIN_LEN = 4   # Minimum surviving byte fragment for -H / -fh
CHUNK_SIZE = 1024 * 1024        # 1 MiB stream read buffer
BINARY_PROBE_SIZE = 1024        # Check first 1KB for null bytes

# --- TRAVERSAL DEFAULTS ---
IGNORE_HIDDEN = True            # Prune dotfiles and dotdirs by default (toggle via --dot)
RESPECT_IGNORE_FILES = True     # Respect .gitignore & .git/info/exclude inside git repos (--no-gitignore to opt out)
CROSS_FILESYSTEMS = False       # Do not cross mount boundaries by default (-xdev)

# --- PRESENTATION & FORMATTING ---
DATE_FORMAT = "%d-%m-%Y %H:%M:%S"   # European timestamp for -v logs
MATCH_COLOR = "\033[1;31m"          # Bold Red for matched pattern
PATH_COLOR = "\033[0;35m"           # Magenta for file paths
LINE_COLOR = "\033[0;32m"           # Green for line numbers / offsets
HINT_COLOR = "\033[0;36m"           # Cyan for footers and hints
RESET_COLOR = "\033[0m"

# --- DEFAULT EXTENSION ALIASES ---
EXT_ALIASES = {
    "web": ["html", "css", "js", "ts", "json"],
    "c": ["c", "h", "cpp", "hpp", "cc"],
    "python": ["py", "pyi"],
    "rust": ["rs"],
}
