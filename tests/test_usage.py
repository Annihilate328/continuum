"""Generated, in-memory telemetry. No session files or account queries."""
from pathlib import Path
import secrets
import sys
import unittest
from unittest.mock import patch
import uuid

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/continuum/scripts"
with patch.object(sys, "path", [str(SCRIPTS), *sys.path]), patch.dict(sys.modules):
    import usage


def uid():
    return str(uuid.uuid4())


def counters(scale=1):
    amount = (10 + secrets.randbelow(500)) * scale
    return dict(inputTokens=amount, cachedInputTokens=amount // 2,
                outputTokens=amount * 2, reasoningOutputTokens=amount,
                totalTokens=amount * 3)


def bill(sid, data, model, effort):
    return dict(threadUsage=dict(threadId=sid, estimatedUsageCreditsMicros=data["totalTokens"],
                groups=[dict(data, model=model, reasoningEffort=effort)]))


def measure(sid, data, previous=None):
    meter = usage.TurnMeter(sid, previous, fresh=not previous)
    turn = dict(id=uid(), status="completed", durationMs=secrets.randbelow(5000))
    meter.feed("turn/started", dict(threadId=sid, turn=turn))
    event = dict(threadId=sid, turnId=turn["id"], tokenUsage=dict(total=data))
    meter.feed("thread/tokenUsage/updated", event)
    meter.feed("thread/tokenUsage/updated", event)
    return meter, turn, event


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.sid, self.model, self.effort = uid(), uid(), uid()
        self.data = counters()
        self.billing = bill(self.sid, self.data, self.model, self.effort)

    def test_deltas_coverage_and_privacy(self):
        meter, turn, event = measure(self.sid, self.data)
        for unrelated in (dict(threadId=uid()), dict(turnId=uid())):
            meter.feed("thread/tokenUsage/updated", dict(event, tokenUsage=None, **unrelated))
        secret = uid()
        self.billing.update(summary=secret, dailyUsageBuckets=[secret])
        self.billing["threadUsage"].update(nativeUsageUsdMicros=None, extra=secret)
        saved, first = meter.finish(turn, self.billing)
        self.assertNotIn(secret, str((saved, first)))
        self.assertEqual(first["tokens"], self.data)
        self.assertEqual(first["route"], dict(model=self.model, effort=self.effort, speed=None))
        self.assertEqual(first["costs"], dict(estimatedUsageCreditsMicros=self.data["totalTokens"]))
        delta = counters()
        total = {k: self.data[k] + delta[k] for k in self.data}
        meter, turn, _ = measure(self.sid, total, saved)
        billing = bill(self.sid, total, self.model, self.effort)
        billing["threadUsage"].update(nativeUsageUsdMicros=0)
        _, second = meter.finish(dict(turn, status="interrupted"), billing)
        self.assertNotIn("nativeUsageUsdMicros", second["costs"])
        self.assertEqual(second["tokens"], delta)
        totals = {}
        for sample in first, second:
            usage.accumulate(totals, sample)
        self.assertEqual(totals["turns"], 2)
        self.assertEqual(totals["incomplete"], 1)
        self.assertEqual(totals["attributed"], 2)
        self.assertEqual(totals["tokens"], total)
        self.assertEqual(totals["coverage"]["estimatedUsageCreditsMicros"], 2)
        self.assertEqual(totals["costs"]["estimatedUsageCreditsMicros"], total["totalTokens"])

    def test_unknown_reset_invalid_and_lagging(self):
        meter, turn, event = measure(self.sid, self.data)
        for bad in (None, {}, dict(threadUsage=None), bill(uid(), self.data, self.model, self.effort),
                    bill(self.sid, dict(self.data, outputTokens=1), self.model, self.effort),
                    bill(self.sid, counters(1000), self.model, self.effort)):
            _, sample = meter.finish(turn, bad)
            self.assertIsNone(sample["route"])
            self.assertFalse(sample["costs"])
            self.assertEqual(sample["tokens"], self.data)
        saved, _ = meter.finish(turn, self.billing)
        for patch_data in (dict(totalTokens=True), dict(cachedInputTokens=-1),
                           dict(inputTokens=0), dict(reasoningOutputTokens=2**64), counters(0)):
            modified = dict(self.data, **patch_data)
            meter, turn, event = measure(self.sid, modified, saved)
            _, sample = meter.finish(turn, self.billing)
            self.assertIsNone(sample["tokens"])
            self.assertFalse(sample["costs"])
        meter, turn, event = measure(self.sid, self.data)
        meter.feed("thread/tokenUsage/updated", dict(event, tokenUsage=dict(total=counters(0))))
        self.assertIsNone(meter.finish(turn, self.billing)[1]["tokens"])

    def test_mixed_routes_and_mismatched_notifications(self):
        meter, turn, event = measure(self.sid, self.data)
        routing = dict(event, fromModel=uid(), toModel=uid())
        meter.feed("model/rerouted", routing)
        _, sample = meter.finish(turn, self.billing)
        self.assertIsNone(sample["route"])
        self.assertEqual(sample["rerouted"]["target"], routing["toModel"])
        meter, turn, _ = measure(self.sid, self.data)
        rows = self.billing["threadUsage"]["groups"]
        rows[0]["totalTokens"] -= 1
        rows[0]["outputTokens"] -= 1
        rows.append(dict(model=uid(), totalTokens=1, inputTokens=0, outputTokens=1))
        _, sample = meter.finish(turn, self.billing)
        self.assertIsNone(sample["route"])
        self.assertTrue(sample["costs"])
        with self.assertRaises(ValueError):
            meter.finish(dict(turn, id=uid()))
        with self.assertRaises(ValueError):
            meter.feed("turn/started", dict(threadId=self.sid, turn=dict(id=uid())))

    def test_turn_start_is_optional_but_cannot_change(self):
        meter, turn, _ = measure(self.sid, self.data)
        for start in (None, 100, 100, None):
            meter.feed("turn/started", dict(threadId=self.sid, turn=dict(turn, startedAt=start)))
        self.assertEqual(meter.started_at, 100)
        for start in (True, 101, -1, "100"):
            with self.assertRaises(ValueError):
                meter.feed("turn/started", dict(threadId=self.sid, turn=dict(turn, startedAt=start)))

    def test_repeated_baseline_never_counts_zero_or_bills_the_gap_to_the_next_turn(self):
        meter, turn, _ = measure(self.sid, self.data)
        saved, first = meter.finish(turn, self.billing)
        totals = {}
        usage.accumulate(totals, first)
        for scale in (1, 1, None, 1, 6, 7):
            if scale is None:
                meter = usage.TurnMeter(self.sid, saved)
                turn = dict(id=uid(), status="interrupted")
                meter.feed("turn/started", dict(threadId=self.sid, turn=turn))
                saved, sample = meter.finish(turn)
                usage.accumulate(totals, sample)
                continue
            total = {key: value * scale for key, value in self.data.items()}
            meter, turn, _ = measure(self.sid, total, saved)
            saved, sample = meter.finish(turn, bill(self.sid, total, self.model, self.effort))
            usage.accumulate(totals, sample)
            if scale < 7:
                self.assertIsNone(sample["tokens"])
                self.assertIsNone(sample["route"])
                self.assertFalse(sample["costs"])
                self.assertNotIn("baseline", saved)
            else:
                self.assertEqual(sample["tokens"], self.data)
                self.assertEqual(sample["route"], first["route"])
        self.assertEqual(totals["turns"], 7)
        self.assertEqual(totals["coverage"]["totalTokens"], 2)
        self.assertEqual(totals["tokens"]["totalTokens"], self.data["totalTokens"] * 2)

    def test_group_totals_cannot_mask_invalid_components(self):
        meter, turn, _ = measure(self.sid, self.data)
        rows = self.billing["threadUsage"]["groups"]
        original = rows[0]
        for override in (dict(cachedInputTokens=True), dict(cachedInputTokens=self.data["inputTokens"] + 1),
                         dict(inputTokens=1, outputTokens=None), dict(outputTokens=-1)):
            rows[:] = [dict(original, **override)]
            _, sample = meter.finish(turn, self.billing)
            self.assertEqual(sample["tokens"], self.data)
            self.assertIsNone(sample["route"])
            self.assertFalse(sample["costs"])
        rows[:] = [dict(original, totalTokens=self.data["totalTokens"] - 1),
                   dict(model=uid(), totalTokens=1)]
        self.assertFalse(meter.finish(turn, self.billing)[1]["costs"])

    def test_reclassified_group_is_not_a_unique_model_delta(self):
        meter, turn, _ = measure(self.sid, self.data)
        saved, first = meter.finish(turn, self.billing)
        total = {key: value * 2 for key, value in self.data.items()}
        meter, turn, _ = measure(self.sid, total, saved)
        other = uid()
        rows = self.billing["threadUsage"]["groups"]
        rows.append(dict(rows[0], model=other))
        self.assertEqual(meter.finish(turn, self.billing)[1]["route"]["model"], other)
        for i, change in enumerate((-1, 1)):
            rows[i]["inputTokens"] += change
            rows[i]["outputTokens"] -= change
        _, sample = meter.finish(turn, self.billing)
        self.assertIsNone(sample["route"])
        self.assertEqual(sample["tokens"], first["tokens"])

    def test_no_baseline_never_attributes_history(self):
        meter = usage.TurnMeter(self.sid)
        turn = dict(id=uid(), status="failed")
        meter.feed("turn/started", dict(threadId=self.sid, turn=turn))
        meter.feed("thread/tokenUsage/updated", dict(threadId=self.sid, turnId=turn["id"],
                                                    tokenUsage=dict(total=self.data)))
        saved, sample = meter.finish(turn, self.billing)
        self.assertFalse(sample["costs"])
        self.assertIsNone(sample["tokens"])
        self.assertIsNone(sample["route"])
        with self.assertRaises(ValueError):
            usage.TurnMeter(uid(), saved)
        with self.assertRaises(ValueError):
            usage.TurnMeter(self.sid, saved, fresh=True)
        with self.assertRaises(ValueError):
            usage.TurnMeter(self.sid, saved).feed("turn/started", dict(threadId=self.sid, turn=turn))

    def test_configured_model_never_substitutes_for_actual_route(self):
        requested = dict(model=self.model, effort=self.effort)
        meter, turn, _ = measure(self.sid, self.data)
        _, sample = meter.finish(turn)
        self.assertEqual(usage.compare(requested, sample), "unknown")
        _, sample = meter.finish(turn, self.billing)
        self.assertEqual(usage.compare(requested, sample), "matched")
        self.assertEqual(usage.compare(dict(requested, effort=uid()), sample), "different")
        del sample["route"]["effort"]
        self.assertEqual(usage.compare(requested, sample), "model_only")
        sample["rerouted"] = dict(source=self.model, target=uid())
        self.assertEqual(usage.compare(requested, sample), "different")
