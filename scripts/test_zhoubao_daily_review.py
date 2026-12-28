import json
import os
import subprocess
import tempfile
import unittest
from collections import defaultdict
from datetime import date
from pathlib import Path
from unittest.mock import patch

from scripts.zhoubao_daily_review import apply_review, branch_commits, collect, finding, ocr_executable, review_commit, submit_report


class RetryTests(unittest.TestCase):
    def test_windows_launcher_uses_installed_native_executable(self):
        with tempfile.TemporaryDirectory() as folder:
            launcher = str(Path(folder) / "ocr.cmd")
            self.assertEqual(ocr_executable(launcher), launcher)
            native = (Path(folder) / "node_modules/@alibaba-group/open-code-review/node_modules"
                      / "@alibaba-group/ocr-win32-x64/bin/opencodereview.exe")
            native.parent.mkdir(parents=True)
            native.touch()
            self.assertEqual(ocr_executable(launcher), str(native))
            self.assertEqual(ocr_executable(str(native)), str(native))

    def run_ocr(self, results, budget=3000):
        commands = []

        def fake_process(args, repo, env, timeout):
            if args[0] == "git":
                return
            commands.append(args)
            result = results[len(commands) - 1]
            if isinstance(result, Exception):
                raise result
            Path(args[-1]).write_text(json.dumps(result), encoding="utf-8")
            if result["status"] == "partial":
                raise subprocess.CalledProcessError(1, args)

        with tempfile.TemporaryDirectory() as folder, patch("scripts.zhoubao_daily_review.process", fake_process):
            dest = Path(folder) / "run"
            raw = review_commit("ocr", folder, "sha", dest, {}, {}, "bg", budget)
            self.assertTrue((dest / "1.json").exists() or (dest / "1.error.json").exists())
            if len(commands) == 2:
                self.assertTrue((dest / "2.json").exists() or (dest / "2.error.json").exists())
        commit = {}
        comments = apply_review(commit, raw)
        return commit, comments, commands

    partial = {"status": "partial", "session_id": "existing", "comments": [{"path": "a"}],
               "manifest": {"coverage": {"selected": [{"path": "a"}, {"path": "b"}],
                                         "failed": [{"path": "b", "reason": "context deadline exceeded SECRET"}]}}}

    def test_resume_and_preserve_first_failure(self):
        commit, comments, calls = self.run_ocr([self.partial, {"status": "complete", "comments": [{"path": "b"}]}])
        self.assertEqual(comments, [{"path": "a"}, {"path": "b"}])
        self.assertEqual(calls[1][-4:-2], ["--resume", "existing"])
        self.assertEqual(commit["status"], "complete")
        self.assertNotIn("ocr_items_failed", commit)
        self.assertEqual(commit["ocr_attempts"][0]["files"], [{"path": "b", "reason": "审查或模型请求超时"}])
        self.assertNotIn("SECRET", str(commit))
        report = {"projects": [{"commits": [commit]}]}
        with patch("scripts.zhoubao_daily_review.read_json") as send:
            submit_report("worker", {}, report, {})
            old = send.call_args.args[2]["projects"][0]["commits"][0]
            self.assertNotIn("ocr_attempts", old)
            self.assertIn("补审完成", old["reason"])
            submit_report("worker", {}, report, {"ocr_attempts": True})
            self.assertEqual(len(send.call_args.args[2]["projects"][0]["commits"][0]["ocr_attempts"]), 2)

    def test_failed_retry_keeps_findings_and_does_not_loop(self):
        commit, comments, calls = self.run_ocr([self.partial, subprocess.TimeoutExpired("ocr", 900)])
        self.assertEqual(len(calls), 2)
        self.assertEqual(comments, [{"path": "a"}])
        self.assertEqual(commit["ocr_items_failed"], 1)
        self.assertEqual(commit["ocr_attempts"][1]["error"], "OCR 进程超时")

    def test_budget_and_success_do_not_retry(self):
        commit, _, calls = self.run_ocr([self.partial], 20)
        self.assertIn("未补审", commit["reason"])
        self.assertEqual(len(calls), 1)
        commit, _, calls = self.run_ocr([{"status": "complete"}])
        self.assertNotIn("ocr_attempts", commit)
        self.assertEqual(len(calls), 1)

    def test_failed_without_session_can_recover_partially(self):
        commit, _, calls = self.run_ocr([{"status": "failed"}, self.partial])
        self.assertNotIn("--resume", calls[1])
        self.assertEqual(commit["status"], "partial")
        self.assertEqual(commit["ocr_items_failed"], 1)

    def test_timeout_retry_allows_more_time_but_respects_deadline(self):
        for budget, limit in ((3000, 1500), (1100, 1099)):
            with self.subTest(budget=budget), patch("scripts.zhoubao_daily_review.time.monotonic", side_effect=[0, 0, 1]):
                with tempfile.TemporaryDirectory() as folder, patch("scripts.zhoubao_daily_review.process") as run:
                    run.side_effect = [None, subprocess.TimeoutExpired("ocr", 900), subprocess.TimeoutExpired("ocr", limit)]
                    review_commit("ocr", folder, "sha", Path(folder) / "run", {}, {}, "bg", budget)
                    self.assertEqual(run.call_args.args[-1], limit)

    def test_broken_tool_arguments_do_not_create_empty_issues(self):
        bad = {"status": "complete", "session_id": "broken",
               "tool_calls": {"failure_by_tool": {"code_comment": 2}},
               "manifest": {"coverage": {"selected": [{"path": "a"}, {"path": "b"}]}},
               "comments": [{"path": "a", "content": "。"}, {"path": "a", "content": "分片缓存。"},
                            {"path": "b", "content": "风险说明：设备可能无法响应"}]}
        commit, comments, calls = self.run_ocr([bad, subprocess.TimeoutExpired("ocr", 900)])
        self.assertNotIn("--resume", calls[1])
        self.assertEqual(commit["status"], "partial")
        self.assertEqual(commit["ocr_items_failed"], 1)
        self.assertEqual([c["path"] for c in comments], ["b"])


