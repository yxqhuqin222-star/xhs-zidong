import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import browser_sync


class BrowserSyncTests(unittest.TestCase):
    def test_link_normalization(self):
        path = browser_sync.post_path("https://instagram.com/p/ABC123/?igsh=example")
        self.assertEqual(path, "/p/ABC123/")
        for link in (
            "https://www.instagram.com.example.org/p/ABC123/",
            "https://instagram.com/accounts/login/",
            "https://instagram.com@somewhere.invalid/p/ABC123/",
        ):
            with self.subTest(link=link), self.assertRaises(ValueError):
                browser_sync.post_path(link)

    def test_failed_account_keeps_baseline_and_other_accounts_are_not_replayed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            original_cutoff = "2026-12-16T10:00:00+00:00"
            state_path = root / "state.json"
            job_path = root / "logs" / "job.json"
            browser_sync.write_json(state_path, {
                "initialized": True,
                "accounts": ["first", "second"],
                "baseline_at": original_cutoff,
                "posts": {},
            })

            def first_attempt(state, username, cutoff, report_saved):
                if username == "second":
                    raise RuntimeError("流程超时")
                report_saved(2)

            with patch.multiple(browser_sync, ROOT=root, STATE=state_path, JOB=job_path):
                with patch.object(browser_sync, "collect_account", side_effect=first_attempt):
                    browser_sync.run()
                self.assertEqual(browser_sync.job_status()["pending"], ["second"])
                self.assertEqual(browser_sync.job_status()["images"], 2)
                with patch.object(browser_sync, "collect_account") as retry:
                    browser_sync.run()
                    _, username, cutoff, _ = retry.call_args.args
                    self.assertEqual((username, cutoff), ("second", original_cutoff))
                    self.assertEqual(retry.call_count, 1)
                self.assertTrue(browser_sync.job_status()["finished"])


if __name__ == "__main__":
    unittest.main()
