import os
import sys
import io
import json
import random
import tempfile
import subprocess
import unittest
from unittest.mock import patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

import config
from src.matcher import parse_hex_string, compile_pattern, is_binary_buffer, MatcherError
from src.scanner import parse_size_string, parse_extensions, should_exclude, should_include, scan_target
from src.stream import build_text_window, search_stream
from src.terminal import format_text_match, strip_ansi, sanitize_terminal_text
from src.heuristic import calculate_entropy, find_heuristic_matches
from src.ignore import parse_ignore_lines, is_ignored

PGRF_BIN = os.path.join(PROJECT_ROOT, "pgrf")
RNG = random.Random(1127)


def run_pgrf(args, cwd=None, stdin_data=None):
    return subprocess.run(
        [sys.executable, PGRF_BIN] + args,
        cwd=cwd or PROJECT_ROOT,
        input=stdin_data,
        text=True,
        capture_output=True,
    )


class TestHexParserExhaustive(unittest.TestCase):
    pass


# 256 single-byte tests (0x00 .. 0xFF)
for _b in range(256):
    def _make_single_byte_test(byte_val=_b):
        def _test(self):
            expected = bytes([byte_val])
            for fmt in (f"{byte_val:02x}", f"{byte_val:02X}", f"0x{byte_val:02x}", f"0X{byte_val:02X}", f"\\x{byte_val:02x}"):
                self.assertEqual(parse_hex_string(fmt), expected)
        return _test
    setattr(TestHexParserExhaustive, f"test_hex_byte_{_b:03d}", _make_single_byte_test())

# 200 random multi-byte delimiter fuzz tests
for _i in range(200):
    _raw = bytes(RNG.randrange(256) for _ in range(RNG.randint(1, 32)))
    _delims = [" ", ",", "\t", ":", "", "\n"]
    _prefixes = ["", "0x", "0X", r"\x"]
    _formatted = "".join(
        f"{RNG.choice(_prefixes)}{b:02x}{RNG.choice(_delims)}"
        if RNG.random() < 0.5 else f"{RNG.choice(_prefixes)}{b:02X}{RNG.choice(_delims)}"
        for b in _raw
    )
    def _make_multi_test(s=_formatted, exp=_raw):
        def _test(self):
            self.assertEqual(parse_hex_string(s), exp)
        return _test
    setattr(TestHexParserExhaustive, f"test_hex_fuzz_valid_{_i:03d}", _make_multi_test())

# 150 invalid hex inputs
_bad_chars = [chr(c) for c in range(33, 127) if chr(c) not in "0123456789abcdefABCDEF,:xX\\"]
for _i in range(150):
    if _i < len(_bad_chars):
        _bad_str = f"0x7F {_bad_chars[_i]}F"
    elif _i % 2 == 0:
        _bad_str = "A" * (RNG.randint(0, 10) * 2 + 1)  # odd lengths
    else:
        _bad_str = RNG.choice(["", "   ", "0x", r"\x", ",,::"])
    def _make_bad_test(s=_bad_str):
        def _test(self):
            with self.assertRaises(MatcherError):
                parse_hex_string(s)
        return _test
    setattr(TestHexParserExhaustive, f"test_hex_invalid_{_i:03d}", _make_bad_test())


class TestSizeAndExtensionExhaustive(unittest.TestCase):
    pass


_UNIT_MULTS = {
    "": 1, "b": 1, "B": 1,
    "k": 1024, "K": 1024, "kb": 1024, "KB": 1024, "kib": 1024, "KiB": 1024,
    "m": 1024**2, "M": 1024**2, "mb": 1024**2, "MiB": 1024**2,
    "g": 1024**3, "G": 1024**3, "gb": 1024**3, "GiB": 1024**3,
    "t": 1024**4, "T": 1024**4, "tb": 1024**4, "TiB": 1024**4,
}
_NUMS = ["0", "1", "1.5", "2.25", "10", "42", "0.5"]
_size_idx = 0
for _u, _mult in _UNIT_MULTS.items():
    for _n in _NUMS:
        def _make_size_test(s=f"{_n}{_u}", exp=int(float(_n) * _mult)):
            def _test(self):
                self.assertEqual(parse_size_string(s), exp)
            return _test
        setattr(TestSizeAndExtensionExhaustive, f"test_size_valid_{_size_idx:03d}", _make_size_test())
        _size_idx += 1

