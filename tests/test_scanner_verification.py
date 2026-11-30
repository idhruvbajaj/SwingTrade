import json
import os
import unittest
from unittest.mock import patch

import scanner_verification as scanner
from scanner_research import QUESTIONS


class VerificationTest(unittest.TestCase):
    def setUp(self):
        self.checks = {
            "technical": {"issues": [], "evidence": {"daily": {"close": 100}}},
            "fundamental": {"issues": [], "evidence": {"annual": {"period": "2026-03-31"}}},
            "news": {"issues": [], "evidence": {"articles": [{"title": "Filed results"}]}},
        }

    def test_statuses(self):
        self.assertEqual(scanner.status(self.checks), scanner.PARTIAL)
        complete = self.checks | {"ai": {"issues": [], "evidence": {"timestamp": "2026-11-29"}}}
        self.assertEqual(scanner.status(complete), scanner.VERIFIED)
        cases = {
            "missing": scanner.PARTIAL,
            "error": scanner.FAILED,
            "stale": scanner.STALE,
        }
        for kind, expected in cases.items():
            with self.subTest(kind=kind):
                self.checks["news"]["issues"] = [scanner.issue("media", "archive", "Unavailable", kind)]
                self.assertEqual(scanner.status(self.checks), expected)
        self.assertEqual(scanner.status({
            "news": {"evidence": {"articles": [], "checked_channels": []}, "issues": []}
        }), scanner.MISSING)

    @patch.dict(os.environ, {"OPENAI_API_KEY": "unit-test"})
    @patch("scanner_verification.requests.post")
    def test_ai_rejects_unsupported_citations(self, post):
        post.return_value.json.return_value = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps({
            "technical": {"reason": "Completed close", "evidence_ids": ["technical.daily"]},
            "fundamental": {"reason": "Annual period", "evidence_ids": ["fundamental.annual"]},
            "news": {"reason": "A filing", "evidence_ids": ["news.99"]},
            "risks": ["Test risk"],
            "missing_information": [],
            "decision":"NO TRADE", "business_health":"unclear", "thesis":"Historical quote alone is insufficient.",
            "answers": {key:{"reason":"Unavailable","evidence_ids":["technical.daily"]} for key in QUESTIONS},
            "event_assessments": [],
        })}}]}
        result = scanner.ai_review({"symbol": "TEST", "exchange": "NSE"}, self.checks)
        self.assertFalse(result["evidence"])
        self.assertEqual(result["issues"][0]["kind"], "error")

        message = post.return_value.json.return_value["choices"][0]["message"]
        message["content"] = message["content"].replace("news.99", "news.0")
        result = scanner.ai_review({"symbol": "TEST", "exchange": "NSE"}, self.checks)
        self.assertEqual(result["evidence"]["news"]["evidence_ids"], ["news.0"])
        self.assertFalse(result["issues"])


if __name__ == "__main__":
    unittest.main()
