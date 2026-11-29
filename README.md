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
8. [Documentation](#documentation)
9. [License](#license)

---

## Key Features

- **Unified Search Model:** Replaces both `grep` and `find` syntax with composable flags for targets, traversal, filters, and payloads.
- **Case-Insensitive by Default:** Matches naturally out of the box. Use `-S` (`--case-sensitive`) when exact casing is required.
- **Raw Hex & Binary Support:** Searches hexadecimal byte patterns (`-h`) with forgiving delimiter stripping (`0x`, spaces, commas, colons). Binary files are safely skipped by default unless `-b` or `-h` is active.
- **Heuristic Partial Matching (`-H` / `-fh`):** Automatically falls back to sliding-window substring decay and Shannon entropy filtering to recover partially truncated or altered strings/bytes.
- **Anti-Explosion Cutoff & `--slow` Pager:** Stops at **20 matches** by default with a dynamic expansion hint (`--max 25`). Use `--slow` to interactively step through matches 20 at a time with smart remaining-count detection.
- **Smart Inward $\rightarrow$ Outward Cascade:** When a search finds zero matches in an interactive terminal, `pgrf` offers to expand into containing folders, descend into subfolders (`inward`), or step up parent directories (`outward`).
- **Terminal-Safe & Pipe-Clean:** Automatically fits results to terminal width, expands tabs safely, sanitizes control characters, and strips all ANSI escape sequences when piped (e.g., into `wl-copy` or `jq`).
- **Multi-Core Scaling:** Dynamically scales worker processes across all logical CPU cores (`-j auto`) while keeping `Ctrl+C` termination instant and silent.

---

## Installation

### Requirements
- Linux (Kernel $\ge$ 5.15 recommended) or Termux
- Python **3.10+** (Standard Library only, zero `pip` dependencies)

### Quick Install
```bash
git clone https://github.com/yourusername/pgrf.git
cd pgrf
chmod +x install.sh
./install.sh
```
This installs `pgrf` into `~/.local/bin/pgrf`, making it available globally from any directory.

---

## Synopsis

```bash
pgrf [OPTIONS] <PATTERN> [PATH...]
pgrf -f|-d [OPTIONS] [PATTERN] [PATH...]
```
*(Running `pgrf` with no arguments prints the built-in quick-start reference.)*

---

## Quick Examples

```bash
# Search literal text in current directory (case-insensitive, skips binaries)
pgrf "database_url"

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

# Modern Python regex search with lookaheads
pgrf -r -re "def [a-z0-9_]+(?=\()" src/

# Read from standard input pipe
cat app.log | pgrf -I "error" -

# Pipe cleanly to clipboard (ANSI colors stripped automatically)
pgrf "token" config.py | wl-copy
```

---

## CLI Options Reference

### Search & Payload Mode
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-s` | `--string` | Literal text search (default, case-insensitive). |
| `-S` | `--case-sensitive` | Force strict case-sensitive matching. |
| `-h` | `--hex` | Raw hexadecimal byte search (`0x`, spaces, commas ignored; auto-enables `-b`). |
| `-re`, `-e`, `-E` | `--re`, `--regex` | Python 3 regular expression search (lookaheads, lookbehinds, backtracking). |
| `-H`, `-fh` | `--heuristic` | Enable heuristic sliding-window partial match discovery on exact-match miss. |
| — | `--heuristic-min-len <N>` | Minimum surviving byte fragment length for `-H` (default: `4`). |

### Target Selection Layer
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-f` | `--files` | Target regular files (name-only listing when used without `-s`/`-h`/`-re`). |
| `-d` | `--dirs`, `--directories` | Target directories (or emit parent directories containing hits when paired with `-s`/`-h`). |

### Scope & Traversal
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-r` | `--recursive` | Recursively descend into subdirectories. |
| `--nest <N>` | `--max-depth <N>` | Restrict recursion depth (`--nest 1` descends 1 level into subfolders). |
| `--dot` | — | Include hidden files and directories (names starting with `.`). |
| `--no-dot` | — | Ignore hidden files and directories (default). |
| `-xdev` | `--one-file-system` | Do not cross filesystem mount boundaries. |

### Filtering & Pruning
| Flag | Long Flag | Description |
| :--- | :--- | :--- |
| `-ext` | `--ext <EXTS>` | Filter by extension (e.g., `py,rs`, `.png .jpg`, or aliases like `web`, `c`). |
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
| `-m <N>` | `--max <N>` | Maximum hits before pausing (default: `20`). |
| `-a` | `--all` | Disable match limit and show all matches. |
| — | `--slow` | Interactive step-paging every 20 matches. |
| `-j <N>` | `--threads <N>` | Set worker process pool size (default: `auto`). |
| `-v` | `--verbose` | Time-throttled diagnostic logs (`%d-%m-%Y %H:%M:%S`) to `stderr`. |
| `-q` | `--quiet` | Scripting mode (`path:line` or `path:0xoffset`, no colors, no prompts). |
| `-c` | `--color` | Force ANSI colors even when piped. |
| — | `--no-color` | Strip all ANSI colors unconditionally. |
| — | `--offset` | Print hexadecimal byte offsets instead of line numbers. |
| `-C <N>` | `--context <N>` | Show `N` lines of context before and after each match. |
| — | `--count` | Print only the total global count of matches. |
| — | `--json` | Emit newline-delimited JSON (`NDJSON`) records. |
| — | `--help` | Display the quick-start reference. |

---

## Configuration (`config.py`)

`pgrf` uses a native Python configuration file (`config.py`) located directly in the project root. You can edit default thread counts, match limits, extension aliases, ANSI colors, and timestamp formats directly in Python without managing external dotfile parsers.

CLI flags always override values set in `config.py`.

---

## Exit Codes

| Code | Meaning |
| :---: | :--- |
| `0` | Success — one or more matches found (or `--help` / `--count` completed). |
| `1` | No matches found. |
| `2` | Invalid arguments, mutually exclusive flags, or malformed hex/regex syntax. |
| `130` | Clean termination via `Ctrl+C` (`SIGINT`). |

---

## Documentation

For an exhaustive breakdown of internal architecture, the 4-layer model, heuristic mathematics, VFS optimizations, and advanced workflows, see **[DOCS.md](DOCS.md)**.

---

## License

This project is licensed under the [GNU General Public License v3.0 (GPLv3)](https://www.gnu.org/licenses/gpl-3.0.html).
