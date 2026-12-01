import unittest
from collections import defaultdict
from datetime import date
from unittest.mock import patch

from scripts.zhoubao_daily_review import branch_commits, finding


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
