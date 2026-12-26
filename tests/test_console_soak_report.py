"""离线样例测试，不创建报告文件。"""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from console_soak_report import render

BASE = 1800000000


def samples(count):
    return [dict(n=i, wall=BASE+i*60, ok=True, latency_us=1000+i,
                 projects=3, agents=6, transfers=2, tokens=43200+i, alerts=4,
                 issues=[]) for i in range(count)]


class ReportTests(unittest.TestCase):
    def test_complete_and_incomplete(self):
        rows = samples(2880)
        summary = dict(job="secret-job", request="secret-request", sha256="a"*64)
        html = render(rows, [], summary).decode()
        self.assertIn("完整覆盖，未见探测失败", html)
        self.assertNotIn("secret-job", html)
        self.assertNotIn("secret-request", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("href=", html)
        self.assertIn("<svg", html)
        rows[4]["ok"] = rows[5]["ok"] = False
        del rows[6]
        html = render(rows, [], summary).decode()
        self.assertIn("覆盖不足，尚不能判定通过", html)
        self.assertIn("未确认恢复", html)
        self.assertIn("缺采样窗口", html)
        self.assertIn("交接和审批须独立验收", html)

    def test_latency_trend_needs_coverage(self):
        rows = samples(2880)
        for row in rows:
            row["latency_us"] = 15000 if row["n"] >= 2520 else 10000
        self.assertIn("变化 +50.0%", render(rows, [], {}).decode())
        self.assertIn("暂不比较", render(rows[:-1], [], {}).decode())
        for row in rows[:19]:
            row["ok"] = False
        self.assertIn("暂不比较", render(rows, [], {}).decode())

    def test_escape_and_malformed(self):
        notes = [dict(epoch=BASE, topic="<script>alert(1)</script>",
                      finding="sk-secret https://example.com/token",
                      evidence="C:\\secret\\file", next="& test")]
        rows = samples(2)
        rows.extend([rows[0], {"wall": float("nan")}, None])
        html = render(rows, notes, {}).decode()
        self.assertNotIn("<script>", html)
        self.assertNotIn("sk-secret", html)
        self.assertNotIn("https://example.com", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("重复分钟或序号 1", html)
        self.assertIn("无效行 2", html)
        self.assertIn("覆盖不足", render([], [], {}).decode())

    def test_recovery_and_sequence(self):
        rows = samples(2880)
        rows[1]["ok"] = False
        html = render(rows, [], {}).decode()
        self.assertIn("完整覆盖，存在失败", html)
        rows[1]["n"], rows[2]["n"] = rows[2]["n"], rows[1]["n"]
        self.assertIn("覆盖不足", render(rows, [], {}).decode())


if __name__ == "__main__":
    unittest.main()
