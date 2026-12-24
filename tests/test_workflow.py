"""从任意目录运行 python tests/test_workflow.py [技能目录]，只在临时目录内生成测试数据。"""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SKILL = Path(__file__).resolve().parents[1] / "skills" / "continuum"


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "项目 目录"
        self.project.mkdir()
        self.file = self.project / "原件.bin"
        self.receipt = self.root / "校验" / "记录.json"

    def cli(self, *args, code=0, encoding="utf-8"):
        result = subprocess.run(
            [sys.executable, "-B", SKILL / "scripts" / "workflow.py", *args],
            cwd=self.root, env=dict(os.environ, PYTHONIOENCODING=encoding),
            capture_output=True, encoding=encoding, timeout=15,
        )
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if code:
            self.assertTrue(result.stderr.strip())
        return result.stdout + result.stderr

    def test_init_relative_path(self):
        self.cli("init", "新建/项目名")
        self.assertIn("项目名", (self.root / "新建/项目名/PROJECT.md").read_text("utf-8"))

    def test_custom_project_name(self):
        name = "项目" + os.urandom(8).hex()
        self.cli("init", self.project, "--name", name)
        self.assertIn(name, (self.project / "PROJECT.md").read_text("utf-8"))

    def test_empty_project_name(self):
        self.cli("init", self.project, "--name", "", code=2)
        self.assertFalse((self.project / "PROJECT.md").exists())

    def test_redirected_gbk(self):
        self.cli("init", "实验🧪", encoding="gbk")
        self.assertIn("实验🧪", (self.root / "实验🧪/PROJECT.md").read_text("utf-8"))

    def test_task_without_init(self):
        task_id, title = "任务-" + os.urandom(6).hex(), "标题" + os.urandom(8).hex()
        self.cli("task", self.project, task_id, title)
        text = (self.project / "records" / (task_id + ".md")).read_text("utf-8")
        self.assertIn(task_id, text)
        self.assertIn(title, text)
        self.assertFalse((self.project / "PROJECT.md").exists())

    def test_identity_history(self):
        def record(key, *rows):
            self.cli("task", self.project, key, key)
            path = self.project / "records" / (key + ".md")
            data = path.read_text("utf-8")
            path.write_text(data.replace("## 实验比较", "\n".join(rows) + "\n## 实验比较"), "utf-8")
            return path
        a = record("a", "| 甲 | a | 新 | 早；旧 | v1 | b | 已替换 |")
        b = record("b", "| 甲 | b | 后 | | v2 | | |", "| 乙 | a | 旧 | | v3 | | |")
        for k, row in enumerate(("#注：历史修订", "| 甲 | b | 甲；乙 | | v | | |")):
            self.cli("resolve", record("bad"+str(k), row), code=2)
        before = a.read_bytes()
        self.cli("resolve", a, code=2)
        self.cli("resolve", a, b, "--name", "旧", code=2)
        self.cli("resolve", a, b, "--name", "无", code=2)
        for alias in ("新", "早", "旧", "A"):
            found = json.loads(self.cli("resolve", b, a, "--scope", "甲", "--name", alias))
            self.assertEqual([x["固定编号"] for x in found["records"]], ["a", "b"])
            self.assertEqual(found["sources"][str(a)], hashlib.sha256(before).hexdigest())
        self.assertEqual(a.read_bytes(), before)
        for index, row in enumerate(("| 甲 | b | 旧 | | v2 | | |", "| 甲 | b | 后 | | v2 | a | |",
                                     "| 甲 | A | 后 | | v2 | | |", "| 甲 | b | 后 | | | | |")):
            self.cli("resolve", a, record(str(index), row), code=2)

    def test_delivery(self):
        self.cli("delivery", self.project, "v1.2_rc")
        self.assertIn("v1.2_rc", (self.project / "delivery/v1.2_rc.md").read_text("utf-8"))

    def test_no_overwrite(self):
        self.file.write_bytes(b"data")
        for path, args in [
            (self.project / "PROJECT.md", ("init", self.project)),
            (self.project / "records/a.md", ("task", self.project, "a", "题目")),
            (self.project / "delivery/v1.md", ("delivery", self.project, "v1")),
            (self.receipt, ("seal", self.file, self.receipt)),
        ]:
            with self.subTest(command=args[0]):
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"original")
                self.cli(*args, code=2)
                self.assertEqual(path.read_bytes(), b"original")

    def test_missing_project(self):
        self.cli("task", "不存在", "a", "题目", code=2)
        self.assertFalse((self.root / "不存在").exists())

    def test_invalid_id(self):
        for name in ("../escape", "a/b", "NUL.txt", "a.", "a" * 81):
            with self.subTest(name=name):
                self.cli("delivery", self.project, name, code=2)
        self.assertEqual(list(self.project.iterdir()), [])

    def test_invalid_title(self):
        for title in ("  ", "第一行\n第二行"):
            self.cli("task", self.project, "a", title, code=2)
        self.assertFalse((self.project / "records/a.md").exists())

    def seal(self, data):
        self.file.write_bytes(data)
        self.cli("seal", self.file, self.receipt)
        return json.loads(self.receipt.read_text("utf-8"))

    def test_multiblock_checksum(self):
        data = bytes(range(256)) * 4096 + b"tail"
        receipt = self.seal(data)
        self.assertEqual(receipt["format"], "sha256-v1")
        self.assertEqual(receipt["file"], self.file.name)
        self.assertEqual(receipt["bytes"], len(data))
        self.assertEqual(receipt["sha256"], hashlib.sha256(data).hexdigest())
        self.cli("verify", self.file, self.receipt)

    def test_empty_file_bom_receipt(self):
        receipt = self.seal(b"")
        self.receipt.write_text(json.dumps(receipt), encoding="utf-8-sig")
        self.cli("verify", self.file, self.receipt)

    def test_renamed_copy(self):
        self.seal(b"same")
        copy = self.root / "回读.bin"
        copy.write_bytes(self.file.read_bytes())
        self.assertIn("文件名", self.cli("verify", copy, self.receipt))

    def test_same_size_modified(self):
        self.seal(b"abc")
        self.file.write_bytes(b"abd")
        self.cli("verify", self.file, self.receipt, code=1)

    def test_wrong_size_with_correct_hash(self):
        receipt = self.seal(b"abc")
        receipt["bytes"] = 4
        self.receipt.write_text(json.dumps(receipt), encoding="utf-8")
        self.cli("verify", self.file, self.receipt, code=1)

    def test_invalid_receipt(self):
        receipt = self.seal(b"a")
        for change in ({"bytes": True}, {"sha256": "z" * 64}, {"format": "unknown"}, {"file": ""}):
            with self.subTest(change=change):
                self.receipt.write_text(json.dumps(receipt | change), encoding="utf-8")
                self.cli("verify", self.file, self.receipt, code=2)

    def test_broken_json(self):
        self.seal(b"abc")
        self.receipt.write_bytes(b"{")
        self.cli("verify", self.file, self.receipt, code=2)

    def test_missing_file_or_directory(self):
        for path in (self.file, self.project):
            self.cli("seal", path, self.receipt, code=2)
        self.assertFalse(self.receipt.exists())


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        SKILL = Path(sys.argv.pop(1)).resolve()
    unittest.main()
