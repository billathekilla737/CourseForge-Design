"""Stop on the progress chip: an auto-grade started before the instructions
were written can be ended, keeping only the students it already finished."""
from __future__ import annotations

import time
import unittest
from unittest import mock

from courseforge import claude_cli
from courseforge.server import Jobs, JobStopped


class TheJobRegistry(unittest.TestCase):
    def wait(self, jobs, job_id):
        for _ in range(200):
            if jobs.get(job_id)["state"] != "running":
                return jobs.get(job_id)
            time.sleep(0.01)
        self.fail("job never finished")

    def test_a_job_that_did_not_promise_to_stop_cleanly_refuses(self):
        jobs = Jobs()
        job_id = jobs.start("push", lambda log: time.sleep(0.3))
        out = jobs.stop(job_id)
        self.assertFalse(out["ok"])
        self.assertIn("cannot be stopped", out["error"])
        self.assertEqual(self.wait(jobs, job_id)["state"], "done")

    def test_a_cancellable_job_ends_as_stopped_not_failed(self):
        jobs = Jobs()

        def work(log):
            while not log.stopped:
                time.sleep(0.01)
            raise JobStopped("Stopped. 0 of 3 finished.")

        job_id = jobs.start("restyle", work, cancellable=True)
        self.assertTrue(jobs.get(job_id)["cancellable"])
        self.assertTrue(jobs.stop(job_id)["ok"])
        info = self.wait(jobs, job_id)
        self.assertEqual(info["state"], "stopped")
        self.assertIn("0 of 3", info["message"])
        self.assertFalse(jobs.stop(job_id)["ok"], "a finished job cannot be stopped again")


class ClaudeCallsFiledUnderAJob(unittest.TestCase):
    def test_a_call_after_stop_never_launches(self):
        claude_cli.stop_owned("job-x")
        with mock.patch.object(claude_cli.subprocess, "Popen") as popen:
            with claude_cli.owned_by("job-x"):
                with self.assertRaises(claude_cli.ClaudeError):
                    claude_cli._invoke("hi", [], "opus", 5, None, None, False)
        popen.assert_not_called()

    def test_stop_kills_only_that_jobs_processes(self):
        mine, theirs = mock.Mock(), mock.Mock()
        with claude_cli._ACTIVE_LOCK:
            claude_cli._OWNED["job-a"] = {mine}
            claude_cli._OWNED["job-b"] = {theirs}
        self.assertEqual(claude_cli.stop_owned("job-a"), 1)
        mine.kill.assert_called_once()
        theirs.kill.assert_not_called()
        with claude_cli._ACTIVE_LOCK:
            claude_cli._OWNED.pop("job-b", None)


if __name__ == "__main__":
    unittest.main()
