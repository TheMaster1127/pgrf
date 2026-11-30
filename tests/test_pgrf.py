import os
import sys
import json
import tempfile
import subprocess
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from src.matcher import parse_hex_string, compile_pattern, MatcherError
from src.heuristic import calculate_entropy, find_heuristic_matches
from src.stream import build_text_window, search_stream
from src.scanner import open_file_safely, scan_target

PGRF_BIN = os.path.join(PROJECT_ROOT, "pgrf")


def run_pgrf(args, cwd=None, stdin_data=None):
    return subprocess.run(
        [sys.executable, PGRF_BIN] + args,
        cwd=cwd or PROJECT_ROOT,
        input=stdin_data,
        text=True,
        capture_output=True,
    )


class TestHexParser(unittest.TestCase):
    def test_valid_delimiters(self):
        expected = b"\x7fELF"
        for sample in ["7F454C46", "0x7F 45 4C 46", "0x7f, 0x45, 0x4c, 0x46", r"\x7f\x45\x4c\x46", "7f:45:4c:46"]:
            self.assertEqual(parse_hex_string(sample), expected)

    def test_invalid_inputs_raise_matcher_error(self):
        for bad in ["", "   ", "7F4", "0x7G 45", "ZZZZ"]:
            with self.assertRaises(MatcherError):
                parse_hex_string(bad)


class TestUTF8BoundarySnapping(unittest.TestCase):
    def test_mid_codepoint_edges_produce_no_replacement_char(self):
        # 4-byte emoji at win_start boundary; 3-byte curly quote at win_end boundary
        prefix = b"a" * 600 + "🔥".encode("utf-8") + b"b" * 511
        needle = b"MATCH"
        suffix = b"c" * 511 + "“".encode("utf-8") + b"d" * 600
        line = prefix + needle + suffix
        idx = len(prefix)

        win, col_s, col_e = build_text_window(line, idx, len(needle), 0, len(line))
        self.assertNotIn("\ufffd", win)
        self.assertEqual(win[col_s:col_e], "MATCH")


class TestHeuristicAndEntropyGate(unittest.TestCase):
    def test_entropy_0_2_boundary(self):
        # 10 bytes with counts (6, 1, 2, 1) -> entropy ~0.1963 < 0.2 (rejected)
        low = b"aaaaaabccd"
        self.assertLess(calculate_entropy(low), 0.2)
        # Pin window size to 10 via min_len=10 so 9-byte sub-slices aren't tested
        self.assertEqual(find_heuristic_matches(b"xx" + low + b"xx", b"a" + low, min_len=10), [])

        # 10 bytes with counts (5, 3, 1, 1) -> entropy ~0.2107 >= 0.2 (accepted)
        high = b"aaaaabbbcd"
        self.assertGreaterEqual(calculate_entropy(high), 0.2)
        hits = find_heuristic_matches(b"xx" + high + b"xx", b"a" + high, min_len=10)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0][1], high)

    def test_invert_plus_heuristic_suppresses_file_with_fragment(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "sample.txt")
            with open(fpath, "w") as f:
                f.write("def parse_hex_string():\n")

            res = run_pgrf(["-V", "-H", "parse_hex_strng_xyz", fpath])
            self.assertEqual(res.returncode, 1)
            self.assertEqual(res.stdout.strip(), "")


class TestDotallOverlapCeiling(unittest.TestCase):
    def test_dotall_4096_hits_and_4097_misses(self):
        chunk = config.CHUNK_SIZE  # 1,048,576 bytes
        rx_mode, rx, raw, overlap_len = compile_pattern("START.*END", False, True, True, dotall=True)
        self.assertEqual(overlap_len, 4096)

        with tempfile.TemporaryDirectory() as tmp:
            p_hit = os.path.join(tmp, "hit_4096.bin")
            with open(p_hit, "wb") as f:
                f.write(b"x" * (chunk - 4095) + b"START" + b"y" * 4088 + b"END" + b"z" * 100)
            with open(p_hit, "rb") as f:
                hits = list(search_stream(f.fileno(), rx_mode, rx, raw, overlap_len, True, False, 4, True))
            self.assertEqual(len(hits), 1)

            p_miss = os.path.join(tmp, "miss_4097.bin")
            with open(p_miss, "wb") as f:
                f.write(b"x" * (chunk - 4096) + b"START" + b"y" * 4089 + b"END" + b"z" * 100)
            with open(p_miss, "rb") as f:
                misses = list(search_stream(f.fileno(), rx_mode, rx, raw, overlap_len, True, False, 4, True))
            self.assertEqual(len(misses), 0)

    def test_default_multiline_does_not_cross_newlines(self):
        rx_mode, rx, raw, overlap_len = compile_pattern("^def .*:", False, True, False, dotall=False)
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "code.py")
            with open(fpath, "wb") as f:
                f.write(b"x = 1\ndef foo()\n    return 2:\n")
            with open(fpath, "rb") as f:
                hits = list(search_stream(f.fileno(), rx_mode, rx, raw, overlap_len, False, False, 4, False))
            self.assertEqual(len(hits), 0)


