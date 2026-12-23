import json
import unittest

from codex_review_gate import BOT_ID, BOT_LOGIN, SUMMARY_MARKER, evaluate

HEAD = "a" * 40


def summary(**changes):
    review = {
        "commit_sha": HEAD,
        "status": "completed",
        "has_any_findings": False,
        "has_unresolved_findings": False,
    }
    review.update(changes)
    return {
        "id": 1,
        "updated_at": "2026-12-23T18:00:00Z",
        "user": {"id": BOT_ID, "login": BOT_LOGIN},
        "body": SUMMARY_MARKER
        + "\n<!-- codex-review-state:v1 "
        + json.dumps({"code_review": review})
        + " -->",
    }


class ReviewGateTests(unittest.TestCase):
    def test_gate_states(self):
        for case, comments, expected in [
            ("missing", [], "pending"),
            ("running", [summary(status="running")], "pending"),
            ("failed", [summary(status="failed")], "pending"),
            ("stale", [summary(commit_sha="b" * 40)], "pending"),
            ("findings", [summary(has_unresolved_findings=True)], "failure"),
            ("unknown", [summary(has_unresolved_findings=None)], "pending"),
            ("unknown findings", [summary(has_any_findings=None)], "pending"),
            ("completed", [summary()], "success"),
            ("resolved", [summary(has_any_findings=True)], "success"),
        ]:
            with self.subTest(case=case):
                self.assertEqual(evaluate(comments, HEAD)[0], expected)

    def test_spoofed_comment(self):
        comment = summary()
        comment["user"]["id"] = 123
        self.assertEqual(evaluate([comment], HEAD)[0], "pending")

    def test_malformed_summary(self):
        comment = summary()
        comment["body"] = SUMMARY_MARKER + "\n<!-- codex-review-state:v1 invalid -->"
        self.assertEqual(evaluate([comment], HEAD)[0], "pending")

    def test_newest_summary_wins(self):
        newer = summary(status="running")
        newer["updated_at"] = "2026-12-23T18:01:00Z"
        self.assertEqual(evaluate([newer, summary()], HEAD)[0], "pending")


if __name__ == "__main__":
    unittest.main()