class MergeIssueAuthorTests(unittest.TestCase):
    def test_merge_routes_each_issue_to_its_line_author(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = Path(folder) / "project-1"
            repo.mkdir()
            env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                   "GIT_AUTHOR_DATE": "2026-12-01T10:00:00+08:00", "GIT_COMMITTER_DATE": "2026-12-01T10:00:00+08:00",
                   "GIT_AUTHOR_NAME": "merger", "GIT_AUTHOR_EMAIL": "merger@example.invalid",
                   "GIT_COMMITTER_NAME": "merger", "GIT_COMMITTER_EMAIL": "merger@example.invalid"}

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo, env=env, text=True,
                                               stderr=subprocess.PIPE).strip()

            git("init", "-b", "main", "--template=")
            code = repo / "service.txt"
            code.write_text("old target code\n", encoding="utf-8")
            git("add", ".")
            git("commit", "-m", "base")
            git("checkout", "-b", "feature")
            code.write_text("old target code\nAlice added a line\n", encoding="utf-8")
            git("commit", "-am", "Alice change", "--author=Developer A <123-alice@example.invalid>")
            code.write_text("old target code\nAlice added a line\nBob added a line\n", encoding="utf-8")
            git("commit", "-am", "Bob change", "--author=bob <dev-b@example.invalid>")
            git("checkout", "main")
            first_parent = git("rev-parse", "HEAD")
            env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = "2026-12-02T10:00:00+08:00"
            git("merge", "--no-ff", "--no-commit", "feature")
            with code.open("a", encoding="utf-8") as file:
                file.write("Added during the merge\n")
            git("add", ".")
            git("commit", "-m", "Merge feature")
            merge = git("rev-parse", "HEAD")
            git("update-ref", "refs/remotes/review/main", merge)

            comments = [{"path": "service.txt", "start_line": start, "end_line": end}
                        for start, end in [(2, 2), (3, 3), (4, 4), (2, 3), (1, 1), (None, None), (99, 99)]]
            comments.append({"path": "missing.txt", "start_line": 1})
            with patch("scripts.zhoubao_daily_review.sync_repo"), patch(
                "scripts.zhoubao_daily_review.review_commit", return_value={"status": "complete", "comments": comments},
            ) as review:
                report = collect([{"id": 1, "alias": "Demo"}], date(2026, 12, 2), date(2026, 12, 3),
                                 Path(folder), "", "", "ocr", env, {"alice": "Alice", "bob": "bob"},
                                 {}, None)
            self.assertEqual(review.call_args.args[-1], first_parent)
            self.assertEqual(report["projects"][0]["commits"][0]["author"], "merger")
            self.assertEqual([issue["author"] for issue in report["issues"]], ["Alice", "bob", "merger", "", "", "", "", ""])
            self.assertTrue(all(issue["sha"] == merge for issue in report["issues"]))


