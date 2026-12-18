"""Checks on the alert issue logic in .github/workflows/pages-retry.yml.

Runs each script that posts the alert issue under bash, against a fake
`gh` that keeps issues in a temporary folder. Nothing reaches GitHub.
Needs bash and timeout (Git Bash on Windows; set PAGES_RETRY_BASH to its
bash.exe if another bash comes first on PATH). PAGES_RETRY_WORKFLOW
points the checks at another copy of the workflow, for mutation runs.

Run: python3 -I tests/check_pages_retry.py
"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = pathlib.Path(
    os.environ.get("PAGES_RETRY_WORKFLOW")
    or ROOT / ".github" / "workflows" / "pages-retry.yml"
)
TITLE = "Pages deploy failed after retries"
BOT = "github-actions[bot]"
MARK = "<!-- pages-retry-alert -->"

# Stands in for gh. Issues live in $STATE/state.json. Each call gets an
# id, RACER.KIND.K: the K-th call of that kind (list, create, comment,
# close, view) by that racer, retries included. $STATE/plan.json
# scripts the interleaving:
#   barrier: each racer's first list is read, then held until every
#     racer has read one, so all of them find no issue (#30);
#   wait: {call: other}: call waits until other has finished;
#   after: {call: [action]}: done as soon as call is: ["close", n] (a
#     person closes issue n) or ["add", {title, login, body}];
#   fail: [glob]: calls whose id matches fail.
FAKE_GH = r'''
import fnmatch
import json
import os
import pathlib
import sys
import time
import urllib.parse

STATE = pathlib.Path(os.environ["STATE"])
RACER = os.environ["RACER"]
MARK = "<!-- pages-retry-alert -->"


def lock():
    while True:
        try:
            os.mkdir(STATE / "lock")
            return
        except FileExistsError:
            time.sleep(0.005)


def unlock():
    os.rmdir(STATE / "lock")


def load():
    return json.loads((STATE / "state.json").read_text("utf-8"))


def save(s):
    (STATE / "state.json").write_text(json.dumps(s), "utf-8")


def wait_until(test, what):
    end = time.time() + 30
    while not test():
        if time.time() > end:
            sys.exit(f"fake gh: gave up waiting for {what}")
        time.sleep(0.01)


def flag(args, name):
    return args[args.index("--" + name) + 1]


def add(s, title, login, body, state="open", made_by=None):
    s["counter"] += 1
    s["issues"][str(s["counter"])] = dict(
        title=title, login=login, body=body, state=state, comments=[],
        made_by=made_by)
    return s["counter"]


def run(s, kind, args):
    if kind == "list" and args[0] == "api":
        url = next(a for a in args if a.startswith("repos/"))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        assert query["state"] == ["open"], url
        per_page = int(query.get("per_page", ["30"])[0])
        rows = sorted(
            ((int(n), i) for n, i in s["issues"].items()
             if i["state"] == "open"), reverse=True)
        if "--paginate" not in args:
            rows = rows[:per_page]
        return "".join(
            f"{n}\t{i['login']}\t{str(MARK in i['body']).lower()}"
            f"\t{i['title']}\n" for n, i in rows), 0
    if kind == "list":  # gh issue list --limit N, as the old code did
        rows = sorted(
            ((int(n), i) for n, i in s["issues"].items()
             if i["state"] == "open"), reverse=True)
        rows = rows[:int(flag(args, "limit"))]
        return "".join(f"{n}\t{i['title']}\n" for n, i in rows), 0
    if kind == "create":
        n = add(s, flag(args, "title"), "github-actions[bot]",
                flag(args, "body"), made_by=RACER)
        return f"https://github.com/o/r/issues/{n}\n", 0
    issue = s["issues"].get(args[2])
    if issue is None:
        return "", 1
    if kind == "comment":
        issue["comments"].append(flag(args, "body"))
        return "", 0
    if kind == "close":
        if issue["state"] == "closed":
            sys.stderr.write(f"! Issue #{args[2]} is already closed\n")
            return "", 0
        issue["state"] = "closed"
        if "--comment" in args:
            issue["comments"].append(flag(args, "comment"))
        return "", 0
    if kind == "view":
        texts = [issue["body"]]
        if "comments" in flag(args, "json"):
            texts += issue["comments"]
        return "".join(t + "\n" for t in texts), 0
    return "", 1


def main():
    args = sys.argv[1:]
    kind = "list" if args[0] == "api" else args[1]
    plan = json.loads((STATE / "plan.json").read_text("utf-8"))
    lock()
    s = load()
    key = f"{RACER}.{kind}"
    s["calls"][key] = s["calls"].get(key, 0) + 1
    call = f"{key}.{s['calls'][key]}"
    s["log"].append(f"{call}: {' '.join(args)}")
    save(s)
    unlock()
    if call in plan["wait"]:
        other = STATE / "done" / plan["wait"][call]
        wait_until(other.exists, other.name)
    lock()
    s = load()
    if any(fnmatch.fnmatch(call, p) for p in plan["fail"]):
        out, code = "", 1
    else:
        out, code = run(s, kind, args)
    for action in plan["after"].get(call, []):
        if action[0] == "close":
            s["issues"][str(action[1])]["state"] = "closed"
        else:
            add(s, **action[1])
        s["log"].append(f"after {call}: {action}")
    save(s)
    unlock()
    if plan["barrier"] and call == f"{RACER}.list.1":
        (STATE / f"first.{RACER}").touch()
        racers = int(os.environ["RACERS"])
        wait_until(
            lambda: len(list(STATE.glob("first.*"))) >= racers, "barrier")
    sys.stdout.buffer.write(out.encode())
    (STATE / "done" / call).touch()
    if code:
        sys.stderr.write(f"fake gh: {call} failed\n")
    sys.exit(code)


main()
'''

SHIM_GH = """#!/usr/bin/env bash
py=$(cygpath -u "$FAKE_PY" 2>/dev/null || echo "$FAKE_PY")
exec "$py" -I "$FAKE_GH_PY" "$@"
"""

# gh_retry sleeps 10 s between tries; the tests need not.
SHIM_SLEEP = "#!/bin/sh\nexit 0\n"

# Puts the fakes first on PATH, in the form bash wants.
PREAMBLE = (
    'PATH="$(cygpath -u "$FAKE_BIN" 2>/dev/null || echo "$FAKE_BIN")'
    ':$PATH"\n'
)


def bash():
    """Returns the bash to run the scripts with, or None."""
    if os.environ.get("PAGES_RETRY_BASH"):
        return os.environ["PAGES_RETRY_BASH"]
    if sys.platform == "win32":
        # System32's bash.exe is WSL; use Git Bash.
        git_bash = pathlib.Path(r"C:\Program Files\Git\bin\bash.exe")
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


def run_scripts():
    """Returns {(job, step name): script} for every `run: |` step."""
    lines = WORKFLOW.read_text(encoding="utf-8").splitlines()
    scripts = {}
    job = name = None
    in_jobs = False
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        indent = len(line) - len(line.lstrip())
        if line == "jobs:":
            in_jobs = True
        elif in_jobs and indent == 2 and stripped.endswith(":"):
            job = stripped[:-1]
        elif stripped.startswith("- name: "):
            name = stripped[len("- name: "):]
        elif stripped == "run: |":
            block = []
            i += 1
            while i < len(lines) and (
                not lines[i].strip()
                or len(lines[i]) - len(lines[i].lstrip()) > indent
            ):
                block.append(lines[i])
                i += 1
            scripts[(job, name)] = textwrap.dedent("\n".join(block)) + "\n"
            continue
        i += 1
    return scripts


def script_of(job):
    (script,) = [s for (j, _), s in run_scripts().items() if j == job]
    return script


RETRY = "retry"
ALERT = "alert"


@unittest.skipIf(bash() is None, "needs bash")
class AlertIssueRaceTest(unittest.TestCase):
    """Alerts posted at the same moment leave one open alert issue (#30),
    which holds every run's details."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name, text in (("gh", SHIM_GH), ("sleep", SHIM_SLEEP)):
            (self.bin / name).write_bytes(text.encode())
            (self.bin / name).chmod(0o755)
        self.fake = self.tmp / "fake_gh.py"
        self.fake.write_text(FAKE_GH, encoding="utf-8")
        self.state = self.tmp / "state"
        (self.state / "done").mkdir(parents=True)
        self.issues = {}
        self.counter = 0
        self.outputs = []

    def add_issue(self, title=TITLE, login=BOT, body=MARK, alert=True):
        """Adds an open issue before the race; returns its number.

        An alert is one the workflow opened earlier.
        """
        self.counter += 1
        self.issues[str(self.counter)] = dict(
            title=title, login=login, body=body, state="open",
            comments=[], made_by="earlier" if alert else None)
        return self.counter

    def race(self, jobs, wait=None, after=None, fail=(), barrier=True):
        """Runs the jobs' scripts at once; returns their exit codes."""
        (self.state / "state.json").write_text(json.dumps(dict(
            counter=self.counter, issues=self.issues, calls={}, log=[])))
        (self.state / "plan.json").write_text(json.dumps(dict(
            barrier=barrier, wait=wait or {}, after=after or {},
            fail=list(fail))))
        procs = []
        for n, job in enumerate(jobs):
            path = self.tmp / f"step{n}.sh"
            path.write_bytes((PREAMBLE + script_of(job)).encode())
            (self.tmp / f"summary{n}").write_bytes(b"")
            env = dict(
                os.environ,
                FAKE_BIN=str(self.bin),
                FAKE_PY=sys.executable,
                FAKE_GH_PY=str(self.fake),
                MSYS2_ARG_CONV_EXCL="*",
                STATE=str(self.state),
                RACER=str(n),
                RACERS=str(len(jobs)),
                GH_TIMEOUT="60",
                ISSUE_TITLE=TITLE,
                HEAD_SHA="0123456789abcdef0123456789abcdef01234567",
                COMMIT_MSG=f"Add episode E{n}X\n\nBody",
                SERVER_URL="https://github.com",
                GH_REPO="o/r",
                RUN_URL=f"https://github.com/o/r/actions/runs/{n}",
                GITHUB_RUN_ID=str(100 + n),
                GITHUB_OUTPUT=(self.tmp / f"output{n}").as_posix(),
                GITHUB_STEP_SUMMARY=(self.tmp / f"summary{n}").as_posix(),
                # Retry step: no re-runs, straight to its alert.
                RUN_ID=str(n),
                FIRST_CONCLUSION="failure",
                BRANCH="main",
                MAX_ATTEMPTS="1",
                POLL_LIMIT="1",
                # Alert job.
                RETRY_RESULT="failure",
                ALERTED="",
            )
            procs.append(subprocess.Popen(
                # GitHub's own bash flags for `run:` steps.
                [bash(), "--noprofile", "--norc", "-eo", "pipefail",
                 str(path)],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
            ))
        codes = []
        for proc in procs:
            out, _ = proc.communicate(timeout=300)
            codes.append(proc.returncode)
            self.outputs.append(out.decode(errors="replace"))
        self.final = json.loads((self.state / "state.json").read_text())
        return codes

    def text_of(self, n):
        issue = self.final["issues"][str(n)]
        return "\n".join([issue["body"]] + issue["comments"])

    def open_alerts(self):
        """The open issues the workflow opened as alerts."""
        return sorted(
            int(n) for n, i in self.final["issues"].items()
            if i["state"] == "open" and i["made_by"] is not None
            and i["title"] == TITLE)

    def created(self):
        return self.final["counter"] - self.counter

    def assert_details_kept(self, racers, one=True):
        """Every racer's details are on an open alert issue; with one,
        there is exactly one, and it holds them all."""
        log = "\n".join(self.final["log"])
        alerts = self.open_alerts()
        if one:
            self.assertEqual(len(alerts), 1, log)
        for n in range(racers):
            self.assertTrue(
                any(f"E{n}X" in self.text_of(a) for a in alerts),
                f"racer {n}'s details are on no open alert {alerts}\n{log}")

    def assert_warned(self, n, text):
        self.assertRegex(self.outputs[n], rf"::warning[^\n]*{text}")
        summary = (self.tmp / f"summary{n}").read_text()
        self.assertRegex(summary, rf"WARNING[^\n]*\n[^\n]*{text}")

    def alerted(self, n):
        out = self.tmp / f"output{n}"
        return out.exists() and "alerted=true" in out.read_text()

    def test_two_alert_jobs(self):
        codes = self.race([ALERT] * 2)
        self.assertEqual(codes, [0, 0])
        self.assertEqual(self.created(), 2)
        self.assert_details_kept(2)

    def test_two_retry_steps(self):
        codes = self.race([RETRY] * 2)
        # The step still fails the run, as before, and says it alerted,
        # so the alert job stays out.
        self.assertEqual(codes, [1, 1])
        self.assertTrue(self.alerted(0) and self.alerted(1))
        self.assertEqual(self.created(), 2)
        self.assert_details_kept(2)

    def test_retry_step_and_alert_job(self):
        codes = self.race([RETRY, ALERT])
        self.assertEqual(codes, [1, 0])
        self.assertEqual(self.created(), 2)
        self.assert_details_kept(2)

    def test_three_at_once(self):
        codes = self.race([ALERT] * 3)
        self.assertEqual(codes, [0, 0, 0])
        self.assertEqual(self.created(), 3)
        self.assert_details_kept(3)

    def test_oldest_closes_the_others_before_they_list_again(self):
        # Review finding: racer 0 opens #1 and closes #2 and #3 before
        # their owners list again. Their details must reach #1.
        codes = self.race([RETRY] * 3, wait={
            "1.create.1": "0.create.1",
            "2.create.1": "1.create.1",
            "0.list.2": "2.create.1",
            "1.list.2": "0.close.2",
            "2.list.2": "0.close.2",
        })
        self.assertEqual(codes, [1, 1, 1])
        self.assertTrue(all(self.alerted(n) for n in range(3)))
        self.assertEqual(self.open_alerts(), [1])
        self.assert_details_kept(3)

    def test_a_failed_copy_is_never_followed_by_a_close(self):
        codes = self.race(
            [ALERT] * 2, wait={"1.create.1": "0.create.1"},
            fail=["*.comment.*"])
        self.assertEqual(codes, [0, 0])
        self.assert_details_kept(2, one=False)
        self.assert_warned(1, "copy")

    def test_a_person_closing_the_alert_meanwhile(self):
        # Review finding: racer 1 copies its details to #1, someone
        # closes #1, racer 1 closes its own #2: no open alert was left.
        codes = self.race([ALERT] * 2, wait={
            "1.create.1": "0.create.1",
            "0.list.2": "1.close.1",
        }, after={"1.comment.1": [["close", 1]]})
        self.assertEqual(codes, [0, 0])
        self.assertIn(1, [
            int(n) for n, i in self.final["issues"].items()
            if i["state"] == "closed"])
        self.assert_details_kept(2)

    def test_same_title_issues_not_made_here_are_never_closed(self):
        # Review finding: only the workflow's own alerts are closed.
        others = [
            dict(title=TITLE, login="jj", body="A person's issue."),
            dict(title=TITLE, login=BOT, body="No marker."),
            dict(title=TITLE, login="jj", body=f"Quoted: {MARK}"),
        ]
        codes = self.race([ALERT], after={
            "0.create.1": [["add", o] for o in others]})
        self.assertEqual(codes, [0])
        for n in (2, 3, 4):
            issue = self.final["issues"][str(n)]
            self.assertEqual(issue["state"], "open", n)
            self.assertEqual(issue["comments"], [], n)
        self.assert_details_kept(1)

    def test_an_older_same_title_issue_by_a_person_is_not_the_alert(self):
        mine = self.add_issue(
            login="jj", body=f"Mine. {MARK}", alert=False)
        codes = self.race([ALERT])
        self.assertEqual(codes, [0])
        self.assertEqual(self.created(), 1)
        self.assertEqual(self.final["issues"][str(mine)]["comments"], [])
        self.assert_details_kept(1)

    def test_open_alert_gets_a_comment_not_a_new_issue(self):
        alert = self.add_issue()
        codes = self.race([ALERT])
        self.assertEqual(codes, [0])
        self.assertEqual(self.created(), 0)
        self.assertEqual(self.open_alerts(), [alert])
        self.assert_details_kept(1)

    def test_an_alert_behind_a_thousand_newer_issues_is_found(self):
        # Review finding: one page, or --limit 1000, missed it.
        alert = self.add_issue()
        for n in range(1000):
            self.add_issue(
                title=f"Issue {n}", login="jj", body="", alert=False)
        codes = self.race([ALERT])
        self.assertEqual(codes, [0])
        self.assertEqual(self.created(), 0)
        self.assertEqual(self.open_alerts(), [alert])
        self.assert_details_kept(1)

    def test_other_open_issues_are_left_alone(self):
        old = self.add_issue(title=TITLE + " (old)")
        self.race([ALERT] * 2)
        self.assertEqual(self.final["issues"][str(old)]["state"], "open")
        self.assert_details_kept(2)

    def test_a_failed_second_listing_is_reported(self):
        codes = self.race([ALERT] * 2, fail=["*.list.[2-9]"])
        self.assertEqual(codes, [0, 0])
        self.assert_details_kept(2, one=False)
        self.assert_warned(0, "list")
        self.assert_warned(1, "list")

    def test_a_failed_close_is_reported(self):
        codes = self.race(
            [ALERT] * 2, wait={"1.create.1": "0.create.1"},
            fail=["*.close.*"])
        self.assertEqual(codes, [0, 0])
        self.assert_details_kept(2, one=False)
        self.assertTrue(any(
            re.search(r"::warning[^\n]*close", o) for o in self.outputs))

    def test_a_failed_create_does_not_claim_an_alert(self):
        codes = self.race([RETRY], fail=["*.create.*"])
        self.assertEqual(codes, [1])
        self.assertFalse(self.alerted(0))


class WorkflowTextTest(unittest.TestCase):

    def test_both_jobs_post_through_the_same_code(self):
        # The two copies of post_alert must not drift apart.
        def post_alert(job):
            script = script_of(job)
            start = script.index("# BEGIN post_alert")
            return script[start:script.index("# END post_alert")]

        self.assertEqual(post_alert(RETRY), post_alert(ALERT))

    def test_alert_issue_is_found_without_search(self):
        # Issue search lags creation by seconds or more, which is the
        # window #30 is about; listing open issues does not.
        for job in (RETRY, ALERT):
            self.assertNotIn("--search", script_of(job), job)

    def test_the_marker_is_the_one_the_listing_looks_for(self):
        script = script_of(ALERT)
        self.assertIn(f"ALERT_MARK='{MARK}'", script)
        self.assertIn(f'contains("{MARK}")', script)


if __name__ == "__main__":
    unittest.main(verbosity=2)
