#!/usr/bin/env python3
"""승인 지연 알림 도구가 원장 v2.6대로 동작하는지 확인하는 시험.

실행: python3 .claude/workflows/approval_nudge.test.py

묶음이 한 단계로 끝나거나 시험이 한 번 통과하면 알림을 내고, 시간으로 끊는 값은
거절한다. 같은 할 일은 줄을 두 번 만들지 않고, 한 시간이 지나야 다시 알리며,
승인된 줄은 다시 알리지 않는다. 이미 있는 대기 파일 형식도 깨지지 않아야 한다.
"""

import importlib.util
import io
import os
import pathlib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

HERE = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location("approval_nudge", HERE / "approval_nudge.py")
nudge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nudge)

NOW = "2026-12-16T10:00:00+09:00"


class ApprovalNudgeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(pathlib.Path(self.tmp.name) / "건우님-대기.md")
        self._old_env = os.environ.pop("APPROVAL_NUDGE_FILE", None)

    def tearDown(self):
        if self._old_env is None:
            os.environ.pop("APPROVAL_NUDGE_FILE", None)
        else:
            os.environ["APPROVAL_NUDGE_FILE"] = self._old_env
        self.tmp.cleanup()

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = nudge.main(argv)
        return code, out.getvalue(), err.getvalue()

    def text(self):
        return pathlib.Path(self.path).read_text(encoding="utf-8")

    def test_stage_batch_nudges(self):
        code, out, err = self.run_cli([
            "batch-done", "--work", "원장", "--item", "병합 승인",
            "--kind", "stage", "--file", self.path, "--now", "2026-12-16T10:18:00+09:00",
        ])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertTrue(out.startswith("「지금 승인해 주세요」"))
        self.assertIn("원장", out)
        self.assertIn("병합 승인", out)
        body = self.text()
        self.assertTrue(body.splitlines()[0].startswith("#"))
        self.assertIn("- [원장] 병합 승인 | 승인 | 12/16 10:18 | 대기", body)

    def test_test_pass_batch_nudges(self):
        code, out, err = self.run_cli([
            "batch-done", "--work", "화면", "--item", "버튼 시험",
            "--kind", "test-pass", "--recommend", "시험 통과, 병합",
            "--file", self.path, "--now", NOW,
        ])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertTrue(out.startswith("「지금 승인해 주세요」"))
        self.assertIn("화면", out)
        self.assertIn("버튼 시험", out)
        self.assertIn("- [화면] 버튼 시험 | 시험 통과, 병합 | 12/16 10:00 | 대기", self.text())

    def test_time_based_kind_rejected(self):
        for kind in ("hour", "time", "30m", "half-day"):
            path = str(pathlib.Path(self.tmp.name) / f"{kind}.md")
            code, out, err = self.run_cli([
                "batch-done", "--work", "업무", "--item", "할 일",
                "--kind", kind, "--file", path, "--now", NOW,
            ])
            self.assertNotEqual(code, 0, kind)
            self.assertNotIn("「지금 승인해 주세요」", out)
            self.assertNotEqual(err, "")
            self.assertFalse(pathlib.Path(path).exists(), kind)

    def test_no_duplicate_line(self):
        argv = [
            "batch-done", "--work", "업무", "--item", "같은 일",
            "--kind", "stage", "--file", self.path, "--now", NOW,
        ]
        code1, out1, err1 = self.run_cli(argv)
        code2, out2, err2 = self.run_cli(argv)
        self.assertEqual((code1, err1, code2, err2), (0, "", 0, ""))
        self.assertTrue(out1.startswith("「지금 승인해 주세요」"))
        self.assertTrue(out2.startswith("「지금 승인해 주세요」"))
        items = [line for line in self.text().splitlines() if line.startswith("- ")]
        self.assertEqual(len(items), 1)

    def test_renudge_after_60_not_59(self):
        code, out, err = self.run_cli([
            "batch-done", "--work", "업무", "--item", "기다리는 일",
            "--kind", "stage", "--file", self.path, "--now", NOW,
        ])
        self.assertEqual(code, 0, err)

        code, out, err = self.run_cli(["due", "--file", self.path, "--now", "2026-12-16T10:59:00+09:00"])
        self.assertEqual((code, out, err), (0, "", ""))

        code, out, err = self.run_cli(["due", "--file", self.path, "--now", "2026-12-16T11:00:00+09:00"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertTrue(out.startswith("「지금 승인해 주세요」"))
        self.assertIn("기다리는 일", out)
        self.assertIn("마지막 알림 12/16 11:00", self.text())

        code, out, err = self.run_cli(["due", "--file", self.path, "--now", "2026-12-16T11:59:00+09:00"])
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertIn("마지막 알림 12/16 11:00", self.text())

        code, out, err = self.run_cli(["due", "--file", self.path, "--now", "2026-12-16T12:00:00+09:00"])
        self.assertEqual(code, 0)
        self.assertIn("기다리는 일", out)
        self.assertIn("마지막 알림 12/16 12:00", self.text())
        self.assertEqual(len([line for line in self.text().splitlines() if line.startswith("- ")]), 1)

    def test_approved_never_renudged(self):
        code, _, err = self.run_cli([
            "batch-done", "--work", "업무", "--item", "승인할 일",
            "--kind", "test-pass", "--file", self.path, "--now", "2026-12-16T08:00:00+09:00",
        ])
        self.assertEqual(code, 0, err)
        code, out, err = self.run_cli([
            "approve", "--item", "승인할 일", "--file", self.path, "--now", "2026-12-16T08:30:00+09:00",
        ])
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertIn("끝(12/16 08:30 승인)", self.text())

        code, out, err = self.run_cli(["due", "--file", self.path, "--now", "2026-12-16T12:00:00+09:00"])
        self.assertEqual((code, out, err), (0, "", ""))
        self.assertIn("끝(12/16 08:30 승인)", self.text())

        code, out, err = self.run_cli([
            "batch-done", "--work", "업무", "--item", "승인할 일",
            "--kind", "stage", "--file", self.path, "--now", "2026-12-16T12:00:00+09:00",
        ])
        self.assertEqual(code, 0)
        self.assertNotIn("「지금 승인해 주세요」", out)
        items = [line for line in self.text().splitlines() if line.startswith("- ")]
        self.assertEqual(len(items), 1)
        self.assertIn("끝(12/16 08:30 승인)", items[0])

    def test_existing_lines_parse(self):
        sample = "\n".join([
            "# 건우님 대기",
            "# 시각은 한국 시간",
            "",
            "- [Wayfinder] 원장 병합 | 그대로 병합 | 12/16 10:18 | 대기",
            "- [Fitstack] 화면 확인 | 사무실에서 | 12/14 15:56 | 끝(12/14 18:02 승인)",
            "- [이사] 도면 서명 | 현장에서 | 12/15 09:10 | 대기(현장 확인)",
            "- [메모] 끝난 메모 | 둠 | 12/13 08:00 | 끝(12/13 09:00 승인 · 메모)",
            "- [업무] 최근 알림 | 승인 | 12/16 08:00 | 대기 · 마지막 알림 12/16 10:00",
            "",
            "그냥 글",
            "",
        ])
        pathlib.Path(self.path).write_text(sample, encoding="utf-8")
        items = nudge.parse_items(sample.splitlines())
        self.assertEqual(len(items), 5)
        self.assertEqual(sum(1 for item in items if item.done()), 2)
        self.assertEqual(sum(1 for item in items if item.waiting()), 3)

        code, out, err = self.run_cli([
            "due", "--file", self.path, "--now", "2026-12-16T10:18:00+09:00",
        ])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("도면 서명", out)
        self.assertNotIn("화면 확인", out)
        self.assertNotIn("끝난 메모", out)
        self.assertNotIn("원장 병합", out)
        self.assertNotIn("최근 알림", out)
        body = self.text()
        self.assertIn("- [Fitstack] 화면 확인 | 사무실에서 | 12/14 15:56 | 끝(12/14 18:02 승인)", body)
        self.assertIn("- [메모] 끝난 메모 | 둠 | 12/13 08:00 | 끝(12/13 09:00 승인 · 메모)", body)
        self.assertIn("대기(현장 확인) · 마지막 알림 12/16 10:18", body)
        self.assertEqual(len(nudge.parse_items(body.splitlines())), 5)

    def test_file_from_env(self):
        os.environ["APPROVAL_NUDGE_FILE"] = self.path
        code, out, err = self.run_cli([
            "batch-done", "--work", "업무", "--item", "환경 파일",
            "--kind", "stage", "--now", NOW,
        ])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("「지금 승인해 주세요」"))
        self.assertIn("환경 파일", self.text())


if __name__ == "__main__":
    unittest.main()
