# `pgrf` — Complete Technical & User Documentation

This document serves as the exhaustive reference for `pgrf`—covering its orthogonal architecture, search algorithms, `.gitignore` filtering engine, NDJSON schema, Linux VFS optimizations, interactive workflows, and edge-case guarantees.

---

## Table of Contents

1. [Architecture & Module Breakdown](#1-architecture--module-breakdown)
2. [The 4-Layer Orthogonal Query Model](#2-the-4-layer-orthogonal-query-model)
3. [Payload Modes, Regex Semantics & Coming from `grep`](#3-payload-modes-regex-semantics--coming-from-grep)
4. [Heuristic Partial-Match Engine (`-H` / `-fh`)](#4-heuristic-partial-match-engine--h---fh)
5. [Interactive Flow: Inward $\rightarrow$ Outward Cascade & `--slow` Mode](#5-interactive-flow-inward--outward-cascade----slow-mode)
6. [Terminal Auto-Fitting, Pipe Mode & NDJSON Schema](#6-terminal-auto-fitting-pipe-mode--ndjson-schema)
7. [Performance, VFS Optimizations, Symlinks & `.gitignore` Engine](#7-performance-vfs-optimizations-symlinks--gitignore-engine)
8. [Size Units, Extensions & Wildcard Rules](#8-size-units-extensions--wildcard-rules)
9. [Configuration Reference (`config.py`)](#9-configuration-reference-configpy)
10. [Comprehensive Cookbook](#10-comprehensive-cookbook)

---

## 1. Architecture & Module Breakdown

`pgrf` is engineered strictly on top of Python 3's standard library (`os`, `sys`, `re`, `math`, `signal`, `unicodedata`, `fnmatch`, `concurrent.futures`, `json`), eliminating third-party installation friction across Linux distributions and CPU architectures.

```text
pgrf/
├── pgrf                    # Executable launcher; sets sys.path and installs kernel-level SIGINT handler
├── config.py               # Python-native configuration constants and extension aliases
├── install.sh              # Installs global executable wrapper into ~/.local/bin/pgrf
├── tests/
│   ├── test_pgrf.py        # Core boundary & regression tests
│   ├── test_exhaustive.py  # 1,600+ fuzzing tests (hex permutations, UTF-8 bounds, chunk splits)
│   └── test_combinations.py# 400+ combinatorial matrix assertions across all flag/scope permutations
└── src/
    ├── __init__.py         # Package marker
    ├── cli.py              # Argument parser, flag validation, and quick-start help renderer
    ├── main.py             # High-level orchestration, disambiguation, and Inward/Outward loop
    ├── engine.py           # Multi-core ProcessPoolExecutor dispatcher, batching, --slow & deduplication
    ├── scanner.py          # os.scandir() d_type walker, inode loop guard, O_NOATIME, size/ext filters
    ├── ignore.py           # Pure-Python gitignore & gitdir/commondir info/exclude compiler
    ├── stream.py           # 1 MiB chunked reader, overlap tails, UTF-8 edge snapping, newline counter
    ├── matcher.py          # Forgiving hex normalizer, regex compiler, and null-byte binary detector
    ├── heuristic.py        # Bidirectional sliding-window decay and Shannon entropy noise filter
    ├── terminal.py         # TTY/pipe detection, tab expansion, wide-char sizing, path truncation
    └── outward.py          # Relative path formatting and interactive cascade prompts
```

---

## 2. The 4-Layer Orthogonal Query Model

Rather than forcing complex expression trees, every query composes across four independent layers:

```text
[1. Traversal] ──► [2. Filter] ──► [3. Target] ──► [4. Payload]
  (-r, --nest)      (-ext, -x)      (-f, -d, -l)   (-s, -h, -re, -H)
```

### Target Layer Composition Matrix

| Flags | Target Evaluated | Behavior |
| :--- | :--- | :--- |
| *(None)* + Pattern | File Contents | Searches file contents (case-insensitive text, skips binaries). |
| `-f` + Pattern *(no `-s`/`-h`/`-re`/`-l`)* | File Names | Matches file names using wildcards (`*`, `?`, `[]`) or substrings. |
| `-d` + Pattern *(no `-s`/`-h`/`-re`)* | Directory Names | Matches directory names. |
| `-f -d` + Pattern *(no `-s`/`-h`/`-re`)* | File & Dir Names | Emits both matching files and matching directories. |
| `-l` + Pattern | **Files-With-Matches** | Searches file contents and emits each matching file path once (early-breaks per file on hit #1; ignores `--offset`). |
| `-l -f` + Pattern | **Files-With-Matches** | Redundant agreement; behaves identically to `-l`. |
| `-l -d` | *(Error)* | Mutually exclusive; exits `2` (`use -d -s for directory-as-match`). |
| `-d -s "TEXT"` / `-d -h "HEX"` | **Directory-as-Match** | Searches file contents, emits **containing parent directory** once per folder. |
| `-f -d -s "TEXT"` | **Union Mode** | Emits `[DIR] /path/` header alongside individual file match lines (or file paths with `-l`). |
| `-V` (`--invert`) + Pattern | Negative Filter | Emits file paths that do **not** contain the pattern anywhere (`-l -V` behaves identically to `-V`, scanning non-matching files to EOF). |

### Smart Path vs. Pattern Disambiguation
If structural flags (`-f` or `-d`) are passed with a single positional argument that resolves to an existing directory or contains `/` (e.g., `pgrf -d ~/Projects`), `pgrf` recognizes the argument as `[PATH]` rather than a search pattern and lists all matching entries inside that path.

Similarly, passing filter flags (`-ext`, `--min-size`, `--max-size`, `-i`, `-x`) with no positional pattern automatically switches into clean file-listing mode rather than scanning for an empty string.

---

## 3. Payload Modes, Regex Semantics & Coming from `grep`

### 3.1 Literal String Mode (Default / `-s`)
- **Case-Insensitive Default:** Patterns match regardless of casing (`"threads"` matches `THREADS`, `Threads`, `threads`).
- **Case-Sensitive Override (`-S`):** Compiles directly to raw `bytes` using CPython's vectorized C-level `bytes.find()` for maximum memory bandwidth.
- **Ignore-Case Override (`-I`):** Explicitly forces case-insensitive matching (overrides `CASE_SENSITIVE = True` in `config.py`).

### 3.2 Forgiving Hexadecimal Mode (`-h`)
The hex parser accepts arbitrary formatting conventions and normalizes them into immutable `bytes`:
- Strips `0x`, `0X`, and `\x` prefixes.
- Strips spaces, commas, tabs, colons, and newlines.
- **Bare `pgrf -h`:** Running `pgrf -h` with no other arguments prints quick help cleanly (`exit 0`). Passing `-h` with invalid hex still fails with `exit 2`.
- **Automatic Binary Scanning:** Passing `-h` implicitly enables `-b` (`--binary`).

### 3.3 Regular Expression Mode (`-re`, `-e`, `-E`, `--regex`)
- Backed by Python's `re` engine compiled directly over byte streams with `re.MULTILINE` by default (plus `re.IGNORECASE` unless `-S` is supplied).
- **Line-Oriented by Default:** `^` and `$` match individual line boundaries, and `.` does **not** cross newlines unless `--dotall` is passed.
- **Byte-Mode Caveat:** Because regex runs over raw byte buffers, character classes such as `\d`, `\w`, and `\s` are ASCII-only. Use explicit byte ranges (e.g., `[^\x00-\x7F]`) when matching arbitrary non-ASCII UTF-8 bytes.
- **Chunk-Overlap Limit (`4,096` bytes):** Regex patterns use a `4,096`-byte overlap window across 1 MiB read chunks. In `--dotall` mode (or single very long lines), regex matches spanning strictly more than `4,096` bytes across a 1 MiB chunk boundary will not match.

### 3.4 Binary Detection (`-b`)
By default, `pgrf` inspects the first `1,024` bytes (`config.BINARY_PROBE_SIZE`) of every regular file. If a null byte (`0x00`) is detected, the file is silently skipped. Passing `-b` disables this probe so executables, archives, and disk images are scanned cleanly.

### 3.5 Note for Users Coming from `grep`
- `-h` means **hex search** (not help — use `--help`, though bare `pgrf -h` prints help).
- `-b` means **binary scan** (not byte-offset — use `--offset`).
- `-l --count` emits a single global integer representing the total count of **unique matching files** (diverging from GNU `grep -l -c` where `-l` suppresses the count entirely to print filenames).
- `-e` and `-E` map to **Python regex** (same as `-re`).
- `-v` means **verbose logging** to `stderr` (use `-V` for invert match).
- `-x` means **exclude** files (matching companion conventions), not exact line match.
- Searches are **case-insensitive by default** (use `-S` for strict case sensitivity).

---

## 4. Heuristic Partial-Match Engine (`-H` / `-fh`)

When exact matching fails inside a file, `-H` engages a sliding-window substring decay engine to locate surviving fragments (useful for recovering partially truncated strings, modified binaries, or corrupted records).

### Mechanism & Interactions
1. **Exact First:** If an exact match exists inside a file, heuristic fallback does not trigger on that file, preventing redundant fragment spam.
2. **Sliding Window Decay:** Generates candidate sub-slices shrinking from length $M - 1$ down to `--heuristic-min-len` (default `4` bytes), scanning prefixes, internal windows, and suffixes.
3. **Shannon Entropy Gate:** Before searching a fragment, `pgrf` computes its normalized Shannon entropy:
   $$H(X) = -\frac{1}{8}\sum_{i=0}^{255} p_i \log_2(p_i)$$
   Fragments scoring below `0.2` (e.g., repeated `0x00` padding, `    ` whitespace runs) are discarded immediately.
4. **Proximity Deduplication:** Overlapping fragments at the same offset are suppressed, outputting only the longest surviving sequence tagged with its survival ratio:
   ```text
   src/matcher.py:7: [Heuristic 13/19] def parse_hex_string(hex_input: str) -> bytes:
   ```
5. **Interaction with `-V` (`--invert`):** When `-V` and `-H` are combined, heuristic hits count as matches—meaning a file containing only a surviving heuristic fragment will be suppressed by `-V`.

---

## 5. Interactive Flow: Inward $\rightarrow$ Outward Cascade & `--slow` Mode

### 5.1 The Three-Stage Expansion Cascade
When running interactively (`stdin` and `stdout` attached to a TTY) and a search yields `0` hits:

1. **Single File $\rightarrow$ Containing Folder (`[Y/n]`):**  
   If a file path was targeted (`pgrf "threads" config.py`), prompts:
   ```text
   No matches found in config.py
   [?] Search the rest of this folder (./ - pgrf)? [Y/n]
   ```
2. **Directory (Non-Recursive) $\rightarrow$ Inward Subfolders (`[Y/n]`):**  
   If `-r` was omitted and subfolders exist, prompts:
   ```text
   No matches found in ./
   [?] Search deeper into subfolders (inward)? [Y/n]
   ```
3. **Directory (Recursive Exhausted) $\rightarrow$ Outward Parent (`[y/N]`):**  
   Prompts to step up one parent directory level (`../`, `../../`, etc.):
   ```text
   No matches found in ./
   [?] Search parent folder (.. - GitHub_Projects)? [y/N]
   ```
   *(Outward escalation defaults to `N` because the parent scope is usually much larger than the invocation directory, preventing accidental whole-drive scans on reflex `Enter`.)*

In non-interactive pipelines or scripts, prompts are completely skipped and `pgrf` exits with status `1`.

### 5.2 Anti-Explosion Limit & Explicit `-m` Truncation Signal
- **Interactive TTY Default:** Stops at **20 matches** (`config.DEFAULT_MAX_MATCHES`) and prints `[--max reached] Showing 20 matches. Use --all, or --max 25 to expand.`
- **Automatic `--count` Precedence:** `--count` unconditionally enables `--all` to return the true global total (or total matching files when paired with `-l`, consistent with `-d -s --count` and `-V --count`). If `-m`/`--max` was also explicitly passed alongside `--count`, `pgrf` emits an unconditional one-line diagnostic to `stderr`: `pgrf: --count ignores -m/--max; counting all matches`.
- **Automatic Pipe Lift:** When `stdout` is piped (`not isatty()`) and `-m` was not explicitly passed, the 20-cap is lifted automatically so pipelines never truncate silently.
- **Explicit `-m <N>` Truncation Contract:** If the user explicitly passes `-m <N>` (without `--count`) and the run halts early on the cap, `pgrf` exits `0` and writes a single diagnostic line to `stderr`:
  ```text
  pgrf: stopped at 20 matches; results incomplete
  ```
  *(Note: `-q` suppresses color and prompts, not this diagnostic; use `2>/dev/null` in scripts if unwanted.)*

### 5.3 `--slow` Interactive Paging
When `--slow` is passed, `pgrf` pauses every 20 matches. On multi-batch trees (> 64 files), intermediate batches display:
```text
[--slow] 20 matches shown. Press Enter to continue (up to 20), or 'q' to stop:
```
Once traversal completes onto the final batch and background workers have drained, the prompt displays the exact remaining count:
```text
[--slow] 40 matches shown. Press Enter for the last 14 matches, or 'q' to stop:
```

---

## 6. Terminal Auto-Fitting, Pipe Mode & NDJSON Schema

### 6.1 Interactive Terminal vs. Piped Mode
- **Interactive TTY (`sys.stdout.isatty() == True`):**
  - Left-truncates ultra-long paths (`…/Notepad Log/file.txt`) so at least 35 columns remain for content.
  - Expands tabs (`\t` $\rightarrow$ 4 spaces) and replaces control characters (`< 0x20`, `0x7f`) with `.`.
  - Accounts for double-width East Asian/emoji columns via `unicodedata.east_asian_width()`.
  - Snaps `±512` byte snippet edges forward/backward to exact UTF-8 codepoint boundaries before decoding, preventing stray `` edge characters while guaranteeing exact highlight coordinates.
- **Piped / Clipboard Mode (`not isatty()`):**
  - Strips all ANSI color escape sequences (`\033[...]`).
  - Lifts the default 20-match cap automatically (unless `-m` was passed).
  - Never truncates file paths or line contents.
  - Suppresses all interactive prompts and `[--max reached]` footers.

### 6.2 Structured NDJSON Schema (`--json`)
When `--json` is passed, each record is a single-line JSON object. `"line"` is `null` exclusively in `-h` (hex) mode; in all text/regex modes (including with `--offset`), `"line"` is a 1-based integer. Path-only target modes (`-l`, `-f`, `-V`) omit `"line"` and `"offset"`.

| Mode | Emitted JSON Fields |
| :--- | :--- |
| **Text / Hex Exact Hit** | `{"type": "match", "match_type": "exact", "path": str, "line": int \| null, "offset": int, "match": str}` |
| **Heuristic Hit (`-H`)** | Same as above, with `"match_type": "heuristic"`, `"heuristic_matched_bytes": int`, `"heuristic_total_bytes": int` |
| **Context (`-C <N>`)** | Adds `"context_before": [str, ...]`, `"context_after": [str, ...]` to match records |
| **Files-With-Matches (`-l`)** | `{"type": "file", "match_type": "exact" \| "heuristic", "path": str}` *(adds heuristic byte counts if heuristic)* |
| **Dir-as-Match (`-d -s`)** | `{"type": "dir", "match_type": "exact", "path": str, "triggered_by": str}` |
| **Name-Only (`-f` / `-d`)** | `{"type": "file" \| "dir", "match_type": "name", "path": str}` |
| **Invert (`-V`)** | `{"type": "file", "match_type": "invert", "path": str}` |
| **Count (`--count --json`)** | `{"count": int}` *(counts matching files when paired with `-l`)* |

---

## 7. Performance, VFS Optimizations, Symlinks & `.gitignore` Engine

### 7.1 `.gitignore` Filtering Rules (`--gitignore` / `--no-gitignore`)
- **Scoped Per-Path Activation:** For each `[PATH]` argument passed, `pgrf` walks upward once looking for a `.git` marker. `.git` may be a directory (standard repository) or a file (`gitdir: ...` — worktrees and submodules); both are detected. When querying multiple paths (e.g., `pgrf -r "TODO" ~/repo-a ~/not-a-repo ~/repo-b`), each path resolves its own `.git` context independently. Outside git repositories, `pgrf` performs zero ignore-file checks and behaves completely raw.
- **Sources Read:** `info/exclude` (resolved via `.git/info/exclude`, or via `gitdir:` / `commondir` in worktrees and submodules) plus per-directory `.gitignore` files scoped to their respective subtrees. Global `~/.config/git/ignore` is omitted in v1.
- **Nested Override Semantics:** Rules from a nested `.gitignore` take precedence over rules from any ancestor `.gitignore` for paths within its directory (last matching rule wins, including `!` re-inclusion).
- **Supported Grammar:**
  - `#` comments, trailing unescaped space trimming, `\#` / `\!` escaping.
  - `!` negation.
  - Leading `/` and internal `/` path anchoring relative to the `.gitignore`'s directory.
  - Trailing `/` directory-only matching.
  - `**` recursive globs (`**/foo`, `foo/**`, `a/**/b`), `*`, `?`, and standard `[...]` character classes.
- **Known Grammar Limits:** Once an ignored parent directory (e.g., `node_modules/`) is pruned from traversal, `pgrf` does not descend inside it to evaluate cross-directory `!` re-inclusion rules.
- **Diagnostics & Escape Hatch:** When `-v` (`--verbose`) is active, the startup log emits the detected `.git` root (or `off (no .git)` / `disabled`). Explicitly targeting a single file bypasses directory ignore rules, and passing `--no-gitignore` disables all ignore-file filtering globally.

### 7.2 VFS & Symlink Policy
- **`os.scandir()` (`getdents64`):** Extracts `d_type` directly from kernel directory entries, avoiding extra `stat()` syscalls during recursive tree pruning.
- **`os.O_NOATIME`:** Opens files with `O_NOATIME` (falling back cleanly to `O_RDONLY` on `PermissionError`), preventing NVMe/SSD inode write amplification during massive scans.
- **`os.posix_fadvise()`:** Issues `POSIX_FADV_SEQUENTIAL` wrapped in `hasattr` + `try/except OSError` to gracefully support exotic filesystems while maximizing Linux page-cache readahead on `ext4`/`btrfs`/`xfs`.
- **Symlink Policy:** Recursive `-r` traversal does **not** follow symbolic links (`follow_symlinks=False`), avoiding cycles and duplicate hits. Explicitly passed root symlink arguments (`pgrf "foo" symlink_target`) are resolved normally, and an `(st_dev, st_ino)` visited set prevents directory loop cycles.
- **Lazy Multi-Core Batches & Instant `Ctrl+C`:** Streams files in batches of 64 to `ProcessPoolExecutor` (`-j auto`), bypassing pool startup completely on $\le 5$ files. Child workers ignore `SIGINT` while the parent catches `SIGINT`, kills worker PIDs, and exits via `os._exit(130)` to prevent `atexit` thread hangs.

---

## 8. Size Units, Extensions & Wildcard Rules

### Size Syntax (`--min-size`, `--max-size`)
Case-insensitive, supports decimals (floored to bytes), and defaults to raw bytes if unit is omitted:
- `B`: $1$ byte · `K`/`KB`/`KiB`: $1,024$ · `M`/`MB`/`MiB`: $1,048,576$ · `G`/`GB`/`GiB`: $1,073,741,824$ · `T`/`TB`/`TiB`: $1,099,511,627,776$

### Extensions (`-ext`, `--ext`)
Accepts spaces or commas, with or without leading dots, case-insensitive. Leading dots (`-ext .c`) match that literal extension only; bare names (`-ext c`) expand `config.EXT_ALIASES` (`web`, `c`, `python`, `rust`).

### Include / Exclude Patterns (`-i`, `-x`, `-id`, `-xd`)
Uses POSIX shell wildcards (`*`, `?`, `[seq]`, `[!seq]`) matched against both **entry name** and **full path**. Comma-separated or repeatable.

---

## 9. Configuration Reference (`config.py`)

`install.sh` generates `~/.local/bin/pgrf` pointing directly to your cloned repository directory, so `config.py` is read from the repository root at runtime. *(Tip: keep local customizations tracked on a local branch or stash before running `git pull` if upstream `config.py` changes.)*

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `THREADS` | `'auto'` | `'auto'` uses `os.cpu_count()`, or set integer (e.g., `1` for serial). |
| `CASE_SENSITIVE` | `False` | Set `True` to invert default behavior to case-sensitive. |
| `DEFAULT_MAX_MATCHES` | `20` | Default TTY match cap before `--max reached` footer appears. |
| `DEFAULT_HEURISTIC_MIN_LEN` | `4` | Minimum byte length for `-H` partial recovery. |
| `CHUNK_SIZE` | `1048576` | Stream read chunk size (1 MiB). |
| `BINARY_PROBE_SIZE` | `1024` | Initial bytes checked for `0x00` to skip binary files. |
| `IGNORE_HIDDEN` | `True` | Skip `.` files/folders by default (`--dot` overrides). |
| `RESPECT_IGNORE_FILES` | `True` | Respect `.gitignore` & `.git/info/exclude` inside git repos (`--no-gitignore` overrides). |
| `DATE_FORMAT` | `"%d-%m-%Y %H:%M:%S"` | Timestamp format used by `-v` verbose mode. |
| `EXT_ALIASES` | `dict` | Expandable shorthand extension groups (`web`, `c`, `python`, `rust`). |

---

## 10. Comprehensive Cookbook

### Text, Codebases & `.gitignore` Control
```bash
# Search current dir (case-insensitive, skips binaries & gitignored dirs e.g. node_modules/ when ignored by .gitignore)
pgrf -r "TODO"

# Print only unique file paths containing matches (stops scanning each file at hit #1)
pgrf -r -l "TODO"

# Count how many distinct files contain matches
pgrf -r -l --count "TODO"

# Opt out of .gitignore inside a repo to scan ignored build outputs / logs / caches too
pgrf -r --no-gitignore "TODO"

# Strict case-sensitive search recursively in C/C++ files
pgrf -r -S -ext c "MALLOC" ~/src

# Show 2 lines of context before and after every match
pgrf -r -C 2 "DEFAULT_MAX_MATCHES"

# Count total matches across the whole project (automatically bypasses 20-cap and -m)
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
# Pipe complete results to Wayland clipboard (20-cap lifted & ANSI stripped)
pgrf -r "TODO" src/ | wl-copy

# Emit raw file:line coordinates in quiet mode
pgrf -q -r "import os" src/

# Stream structured NDJSON hits directly into jq
pgrf -r --json "MatcherError" src/ | jq '{file: .path, line: .line, type: .match_type}'

# Read and filter standard input streams
journalctl -n 500 | pgrf "failed" -

# Live 1-second throttled verbose scan showing active gitignore root
pgrf -r -v "target_string" ~/GitHub_Projects/pgrf
```