class TestMultiChunkLineNumbersAndDedup(unittest.TestCase):
    def test_line_numbers_stay_accurate_across_1mib_chunk_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "big.txt")
            # 60,000 lines * 20 bytes = 1.2 MB (crosses 1 MiB chunk boundary)
            with open(fpath, "wb") as f:
                f.write(b"filler filler line\n" * 60000)
                f.write(b"TARGET_NEEDLE_HERE\n")

            res = run_pgrf(["TARGET_NEEDLE_HERE", fpath])
            self.assertEqual(res.returncode, 0)
            self.assertIn(":60001:", res.stdout)

    def test_proximity_dedup_on_short_lines_vs_single_line_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) Same word twice on a short line (< 120 bytes apart) -> emitted ONCE
            f_short = os.path.join(tmp, "short.txt")
            with open(f_short, "w") as f:
                f.write("needle = check(needle)\n")
            res1 = run_pgrf(["needle", f_short])
            self.assertEqual(len(res1.stdout.strip().splitlines()), 1)

            # 2) Same word twice on a 1-line file (>= 120 bytes apart) -> emitted TWICE
            f_long = os.path.join(tmp, "minified.json")
            with open(f_long, "w") as f:
                f.write("needle" + ("x" * 200) + "needle")
            res2 = run_pgrf(["needle", f_long])
            self.assertEqual(len(res2.stdout.strip().splitlines()), 2)


