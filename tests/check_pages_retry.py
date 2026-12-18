"""Checks on the alert in .github/workflows/pages-retry.yml.

A failed deploy alerts by commenting on one standing issue, whose number
is in the PAGES_ALERT_ISSUE repository variable, and reopening it if it
is closed (#30). These checks run each script that posts the alert
under bash, against a fake `gh` that keeps issues in a temporary folder
and answers as the GitHub API does. Nothing reaches GitHub. Needs bash
and timeout (Git Bash on Windows; set PAGES_RETRY_BASH to its bash.exe
if another bash comes first on PATH). PAGES_RETRY_WORKFLOW points the
checks at another copy of the workflow, for mutation runs.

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
ISSUE = 41

# Stands in for gh, for the calls the alert may make, with the argument
# shapes and JSON the real gh and API give; any other call fails and is
# logged as unexpected. Issues live in $STATE/state.json. --jq takes
# only a path such as .id, and is applied to the real JSON. Each call
# gets an id, RACER.KIND.K (the K-th call of that kind by that racer,
# retries included). $STATE/plan.json:
#   barrier: each racer's first call waits until every racer has made
#     one, so they all post at the same moment;
#   fail: [glob]: calls whose id matches fail as a 5xx would;
#   comment_id: the id the comments API answers with ("absent" leaves
#     it out), though the comment is still posted;
#   state: the state `issue view` answers with, whatever it really is.
FAKE_GH = r'''
import fnmatch
import json
import os
import pathlib
import sys
import time

STATE = pathlib.Path(os.environ["STATE"])
RACER = os.environ["RACER"]
REPO = os.environ["GH_REPO"]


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


class Usage(Exception):
    pass


def parse(args, flags, repeatable=()):
    """Splits args into positionals and {flag: [values]}.

    As gh does, refuses a flag without its value, an unknown flag, and
    a second value for a flag that takes one.
    """
    pos, opts = [], {}
    i = 0
    while i < len(args):
        a = args[i]
        if a in flags:
            if i + 1 == len(args):
                raise Usage(f"{a} needs a value")
            if a in opts and a not in repeatable:
                raise Usage(f"{a} given twice")
            opts.setdefault(a, []).append(args[i + 1])
            i += 1
        elif a.startswith("-"):
            raise Usage(f"unknown flag {a}")
        else:
            pos.append(a)
        i += 1
    return pos, opts


def jq(data, expr):
    """Applies a path such as .id or .a.b, as gh --jq prints it."""
    if not expr.startswith(".") or not all(
            p.isidentifier() for p in expr[1:].split(".")):
        raise Usage(f"fake gh only takes --jq paths, not {expr!r}")
    for part in expr[1:].split("."):
        data = data.get(part) if isinstance(data, dict) else None
    if data is None:
        return "null\n"
    if isinstance(data, str):
        return data + "\n"
    return json.dumps(data) + "\n"


def issue_of(s, number):
    if not number.isdigit() or number not in s["issues"]:
        return None
    return s["issues"][number]


def run(s, args, plan):
    """Returns (kind, stdout, stderr, code)."""
    if args[:1] == ["api"]:
        pos, opts = parse(
            args[1:], {"--method", "-X", "-f", "--raw-field", "--jq"},
            repeatable={"-f", "--raw-field"})
        if "--method" in opts and "-X" in opts:
            raise Usage("both --method and -X")
        method = (opts.get("--method") or opts.get("-X") or ["GET"])[0]
        fields = opts.get("-f", []) + opts.get("--raw-field", [])
        prefix = f"repos/{REPO}/issues/"
        if (method != "POST" or len(pos) != 1
                or not pos[0].startswith(prefix)
                or not pos[0].endswith("/comments")):
            raise Usage(f"unexpected api call {args}")
        number = pos[0][len(prefix):-len("/comments")]
        for f in fields:
            if "=" not in f or f.startswith("="):
                # gh: "field \"body\" requires a value separated by
                # an '=' sign"
                raise Usage(f"field {f!r} is not key=value")
        if len(fields) != 1 or not fields[0].startswith("body=") or (
                fields[0] == "body="):
            raise Usage(f"comment needs one -f body=TEXT, got {fields}")
        issue = issue_of(s, number)
        if issue is None:
            return "comment", "", "gh: Not Found (HTTP 404)\n", 1
        s["comment_ids"] += 1
        comment = dict(id=s["comment_ids"], body=fields[0][5:],
                       html_url=f"https://github.com/{REPO}/issues/"
                       f"{number}#issuecomment-{s['comment_ids']}")
        issue["comments"].append(comment)
        comment = dict(comment)
        if plan.get("comment_id") == "absent":
            del comment["id"]
        elif "comment_id" in plan:
            comment["id"] = plan["comment_id"]
        out = jq(comment, opts["--jq"][0]) if "--jq" in opts else (
            json.dumps(comment) + "\n")
        return "comment", out, "", 0
    if args[:2] == ["issue", "view"]:
        pos, opts = parse(args[2:], {"--json", "--jq"})
        if len(pos) != 1 or "--json" not in opts:
            raise Usage(f"unexpected issue view {args}")
        issue = issue_of(s, pos[0])
        if issue is None:
            return ("view", "", "GraphQL: Could not resolve to an issue "
                    f"or pull request with the number of {pos[0]}.\n", 1)
        data = {k: dict(number=int(pos[0]), state=issue["state"],
                        title=issue["title"])[k]
                for k in opts["--json"][0].split(",")}
        if "state" in plan and "state" in data:
            data["state"] = plan["state"]
        out = jq(data, opts["--jq"][0]) if "--jq" in opts else (
            json.dumps(data) + "\n")
        return "view", out, "", 0
    if args[:2] == ["issue", "reopen"]:
        pos, opts = parse(args[2:], set())
        issue = issue_of(s, pos[0]) if len(pos) == 1 else None
        if issue is None:
            raise Usage(f"unexpected issue reopen {args}")
        if issue["state"] == "OPEN":
            return "reopen", "", f"! Issue #{pos[0]} is already open\n", 0
        issue["state"] = "OPEN"
        return "reopen", "", f"✓ Reopened issue #{pos[0]}\n", 0
    raise Usage(f"unexpected call {args}")


def main():
    args = sys.argv[1:]
    plan = json.loads((STATE / "plan.json").read_text("utf-8"))
    kind = {"api": "comment"}.get(args[0]) or (
        args[1] if len(args) > 1 else args[0])
    lock()
    s = load()
    key = f"{RACER}.{kind}"
    s["calls"][key] = s["calls"].get(key, 0) + 1
    call = f"{key}.{s['calls'][key]}"
    s["log"].append([call, args])
    save(s)
    unlock()
    if plan["barrier"] and not (STATE / f"first.{RACER}").exists():
        (STATE / f"first.{RACER}").touch()
        racers = int(os.environ["RACERS"])
        end = time.time() + 30
        while len(list(STATE.glob("first.*"))) < racers:
            if time.time() > end:
                sys.exit("fake gh: gave up waiting at the barrier")
            time.sleep(0.01)
    lock()
    s = load()
    try:
        if any(fnmatch.fnmatch(call, p) for p in plan["fail"]):
            out, err, code = "", "gh: Server Error (HTTP 502)\n", 1
        else:
            _, out, err, code = run(s, args, plan)
    except Usage as e:
        s["unexpected"].append(f"{call}: {e}")
        out, err, code = "", f"fake gh: {e}\n", 1
    save(s)
    unlock()
    sys.stdout.buffer.write(out.encode())
    sys.stderr.buffer.write(err.encode())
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
class StandingAlertIssueTest(unittest.TestCase):
    """Every failed run comments on the standing issue and reopens it."""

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
        self.state.mkdir()
        self.issues = {str(ISSUE): dict(
            title="Pages deploy alerts", state="OPEN", comments=[])}
        self.outputs = []

    def race(self, jobs, issue=str(ISSUE), fail=(), barrier=True,
             **answers):
        """Runs the jobs' scripts at once; returns their exit codes.

        answers: comment_id or state, as in FAKE_GH's plan.
        """
        (self.state / "state.json").write_text(json.dumps(dict(
            issues=self.issues, comment_ids=1000, calls={}, log=[],
            unexpected=[])))
        (self.state / "plan.json").write_text(json.dumps(dict(
            barrier=barrier, fail=list(fail), **answers)))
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
                ALERT_ISSUE=issue,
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

    def tearDown(self):
        # Whatever happened, only the expected calls were made: never
        # an issue created, closed, listed or searched.
        final = getattr(self, "final", None)
        if final is not None:
            self.assertEqual(final["unexpected"], [], final["log"])
            self.assertEqual(sorted(final["issues"]), [str(ISSUE)])

    def comments(self):
        return [c["body"] for c in
                self.final["issues"][str(ISSUE)]["comments"]]

    def assert_each_posted(self, racers):
        """Each racer's details are in a comment of its own."""
        comments = self.comments()
        for n in range(racers):
            self.assertEqual(
                sum(f"E{n}X" in c for c in comments), 1,
                f"racer {n}: {comments}\n{self.final['log']}")

    def alerted(self, n):
        out = self.tmp / f"output{n}"
        return out.exists() and "alerted=true" in out.read_text()

    def assert_loud(self, n):
        self.assertRegex(self.outputs[n], r"::error[^\n]*alert")
        summary = (self.tmp / f"summary{n}").read_text()
        self.assertRegex(summary, r"CAUTION")

    def test_two_retry_steps(self):
        codes = self.race([RETRY] * 2)
        # The step still fails the run, as before, and says it alerted,
        # so the alert job stays out.
        self.assertEqual(codes, [1, 1])
        self.assertTrue(self.alerted(0) and self.alerted(1))
        self.assert_each_posted(2)

    def test_three_alert_jobs(self):
        codes = self.race([ALERT] * 3)
        self.assertEqual(codes, [0, 0, 0])
        self.assert_each_posted(3)

    def test_retry_step_and_alert_job(self):
        codes = self.race([RETRY, ALERT])
        self.assertEqual(codes, [1, 0])
        self.assertTrue(self.alerted(0))
        self.assert_each_posted(2)

    def test_a_closed_issue_is_reopened(self):
        self.issues[str(ISSUE)]["state"] = "CLOSED"
        codes = self.race([RETRY, ALERT])
        self.assertEqual(codes, [1, 0])
        self.assertEqual(self.final["issues"][str(ISSUE)]["state"], "OPEN")
        self.assert_each_posted(2)

    def test_an_open_issue_is_left_open(self):
        codes = self.race([ALERT])
        self.assertEqual(codes, [0])
        self.assertEqual(self.final["issues"][str(ISSUE)]["state"], "OPEN")
        self.assertEqual(
            [c for c, _ in self.final["log"] if ".reopen." in c], [])

    def test_a_failed_comment_is_loud_and_not_claimed(self):
        codes = self.race([RETRY, ALERT], fail=["*.comment.*"])
        self.assertEqual(codes, [1, 1])
        self.assertFalse(self.alerted(0))
        self.assertEqual(self.comments(), [])
        self.assert_loud(0)
        self.assert_loud(1)

    def test_one_failed_try_is_retried(self):
        codes = self.race([RETRY], fail=["0.comment.1"])
        self.assertEqual(codes, [1])
        self.assertTrue(self.alerted(0))
        self.assert_each_posted(1)

    def test_a_failed_reopen_is_loud_and_not_claimed(self):
        self.issues[str(ISSUE)]["state"] = "CLOSED"
        codes = self.race([RETRY], fail=["*.reopen.*"])
        self.assertEqual(codes, [1])
        self.assertFalse(self.alerted(0))
        self.assert_loud(0)

    def test_an_unreadable_issue_state_is_loud_and_not_claimed(self):
        codes = self.race([RETRY], fail=["*.view.*"])
        self.assertEqual(codes, [1])
        self.assertFalse(self.alerted(0))
        self.assert_loud(0)

    def test_an_unset_variable_is_loud_and_not_claimed(self):
        codes = self.race([RETRY, ALERT], issue="")
        self.assertEqual(codes, [1, 1])
        self.assertFalse(self.alerted(0))
        self.assertEqual(self.final["log"], [])
        self.assert_loud(0)
        self.assert_loud(1)

    def test_a_variable_that_is_not_a_number_is_loud(self):
        codes = self.race([ALERT], issue="#41")
        self.assertEqual(codes, [1])
        self.assertEqual(self.final["log"], [])
        self.assert_loud(0)

    def test_a_missing_issue_is_loud_and_not_claimed(self):
        codes = self.race([RETRY, ALERT], issue="999")
        self.assertEqual(codes, [1, 1])
        self.assertFalse(self.alerted(0))
        self.assertEqual(self.comments(), [])
        self.assert_loud(0)
        self.assert_loud(1)


    def calls_of(self, kind):
        return [c for c, _ in self.final["log"] if f".{kind}." in c]

    def assert_bad_comment_id_is_loud(self, comment_id):
        codes = self.race([RETRY, ALERT], comment_id=comment_id)
        self.assertEqual(codes, [1, 1])
        self.assertFalse(self.alerted(0))
        self.assertEqual(self.calls_of("view"), [])
        self.assert_loud(0)
        self.assert_loud(1)

    def test_a_comment_answer_without_an_id_is_loud(self):
        self.assert_bad_comment_id_is_loud("absent")

    def test_a_comment_answer_with_a_non_numeric_id_is_loud(self):
        self.assert_bad_comment_id_is_loud("abc")

    def assert_bad_state_is_loud(self, state, real="OPEN"):
        self.issues[str(ISSUE)]["state"] = real
        codes = self.race([RETRY, ALERT], state=state)
        self.assertEqual(codes, [1, 1])
        self.assertFalse(self.alerted(0))
        self.assertEqual(self.calls_of("reopen"), [])
        self.assert_loud(0)
        self.assert_loud(1)

    def test_an_empty_state_is_loud(self):
        self.assert_bad_state_is_loud("")

    def test_a_null_state_is_loud(self):
        self.assert_bad_state_is_loud(None)

    def test_an_unknown_state_is_loud(self):
        self.assert_bad_state_is_loud("closed", real="CLOSED")


