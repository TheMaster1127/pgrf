import os
import re

class IgnoreRule:
    __slots__ = ("regex", "negated", "dir_only", "anchored")

    def __init__(self, regex: re.Pattern, negated: bool, dir_only: bool, anchored: bool):
        self.regex = regex
        self.negated = negated
        self.dir_only = dir_only
        self.anchored = anchored

def _strip_unescaped_trailing_spaces(line: str) -> str:
    while line.endswith(" ") and not line.endswith("\\ "):
        line = line[:-1]
    return line.replace("\\ ", " ")

def _glob_to_regex(pat: str) -> re.Pattern:
    """Converts a .gitignore glob pattern (!, /, **, *, ?, [...]) into a compiled regex."""
    regex_parts = ["^"]
    i = 0
    n = len(pat)

    while i < n:
        c = pat[i]

        if c == "\\" and i + 1 < n:
            regex_parts.append(re.escape(pat[i + 1]))
            i += 2
            continue

        if pat[i : i + 3] == "**/":
            regex_parts.append("(?:.+/)?")
            i += 3
            continue

        if pat[i : i + 3] == "/**" and i + 3 == n:
            regex_parts.append("/.*")
            i += 3
            continue

        if pat[i : i + 2] == "**":
            regex_parts.append(".*")
            i += 2
            continue

        if c == "*":
            regex_parts.append("[^/]*")
            i += 1
        elif c == "?":
            regex_parts.append("[^/]")
            i += 1
        elif c == "[":
            j = i + 1
            if j < n and pat[j] in ("!", "^"):
                j += 1
            if j < n and pat[j] == "]":
                j += 1
            while j < n and pat[j] != "]":
                j += 1
            if j >= n:
                regex_parts.append(r"\[")
                i += 1
            else:
                inner = pat[i + 1 : j]
                if inner.startswith("!"):
                    inner = "^" + inner[1:]
                regex_parts.append(f"[{inner}]")
                i = j + 1
        else:
            regex_parts.append(re.escape(c))
            i += 1

    regex_parts.append("$")
    return re.compile("".join(regex_parts))

def parse_ignore_lines(lines: list[str]) -> list[IgnoreRule]:
    rules = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        line = _strip_unescaped_trailing_spaces(line)
        if not line:
            continue

        if line.startswith("#"):
            continue
        if line.startswith(r"\#"):
            line = line[1:]

        negated = False
        if line.startswith("!"):
            negated = True
            line = line[1:]
        elif line.startswith(r"\!"):
            line = line[1:]

        if not line:
            continue

        dir_only = False
        if line.endswith("/") and not line.endswith(r"\/"):
            dir_only = True
            line = line.rstrip("/")
        if not line:
            continue

        anchored = False
        if line.startswith("/"):
            anchored = True
            line = line.lstrip("/")
        elif "/" in line:
            anchored = True

        if not line:
            continue

        try:
            rx = _glob_to_regex(line)
            rules.append(IgnoreRule(rx, negated, dir_only, anchored))
        except re.error:
            continue

    return rules

def load_ignore_file(filepath: str, base_dir: str):
    if not os.path.isfile(filepath):
        return None
    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            rules = parse_ignore_lines(f.readlines())
        if rules:
            return (os.path.abspath(base_dir), rules)
    except OSError:
        pass
    return None

def find_git_root(start_path: str) -> str | None:
    """Walks up once from start_path to find the nearest .git marker (directory OR worktree/submodule file)."""
    curr = os.path.abspath(start_path)
    if os.path.isfile(curr):
        curr = os.path.dirname(curr)

    while True:
        git_marker = os.path.join(curr, ".git")
        if os.path.isdir(git_marker) or os.path.isfile(git_marker):
            return curr
        parent = os.path.dirname(curr)
        if parent == curr:
            return None
        curr = parent

def resolve_exclude_files(git_root: str) -> list[str]:
    """Resolves info/exclude paths for standard repos, worktrees, and submodules."""
    git_marker = os.path.join(git_root, ".git")
    excludes = []

    if os.path.isdir(git_marker):
        excludes.append(os.path.join(git_marker, "info", "exclude"))
        return excludes

    # Worktree or submodule: .git is a file containing 'gitdir: <path>'
    if os.path.isfile(git_marker):
        try:
            with open(git_marker, "r", encoding="utf-8", errors="replace") as f:
                content = f.read().strip()
            if content.lower().startswith("gitdir:"):
                raw_dir = content.split(":", 1)[1].strip()
                git_dir = os.path.normpath(os.path.join(git_root, raw_dir))
                # Worktrees use a commondir pointer back to main .git/info/exclude
                commondir_file = os.path.join(git_dir, "commondir")
                if os.path.isfile(commondir_file):
                    with open(commondir_file, "r", encoding="utf-8", errors="replace") as cf:
                        c_rel = cf.read().strip()
                    common_dir = os.path.normpath(os.path.join(git_dir, c_rel))
                    excludes.append(os.path.join(common_dir, "info", "exclude"))
                excludes.append(os.path.join(git_dir, "info", "exclude"))
        except OSError:
            pass

    return excludes

def init_ignore_rules(target_path: str) -> tuple[str | None, list]:
    git_root = find_git_root(target_path)
    if not git_root:
        return None, []

    active_rules = []

    # 1. Load info/exclude (supports standard repos, worktrees, and submodules)
    for info_exclude in resolve_exclude_files(git_root):
        res = load_ignore_file(info_exclude, git_root)
        if res:
            active_rules.append(res)

    # 2. Walk chain from git_root down to target_path loading intermediate .gitignore files
    abs_target = os.path.abspath(target_path)
    if os.path.isfile(abs_target):
        abs_target = os.path.dirname(abs_target)

    rel = os.path.relpath(abs_target, git_root)
    chain_dirs = [git_root]
    if rel != "." and not rel.startswith(".."):
        curr = git_root
        for part in rel.split(os.sep):
            curr = os.path.join(curr, part)
            chain_dirs.append(curr)

    for d in chain_dirs:
        gi_path = os.path.join(d, ".gitignore")
        res = load_ignore_file(gi_path, d)
        if res:
            active_rules.append(res)

    return git_root, active_rules

def push_dir_ignore_rules(dir_path: str, active_rules: list) -> list:
    gi_path = os.path.join(dir_path, ".gitignore")
    res = load_ignore_file(gi_path, dir_path)
    if res:
        return active_rules + [res]
    return active_rules

def is_ignored(full_path: str, name: str, is_dir: bool, active_rules: list) -> bool:
    if not active_rules:
        return False

    ignored = False
    abs_path = os.path.abspath(full_path)

    for base_dir, rules in active_rules:
        rel_path = None
        for rule in rules:
            if rule.dir_only and not is_dir:
                continue

            if rule.anchored:
                if rel_path is None:
                    try:
                        rel_path = os.path.relpath(abs_path, base_dir).replace(os.sep, "/")
                    except ValueError:
                        rel_path = name
                if rule.regex.match(rel_path):
                    ignored = not rule.negated
            else:
                if rule.regex.match(name):
                    ignored = not rule.negated

    return ignored
