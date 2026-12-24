"""仅在内存中生成计划与回执，核对漏测和错配。"""

import hashlib
import json
import unittest
from uuid import uuid4

import benchmark


def uid():
    return uuid4().hex


def encode(value):
    return json.dumps(value).encode()


class BenchmarkTests(unittest.TestCase):
    def setUp(self):
        self.case = dict(id=uid(), split="dev", level=uid(), condition=uid(), gates=[uid(), uid()])
        versions = {arm: uid() for arm in benchmark.ARMS}
        self.plan = dict(arms=versions, repeats=2, cases=[self.case])
        self.runs = [
            dict(case=self.case["id"], arm=arm, round=n, version=versions[arm],
                 condition=self.case["condition"], status="ok", model="m", evidence=uid(),
                 gates=dict.fromkeys(self.case["gates"], True), tokens=n, elapsed_ms=n * 1.5)
            for arm in versions for n in (1, 2)
        ]

    def report(self):
        data = encode(self.plan)
        return benchmark.score(data, encode(dict(plan_sha256=hashlib.sha256(data).hexdigest(), runs=self.runs)))

    def test_unknown_is_not_a_shared_model(self):
        for row in self.runs:
            row["model"] = "N/A"
        case = self.report()["cases"][0]
        self.assertFalse(case["comparable"])
        self.assertIsNone(case["resources"]["tokens"])

    def test_digest_binds_exact_file(self):
        data = encode(self.plan)
        frozen = benchmark.score(data)
        self.assertEqual(frozen["planned"], 8)
        with self.assertRaises(ValueError):
            benchmark.score(data + b"\n", encode(dict(frozen, runs=self.runs)))
        with self.assertRaises(ValueError):
            benchmark.score(data, b'{"runs":[],"runs":[]}')

    def test_split_level_and_denominators(self):
        self.plan["cases"].append(dict(self.case, id=uid(), level=uid(), split="holdout"))
        report = self.report()
        self.assertEqual((report["planned"], report["observed"]), (16, 8))
        dev, holdout = report["cases"]
        self.assertNotEqual(dev["level"], holdout["level"])
        self.assertEqual((dev["split"], holdout["split"]), ("dev", "holdout"))
        self.assertTrue(dev["comparable"])
        self.assertEqual(dev["resources"]["tokens"]["dev"], dict(min=1, max=2, median=1.5))
        self.assertFalse(holdout["comparable"])
        self.assertEqual(len(holdout["issues"]), 8)
        self.assertEqual(holdout["arms"]["candidate"]["missing"], 2)
        self.plan["cases"][1]["id"] = self.case["id"]
        with self.assertRaises(ValueError):
            self.report()

    def test_omitted_failed_and_unrun_are_distinct(self):
        self.runs[0]["status"] = "failed"
        self.runs[1]["status"] = "incomparable"
        self.runs[2]["status"] = "not_run"
        del self.runs[3]
        case = self.report()["cases"][0]
        self.assertEqual([i["state"] for i in case["issues"]], ["failed", "incomparable", "not_run", "missing"])
        self.assertFalse(case["comparable"])
        self.assertIsNone(case["resources"]["tokens"])

    def test_fast_failure_cannot_earn_an_efficiency_result(self):
        gate = self.case["gates"][0]
        self.runs[-1]["gates"][gate] = False
        self.runs[-1]["elapsed_ms"] = 0
        case = self.report()["cases"][0]
        self.assertTrue(case["comparable"])
        self.assertEqual(case["arms"]["candidate"]["gate_failed"], 1)
        self.assertEqual(case["issues"][0]["gaps"], ["failed:" + gate])
        self.assertEqual(case["resources"], dict(tokens=None, elapsed_ms=None))

    def test_incomplete_or_wrong_execution_cannot_pass(self):
        first = self.runs[0]
        for change in (dict(gates={}), dict(evidence=""), dict(evidence="unknown"), dict(version=uid()), dict(condition=uid()),
                       dict(level=uid()), dict(split="holdout")):
            with self.subTest(change=change):
                self.runs[0] = dict(first, **change)
                case = self.report()["cases"][0]
                self.assertEqual(case["arms"]["native"]["incomparable"], 1)
                self.assertFalse(case["comparable"])

    def test_unknown_or_changed_model_keeps_local_counts_only(self):
        for model in (None, "unknown", "unverified", "?", "待核实", uid()):
            self.runs[0]["model"] = model
            case = self.report()["cases"][0]
            self.assertEqual(case["arms"]["native"]["passed"], 2)
            self.assertFalse(case["comparable"])
            self.assertIsNone(case["resources"]["elapsed_ms"])

    def test_incomplete_meter_does_not_become_zero(self):
        del self.runs[0]["tokens"]
        self.runs[1]["tokens"] = 0
        case = self.report()["cases"][0]
        self.assertEqual(case["arms"]["native"]["tokens_n"], 1)
        self.assertIsNone(case["resources"]["tokens"])
        self.assertIsNotNone(case["resources"]["elapsed_ms"])

    def test_invalid_rows_cannot_replace_a_failure(self):
        first = self.runs[0]
        for change in (dict(round=2), dict(round=0), dict(round=True), dict(arm=uid()), dict(case=uid()),
                       dict(evidence=self.runs[1]["evidence"]), dict(tokens=False), dict(tokens=-1),
                       dict(elapsed_ms=float("nan")), dict(gates={self.case["gates"][0]: 1})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.runs[0] = dict(first, **change)
                self.report()


if __name__ == "__main__":
    unittest.main()
