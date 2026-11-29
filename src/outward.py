import os
import sys
from src.terminal import is_interactive, colorize
import config

def get_friendly_path(target: str) -> str:
    """Converts absolute path to clean relative path like ./, ../, or folder name."""
    cwd = os.getcwd()
    abs_target = os.path.abspath(target)
    if abs_target == cwd:
        return "./"
    try:
        rel = os.path.relpath(abs_target, cwd)
        return rel if rel.startswith(".") else f"./{rel}"
    except ValueError:
        return abs_target

def has_subdirectories(path: str, dot_files: bool = False) -> bool:
    if not os.path.isdir(path):
        return False
    try:
        with os.scandir(path) as it:
            for entry in it:
                if not dot_files and entry.name.startswith('.'):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    return True
    except OSError:
        pass
    return False

def prompt_file_to_folder(file_path: str) -> str | None:
    """When a single file has 0 matches, ask to search the containing folder."""
    if not is_interactive():
        return None
    parent = os.path.dirname(os.path.abspath(file_path))
    folder_display = get_friendly_path(parent)
    folder_name = os.path.basename(parent) or parent
    prompt_msg = (
        f"\nNo matches found in {os.path.basename(file_path)}\n"
        f"{colorize('[?]', config.HINT_COLOR)} Search the rest of this folder ({folder_display} - {folder_name})? [Y/n] "
    )
    try:
        sys.stdout.write(prompt_msg)
        sys.stdout.flush()
        choice = sys.stdin.readline().strip().lower()
        return parent if choice in ("", "y", "yes") else None
    except (KeyboardInterrupt, EOFError):
        sys.stdout.write("\n")
        return None

def prompt_inward_step(current_path: str) -> bool:
    """Asks user to search deeper into subdirectories (inward)."""
    if not is_interactive():
        return False
    folder_display = get_friendly_path(current_path)
    prompt_msg = (
        f"\nNo matches found in {folder_display}\n"
        f"{colorize('[?]', config.HINT_COLOR)} Search deeper into subfolders (inward)? [Y/n] "
    )
    try:
        sys.stdout.write(prompt_msg)
        sys.stdout.flush()
        choice = sys.stdin.readline().strip().lower()
        return choice in ("", "y", "yes")
    except (KeyboardInterrupt, EOFError):
        sys.stdout.write("\n")
        return False

def prompt_outward_step(current_path: str) -> str | None:
    """Asks user to expand search outward into parent directory (../)."""
    if not is_interactive():
        return None

    abs_current = os.path.abspath(current_path)
    parent = os.path.dirname(abs_current)

    if parent == abs_current or not os.path.exists(parent):
        return None

    parent_display = get_friendly_path(parent)
    parent_name = os.path.basename(parent) or parent
    prompt_msg = (
        f"\nNo matches found in {get_friendly_path(current_path)}\n"
        f"{colorize('[?]', config.HINT_COLOR)} Search parent folder ({parent_display} - {parent_name})? [Y/n] "
    )

    try:
        sys.stdout.write(prompt_msg)
        sys.stdout.flush()
        choice = sys.stdin.readline().strip().lower()
        if choice in ("", "y", "yes"):
            return parent
        return None
    except (KeyboardInterrupt, EOFError):
        sys.stdout.write("\n")
        return None
