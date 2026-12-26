"""Short offline load and fault tests for the disposable console probe."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import console_soak_probe as probe


class ConsoleSoakTests(unittest.TestCase):
    def test_load_and_recovery(self):
        with probe.probe() as sample:
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(lambda _: sample(), range(24)))
            for result in results:
                self.assertTrue(result["ok"], result)
                self.assertEqual({k: result[k] for k in
                                  ("projects", "agents", "transfers", "tokens", "alerts")},
                                 dict(projects=3, agents=6, transfers=2, tokens=43200, alerts=4))
                self.assertGreater(result["bytes"], 0)
                self.assertGreater(result["latency_us"], 0)
                self.assertEqual(set(result), set("ok latency_us bytes projects agents transfers tokens alerts issues".split()))
            with patch.object(probe, "_request", side_effect=OSError("sensitive")):
                result = sample()
                self.assertFalse(result["ok"])
                self.assertEqual(result["issues"], ["request"])
            self.assertTrue(sample()["ok"])

    def test_corrupt_observation(self):
        original = probe._request
        def corrupt(port):
            data = json.loads(original(port))
            data["workspace"] = "sensitive"
            data["projects"][0]["ops"][0]["monitoring"]["lastReading"]["used"] = 1
            data["projects"][1]["ops"][0]["agents"][0]["thread"] = data["projects"][0]["ops"][0]["agents"][0]["thread"]
            data["projects"][2]["ops"][0]["usage"][0]["total"] = 0
            return json.dumps(data).encode()
        with probe.probe() as sample:
            with patch.object(probe, "_request", side_effect=corrupt):
                result = sample()
            self.assertFalse(result["ok"])
            self.assertTrue({"identity", "reading", "agents", "tokens"} <= set(result["issues"]))
            self.assertNotIn("sensitive", str(result))
            self.assertTrue(sample()["ok"])


if __name__ == "__main__":
    unittest.main()