class BranchScopeTests(unittest.TestCase):
    def test_only_eligible_refs_contribute_to_each_sha(self):
        branches = ["main", "Main", "main-old", "release/1", "old.tmp", "tmp", "Xtmp", "其他"]
        prefix = "refs/remotes/review/"
        cases = [
            ({"skip_slash_branches": True}, [b for b in branches if "/" not in b]),
            ({"skip_slash_branches": False}, branches),
            ({"branch_exclusions_enabled": True, "excluded_branch_substrings": ["/", ".tmp"],
              "review_branches": ["main", "old.tmp", "release/1", "其他"]}, ["main", "其他"]),
            ({"branch_exclusions_enabled": False, "excluded_branch_substrings": ["/"],
              "review_branches": ["main", "release/1"]}, ["main", "release/1"]),
            ({"branch_exclusions_enabled": True, "excluded_branch_substrings": ["tmp"], "review_branches": []},
             ["main", "Main", "main-old", "release/1", "其他"]),
            ({"branch_exclusions_enabled": True, "excluded_branch_substrings": [], "review_branches": []}, branches),
            ({"branch_exclusions_enabled": False, "review_branches": ["deleted-branch"]}, []),
        ]
        for project, expected in cases:
            with self.subTest(project=project), patch("scripts.zhoubao_daily_review.process") as git:
                git.side_effect = lambda args, *_: ("\n".join(prefix + b for b in branches)
                                                    if args[1] == "for-each-ref" else "shared-sha")
                commits = branch_commits(None, {}, date(2026, 12, 1), project)
                self.assertEqual(dict(commits), {"shared-sha": expected} if expected else {})
                self.assertEqual([call.args[0][-2] for call in git.call_args_list[1:]], [prefix + b for b in expected])


class ReviewFindingTests(unittest.TestCase):
    def review(self, content):
        commit = {"author": "tester", "sha": "abcd", "message": "修改请求处理"}
        comment = {"content": content, "category": "bug", "path": "src/handler.py"}
        return finding(1, date(2026, 11, 16), commit, comment, defaultdict(int))

    def test_reads_title_risk_and_suggestion_separately(self):
        issue = self.review("**问题标题：** 解析空请求时会抛异常\n风险说明：空请求导致服务报错。\n修改建议：先检查请求体。")
        self.assertEqual(issue["title"], "解析空请求时会抛异常")
        self.assertEqual(issue["risk"], "空请求导致服务报错。")
        self.assertEqual(issue["suggestion"], "先检查请求体。")

    def test_uses_a_complete_sentence_instead_of_cutting_a_long_description(self):
        detail = "错误分支一直重试。" + "请求队列持续积压，" * 40
        issue = self.review(f"问题描述：{detail}\n风险说明：流量高峰时会耗尽队列。\n修改建议：限制重试次数。")
        self.assertEqual(issue["title"], "错误分支一直重试。")
        self.assertIn(detail, issue["risk"])
        self.assertEqual(issue["suggestion"], "限制重试次数。")

    def test_falls_back_to_risk_when_title_has_no_short_sentence(self):
        issue = self.review(f"问题标题：{'长' * 151}\n风险说明：重复写入会产生重复数据。\n修改建议：按请求编号去重。")
        self.assertEqual(issue["title"], "重复写入会产生重复数据。")

    def test_uses_a_short_label_when_neither_field_has_a_complete_short_sentence(self):
        detail = "长" * 200
        issue = self.review(f"问题描述：{detail}\n风险说明：{detail}")
        self.assertLessEqual(len(issue["title"]), 150)
        self.assertIn("缺陷", issue["title"])
        self.assertEqual(issue["risk"], detail)


if __name__ == "__main__":
    unittest.main()
