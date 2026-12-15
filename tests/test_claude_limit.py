"""A usage limit is not "not signed in".

When the designer's Claude allowance ran out, the header said Claude was not
signed in and told them to run /login, which fixes nothing. The two are now
told apart everywhere a Claude call can fail.

    python -m unittest tests.test_claude_limit
"""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from courseforge import claude_cli, llm

REPO = Path(__file__).resolve().parents[1]
LIMITS = ["Claude AI usage limit reached|1797300000",
          "You\'ve hit your 5-hour limit \u00b7 resets 8:20pm (America/Chicago)",
          'API Error: 429 {"type":"error","error":{"type":"rate_limit_error"}}',
          "You have hit your weekly limit. It resets Monday at 9am."]
NOT_LIMITS = ["Invalid API key", "not logged in", "The page is limited to 5 items",
              "at cli.js:429:12", "output token limit reached", "Context limit reached",
              "limit reached for file descriptors",
              "A timeout was reached", "", "Overloaded"]


class TellingThemApart(unittest.TestCase):
    def test_what_counts_as_a_usage_limit(self):
        for text in LIMITS:
            self.assertTrue(claude_cli.is_usage_limit(text), text)
        for text in NOT_LIMITS:
            self.assertFalse(claude_cli.is_usage_limit(text), text)

    def test_when_it_resets_is_read_from_the_message(self):
        self.assertEqual(claude_cli.limit_resets(LIMITS[1]), "at 8:20pm")
        self.assertTrue(claude_cli.limit_resets(LIMITS[0]).startswith("at "))
        self.assertEqual(claude_cli.limit_resets(LIMITS[2]), "")
        self.assertEqual(claude_cli.limit_resets(LIMITS[3]), "Monday at 9am")       # not "at Monday at 9am"
        self.assertEqual(claude_cli.limit_resets("limit reached, resets in 2h 15m"), "in 2h 15m")

    def test_the_message_is_a_sentence_that_says_to_wait_not_to_sign_in(self):
        text = str(claude_cli.UsageLimit(LIMITS[1]))
        self.assertIn("usage limit has been reached", text)
        self.assertIn("it resets at 8:20pm", text)
        self.assertIn("Nothing is wrong with the sign-in", text)
        self.assertNotIn("/login", text)
        self.assertTrue(issubclass(llm.UsageLimit, llm.ClaudeError))
        self.assertFalse(issubclass(llm.UsageLimit, llm.NotLoggedIn))

    def _run(self, stdout="", stderr="", code=1):
        with mock.patch.object(claude_cli, "_invoke", return_value=(stdout, stderr, code)):
            return claude_cli.run("hello", expect_json=False)

    def test_a_call_that_hits_the_limit_raises_it(self):
        envelope = '{"type":"result","is_error":true,"result":"Claude AI usage limit reached|1797300000"}'
        with self.assertRaises(claude_cli.UsageLimit):
            self._run(stdout=envelope)
        with self.assertRaises(claude_cli.UsageLimit):
            self._run(stderr=LIMITS[1])
        # Signing in is still its own thing, and so is any other error.
        with self.assertRaises(claude_cli.NotLoggedIn):
            self._run(stdout='{"type":"result","is_error":true,"result":"Not logged in"}')
        with self.assertRaises(claude_cli.ClaudeError) as ctx:
            self._run(stdout='{"type":"result","is_error":true,"result":"Model not found"}')
        self.assertNotIsInstance(ctx.exception, claude_cli.UsageLimit)

    def test_a_reply_that_only_mentions_a_limit_is_not_one(self):
        envelope = '{"type":"result","is_error":false,"result":"The usage limit reached in week 3 is covered."}'
        self.assertIn("week 3", self._run(stdout=envelope, code=0).text)

    def test_the_header_check_says_signed_in_but_limited(self):
        with mock.patch.object(claude_cli, "cli_path", return_value="claude"), \
                mock.patch.object(claude_cli.subprocess, "run",
                                  return_value=mock.Mock(stdout="2.0.0", stderr="")), \
                mock.patch.object(claude_cli, "run", side_effect=claude_cli.UsageLimit(LIMITS[1])):
            info = claude_cli.doctor()
        self.assertTrue(info["logged_in"])
        self.assertTrue(info["limited"])
        self.assertEqual(info["resets"], "at 8:20pm")
        with mock.patch.object(claude_cli, "cli_path", return_value="claude"), \
                mock.patch.object(claude_cli.subprocess, "run",
                                  return_value=mock.Mock(stdout="2.0.0", stderr="")), \
                mock.patch.object(claude_cli, "run", side_effect=claude_cli.NotLoggedIn()):
            info = claude_cli.doctor()
        self.assertFalse(info["logged_in"])
        self.assertFalse(info["limited"])


class OnThePage(unittest.TestCase):
    def test_a_job_that_hits_the_limit_is_reported_as_one(self):
        server = (REPO / "courseforge/server.py").read_text(encoding="utf-8")
        self.assertIn("except llm.UsageLimit as exc:", server)
        self.assertIn("usage_limit=True, resets=exc.resets", server)
        self.assertIn('"UsageLimit"', server)                 # its sentence is shown as written

    def test_the_banner_has_its_own_words(self):
        js = (REPO / "courseforge/web/js/core.js").read_text(encoding="utf-8")
        at = js.index("} else if (c.limited) {")
        block = js[at:at + 900]
        self.assertIn("usage limit has been reached for now", block)
        self.assertIn("everything that does not need Claude still works", block)
        self.assertIn("Nothing is wrong with the sign-in", block)
        self.assertNotIn("/login", block)
        self.assertLess(js.index("if (c.logged_in === false) {"), at)      # not signed in is still checked first
        self.assertIn("if (info.usage_limit && S.health) {", js)


if __name__ == "__main__":
    unittest.main()