@unittest.skipIf(bash() is None, "needs bash")
class FakeGhTest(unittest.TestCase):
    """The fake refuses the calls real gh refuses, so a broken call in
    the workflow cannot pass the checks above."""

    def call(self, *args):
        """Runs the fake once; returns (exit code, unexpected calls)."""
        tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        (tmp / "fake_gh.py").write_text(FAKE_GH, encoding="utf-8")
        (tmp / "state.json").write_text(json.dumps(dict(
            issues={str(ISSUE): dict(
                title="Pages deploy alerts", state="OPEN", comments=[])},
            comment_ids=1000, calls={}, log=[], unexpected=[])))
        (tmp / "plan.json").write_text(json.dumps(dict(
            barrier=False, fail=[])))
        proc = subprocess.run(
            [sys.executable, "-I", str(tmp / "fake_gh.py"), *args],
            env=dict(os.environ, STATE=str(tmp), RACER="0", RACERS="1",
                     GH_REPO="o/r"),
            capture_output=True)
        state = json.loads((tmp / "state.json").read_text())
        return proc.returncode, state["unexpected"]

    COMMENTS = f"repos/o/r/issues/{ISSUE}/comments"

    def assert_refused(self, *args):
        code, unexpected = self.call(*args)
        self.assertEqual(code, 1, args)
        self.assertEqual(len(unexpected), 1, args)

    def test_a_well_formed_comment_is_taken(self):
        self.assertEqual(self.call(
            "api", "--method", "POST", self.COMMENTS, "-f", "body=Hi",
            "--jq", ".id"), (0, []))

    def test_a_field_without_a_value_is_refused(self):
        self.assert_refused(
            "api", "--method", "POST", self.COMMENTS, "-f", "body",
            "--jq", ".id")

    def test_an_empty_body_is_refused(self):
        self.assert_refused(
            "api", "--method", "POST", self.COMMENTS, "-f", "body=",
            "--jq", ".id")

    def test_a_second_field_is_refused(self):
        self.assert_refused(
            "api", "--method", "POST", self.COMMENTS, "-f", "body=Hi",
            "-f", "title=x", "--jq", ".id")

    def test_both_method_flags_are_refused(self):
        self.assert_refused(
            "api", "--method", "POST", "-X", "GET", self.COMMENTS,
            "-f", "body=Hi", "--jq", ".id")

    def test_a_second_jq_is_refused(self):
        self.assert_refused(
            "api", "--method", "POST", self.COMMENTS, "-f", "body=Hi",
            "--jq", ".id", "--jq", ".bogus")

    def test_a_second_json_is_refused(self):
        self.assert_refused(
            "issue", "view", str(ISSUE), "--json", "state", "--json",
            "title", "--jq", ".state")

    def test_a_get_is_refused(self):
        self.assert_refused(
            "api", "-X", "GET", self.COMMENTS, "-f", "body=Hi")


class WorkflowTextTest(unittest.TestCase):

    def test_both_jobs_post_through_the_same_code(self):
        # The two copies of post_alert must not drift apart.
        def post_alert(job):
            script = script_of(job)
            start = script.index("# BEGIN post_alert")
            return script[start:script.index("# END post_alert")]

        self.assertEqual(post_alert(RETRY), post_alert(ALERT))

    def test_the_issue_number_comes_from_the_repository_variable(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertRegex(
            text, r"\n  ALERT_ISSUE: \$\{\{ vars\.PAGES_ALERT_ISSUE \}\}\n")

    def test_no_issue_is_ever_created_or_closed(self):
        for job in (RETRY, ALERT):
            script = script_of(job)
            for call in ("issue create", "issue close", "issue list",
                         "--search", "issue edit", "issue delete"):
                self.assertNotIn(call, script, job)


if __name__ == "__main__":
    unittest.main(verbosity=2)