for _i, _bad_sz in enumerate(["", "abc", "-5k", "1.2.3m", "10xyz", "100p", "50bb", "k", ".kb", "--1"]):
    def _make_bad_sz_test(s=_bad_sz):
        def _test(self):
            self.assertEqual(parse_size_string(s), 0)
        return _test
    setattr(TestSizeAndExtensionExhaustive, f"test_size_invalid_{_i:03d}", _make_bad_sz_test())

_EXT_CASES = [
    ("py", ["py"]), (".py", ["py"]), ("PY,RS", ["py", "rs"]),
    ("png jpg webp", ["png", "jpg", "webp"]), (".c, .h, .cpp", ["c", "h", "cpp"]),
    ("web", config.EXT_ALIASES["web"]), ("rust,python", config.EXT_ALIASES["rust"] + config.EXT_ALIASES["python"]),
]
for _i in range(50):
    _base_inp, _base_exp = _EXT_CASES[_i % len(_EXT_CASES)]
    def _make_ext_test(inp=_base_inp, exp=_base_exp):
        def _test(self):
            self.assertEqual(parse_extensions(inp), exp)
        return _test
    setattr(TestSizeAndExtensionExhaustive, f"test_ext_parse_{_i:03d}", _make_ext_test())


class TestUTF8AndTerminalFuzz(unittest.TestCase):
    pass


_FUZZ_ALPHABET = ["a", "b", "Z", "é", "ж", "中", "“", "”", "🔥", "💀", "\t", "\x01", "\x07", "\x1b", "\x7f", " "]
for _i in range(300):
    _pre = "".join(RNG.choice(_FUZZ_ALPHABET) for _ in range(RNG.randint(0, 700)))
    _suf = "".join(RNG.choice(_FUZZ_ALPHABET) for _ in range(RNG.randint(0, 700)))
    _term_w = RNG.choice([40, 60, 80, 120, 180])
    def _make_utf8_test(pre=_pre, suf=_suf, w=_term_w):
        def _test(self):
            needle = b"NEEDLE"
            raw_line = pre.encode("utf-8") + needle + suf.encode("utf-8")
            idx = len(pre.encode("utf-8"))
            win, col_s, col_e = build_text_window(raw_line, idx, len(needle), 0, len(raw_line))
            self.assertNotIn("\ufffd", win)
            self.assertEqual(win[col_s:col_e], "NEEDLE")

            # Check terminal formatting (no raw control characters, no ANSI when piped)
            with patch("src.terminal.is_tty", return_value=False):
                piped = format_text_match("/tmp/very/long/path/file.txt", 1, win, col_s, col_e, force_color=False)
                self.assertNotIn("\033[", piped)

            with patch("src.terminal.is_tty", return_value=True), patch("src.terminal.get_terminal_width", return_value=w):
                tty_out = format_text_match("/tmp/very/long/nested/directory/structure/file.txt", 42, win, col_s, col_e)
                stripped = strip_ansi(tty_out)
                for ch in stripped:
                    self.assertGreaterEqual(ord(ch), 32)
                    self.assertNotEqual(ord(ch), 127)
                    self.assertNotEqual(ch, "\t")
        return _test
    setattr(TestUTF8AndTerminalFuzz, f"test_utf8_terminal_fuzz_{_i:03d}", _make_utf8_test())


class TestChunkBoundarySplitsExhaustive(unittest.TestCase):
    pass


# Test exact chunk splits across EVERY byte offset around chunk_size=64 for needles of length 1..16
_split_idx = 0
for _nlen in range(1, 17):
    _needle = bytes(65 + k for k in range(_nlen))  # A, AB, ABC, ...
    for _split_pos in range(64 - _nlen, 65):
        def _make_split_test(needle=_needle, pos=_split_pos):
            def _test(self):
                # Filler uses 'z' and occasional '\n' so no false positives
                lines_before = 3
                pre = b"z\nz\nz\n" + b"z" * (pos - 6)
                data = pre + needle + b"\nzzzzzzzzzz" * 10
                with patch.object(config, "CHUNK_SIZE", 64):
                    with tempfile.TemporaryFile() as tf:
                        tf.write(data)
                        tf.seek(0)
                        hits = list(search_stream(tf.fileno(), "bytes", needle, needle, len(needle), False, False, 4, True))
                        self.assertEqual(len(hits), 1)
                        self.assertEqual(hits[0][0], pos)
                        self.assertEqual(hits[0][1], needle)
                        self.assertEqual(hits[0][2][0], lines_before + 1)
            return _test
        setattr(TestChunkBoundarySplitsExhaustive, f"test_chunk_split_{_split_idx:03d}", _make_split_test())
        _split_idx += 1

