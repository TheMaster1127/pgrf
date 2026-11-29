# `pgrf` — Complete Technical & User Documentation

This document serves as the exhaustive reference for `pgrf`—covering its orthogonal architecture, search algorithms, Linux VFS optimizations, interactive workflows, and edge-case guarantees.

---

## Table of Contents

1. [Architecture & Module Breakdown](#1-architecture--module-breakdown)
2. [The 4-Layer Orthogonal Query Model](#2-the-4-layer-orthogonal-query-model)
3. [Payload Modes & Parsers](#3-payload-modes--parsers)
4. [Heuristic Partial-Match Engine (`-H` / `-fh`)](#4-heuristic-partial-match-engine--h---fh)
5. [Interactive Flow: Inward $\rightarrow$ Outward Cascade & `--slow` Mode](#5-interactive-flow-inward--outward-cascade----slow-mode)
6. [Terminal Auto-Fitting & Pipe Safety](#6-terminal-auto-fitting--pipe-safety)
7. [Performance, VFS Optimizations & Multi-Core Engine](#7-performance-vfs-optimizations--multi-core-engine)
8. [Size Units, Extensions & Wildcard Rules](#8-size-units-extensions--wildcard-rules)
9. [Configuration Reference (`config.py`)](#9-configuration-reference-configpy)
10. [Comprehensive Cookbook](#10-comprehensive-cookbook)

---

## 1. Architecture & Module Breakdown

`pgrf` is engineered strictly on top of Python 3's standard library (`os`, `sys`, `re`, `math`, `signal`, `unicodedata`, `fnmatch`, `concurrent.futures`, `json`), eliminating third-party installation friction across Linux distributions and CPU architectures.

```text
pgrf/
├── pgrf              # Executable launcher; sets sys.path and installs kernel-level SIGINT handler
├── config.py         # Python-native configuration constants and extension aliases
├── install.sh        # Installs global executable wrapper into ~/.local/bin/pgrf
└── src/
    ├── __init__.py   # Package marker
    ├── cli.py        # Argument parser, flag validation, and quick-start help renderer
    ├── main.py       # High-level orchestration, disambiguation, and Inward/Outward loop
    ├── engine.py     # Multi-core ProcessPoolExecutor dispatcher, batching, --slow & deduplication
    ├── scanner.py    # os.scandir() d_type walker, inode loop guard, O_NOATIME, size/ext filters
    ├── stream.py     # 1 MiB chunked reader, overlap tails, UTF-8 window slicing, newline counter
    ├── matcher.py    # Forgiving hex normalizer, regex compiler, and null-byte binary detector
    ├── heuristic.py  # Bidirectional sliding-window decay and Shannon entropy noise filter
    ├── terminal.py   # TTY/pipe detection, tab expansion, wide-char sizing, path truncation
    └── outward.py    # Relative path formatting and interactive cascade prompts
```

---

## 2. The 4-Layer Orthogonal Query Model

Rather than forcing complex expression trees, every query composes across four independent layers:

```text
[1. Traversal] ──► [2. Filter] ──► [3. Target] ──► [4. Payload]
  (-r, --nest)      (-ext, -x)      (-f, -d)      (-s, -h, -re, -H)
```

### Target Layer Composition Matrix

| Flags | Target Evaluated | Behavior |
| :--- | :--- | :--- |
| *(None)* + Pattern | File Contents | Searches file contents (case-insensitive text, skips binaries). |
| `-f` + Pattern *(no `-s`/`-h`/`-re`)* | File Names | Matches file names using wildcards (`*`, `?`, `[]`) or substrings. |
| `-d` + Pattern *(no `-s`/`-h`/`-re`)* | Directory Names | Matches directory names. |
| `-f -d` + Pattern *(no `-s`/`-h`/`-re`)* | File & Dir Names | Emits both matching files and matching directories. |
| `-d -s "TEXT"` / `-d -h "HEX"` | **Directory-as-Match** | Searches file contents, emits **containing parent directory** once per folder. |
| `-f -d -s "TEXT"` | **Union Mode** | Emits `[DIR] /path/` header alongside individual file match lines. |
| `-V` (`--invert`) + Pattern | Negative Filter | Emits file paths that do **not** contain the pattern anywhere. |

### Smart Path vs. Pattern Disambiguation
If structural flags (`-f` or `-d`) are passed with a single positional argument that resolves to an existing directory or contains `/` (e.g., `pgrf -d ~/Projects`), `pgrf` recognizes the argument as `[PATH]` rather than a search pattern and lists all matching entries inside that path.

Similarly, passing filter flags (`-ext`, `--min-size`, `--max-size`, `-i`, `-x`) with no positional pattern automatically switches into clean file-listing mode rather than scanning for an empty string.

---

## 3. Payload Modes & Parsers

### 3.1 Literal String Mode (Default / `-s`)
- **Case-Insensitive Default:** Patterns match regardless of casing (`"threads"` matches `THREADS`, `Threads`, `threads`).
- **Case-Sensitive Override (`-S`):** Compiles directly to raw `bytes` using CPython's vectorized C-level `bytes.find()` for maximum memory bandwidth.

### 3.2 Forgiving Hexadecimal Mode (`-h`)
The hex parser accepts arbitrary formatting conventions and normalizes them into immutable `bytes`:
- Strips `0x`, `0X`, and `\x` prefixes.
- Strips spaces, commas, tabs, colons, and newlines.
- Examples that all compile identically to `b'\x7fELF'`:
  - `"7F454C46"`
  - `"7f 45 4c 46"`
  - `"0x7F 0x45 0x4C 0x46"`
  - `"7f, 45, 4c, 46"`
- **Automatic Binary Scanning:** Passing `-h` implicitly enables `-b` (`--binary`).
- **Clean Error Reporting:** Odd lengths or invalid characters (e.g., `0x7G`) fail immediately with a single-line human diagnostic rather than a Python stack trace.

### 3.3 Regular Expression Mode (`-re`, `-e`, `-E`, `--regex`)
- Backed by Python's full `re` engine compiled directly over byte streams (`re.DOTALL`, plus `re.IGNORECASE` unless `-S` is supplied).
- Supports lookaheads `(?=...)`, negative lookaheads `(?!...)`, lookbehinds `(?<=...)`, backreferences, and non-greedy quantifiers.
- Enforces a **4,096-byte chunk overlap tail** so regex hits crossing 1 MiB chunk boundaries are preserved accurately.

### 3.4 Binary Detection (`-b`)
By default, `pgrf` inspects the first `1,024` bytes (`config.BINARY_PROBE_SIZE`) of every regular file. If a null byte (`0x00`) is detected, the file is silently skipped. Passing `-b` disables this probe so executables, archives, and disk images are scanned cleanly.

---

## 4. Heuristic Partial-Match Engine (`-H` / `-fh`)

When exact matching fails inside a file, `-H` engages a sliding-window substring decay engine to locate surviving fragments (useful for recovering partially truncated strings, modified binaries, or corrupted records).

### Mechanism
1. **Exact First:** If an exact match exists inside a file, heuristic fallback does not trigger on that file, preventing redundant fragment spam.
2. **Sliding Window Decay:** Generates candidate sub-slices shrinking from length $M - 1$ down to `--heuristic-min-len` (default `4` bytes), scanning prefixes, internal windows, and suffixes.
3. **Shannon Entropy Gate:** Before searching a fragment, `pgrf` computes its normalized Shannon entropy:
   $$H(X) = -\frac{1}{8}\sum_{i=0}^{255} p_i \log_2(p_i)$$
   Fragments scoring below `0.2` (e.g., repeated `0x00` padding, `    ` whitespace runs) are discarded immediately to suppress false positives.
4. **Proximity Deduplication:** Overlapping fragments at the same byte offset are suppressed, outputting only the longest surviving sequence tagged with its survival ratio:
   ```text
   src/matcher.py:7: [Heuristic 13/19] def parse_hex_string(hex_input: str) -> bytes:
   ```

---

## 5. Interactive Flow: Inward $\rightarrow$ Outward Cascade & `--slow` Mode

### 5.1 The Three-Stage Expansion Cascade
When running interactively (`stdin` and `stdout` attached to a TTY) and a search yields `0` hits:

1. **Single File $\rightarrow$ Containing Folder:**  
   If a file path was targeted (`pgrf "threads" config.py`), prompts:
   ```text
   No matches found in config.py
   [?] Search the rest of this folder (./ - pgrf)? [Y/n]
   ```
2. **Directory (Non-Recursive) $\rightarrow$ Inward Subfolders:**  
   If `-r` was omitted and subfolders exist, prompts:
   ```text
   No matches found in ./
   [?] Search deeper into subfolders (inward)? [Y/n]
   ```
3. **Directory (Recursive Exhausted) $\rightarrow$ Outward Parent:**  
   Prompts to step up one parent directory level (`../`, `../../`, etc.) until hits are found or the filesystem root is reached:
   ```text
   No matches found in ./
   [?] Search parent folder (.. - GitHub_Projects)? [Y/n]
   ```

Pressing `Enter` or `y` advances; pressing `n` or `Ctrl+C` exits immediately. In non-interactive pipelines or scripts, prompts are completely skipped and `pgrf` exits with status `1`.

### 5.2 Anti-Explosion Limit & Dynamic Hint
Default output halts at **20 matches** (`config.DEFAULT_MAX_MATCHES`), printing:
```text
[--max reached] Showing 20 matches. Use --all, or --max 25 to expand.
```
The suggested `--max` parameter is dynamically calculated as `current_limit + 5`.

### 5.3 `--slow` Interactive Paging
When `--slow` is passed, `pgrf` pauses every 20 matches. If background worker processes have already resolved the remaining queued files, the prompt reports the exact count left:
```text
[--slow] 40 matches shown. Press Enter for the last 14 matches, or 'q' to stop:
```

---

## 6. Terminal Auto-Fitting & Pipe Safety

`pgrf` alters presentation strictly based on `sys.stdout.isatty()` and flags (`-c`, `--no-color`, `-q`):

### Interactive Terminal Mode (`TTY`)
1. **Dynamic Width Tracking:** Queries `os.get_terminal_size().columns`.
2. **Long Path Protection:** If a deeply nested file path consumes nearly the entire terminal width, `pgrf` left-truncates the displayed path (`…/Notepad Log/file.txt`) so at least 35 columns remain for match context, preventing line spillover.
3. **Tab & Control Sanitization:** Replaces `\t` with 4 spaces and unprintable control bytes (`< 0x20`, `0x7f`) with `.` so binary scans (`-b`) never corrupt terminal state.
4. **Wide Unicode Accounting:** Uses `unicodedata.east_asian_width()` to measure double-width CJK characters and emojis accurately.
5. **Bounded `±512` Byte Windowing:** On massive single-line files (e.g., 50 MB minified `.json`), only a `±512` byte slice around each match is decoded into UTF-8, guaranteeing exact UTF-8 character coordinates for red highlighting while keeping memory usage constant.

### Piped / Clipboard Mode (`not isatty()`, e.g., `| wl-copy`)
- Strips all ANSI color escape sequences.
- Never truncates file paths or line contents.
- Emits clean `path:line:content` (or `path:0xoffset:hex`) records.
- Suppresses all prompts and `--max reached` footers.

---

## 7. Performance, VFS Optimizations & Multi-Core Engine

### Linux Syscall & Kernel Optimizations
- **`os.scandir()` (`getdents64`):** Extracts `d_type` directly from kernel directory entries, avoiding extra `stat()` syscalls during recursive tree pruning.
- **`os.O_NOATIME`:** Opens files with `O_NOATIME` (falling back cleanly to `O_RDONLY` on `PermissionError`), preventing NVMe/SSD inode write amplification during massive scans.
- **`os.posix_fadvise()`:** Issues `POSIX_FADV_SEQUENTIAL` prior to reading to engage aggressive Linux page-cache readahead.
- **Inode Cycle Prevention:** Tracks visited `(st_dev, st_ino)` pairs to safely prevent infinite traversal loops without overhead.

### Streaming Pipeline & Signal Handling
- **1 MiB Chunking with Exact Line Counting:** Maintains an incremental `total_newlines_before` accumulator and `last_emitted_offset` deduplicator across chunks, ensuring exact 1-based line numbers even inside multi-gigabyte files.
- **Lazy Multi-Core Batches:** Files are streamed in batches of 64 to a `ProcessPoolExecutor` (`-j auto`). Single-file and tiny searches bypass process spawning entirely for sub-10ms latency.
- **Smart Proximity Line Deduplication:** Prevents printing the same short code line multiple times when a keyword appears twice on one line, while allowing distinct distant hits (distance $\ge 120$ bytes) inside single-line minified files to emit normally.
- **Instant `Ctrl+C` Exit:** Workers ignore `SIGINT` while the parent catches `SIGINT`, terminates worker PIDs, and calls `os._exit(130)` directly at the kernel level—avoiding Python `atexit` thread-join hangs and tracebacks.

---

## 8. Size Units, Extensions & Wildcard Rules

### Size Syntax (`--min-size`, `--max-size`)
Case-insensitive, supports decimals (floored to bytes), and defaults to raw bytes if unit is omitted:
- `B`: $1$ byte
- `K`, `KB`, `KiB`: $1,024$ bytes
- `M`, `MB`, `MiB`: $1,048,576$ bytes
- `G`, `GB`, `GiB`: $1,073,741,824$ bytes
- `T`, `TB`, `TiB`: $1,099,511,627,776$ bytes

*Examples:* `500`, `1.5k`, `25mb`, `0.5g`.

### Extensions (`-ext`, `--ext`)
Accepts spaces or commas, with or without leading dots, case-insensitive:
```bash
pgrf -ext py,rs "main"
pgrf -ext ".png .jpg .webp" -f
pgrf -ext web "fetch("
```

### Include / Exclude Patterns (`-i`, `-x`, `-id`, `-xd`)
Uses POSIX shell wildcards (`*`, `?`, `[seq]`, `[!seq]`) matched against both the **entry name** and the **full path**. Multiple patterns may be comma-separated or repeated:
```bash
pgrf -r "token" -xd ".git, node_modules, __pycache__" -x "*.log, *.tmp"
```

---

## 9. Configuration Reference (`config.py`)

Edit `config.py` in the project directory to customize system-wide defaults:

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `THREADS` | `'auto'` | `'auto'` uses `os.cpu_count()`, or set integer (e.g., `1` for serial). |
| `CASE_SENSITIVE` | `False` | Set `True` to invert default behavior to case-sensitive. |
| `DEFAULT_MAX_MATCHES` | `20` | Default match cap before `--max reached` footer appears. |
| `DEFAULT_HEURISTIC_MIN_LEN` | `4` | Minimum byte length for `-H` partial recovery. |
| `CHUNK_SIZE` | `1048576` | Stream read chunk size (1 MiB). |
| `BINARY_PROBE_SIZE` | `1024` | Initial bytes checked for `0x00` to skip binary files. |
| `IGNORE_HIDDEN` | `True` | Skip `.` files/folders by default (`--dot` overrides). |
| `DATE_FORMAT` | `"%d-%m-%Y %H:%M:%S"` | Timestamp format used by `-v` verbose mode. |
| `EXT_ALIASES` | `dict` | Expandable shorthand extension groups (`web`, `c`, `python`, `rust`). |

---

## 10. Comprehensive Cookbook

### Text & Codebase Hunting
```bash
# Search current dir (case-insensitive, skips binaries, max 20 hits)
pgrf "connect_db"

# Strict case-sensitive search recursively in C/C++ files
pgrf -r -S -ext c "MALLOC" ~/src

# Show 2 lines of context before and after every match
pgrf -r -C 2 "DEFAULT_MAX_MATCHES" .

# Count total matches across the whole project without printing lines
pgrf -r --count "def " ~/GitHub_Projects/pgrf
```

### Filesystem Navigation (`find` Replacement)
```bash
# List all directories inside ~/GitHub_Projects
pgrf -d ~/GitHub_Projects

# List all PNG/JPG images larger than 2 MiB recursively
pgrf -r -f -ext png,jpg --min-size 2m ~/Pictures

# Find files named "config*" descending at most 2 levels deep
pgrf -r --nest 2 -f "config*" /etc

# Find folders containing any file referencing a specific API key
pgrf -r -d -s "STRIPE_LIVE_KEY" ~/projects

# Find files that do NOT contain a copyright header
pgrf -r -V -ext py "GPLv3" src/
```

### Binary, Hex & Reverse Engineering
```bash
# Scan /usr/local/bin for ELF binary headers (auto-enables binary mode)
pgrf -r -h "7F 45 4C 46" /usr/local/bin

# Search for x86_64 syscall instructions with flexible hex notation
pgrf -h "0x0F, 0x05" -m 10 /bin/ls

# Force text search inside a compiled binary and print byte offsets
pgrf -b --offset "GLIBC_2.34" /usr/bin/python3

# Recover partially altered or truncated signatures with Heuristic mode
pgrf -r -H --heuristic-min-len 6 "48 89 E5 48 83 EC 20" ~/firmware
```

### Scripting, Piping & Diagnostics
```bash
# Pipe clean results to Wayland clipboard (zero ANSI codes)
pgrf -r "TODO" src/ | wl-copy

# Emit raw file:line coordinates in quiet mode
pgrf -q -r "import os" src/

# Stream structured NDJSON hits directly into jq
pgrf -r --json "MatcherError" src/ | jq '{file: .path, line: .line}'

# Read and filter standard input streams
journalctl -n 500 | pgrf -I "failed" -

# Live 1-second throttled verbose scan across large directory trees
pgrf -r -v "target_string" ~/Storage
```
