"""GitHub skips a workflow file it cannot parse, so its checks never run. Catch that in the unit tests."""

import unittest
from pathlib import Path

import yaml


WORKFLOWS = sorted((Path(__file__).resolve().parents[1] / ".github/workflows").glob("*.yml"))


class GithubWorkflowTests(unittest.TestCase):
    def test_every_workflow_parses_and_every_step_does_something(self) -> None:
        self.assertTrue(WORKFLOWS)
        for path in WORKFLOWS:
            with self.subTest(path.name):
                jobs = yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"]
                for step in (step for job in jobs.values() for step in job["steps"]):
                    self.assertTrue(isinstance(step.get("run"), str) or isinstance(step.get("uses"), str), step)


if __name__ == "__main__":
    unittest.main()