# Additional multi-chunk newline tests across 15 chunks (with CHUNK_SIZE=64)
for _i in range(40):
    def _make_line_count_test(seed_i=_i):
        def _test(self):
            r = random.Random(5000 + seed_i)
            nl_count = r.randint(25, 180)
            parts = [b"zzzz" * r.randint(1, 4) + b"\n" for _ in range(nl_count)]
            prefix = b"".join(parts)
            data = prefix + b"TARGET_HERE\n" + b"zzzz\n" * 5
            with patch.object(config, "CHUNK_SIZE", 64):
                with tempfile.TemporaryFile() as tf:
                    tf.write(data)
                    tf.seek(0)
                    hits = list(search_stream(tf.fileno(), "bytes", b"TARGET_HERE", b"TARGET_HERE", 11, False, False, 4, True))
                    self.assertEqual(len(hits), 1)
                    self.assertEqual(hits[0][2][0], nl_count + 1)
        return _test
    setattr(TestChunkBoundarySplitsExhaustive, f"test_multi_chunk_lines_{_i:03d}", _make_line_count_test())


class TestGitignoreGrammarMatrix(unittest.TestCase):
    pass


_GI_CASES = [
    (["*.log"], "app.log", "app.log", False, True),
    (["*.log"], "sub/app.log", "app.log", False, True),
    (["*.log"], "app.py", "app.py", False, False),
    (["*.log", "!important.log"], "important.log", "important.log", False, False),
    (["*.log", "!important.log"], "debug.log", "debug.log", False, True),
    (["/root.txt"], "root.txt", "root.txt", False, True),
    (["/root.txt"], "sub/root.txt", "root.txt", False, False),
    (["build/"], "build", "build", True, True),
    (["build/"], "build", "build", False, False),
    (["build/"], "sub/build", "build", True, True),
    (["a/b"], "a/b", "b", False, True),
    (["a/b"], "x/a/b", "b", False, False),
    (["**/cache"], "cache", "cache", True, True),
    (["**/cache"], "a/b/cache", "cache", True, True),
    (["logs/**"], "logs/2025/a.txt", "a.txt", False, True),
    (["a/**/z"], "a/z", "z", False, True),
    (["a/**/z"], "a/b/c/z", "z", False, True),
    (["#comment", r"\#real"], "#real", "#real", False, True),
    (["#comment", r"\#real"], "comment", "comment", False, False),
    ([r"\!bang"], "!bang", "!bang", False, True),
    (["trail   "], "trail", "trail", False, True),
    ([r"trail\   "], "trail ", "trail ", False, True),
    (["*.py[cod]"], "main.pyc", "main.pyc", False, True),
    (["*.py[cod]"], "main.pyo", "main.pyo", False, True),
    (["*.py[cod]"], "main.py", "main.py", False, False),
    (["file[!0-9].txt"], "filea.txt", "filea.txt", False, True),
    (["file[!0-9].txt"], "file5.txt", "file5.txt", False, False),
    (["unclosed["], "unclosed[", "unclosed[", False, True),
    (["temp?"], "temp1", "temp1", False, True),
    (["temp?"], "temp12", "temp12", False, False),
]

for _i in range(150):
    _lines, _rel, _name, _isdir, _exp = _GI_CASES[_i % len(_GI_CASES)]
    def _make_gi_test(lines=_lines, rel=_rel, name=_name, isdir=_isdir, exp=_exp):
        def _test(self):
            rules = parse_ignore_lines(lines)
            base = "/fake/repo"
            active = [(base, rules)]
            full = os.path.join(base, rel.replace("/", os.sep))
            self.assertEqual(is_ignored(full, name, isdir, active), exp)
        return _test
    setattr(TestGitignoreGrammarMatrix, f"test_gitignore_rule_{_i:03d}", _make_gi_test())


