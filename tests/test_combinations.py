import os
import sys
import io
import json
import itertools
import tempfile
import subprocess
import unittest
from contextlib import redirect_stdout, redirect_stderr
from unittest.mock import patch

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from src.main import main as pgrf_main

PGRF_BIN = os.path.join(PROJECT_ROOT, "pgrf")


def run_pgrf(args, cwd=None, stdin_data=None):
    return subprocess.run(
        [sys.executable, PGRF_BIN] + args,
        cwd=cwd or PROJECT_ROOT,
        input=stdin_data,
        text=True,
        capture_output=True,
    )


def run_pgrf_inproc(args):
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    rc = 0
    with patch.object(sys, "argv", ["pgrf"] + args), redirect_stdout(out_buf), redirect_stderr(err_buf):
        try:
            rc = pgrf_main()
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 2
    return rc, out_buf.getvalue(), err_buf.getvalue()


class TestCombinatorialFlagMatrix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp_ctx = tempfile.TemporaryDirectory()
        cls.fixture_dir = cls._tmp_ctx.name
        os.makedirs(os.path.join(cls.fixture_dir, "sub"))
        os.makedirs(os.path.join(cls.fixture_dir, ".hidden_dir"))

        cls.top_file = os.path.join(cls.fixture_dir, "top.py")
        cls.nested_file = os.path.join(cls.fixture_dir, "sub", "nested.py")
        cls.plain_file = os.path.join(cls.fixture_dir, "sub", "plain.txt")
        cls.secret_file = os.path.join(cls.fixture_dir, ".hidden_dir", "secret.py")

        with open(cls.top_file, "w") as f:
            f.write("# header top\ndef f_top():\n    return 'ALPHA_TOKEN'\n")
        with open(cls.nested_file, "w") as f:
            f.write("# header sub\ndef f_sub():\n    return 'ALPHA_TOKEN'\n")
        with open(cls.plain_file, "w") as f:
            f.write("nothing matches in plain\n")
        with open(cls.secret_file, "w") as f:
            f.write("# header hid\ndef f_hid():\n    return 'ALPHA_TOKEN'\n")

    @classmethod
    def tearDownClass(cls):
        cls._tmp_ctx.cleanup()


_PAYLOAD_MODES = [
    ("lit_ci", [], "alpha_token", True),
    ("lit_s", ["-s"], "alpha_token", True),
    ("lit_S_hit", ["-S"], "ALPHA_TOKEN", True),
    ("lit_S_miss", ["-S"], "alpha_token", False),
    ("lit_I", ["-I"], "alpha_token", True),
    ("regex", ["-re"], r"^def f_[a-z]+", True),
    ("hex", ["-h"], "41 4C 50 48 41", True),
]

_TARGET_OUTPUT_MODES = [
    ("default", []),
    ("quiet", ["-q"]),
    ("offset", ["--offset"]),
    ("json", ["--json"]),
    ("files_with_matches", ["-l"]),
    ("files_with_matches_json", ["-l", "--json"]),
    ("files_with_matches_count", ["-l", "--count"]),
    ("dir_as_match", ["-d"]),
    ("union", ["-f", "-d"]),
    ("invert", ["-V"]),
    ("count", ["--count"]),
]

_THREAD_MODES = [("serial", ["-j", "1"]), ("parallel", ["-j", "4"])]
_SCOPE_MODES = [("cur", []), ("rec", ["-r"]), ("rec_dot", ["-r", "--dot"])]