class TestGitignoreAndWorktrees(unittest.TestCase):
    def test_nested_negation_reinclusion_when_parent_not_pruned(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            with open(os.path.join(tmp, ".gitignore"), "w") as f:
                f.write("*.log\n")
            sub = os.path.join(tmp, "sub")
            os.makedirs(sub)
            with open(os.path.join(sub, ".gitignore"), "w") as f:
                f.write("!keep.log\n")
            with open(os.path.join(sub, "drop.log"), "w") as f:
                f.write("needle\n")
            with open(os.path.join(sub, "keep.log"), "w") as f:
                f.write("needle\n")

            files = [p for t, p, _, _ in scan_target(tmp, True, 0, False, [], [], [], [], [], 0, 0, respect_ignore_files=True) if t == "file"]
            basenames = [os.path.basename(p) for p in files]
            self.assertIn("keep.log", basenames)
            self.assertNotIn("drop.log", basenames)

    def test_known_limit_pruned_parent_blocks_nested_negation(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
            with open(os.path.join(tmp, ".gitignore"), "w") as f:
                f.write("ignored_dir/\n")
            ig_dir = os.path.join(tmp, "ignored_dir")
            os.makedirs(ig_dir)
            with open(os.path.join(ig_dir, ".gitignore"), "w") as f:
                f.write("!keep.txt\n")
            with open(os.path.join(ig_dir, "keep.txt"), "w") as f:
                f.write("needle\n")

            files = [p for t, p, _, _ in scan_target(tmp, True, 0, False, [], [], [], [], [], 0, 0, respect_ignore_files=True) if t == "file"]
            self.assertEqual(files, [])

    def test_worktree_gitdir_commondir_info_exclude(self):
        with tempfile.TemporaryDirectory() as base:
            repo = os.path.join(base, "main_repo")
            wt = os.path.join(base, "wt_repo")
            os.makedirs(repo)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            with open(os.path.join(repo, "root.txt"), "w") as f:
                f.write("needle\n")
            subprocess.run(["git", "add", "root.txt"], cwd=repo, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init"], cwd=repo, check=True)
            subprocess.run(["git", "worktree", "add", wt, "-q"], cwd=repo, check=True)

            with open(os.path.join(repo, ".git", "info", "exclude"), "a") as f:
                f.write("*.secret\n")
            with open(os.path.join(wt, "leak.secret"), "w") as f:
                f.write("needle\n")

            res = run_pgrf(["-r", "needle", wt])
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout.strip(), f"{os.path.join(wt, 'root.txt')}:1:needle")


class TestOnoatimeFallback(unittest.TestCase):
    def test_permission_error_falls_back_to_rdonly(self):
        if not hasattr(os, "O_NOATIME"):
            self.skipTest("O_NOATIME not available on platform")
        with patch("os.open", side_effect=[PermissionError("EPERM"), 99]) as mocked_open:
            fd = open_file_safely("/tmp/fake")
            self.assertEqual(fd, 99)
            self.assertEqual(mocked_open.call_count, 2)
            self.assertEqual(mocked_open.call_args_list[0][0][1], os.O_RDONLY | os.O_NOATIME)
            self.assertEqual(mocked_open.call_args_list[1][0][1], os.O_RDONLY)


class TestCliAndLFlagInteractions(unittest.TestCase):
    def test_bare_dash_h_shows_help(self):
        res = run_pgrf(["-h"])
        self.assertEqual(res.returncode, 0)
        self.assertIn("pretty grep, reliable find", res.stdout)

    def test_invalid_hex_still_exits_2(self):
        res = run_pgrf(["-h", "0x7G"])
        self.assertEqual(res.returncode, 2)
        self.assertIn("Invalid hex token", res.stderr)

    def test_pipe_cap_lift_vs_explicit_m_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "many.txt")
            with open(fpath, "w") as f:
                f.write("needle\n" * 35)

            # Piped execution lifts default 20-cap automatically
            res_all = run_pgrf(["needle", fpath])
            self.assertEqual(res_all.returncode, 0)
            self.assertEqual(len(res_all.stdout.strip().splitlines()), 35)
            self.assertEqual(res_all.stderr, "")

            # Explicit -m 5 stops at 5 and warns to stderr
            res_cap = run_pgrf(["-m", "5", "needle", fpath])
            self.assertEqual(res_cap.returncode, 0)
            self.assertEqual(len(res_cap.stdout.strip().splitlines()), 5)
            self.assertIn("stopped at 5 matches; results incomplete", res_cap.stderr)

    def test_count_with_m_warns_unconditionally_to_stderr(self):
        res = run_pgrf(["-r", "--count", "-m", "1", "def ", os.path.join(PROJECT_ROOT, "src")])
        self.assertEqual(res.returncode, 0)
        self.assertIn("ignores -m/--max", res.stderr)
        self.assertGreater(int(res.stdout.strip()), 1)

    def test_l_flag_dedup_json_count_and_offset(self):
        with tempfile.TemporaryDirectory() as tmp:
            f1 = os.path.join(tmp, "a.txt")
            f2 = os.path.join(tmp, "b.txt")
            f3 = os.path.join(tmp, "c.txt")
            with open(f1, "w") as f:
                f.write("needle one\nneedle two\n")
            with open(f2, "w") as f:
                f.write("needle three\n")
            with open(f3, "w") as f:
                f.write("nothing here\n")

            res = run_pgrf(["-l", "--offset", "needle", tmp])
            self.assertEqual(res.returncode, 0)
            lines = sorted(res.stdout.strip().splitlines())
            self.assertEqual(lines, sorted([f1, f2]))

            res_json = run_pgrf(["-l", "--json", "needle", tmp])
            records = [json.loads(line) for line in res_json.stdout.strip().splitlines()]
            self.assertEqual(len(records), 2)
            for r in records:
                self.assertEqual(r["type"], "file")
                self.assertEqual(r["match_type"], "content")
                self.assertNotIn("line", r)

            res_cnt = run_pgrf(["-l", "--count", "needle", tmp])
            self.assertEqual(res_cnt.stdout.strip(), "2")

            res_inv = run_pgrf(["-l", "-V", "needle", tmp])
            self.assertEqual(res_inv.stdout.strip(), f3)


if __name__ == "__main__":
    unittest.main()