class TestHeuristicAndEntropyFuzz(unittest.TestCase):
    pass


for _i in range(120):
    def _make_heur_test(seed_i=_i):
        def _test(self):
            r = random.Random(9000 + seed_i)
            # Any binary alphabet (2 distinct bytes) MUST have entropy <= 0.125 < 0.2
            b2 = bytes(r.choice([0x00, 0xFF]) for _ in range(r.randint(4, 24)))
            self.assertLessEqual(calculate_entropy(b2), 0.125 + 1e-9)
            self.assertEqual(find_heuristic_matches(b"xx" + b2 + b"xx", b2 + b"Z", min_len=4), [])

            # High-entropy substring of length 12..20 with 1 corrupted char at start or end
            chunk = bytes(r.randrange(65, 91) for _ in range(r.randint(12, 20)))
            if calculate_entropy(chunk[1:]) >= 0.2:
                corrupted = b"!" + chunk[1:]
                buf = b"0000" + chunk + b"0000"
                hits = find_heuristic_matches(buf, corrupted, min_len=4, case_sensitive=False)
                self.assertGreater(len(hits), 0)
                for off, matched, tot, sur in hits:
                    self.assertEqual(buf[off : off + sur].lower(), matched.lower())
        return _test
    setattr(TestHeuristicAndEntropyFuzz, f"test_heuristic_fuzz_{_i:03d}", _make_heur_test())