_combo_idx = 0
for (_p_name, _p_flags, _pat, _expect_hit), (_o_name, _o_flags), (_t_name, _t_flags), (_s_name, _s_flags) in itertools.product(
    _PAYLOAD_MODES, _TARGET_OUTPUT_MODES, _THREAD_MODES, _SCOPE_MODES
):
    if _o_name == "dir_as_match" and _p_name.startswith("lit_ci"):
        continue
    if _o_name == "union" and _p_name.startswith("lit_ci"):
        continue

    def _make_combo_test(pf=_p_flags, pat=_pat, exp_hit=_expect_hit, of=_o_flags, tf=_t_flags, sf=_s_flags, o_name=_o_name, s_name=_s_name, p_name=_p_name):
        def _test(self):
            rc, out, err = run_pgrf_inproc(sf + tf + of + pf + [pat, self.fixture_dir])

            # 1. Misses (e.g. strict case mismatch)
            if not exp_hit:
                if o_name in ("count", "files_with_matches_count"):
                    # Documented contract: --count always exits 0 and prints "0" on zero hits
                    self.assertEqual(rc, 0)
                    self.assertEqual(out.strip(), "0")
                elif o_name == "invert":
                    self.assertEqual(rc, 0)
                else:
                    self.assertEqual(rc, 1, f"Expected rc=1 for miss, got {rc}. Out: {out}")
                    self.assertEqual(out.strip(), "")
                return

            # 2. Invert mode (-V)
            if o_name == "invert":
                if s_name == "cur":
                    self.assertIn(rc, (0, 1))
                else:
                    self.assertEqual(rc, 0)
                    self.assertIn("plain.txt", out)
                    self.assertNotIn("top.py", out)
                return

            # 3. Regular hits must exit 0
            self.assertEqual(rc, 0, f"Expected rc=0, got {rc}. Err: {err}")

            expected_files = 1 if s_name == "cur" else (3 if s_name == "rec_dot" else 2)

            if o_name == "files_with_matches":
                lines = [line for line in out.strip().splitlines() if line]
                self.assertEqual(len(lines), expected_files, f"Expected {expected_files} file paths, got: {lines}")
                for line in lines:
                    self.assertTrue(os.path.isfile(line), f"Expected real file path, got: {line}")
                    self.assertNotIn(":", line, f"-l output should not contain colons: {line}")

            elif o_name in ("files_with_matches_count", "count"):
                self.assertEqual(out.strip(), str(expected_files))

            elif o_name == "dir_as_match":
                self.assertIn("/", out)

            elif o_name == "json":
                for line in out.strip().splitlines():
                    rec = json.loads(line)
                    self.assertIn("path", rec)

            elif o_name == "default":
                if p_name == "hex":
                    self.assertIn("414c504841", out)
                elif p_name == "regex":
                    self.assertIn("def f_", out)
                else:
                    self.assertIn("ALPHA_TOKEN", out)

                self.assertIn("top.py", out)
                if s_name != "cur":
                    self.assertIn("nested.py", out)
                if s_name == "rec_dot":
                    self.assertIn("secret.py", out)

        return _test

    setattr(TestCombinatorialFlagMatrix, f"test_semantic_{_combo_idx:03d}_{_p_name}_{_o_name}_{_t_name}_{_s_name}", _make_combo_test())
    _combo_idx += 1


class TestStdinCartesianAndContracts(unittest.TestCase):
    pass


_STDIN_CASES = [
    (["needle"], "hello\nNEEDLE\nbye\n", 0, "<stdin>:2:NEEDLE"),
    (["-S", "needle"], "hello\nNEEDLE\nbye\n", 1, ""),
    (["-I", "needle"], "hello\nNEEDLE\nbye\n", 0, "<stdin>:2:NEEDLE"),
    (["-re", "^line_[0-9]+"], "x\nline_42\ny\n", 0, "<stdin>:2:line_42"),
    (["-h", "6E 65 65"], "needle", 0, "<stdin>:0x0:6e6565"),
    (["-l", "needle"], "needle one\nneedle two\n", 0, "<stdin>"),
    (["-V", "needle"], "nothing here\n", 0, "<stdin>"),
    (["-V", "needle"], "contains needle here\n", 1, ""),
    (["--count", "needle"], "needle\nneedle\n", 0, "2"),
    (["--json", "needle"], "needle\n", 0, '"path": "<stdin>"'),
]
for _idx, (_flags, _inp, _rc, _substr) in enumerate(_STDIN_CASES):
    def _make_stdin_test(fl=_flags, inp=_inp, rc=_rc, sub=_substr):
        def _test(self):
            res = run_pgrf(fl + ["-"], stdin_data=inp)
            self.assertEqual(res.returncode, rc, res.stderr)
            if sub:
                self.assertIn(sub, res.stdout)
            else:
                self.assertEqual(res.stdout.strip(), "")
        return _test
    setattr(TestStdinCartesianAndContracts, f"test_stdin_case_{_idx:02d}", _make_stdin_test())


