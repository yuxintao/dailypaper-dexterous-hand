"""Offline regression tests for the run commands in daily.yml."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
BASH = os.environ.get("DAILY_TEST_BASH", "bash")
REPORT_DATE = "2026-12-03"
BEFORE_MIDNIGHT = "2026-12-03 23:48:00Z"
AFTER_MIDNIGHT = "2026-12-04 00:11:00Z"
REPORT_PATH = "papers/2026/12/1203.md"
NEXT_DAY_PATH = "papers/2026/12/1204.md"
PAPER_TITLE = "Magnetic Tactile Sensor for the UTC Rollover Regression"
ISSUE_TITLE = "[每日推荐] 每日论文推荐 — 2026年12月03日"

SEARCH_FIXTURE = """
import datetime
import os
from pathlib import Path
import sys
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent / 'scripts'))
import search

class SimulatedDateTime(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        current = cls.fromisoformat(os.environ['DAILY_TEST_NOW'])
        return current.replace(tzinfo=None) if tz is None else current.astimezone(tz)

def disallow_http(*args, **kwargs):
    raise AssertionError('Regression test must run offline')

datetime.datetime = SimulatedDateTime
requests.sessions.Session.request = disallow_http
search.run_search = lambda **kwargs: [{
    'title': os.environ['DAILY_TEST_PAPER'], 'year': 2026, 'source': 'fixture',
}]
search.enrich_reference_fields = lambda paper: None
"""

MOCK_GH = """
import json
from pathlib import Path
import sys

log = Path('gh.jsonl')
history = [json.loads(line) for line in log.read_text(encoding='utf-8').splitlines()] if log.exists() else []
args = sys.argv[1:]
call = {'args': args}
if args[:2] == ['issue', 'create']:
    call['title'] = args[args.index('--title') + 1]
    call['body'] = Path(args[args.index('--body-file') + 1]).read_bytes().decode('utf-8')
elif args[0] != 'api':
    raise ValueError(f'Unexpected gh call: {args}')
with log.open('a', encoding='utf-8') as f:
    f.write(json.dumps(call) + '\\n')
if args[0] == 'api' and any(item.get('title') and item['title'] in args[-1] for item in history):
    print('42')
"""


class DailyWorkflowTest(unittest.TestCase):
    def setUp(self):
        workdir = tempfile.TemporaryDirectory()
        self.addCleanup(workdir.cleanup)
        self.root = Path(workdir.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        shutil.copytree(ROOT / "scripts", self.root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "sitecustomize.py").write_text(SEARCH_FIXTURE, encoding="utf-8")
        (self.bin / "gh.py").write_text(MOCK_GH, encoding="utf-8")
        self.write_executable("gh", '#!/bin/bash\nexec python "$0.py" "$@"\n')
        self.write_executable("date", '#!/bin/bash\nexec /usr/bin/date --date="$DAILY_TEST_NOW" "$@"\n')
        self.steps = yaml.safe_load((ROOT / ".github/workflows/daily.yml").read_text(encoding="utf-8"))[
            "jobs"]["recommend"]["steps"]
        self.outputs = {}

    def write_executable(self, name, content):
        path = self.bin / name
        path.write_bytes(content.encode("utf-8"))
        path.chmod(0o755)

    def write_report(self, path, title):
        report = self.root / path
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(f"# 每日论文推荐\n\n# {title}\n", encoding="utf-8")

    def run_step(self, name, simulated_time, expected_exit=0):
        step = next(step for step in self.steps if step["name"] == name)
        output_file = self.root / "github-output"
        output_file.write_text("", encoding="utf-8")
        env = os.environ.copy()
        env.update(
            PATH=os.pathsep.join([str(Path(sys.executable).parent), env["PATH"]]),
            PYTHONPATH=str(self.root), PYTHONUTF8="1", GITHUB_OUTPUT=str(output_file),
            TZ="UTC", PATENT_SOURCE="off", DAILY_TEST_NOW=simulated_time, DAILY_TEST_PAPER=PAPER_TITLE,
        )
        for key, value in step.get("env", {}).items():
            match = re.fullmatch(r"\$\{\{ steps\.(\w+)\.outputs\.(\w+) \}\}", value)
            env[key] = self.outputs[match[1]][match[2]] if match else ""
        # Git Bash prepends its own tools at startup. Put the mocks first afterward.
        script = 'export PATH="$PWD/bin:$PATH"\n' + step["run"]
        result = subprocess.run(
            [BASH, "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
            cwd=self.root, env=env, capture_output=True, text=True, encoding="utf-8", timeout=30,
        )
        self.assertEqual(result.returncode, expected_exit, result.stdout + result.stderr)
        if "id" in step:
            self.outputs[step["id"]] = dict(
                line.split("=", 1) for line in output_file.read_text(encoding="utf-8").splitlines()
            )
        return result.stdout + result.stderr

    def generate(self):
        self.run_step("Set UTC report date", BEFORE_MIDNIGHT)
        self.assertEqual(self.outputs["report_date"]["date"], REPORT_DATE)
        return self.run_step("Run daily recommendation", BEFORE_MIDNIGHT)

    def test_publish_previous_day_report_once_after_midnight(self):
        self.write_report(NEXT_DAY_PATH, "Unrelated next-day report")
        self.generate()
        self.assertEqual(self.outputs["recommendation"]["report_path"], REPORT_PATH)
        body = (self.root / REPORT_PATH).read_bytes().decode("utf-8")
        self.assertIn("2026年12月03日", body)
        self.assertIn("23:48 UTC", body)
        self.assertIn(f"推荐日期：{REPORT_DATE}", body)
        self.assertIn(PAPER_TITLE, body)

        output = self.run_step("Create GitHub Issue", AFTER_MIDNIGHT)
        self.assertIn(f"Created Issue for {REPORT_DATE} from {REPORT_PATH}", output)
        output = self.run_step("Create GitHub Issue", AFTER_MIDNIGHT)
        self.assertIn(f"Issue already exists for {REPORT_DATE}", output)
        calls = [json.loads(line) for line in (self.root / "gh.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual([call["args"][0] for call in calls], ["api", "issue", "api"])
        for call in (calls[0], calls[2]):
            self.assertIn(f"since={REPORT_DATE}T00:00:00Z", call["args"][1])
            self.assertIn("state=all", call["args"][1])
            self.assertIn(ISSUE_TITLE, call["args"][-1])
        self.assertEqual(calls[1]["args"], ["issue", "create", "--title", ISSUE_TITLE, "--body-file", REPORT_PATH])
        self.assertEqual(calls[1]["body"], body)

    def test_skip_when_all_papers_already_recommended_and_old_reports_exist(self):
        self.write_report(REPORT_PATH, PAPER_TITLE)
        self.write_report(NEXT_DAY_PATH, "Unrelated next-day report")
        self.assertIn("No new papers today", self.generate())
        self.assertEqual(self.outputs["recommendation"]["report_path"], "")
        output = self.run_step("Create GitHub Issue", AFTER_MIDNIGHT)
        self.assertIn(f"No new report for {REPORT_DATE}. Skipping issue creation.", output)
        self.assertFalse((self.root / "gh.jsonl").exists())

    def test_fail_when_returned_report_is_missing(self):
        self.run_step("Set UTC report date", BEFORE_MIDNIGHT)
        self.outputs["recommendation"] = {"report_path": REPORT_PATH}
        output = self.run_step("Create GitHub Issue", AFTER_MIDNIGHT, expected_exit=1)
        self.assertIn(f"Reported Markdown file does not exist: {REPORT_PATH}", output)
        self.assertFalse((self.root / "gh.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