class TestEndToEndMatrixAndParallelConsistency(unittest.TestCase):
    def test_serial_vs_parallel_equivalence_across_80_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            for d_idx in range(4):
                sub = os.path.join(tmp, f"dir_{d_idx}")
                os.makedirs(sub)
                for f_idx in range(20):
                    fpath = os.path.join(sub, f"file_{f_idx}.py" if f_idx % 2 == 0 else f"note_{f_idx}.txt")
                    with open(fpath, "w") as f:
                        if f_idx % 3 == 0:
                            f.write(f"# header {d_idx}\ndef func_{f_idx}():\n    return 'ALPHA_TOKEN'\n")
                        else:
                            f.write(f"nothing relevant here {f_idx}\n")

            # Compare -j 1 vs -j 4 across multiple flags on 80-file tree (> 64 batch size!)
            for extra_flags in [
                ["-r", "ALPHA_TOKEN"],
                ["-r", "-S", "ALPHA_TOKEN"],
                ["-r", "-re", "^def func_[0-9]+"],
                ["-r", "-l", "ALPHA_TOKEN"],
                ["-r", "-V", "ALPHA_TOKEN"],
                ["-r", "-d", "-s", "ALPHA_TOKEN"],
                ["-r", "--count", "ALPHA_TOKEN"],
                ["-r", "-l", "--count", "ALPHA_TOKEN"],
                ["-r", "-ext", "py", "ALPHA_TOKEN"],
            ]:
                r1 = run_pgrf(extra_flags + ["-j", "1", tmp])
                r4 = run_pgrf(extra_flags + ["-j", "4", tmp])
                self.assertEqual(r1.returncode, r4.returncode, f"Flags: {extra_flags}")
                self.assertEqual(sorted(r1.stdout.splitlines()), sorted(r4.stdout.splitlines()), f"Flags: {extra_flags}")

    def test_symlink_loop_terminates_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, "sub")
            os.makedirs(sub)
            with open(os.path.join(sub, "hit.txt"), "w") as f:
                f.write("FIND_ME_LOOP\n")
            os.symlink(tmp, os.path.join(sub, "loop_back"))

            res = run_pgrf(["-r", "FIND_ME_LOOP", tmp])
            self.assertEqual(res.returncode, 0)
            self.assertEqual(len(res.stdout.strip().splitlines()), 1)

    def test_nest_depth_precision_1_2_3(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = os.path.join(tmp, "l1")
            d2 = os.path.join(d1, "l2")
            d3 = os.path.join(d2, "l3")
            os.makedirs(d3)
            for idx, d in enumerate([tmp, d1, d2, d3]):
                with open(os.path.join(d, f"f{idx}.txt"), "w") as f:
                    f.write("DEPTH_NEEDLE\n")

            # No -r: only depth 0 (f0)
            r0 = run_pgrf(["DEPTH_NEEDLE", tmp])
            self.assertEqual(len(r0.stdout.strip().splitlines()), 1)

            # -r --nest 1: depths 0 and 1 (f0, f1)
            r1 = run_pgrf(["-r", "--nest", "1", "DEPTH_NEEDLE", tmp])
            self.assertEqual(len(r1.stdout.strip().splitlines()), 2)

            # -r --nest 2: depths 0, 1, 2 (f0, f1, f2)
            r2 = run_pgrf(["-r", "--nest", "2", "DEPTH_NEEDLE", tmp])
            self.assertEqual(len(r2.stdout.strip().splitlines()), 3)

            # -r: all 4
            r_all = run_pgrf(["-r", "DEPTH_NEEDLE", tmp])
            self.assertEqual(len(r_all.stdout.strip().splitlines()), 4)

    def test_binary_probe_boundary_and_b_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            # Null byte at index 1023 -> classified as binary (skipped by default, scanned with -b)
            f_bin = os.path.join(tmp, "probe_1023.dat")
            with open(f_bin, "wb") as f:
                f.write(b"a" * 1023 + b"\x00" + b"BINARY_NEEDLE")

            r_skip = run_pgrf(["BINARY_NEEDLE", f_bin])
            self.assertEqual(r_skip.returncode, 1)

            r_bin = run_pgrf(["-b", "BINARY_NEEDLE", f_bin])
            self.assertEqual(r_bin.returncode, 0)
            self.assertIn("BINARY_NEEDLE", r_bin.stdout)

            # Null byte at index 1024 (outside first 1024 probe) -> scanned by default
            f_after = os.path.join(tmp, "probe_1024.dat")
            with open(f_after, "wb") as f:
                f.write(b"a" * 1024 + b"\x00" + b"BINARY_NEEDLE")
            r_after = run_pgrf(["BINARY_NEEDLE", f_after])
            self.assertEqual(r_after.returncode, 0)

    def test_slow_multi_batch_over_64_files(self):
        # Verify --slow on 70 files (> 64 batch size) works cleanly via -j 4
        with tempfile.TemporaryDirectory() as tmp:
            for i in range(70):
                with open(os.path.join(tmp, f"f_{i:02d}.txt"), "w") as f:
                    f.write("SLOW_TOKEN\n")

            res = run_pgrf(["-r", "--slow", "-j", "4", "SLOW_TOKEN", tmp], stdin_data="\n\n\n\n")
            self.assertEqual(res.returncode, 0)
            self.assertEqual(len(res.stdout.strip().splitlines()), 70)

    def test_json_context_and_hex_line_null(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "sample.txt")
            with open(fpath, "wb") as f:
                f.write(b"line_one\nTARGET_WORD\nline_three\n")

            # Text with -C 1 + --offset -> JSON still has integer "line" AND "context_before"/"context_after"
            r_txt = run_pgrf(["--json", "--offset", "-C", "1", "TARGET_WORD", fpath])
            rec_txt = json.loads(r_txt.stdout.strip())
            self.assertEqual(rec_txt["line"], 2)
            self.assertEqual(rec_txt["offset"], 9)
            self.assertEqual(rec_txt["context_before"], ["line_one"])
            self.assertEqual(rec_txt["context_after"], ["line_three"])

            # Hex mode -> JSON "line" is explicitly null
            r_hex = run_pgrf(["--json", "-h", "54 41 52 47 45 54", fpath])
            rec_hex = json.loads(r_hex.stdout.strip())
            self.assertIsNone(rec_hex["line"])
            self.assertEqual(rec_hex["offset"], 9)

    def test_disambiguation_and_mutual_exclusions(self):
        self.assertEqual(run_pgrf(["-s", "-h", "aa"]).returncode, 2)
        self.assertEqual(run_pgrf(["-re", "-H", "aa"]).returncode, 2)
        self.assertEqual(run_pgrf(["-S", "-I", "aa"]).returncode, 2)
        self.assertEqual(run_pgrf(["--gitignore", "--no-gitignore", "aa"]).returncode, 2)
        self.assertEqual(run_pgrf(["-l", "-d", "aa"]).returncode, 2)


if __name__ == "__main__":
    unittest.main()