class TestDisambiguationAndDocTruth(unittest.TestCase):
    def test_recursive_file_name_search_not_tricked_by_cwd_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, "sub")
            os.makedirs(sub)
            f1 = os.path.join(tmp, "config.py")
            f2 = os.path.join(sub, "config.py")
            open(f1, "w").close()
            open(f2, "w").close()

            res = run_pgrf(["-r", "-f", "config.py"], cwd=tmp)
            self.assertEqual(res.returncode, 0)
            self.assertEqual(sorted(res.stdout.strip().splitlines()), sorted([f1, f2]))

    def test_multi_directory_listing_without_pattern(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = os.path.join(tmp, "d1")
            d2 = os.path.join(tmp, "d2")
            os.makedirs(os.path.join(d1, "alpha"))
            os.makedirs(os.path.join(d2, "beta"))

            res = run_pgrf(["-d", d1, d2])
            self.assertEqual(res.returncode, 0)
            self.assertIn("alpha/", res.stdout)
            self.assertIn("beta/", res.stdout)

    def test_d_with_stdin_errors_cleanly(self):
        res = run_pgrf(["-d", "needle", "-"], stdin_data="needle\n")
        self.assertEqual(res.returncode, 2)
        self.assertIn("standard input", res.stderr)

    def test_extension_dot_vs_alias_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            fc = os.path.join(tmp, "a.c")
            fcpp = os.path.join(tmp, "b.cpp")
            with open(fc, "w") as f: f.write("X_TOK\n")
            with open(fcpp, "w") as f: f.write("X_TOK\n")

            r_lit = run_pgrf(["-ext", ".c", "X_TOK", tmp])
            self.assertEqual(r_lit.stdout.strip(), f"{fc}:1:X_TOK")

            r_alias = run_pgrf(["-ext", "c", "X_TOK", tmp])
            self.assertEqual(len(r_alias.stdout.strip().splitlines()), 2)

    def test_heuristic_with_context_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            fpath = os.path.join(tmp, "ctx.txt")
            with open(fpath, "w") as f:
                f.write("before_line\ndef parse_hex_string():\nafter_line\n")

            res = run_pgrf(["-H", "-C", "1", "parse_hex_strng_xyz", fpath])
            self.assertEqual(res.returncode, 0)
            self.assertIn("before_line", res.stdout)
            self.assertIn("after_line", res.stdout)

    def test_filters_and_exclusions_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            d_inc = os.path.join(tmp, "keep_dir")
            d_exc = os.path.join(tmp, "skip_dir")
            os.makedirs(d_inc)
            os.makedirs(d_exc)
            with open(os.path.join(d_inc, "good.py"), "w") as f: f.write("MATCH_KEY\n" * 10)
            with open(os.path.join(d_inc, "bad.tmp"), "w") as f: f.write("MATCH_KEY\n")
            with open(os.path.join(d_inc, "tiny.py"), "w") as f: f.write("MATCH_KEY")
            with open(os.path.join(d_exc, "ignored.py"), "w") as f: f.write("MATCH_KEY\n")

            res = run_pgrf([
                "-r", "-l",
                "-id", "keep_dir", "-xd", "skip_dir",
                "-i", "*.py", "-x", "*bad*",
                "--min-size", "20b", "--max-size", "1k",
                "MATCH_KEY", tmp
            ])
            self.assertEqual(res.returncode, 0)
            self.assertEqual(res.stdout.strip(), os.path.join(d_inc, "good.py"))

    def test_readme_and_docs_exit_codes_exact(self):
        self.assertEqual(run_pgrf([]).returncode, 0)
        self.assertEqual(run_pgrf(["--help"]).returncode, 0)
        self.assertEqual(run_pgrf(["-h"]).returncode, 0)
        self.assertEqual(run_pgrf(["-h", "ZZ"]).returncode, 2)
        self.assertEqual(run_pgrf(["-re", "[unclosed", "."]).returncode, 2)


if __name__ == "__main__":
    unittest.main()
