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


def event(kind, **fields):
    return dict(type="event_msg", payload=dict(type=kind, **fields))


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

    def scoped(self, *records, stage=None):
        write(self.path, *records)
        if stage is None:
            return meter.sample(SID, self.path, turn="active")
        with self.assertRaises(meter.SampleError) as caught:
            meter.sample(SID, self.path, turn="active")
        self.assertIsNone(caught.exception.__context__)
        self.assertEqual(caught.exception.stage, stage)

    def test_turn_requires_current_open_boundary_and_a_later_reading(self):
        old = event("task_started", turn_id="past")
        for alias in ("task_started", "turn_started"):
            current = event(alias, turn_id="active")
            for history in ((token(),), (old, token()), (current, token(), old),
                            (current, token(), dict(type="turn_context", payload=dict(turn_id="past"))),
                            (dict(current, timestamp="2026-12-17T02:00:00Z"), token())):
                self.scoped(*history, stage="turn")
            for end in ("task_complete", "turn_complete", "turn_aborted", "thread_rolled_back"):
                self.scoped(current, token(), event(end), stage="turn")
                self.scoped(current, token(), event(end), token(800), stage="turn")
            good = self.scoped(old, token(), event("task_complete"), current, token(800))
            self.assertEqual(good, dict(used=800, window=1000, percent=80, observed_at=STAMP))

    def test_current_turn_before_first_count_does_not_use_response_or_previous_turn(self):
        info = token()["payload"]["info"]
        response = dict(type="token_usage_record", payload=dict(turn_id="active", root_turn_id="active",
                        thread_id=SID, session_id=SID, usage=info["last_token_usage"],
                        thread_token_usage=info["total_token_usage"]))
        for alias in ("task_started", "turn_started"):
            start = event(alias, turn_id="active", model_context_window=1000)
            self.scoped(start, stage="awaiting_count")
            self.scoped(token(), start, stage="awaiting_count")
            history = [token(905), event("task_complete"), start, response, event("item_completed")]
            self.scoped(*history, stage="awaiting_count")
            self.scoped(*history, event("task_complete"), stage="turn")
            self.scoped(*history, dict(type="compacted"), stage="compaction")
            self.assertEqual(self.scoped(*history, token())["used"], 750)

    def test_repeated_counts_do_not_renew_age_or_cross_boundaries(self):
        start = event("task_started", turn_id="active")
        again = token(stamp="2026-12-17T01:04:07Z")
        again["payload"]["rate_limits"] = {}
        again["payload"]["info"]["last_usage_includes_reasoning"] = True
        self.assertEqual(self.scoped(start, token(), again)["observed_at"], STAMP)
        self.scoped(token(), start, again, stage="replay")
        unknown = event("token_count", info=None)
        self.scoped(token(), start, unknown, again, stage="replay")
        self.scoped(start, token(), unknown, stage="snapshot")
        for boundary in (dict(type="compacted"), event("context_compacted")):
            self.scoped(start, token(), boundary, stage="compaction")
            self.scoped(start, token(), boundary, again, stage="replay")
            self.assertEqual(self.scoped(start, token(), boundary, token(15))["used"], 15)
        # Same size with a real cumulative increment is a new observation.
        again["payload"]["info"]["total_token_usage"]["total_tokens"] += 750
        self.assertEqual(self.scoped(token(), start, again)["observed_at"], again["timestamp"])

    def test_long_turn_requires_matching_response_and_a_distinct_count(self):
        start = event("task_started", turn_id="active")
        padding = dict(type="response_item", payload="x" * 2048)
        info = token()["payload"]["info"]
        proof = dict(turn_id="active", root_turn_id="active", thread_id=SID, session_id=SID,
                     usage=info["last_token_usage"], thread_token_usage=info["total_token_usage"])
        response = dict(type="token_usage_record", payload=proof)
        with patch.object(meter, "_LIMIT", 1536), patch.object(meter, "_CHUNK", 37):
            prefix = (start, padding, token(500))
            self.scoped(*prefix, token(), stage="turn")
            self.scoped(*prefix, response, stage="turn")
            self.scoped(start, padding, response, token(), stage="turn")
            self.scoped(*prefix, response, dict(type="compacted"), token(), stage="turn")
            for key in proof:
                wrong = {key: "other" if key.endswith("_id") else dict(total_tokens=42)}
                self.scoped(*prefix, dict(response, payload=dict(proof, **wrong)), token(), stage="turn")
            self.assertEqual(self.scoped(*prefix, response, token())["used"], 750)

    def test_after_compaction_prove_the_missing_charge_before_linked_counts(self):
        def pair(n, used, counted, cost):
            stamp = f"2026-12-17T01:02:{n:02d}Z"
            count = token(used, stamp=stamp)
            count["payload"]["info"]["total_token_usage"]["total_tokens"] = counted
            record = dict(turn_id="active", root_turn_id="01a28130-f8c0-7000-8000-000000000026",
                          thread_id=SID, session_id=SID, response_id=str(n), usage=dict(total_tokens=used),
                          turn_token_usage=dict(total_tokens=counted+cost), thread_token_usage=dict(total_tokens=counted+cost))
            return dict(type="token_usage_record", timestamp=stamp, payload=record), count
        start = event("task_started", turn_id="active")
        old = pair(1, 910, 5000, 0)[1]
        compress = pair(2, 975, 5975, 0)[0]
        marker = dict(type="compacted", timestamp="2026-12-17T01:02:03Z")
        after = pair(4, 120, 5000, 975)[1]
        fresh = (*pair(5, 700, 5700, 975), *pair(6, 825, 6525, 975))
        prefix = (start, dict(type="response_item", payload="x"*7000), old)
        with patch.object(meter, "_LIMIT", 5000):
            ok = self.scoped(*prefix, compress, marker, after, *fresh)
            self.assertEqual(ok["used"], 825)
            self.assertEqual(ok["since_compaction"], after["timestamp"])
            self.scoped(*prefix, after, *fresh, stage="turn")
            self.scoped(*prefix, marker, after, *fresh, stage="turn")
            for patch_key, value in (("session_id", "other"), ("root_turn_id", SID),
                                     ("usage", dict(total_tokens=974)), ("response_id", "")):
                changed = dict(compress,payload=dict(compress["payload"], **{patch_key:value}))
                self.scoped(*prefix, changed, marker, after, *fresh, stage="turn")
            shifted = (*pair(5, 700, 5700, 970), *pair(6, 825, 6525, 970))
            self.scoped(*prefix, compress, marker, after, *shifted, stage="turn")

    def test_linked_desktop_turn_requires_two_scoped_responses(self):
        root = "01a28130-f8c0-7000-8000-000000000026"
        start = event("task_started", turn_id="active")
        padding = dict(type="response_item", payload="x" * 4096)
        def pair(i, used, total, running):
            stamp = f"2026-12-17T01:02:{i:02d}Z"
            count = token(used, stamp=stamp)
            count["payload"]["info"]["total_token_usage"]["total_tokens"] = total
            response = dict(type="token_usage_record", timestamp=stamp, payload=dict(
                turn_id="active", root_turn_id=root, session_id=SID, thread_id=SID,
                response_id=str(i), usage=dict(total_tokens=used),
                turn_token_usage=dict(total_tokens=running), thread_token_usage=dict(total_tokens=total)))
            return response, count
        old, first = pair(1, 710, 5000, 3000)
        new, second = pair(2, 820, 5820, 3820)
        with patch.object(meter, "_LIMIT", 2500):
            prefix = (start, padding)
            self.assertEqual(self.scoped(*prefix, old, first, new, second)["used"], 820)
            pending, _ = pair(3, 915, 6735, 4735)
            ready = (*prefix, old, first, new, second)
            latest = self.scoped(*ready, pending)
            self.assertEqual((latest["used"], latest["observed_at"]), (820, second["timestamp"]))
            self.scoped(*ready, pending, pending, stage="turn")
            for field, value in (("root_turn_id", SID), ("turn_id", "other"), ("session_id", SID+"x"),
                                 ("thread_id", "other"), ("usage", dict(total_tokens=1)),
                                 ("turn_token_usage", dict(total_tokens=4736)), ("response_id", "2"),
                                 ("thread_token_usage", dict(total_tokens=9999))):
                self.scoped(*ready, dict(pending, payload=dict(pending["payload"], **{field: value})),
                            stage="turn")
            early = dict(pending, timestamp=old["timestamp"])
            self.scoped(*ready, early, stage="turn")
            below, low_count = pair(2, 760, 5760, 3760)
            pending_high, _ = pair(3, 900, 6660, 4660)
            low = self.scoped(*prefix, old, first, below, low_count, pending_high)
            self.assertEqual(low["used"], 760)
            earliest, zero = pair(0, 650, 4290, 2290)
            self.assertEqual(self.scoped(*prefix, earliest, zero, old, first, new, second)["used"], 820)
            for previous in (dict(earliest, payload=dict(earliest["payload"], response_id="2")),
                             dict(earliest, payload=dict(earliest["payload"], response_id="1")),
                             dict(earliest, payload=dict(earliest["payload"], thread_token_usage=dict(total_tokens=5000)))):
                self.scoped(*prefix, previous, zero, old, first, new, second, stage="turn")
            replay_old, replay_first = pair(3, 710, 5000, 3000)
            replay_new, replay_second = pair(4, 820, 5820, 3820)
            replay_old["payload"]["response_id"] = "1"
            replay_new["payload"]["response_id"] = "2"
            with patch.object(meter, "_LIMIT", 3900):
                self.scoped(*prefix, old, first, new, second,
                            replay_old, replay_first, replay_new, replay_second, stage="turn")
            self.scoped(*prefix, first, new, second, stage="turn")
            self.scoped(*prefix, old, first, second, stage="turn")
            self.scoped(*prefix, old, first, dict(type="compacted"), new, second, stage="turn")
            for field, value in (("root_turn_id", SID), ("root_turn_id", None), ("turn_id", "other"),
                                 ("response_id", "1"), ("session_id", "other"), ("thread_id", "other"),
                                 ("usage", dict(total_tokens=819)), ("turn_token_usage", dict(total_tokens=3821)),
                                 ("thread_token_usage", dict(total_tokens=5821))):
                bad = dict(new, payload=dict(new["payload"], **{field: value}))
                self.scoped(*prefix, old, first, bad, second, stage="turn")
            self.scoped(*prefix, old, first, dict(new, timestamp=STAMP), second, stage="turn")
            self.scoped(*prefix, old, first, new, second, event("task_complete"), stage="turn")
            self.scoped(*prefix, old, first, new, second, second, stage="turn")

    def test_response_total_can_include_compression_outside_the_window_counters(self):
        start = event("task_started", turn_id="active")
        info = token()["payload"]["info"]
        proof = dict(turn_id="active", root_turn_id="active", thread_id=SID, session_id=SID,
                     usage=info["last_token_usage"],
                     thread_token_usage=dict(total_tokens=info["total_token_usage"]["total_tokens"] + 1))
        response = dict(type="token_usage_record", payload=proof)
        self.assertEqual(self.scoped(start, response, token())["used"], 750)
        # A difference in the counters is not a transferable offset. Once the
        # start is gone the response can no longer corroborate an unscoped count.
        padding = dict(type="response_item", payload="x" * 2048)
        with patch.object(meter, "_LIMIT", 1536):
            self.scoped(start, padding, token(500), response, token(), stage="turn")

    def test_full_budget_requires_response_before_original_count(self):
        start = event("task_started", turn_id="active")
        padding = dict(type="response_item", payload="x" * (2 * 1024 * 1024))
        count = token(206720, 258400)
        info = count["payload"]["info"]
        proof = dict(type="token_usage_record", timestamp=STAMP, payload=dict(
            turn_id="active", root_turn_id="active", thread_id=SID, session_id=SID,
            usage=info["last_token_usage"], thread_token_usage=info["total_token_usage"]))
        prefix = (start, padding, token(206719, 258400))
        later = "2026-12-17T01:02:06Z"
        repeat = dict(count, timestamp=later)
        current = self.scoped(*prefix, proof, count, repeat)
        self.assertEqual((current["percent"], current["observed_at"]), (80, STAMP))
        self.scoped(*prefix, dict(proof, timestamp=later), count, stage="turn")
        self.scoped(*prefix, count, proof, repeat, stage="turn")

    def test_changed_tail_is_not_used_to_issue_a_signal(self):
        original = meter._tail

        def changing(stream):
            lines = list(original(stream))
            with self.path.open("ab") as out:
                out.write(b'{"type":"compacted"}\n')
            yield from lines

        for turn in ("active", None):
            with self.subTest(turn=turn):
                write(self.path, event("task_started", turn_id="active"), token(800))
                with patch.object(meter, "_tail", changing), self.assertRaises(meter.SampleError) as caught:
                    meter.sample(SID, turn=turn)
                self.assertEqual(caught.exception.stage, "snapshot")
                with self.assertRaises(meter.SampleError) as caught:
                    meter.sample(SID, turn=turn)
                self.assertEqual(caught.exception.stage, "compaction")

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
