import os
import fnmatch
from src.ignore import init_ignore_rules, push_dir_ignore_rules, is_ignored
import config

def parse_size_string(size_str: str) -> int:
    if not size_str:
        return 0
    s = size_str.strip().lower()
    units = {
        'b': 1,
        'k': 1024, 'kb': 1024, 'kib': 1024,
        'm': 1024**2, 'mb': 1024**2, 'mib': 1024**2,
        'g': 1024**3, 'gb': 1024**3, 'gib': 1024**3,
        't': 1024**4, 'tb': 1024**4, 'tib': 1024**4,
    }
    num_part = ""
    unit_part = ""
    for i, char in enumerate(s):
        if char.isdigit() or char == '.':
            num_part += char
        else:
            unit_part = s[i:]
            break

    if not num_part or (unit_part and unit_part not in units):
        return 0

    try:
        val = float(num_part)
        mult = units.get(unit_part, 1)
        return int(val * mult)
    except (ValueError, KeyError):
        return 0

def parse_extensions(ext_input: str) -> list[str]:
    if not ext_input:
        return []
    cleaned = ext_input.replace(",", " ")
    tokens = cleaned.split()
    exts = []
    seen = set()
    for t in tokens:
        stripped = t.strip()
        had_dot = stripped.startswith('.')
        clean_ext = stripped.lstrip('.').lower()
        if not clean_ext:
            continue
        # Only expand aliases (e.g. 'c', 'web') when no explicit leading dot was typed
        if not had_dot and clean_ext in config.EXT_ALIASES:
            for item in config.EXT_ALIASES[clean_ext]:
                if item not in seen:
                    seen.add(item)
                    exts.append(item)
        else:
            if clean_ext not in seen:
                seen.add(clean_ext)
                exts.append(clean_ext)
    return exts

def should_exclude(name: str, full_path: str, exclude_patterns: list[str]) -> bool:
    for pat in exclude_patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(full_path, pat):
            return True
    return False

def should_include(name: str, full_path: str, include_patterns: list[str]) -> bool:
    if not include_patterns:
        return True
    for pat in include_patterns:
        if fnmatch.fnmatch(name, pat) or fnmatch.fnmatch(full_path, pat):
            return True
    return False

def open_file_safely(path: str):
    flags = os.O_RDONLY
    if hasattr(os, 'O_NOATIME'):
        try:
            return os.open(path, flags | os.O_NOATIME)
        except (PermissionError, OSError):
            pass
    try:
        return os.open(path, flags)
    except OSError:
        return None

def scan_target(target_path: str, recursive: bool, max_depth: int, dot_files: bool,
                include_files: list[str], exclude_files: list[str],
                include_dirs: list[str], exclude_dirs: list[str],
                extensions: list[str], min_size: int, max_size: int,
                one_fs: bool = False, respect_ignore_files: bool = True):
    if not os.path.exists(target_path):
        return

    if os.path.isfile(target_path):
        name = os.path.basename(target_path)
        if extensions:
            ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
            if ext not in extensions:
                return
        if should_exclude(name, target_path, exclude_files):
            return
        if not should_include(name, target_path, include_files):
            return
        try:
            fsize = os.path.getsize(target_path)
            if min_size > 0 and fsize < min_size:
                return
            if max_size > 0 and fsize > max_size:
                return
            yield "file", os.path.abspath(target_path), name, fsize
        except OSError:
            return
        return

    git_root = None
    initial_rules = []
    if respect_ignore_files:
        git_root, initial_rules = init_ignore_rules(target_path)

    root_dev = None
    if one_fs:
        try:
            root_dev = os.stat(target_path).st_dev
        except OSError:
            pass

    dirs_to_visit = [(os.path.abspath(target_path), 0, initial_rules)]
    visited_inodes = set()

    while dirs_to_visit:
        current_dir, depth, active_rules = dirs_to_visit.pop()

        try:
            dir_stat = os.stat(current_dir)
            inode_key = (dir_stat.st_dev, dir_stat.st_ino)
            if inode_key in visited_inodes:
                continue
            visited_inodes.add(inode_key)

            if one_fs and root_dev is not None and dir_stat.st_dev != root_dev:
                continue
        except OSError:
            continue

        try:
            with os.scandir(current_dir) as entries:
                subdirs = []
                for entry in entries:
                    name = entry.name
                    if not dot_files and name.startswith('.'):
                        continue

                    full_path = entry.path

                    try:
                        is_dir = entry.is_dir(follow_symlinks=False)
                        is_file = entry.is_file(follow_symlinks=False)
                    except OSError:
                        continue

                    if git_root and is_ignored(full_path, name, is_dir, active_rules):
                        continue

                    if is_dir:
                        if should_exclude(name, full_path, exclude_dirs):
                            continue
                        if not should_include(name, full_path, include_dirs):
                            continue

                        yield "dir", full_path, name, None

                        if recursive and (max_depth == 0 or depth < max_depth):
                            child_rules = push_dir_ignore_rules(full_path, active_rules) if git_root else active_rules
                            subdirs.append((full_path, depth + 1, child_rules))

                    elif is_file:
                        if extensions:
                            ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
                            if ext not in extensions:
                                continue

                        if should_exclude(name, full_path, exclude_files):
                            continue
                        if not should_include(name, full_path, include_files):
                            continue

                        try:
                            fsize = entry.stat(follow_symlinks=False).st_size
                            if min_size > 0 and fsize < min_size:
                                continue
                            if max_size > 0 and fsize > max_size:
                                continue
                        except OSError:
                            continue

                        yield "file", full_path, name, fsize

                dirs_to_visit.extend(reversed(subdirs))
        except (PermissionError, OSError):
            continue
