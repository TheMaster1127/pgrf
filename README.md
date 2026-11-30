# `pgrf` — Pretty Grep, Reliable Find

`pgrf` is a fast, zero-dependency Linux command-line utility that unifies filesystem hunting (`find`) and pattern/byte-stream scanning (`grep`) into a single, predictable, human-friendly tool.

Written strictly in the **Python 3 Standard Library** (`python >= 3.10`), `pgrf` runs without external packages or compilation across all Linux architectures (`x86_64`, `aarch64`, 32-bit `ARM`, `riscv64`, and Android `Termux`).

---

## Table of Contents

1. [Key Features](#key-features)
2. [Installation](#installation)
3. [Synopsis](#synopsis)
4. [Quick Examples](#quick-examples)
5. [CLI Options Reference](#cli-options-reference)
6. [Configuration (`config.py`)](#configuration-configpy)
7. [Exit Codes](#exit-codes)
8. [Automated Test Suite](#automated-test-suite)
9. [Documentation](#documentation)
10. [License](#license)

---

## Key Features

- **Unified Search Model:** Replaces both `grep` and `find` syntax with composable layers for targets, traversal, filters, and payloads.
- **Gitignore-Aware Inside Repositories:** Automatically respects `.gitignore` and `.git/info/exclude` inside standard `.git` repositories, worktrees (`gitdir:` / `commondir`), and submodules (use `--no-gitignore` to opt out and scan raw), while leaving non-git directories completely unfiltered.
- **Case-Insensitive by Default:** Matches naturally out of the box. Use `-S` (`--case-sensitive`) when exact casing is required, or `-I` (`--ignore-case`) to override `config.py`.
- **Raw Hex & Binary Support:** Searches hexadecimal byte patterns (`-h`) with forgiving delimiter stripping (`0x`, spaces, commas, colons). Binary files are safely skipped by default unless `-b` or `-h` is active. Bare `pgrf -h` displays help.
- **Files-With-Matches (`-l`):** Quickly list only unique file paths containing matches, early-breaking on hit #1 per file for maximum speed.
- **Heuristic Partial Matching (`-H` / `-fh`):** Automatically falls back to sliding-window substring decay and Shannon entropy filtering to recover partially truncated or altered strings/bytes.
- **Anti-Explosion Terminal Cutoff & Pipe Safety:** Stops at **20 matches** by default in interactive terminals with a dynamic expansion hint (`--max 25`), while lifting the cap automatically when piped (`| wl-copy`, `| jq`) or using `--count`. Use `--slow` to interactively step through matches 20 at a time with exact remaining-count detection.
- **Smart Inward $\rightarrow$ Outward Cascade:** When a search finds zero matches in an interactive terminal, `pgrf` offers to expand into containing folders (`[Y/n]`), descend into subfolders (`[Y/n]`), or escalate to parent directories (`[y/N]`).
- **Terminal-Safe & Pipe-Clean:** Automatically fits results to terminal width, expands tabs safely, sanitizes control characters, snaps UTF-8 slices to codepoint boundaries, and strips all ANSI escape sequences when piped.
- **Multi-Core Scaling:** Dynamically scales worker processes across all logical CPU cores (`-j auto`) while keeping `Ctrl+C` termination instant and silent via kernel-level `SIGINT` handling.

---

## Installation

### Requirements
- Linux (Kernel $\ge$ 5.15 recommended) or Termux
- Python **3.10+** (Standard Library only, zero `pip` dependencies)

### Quick Install
```bash
git clone https://github.com/TheMaster1127/pgrf.git
cd pgrf
chmod +x install.sh
./install.sh
```
This installs `pgrf` into `~/.local/bin/pgrf`, making it available globally from any directory.

---

## Synopsis

```bash
pgrf [OPTIONS] <PATTERN> [PATH...]
pgrf -f|-d|-l [OPTIONS] [PATTERN] [PATH...]
```
*(Running bare `pgrf` or `pgrf -h` prints the built-in quick-start reference.)*

---

## Quick Examples

```bash
# Search literal text in current directory (case-insensitive, skips binaries & gitignored entries)
pgrf "database_url"

# Print only unique file paths containing a match
pgrf -r -l "database_url"

# Bypass .gitignore inside a repo to search build artifacts / ignored logs too
pgrf -r --no-gitignore "TODO"

# Recursive search restricted to Python and Rust files
pgrf -r -ext py,rs "connect"

# Interactive 20-by-20 chunk paging
pgrf -r --slow "TODO:"

# Search raw hex bytes across /usr/local/bin (auto-enables binary mode)
pgrf -r -h "0x7F 45 4C 46" /usr/local/bin

# Find directories containing files that match a string (Directory-as-Match)
pgrf -r -d -s "SECRET_KEY" ~/projects

# Heuristic search for a slightly misspelled or partially corrupted string
pgrf -r -H "parse_hex_strng_xyz" ~/projects

# Find files by wildcard name recursively, excluding build directories
pgrf -r -f "main*" -xd "__pycache__, .git, build"

# Modern Python regex search with lookaheads (line-oriented by default)
pgrf -r -re "def [a-z0-9_]+(?=\()" src/

# Read from standard input pipe
cat app.log | pgrf "error" -

# Pipe complete results cleanly to clipboard (20-cap lifted & ANSI stripped automatically)
pgrf -r "TODO" src/ | wl-copy
```

---

## CLI Options Reference

### Search & Payload Mode
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-s` | `--string` | Literal text search (default, case-insensitive). |
| `-S` | `--case-sensitive` | Force strict case-sensitive matching. |
| `-I` | `--ignore-case` | Force case-insensitive matching (useful if `CASE_SENSITIVE = True` in `config.py`). |
| `-h` | `--hex` | Raw hexadecimal byte search (`0x`, spaces, commas ignored; auto-enables `-b`). Bare `pgrf -h` prints help. |
| `-re`, `-e`, `-E` | `--re`, `--regex` | Python 3 regular expression search (`re.MULTILINE` by default, ASCII byte classes). |
| — | `--dotall` | Enable `re.DOTALL` so `.` matches newlines (4,096-byte chunk overlap limit). |
| `-H`, `-fh` | `--heuristic` | Enable heuristic sliding-window partial match discovery on exact-match miss. |
| — | `--heuristic-min-len <N>` | Minimum surviving byte fragment length for `-H` (default: `4`). |

### Target Selection Layer
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-f` | `--files` | Target regular files (name-only listing when used without `-s`/`-h`/`-re`/`-l`). |
| `-d` | `--dirs`, `--directories` | Target directories (or emit parent directories containing hits when paired with `-s`/`-h`). |
| `-l` | `--files-with-matches` | Print only paths of matching files (once per file; early-breaks on hit #1; ignores `--offset`). |

### Scope & Traversal
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-r` | `--recursive` | Recursively descend into subdirectories (does not follow symlinks). |
| `--nest <N>` | `--max-depth <N>` | Restrict recursion depth (`--nest 1` descends 1 level into subfolders). |
| `--dot` | — | Include hidden files and directories (names starting with `.`). |
| `--no-dot` | — | Ignore hidden files and directories (default). |
| — | `--gitignore` | Force `.gitignore` filtering even if `RESPECT_IGNORE_FILES = False` in `config.py`. |
| — | `--no-gitignore` | Disable `.gitignore` filtering and scan ignored files/folders raw. |
| `-xdev` | `--one-file-system` | Do not cross filesystem mount boundaries. |

### Filtering & Pruning
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-ext` | `--ext <EXTS>` | Filter by extension (e.g., `py,rs`, `.png .jpg`, or aliases like `web`, `c`). Leading dot matches literal extension. |
| `-x` | `--exclude <PAT>` | Exclude files matching shell wildcard patterns (comma-separated or repeatable). |
| `-i` | `--include <PAT>` | Include only files matching wildcard patterns. |
| `-xd` | `--exclude-dir <PAT>` | Prune matching directories completely from traversal. |
| `-id` | `--include-dir <PAT>` | Traverse only into matching directories. |
| `-b` | `--binary` | Force scanning inside binary files (overrides null-byte skip). |
| — | `--min-size <SIZE>` | Skip files smaller than `SIZE` (`B`, `K`, `M`, `G`, `T` suffixes). |
| — | `--max-size <SIZE>` | Skip files larger than `SIZE`. |
| `-V` | `--invert` | Invert match (emit files that do **not** contain the pattern). |

### Flow Control & Output
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-m <N>` | `--max <N>` | Explicit match cap. Prints `stderr` warning if scan truncates early (`2>/dev/null` to silence). Default is `20` in TTY and unlimited in pipes. |
| `-a` | `--all` | Disable match limit in interactive terminals and show all matches. |
| — | `--slow` | Interactive step-paging every 20 matches. |
| `-j <N>` | `--threads <N>` | Set worker process pool size (default: `auto`). |
| `-v` | `--verbose` | Time-throttled diagnostic logs (`%d-%m-%Y %H:%M:%S`) to `stderr`, including active `.git` root status. |
| `-q` | `--quiet` | Scripting mode (`path:line` or `path:0xoffset`, no colors, no interactive prompts). |
| `-c` | `--color` | Force ANSI colors even when piping. |
| — | `--no-color` | Strip all ANSI colors unconditionally. |
| — | `--offset` | Print hexadecimal byte offsets instead of line numbers. |
| `-C <N>` | `--context <N>` | Show `N` lines of context before and after each match. |
| — | `--count` | Print only the total global count of matches (or matching files with `-l`; warns on `stderr` and overrides `-m`). |
| — | `--json` | Emit newline-delimited JSON (`NDJSON`) records. |
| — | `--help` | Display the quick-start reference. |

---

## Configuration (`config.py`)

`pgrf` uses a native Python configuration file (`config.py`) located directly inside the cloned project root (`install.sh` points `~/.local/bin/pgrf` directly to that directory). You can edit default thread counts, match limits, default case sensitivity, `.gitignore` behavior, extension aliases, ANSI colors, and timestamp formats directly in Python.

CLI flags always override values set in `config.py`.

---

## Exit Codes

| Code | Meaning |
| :---: | :--- |
| `0` | Success — one or more matches found (or `--help` / `--count` completed). *Note: exit `0` does not guarantee full traversal when `-m` explicitly caps the run; when `-m` truncates, a single-line warning is written to `stderr`.* |
| `1` | No matches found. |
| `2` | Invalid arguments, mutually exclusive flags, or malformed hex/regex syntax. |
| `130` | Clean termination via `Ctrl+C` (`SIGINT`). |

---

## Automated Test Suite

Run the 2,000+ pure standard-library test suite from the project root:
```bash
python3 -m unittest discover -s tests -v
```

---

## Documentation

For an exhaustive breakdown of internal architecture, the 4-layer model, `.gitignore` grammar rules, NDJSON schema, heuristic mathematics, VFS optimizations, and advanced workflows, see **[DOCS.md](DOCS.md)**.

---

## License

This project is licensed under the [GNU General Public License v3.0 (GPLv3)](https://www.gnu.org/licenses/gpl-3.0.html).
