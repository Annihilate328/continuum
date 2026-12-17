"""All session data and homes in these tests are synthetic and temporary."""

from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "skills/continuum/scripts/context_meter.py"
spec = importlib.util.spec_from_file_location("context_meter", SCRIPT)
meter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(meter)
SID = "01a28130-f8c0-7000-8000-000000000015"  # 2026-12-16 23:30 UTC
STAMP = "2026-12-17T01:02:03.456Z"


def token(used=750, window=1000, stamp=STAMP):
    info = {"last_token_usage": {"total_tokens": used}, "model_context_window": window,
            "total_token_usage": {"total_tokens": 900000}}
    return {"type": "event_msg", "timestamp": stamp, "payload": {"type": "token_count", "info": info}}


def write(path, *events):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(json.dumps(e).encode() + b"\r\n" for e in events))


class ContextMeterTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / ".codex"
        env = patch.dict(os.environ, {"CODEX_HOME": str(self.home)})
        env.start()
        self.addCleanup(env.stop)
        self.path = self.home / "sessions/2026/12/16" / f"rollout-2026-12-16T23-30-00-{SID}.jsonl"
        self.other = self.path.with_name(self.path.name.replace(SID, SID[:-1] + "6"))

    def unavailable(self, sid=SID, path=None):
        with self.assertRaisesRegex(ValueError, "^context sample unavailable$") as caught:
            meter.sample(sid, path)
        self.assertIsNone(caught.exception.__context__)

    def test_latest_snapshot_without_cumulative_or_other_session(self):
        write(self.path, token(333), token(), {"type": "response_item", "payload": token(888)["payload"]})
        write(self.other, token(991))
        with patch.object(Path, "open", autospec=True, side_effect=Path.open) as opened:
            result = meter.sample(SID)
        opened.assert_called_once_with(self.path, "rb")
        self.assertEqual(result, dict(used=750, window=1000, percent=75.0, observed_at=STAMP))
        self.assertIs(type(result["percent"]), float)

    def test_fallback_home_and_adjacent_day(self):
        path = self.home / "sessions/2026/12/17" / f"rollout-2026-12-17T10-30-00-{SID}.jsonl"
        write(path, token(2, 3))
        del os.environ["CODEX_HOME"]
        with patch.object(Path, "home", return_value=self.home.parent):
            self.assertEqual(meter.sample(SID)["percent"], 200 / 3)

    def test_explicit_path_and_id(self):
        write(self.path, token(0))
        for path in (self.path, str(self.path)):
            self.assertEqual(meter.sample(SID, path)["used"], 0)
        write(self.other, token(500))
        self.unavailable(path=self.other)
        for sid in ("", None, "*", "../" + SID, SID.replace("-", ""), SID.replace("7000", "4000")):
            self.unavailable(sid)

    @unittest.skipUnless(os.name == "nt", "Windows extended drive paths")
    def test_extended_drive_alias_is_only_valid_in_the_same_store(self):
        write(self.path, token())
        prefix = "\\\\?\\"
        self.assertEqual(meter.sample(SID, prefix + str(self.path)), meter.sample(SID, self.path))
        with patch.dict(os.environ, CODEX_HOME=prefix + str(self.home)):
            self.assertEqual(meter.sample(SID, self.path)["used"], 750)
        with patch.object(Path, "open", side_effect=AssertionError("unexpected read")):
            for value in (prefix + str(self.home.parent / self.path.name),
                          prefix + str(self.path.parent / ".." / "16" / self.path.name),
                          prefix + "GLOBALROOT\\Device\\" + self.path.name,
                          prefix + "UNC\\server\\share\\" + self.path.name):
                self.unavailable(path=value)

    def test_outside_tree_and_bad_names_rejected_without_reading(self):
        for path in (self.home / self.path.name, self.home / "sessions" / self.path.name,
                     self.path.with_name("archive-" + self.path.name),
                     self.path.with_name(self.path.name.replace("23-30-00", "99-00-00")),
                     self.path.parent / ".." / "16" / self.path.name):
            write(path, token())
            with patch.object(Path, "open", side_effect=AssertionError("unexpected read")):
                self.unavailable(path=path)

    def test_missing_or_ambiguous_file(self):
        self.unavailable()
        write(self.path, token())
        write(self.path.with_name(self.path.name.replace("23-30-00", "23-31-00")), token())
        self.unavailable()

    def test_link_or_reparse_point_in_path(self):
        write(self.path, token())
        original = Path.lstat
        for target, mode, attrs in ((self.path, stat.S_IFLNK, 0),
                                    (self.path.parent.parent, stat.S_IFDIR, stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            def inspect(path):
                if path == target:
                    return SimpleNamespace(st_mode=mode, st_file_attributes=attrs)
                return original(path)
            with patch.object(Path, "lstat", inspect), patch.object(Path, "open") as opened:
                self.unavailable()
                self.unavailable(path=self.path)
                opened.assert_not_called()

    def test_compaction_invalidates_until_next_snapshot(self):
        for event in ({"type": "compacted"}, {"type": "event_msg", "payload": {"type": "context_compacted"}}):
            write(self.path, token(), event)
            self.unavailable()
            write(self.path, token(), event, token(7))
            self.assertEqual(meter.sample(SID)["used"], 7)

    def test_latest_missing_or_invalid_values_never_fall_back(self):
        missing = token()
        del missing["payload"]["info"]["last_token_usage"]
        for bad in (missing, {"type": "event_msg", "payload": {"type": "token_count", "info": None}},
                    token(False), token(-1), token(1.5), token("5"), token(1, 0), token(1, True),
                    token(1001), token(stamp=STAMP[:-1]), token(stamp="invalid"), token(stamp=None)):
            with self.subTest(bad=bad):
                write(self.path, token(), bad)
                self.unavailable()

    def test_read_budget_and_chunk_boundary(self):
        write(self.path, token(), {"type": "turn_context", "padding": "x" * 190})
        with patch.object(meter, "_CHUNK", 31):
            self.assertEqual(meter.sample(SID)["used"], 750)
        with patch.object(meter, "_LIMIT", 128):
            self.unavailable()
        self.path.write_bytes(b"invalid prefix\n" * 10000 + json.dumps(token()).encode())
        self.assertEqual(meter.sample(SID)["used"], 750)

    def test_truncated_record_is_private_and_unavailable(self):
        write(self.path, token())
        with self.path.open("ab") as stream:
            stream.write(b'{"type":"event_msg","secret":"never print this')
        before = self.path.read_bytes()
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.unavailable()
        self.assertEqual(output.getvalue(), "")
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])


if __name__ == "__main__":
    unittest.main()
