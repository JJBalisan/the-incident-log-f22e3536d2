"""Checks on the alert issue logic in .github/workflows/pages-retry.yml.

Runs each script that opens the alert issue under bash, against a fake
`gh` that keeps issues in a temporary folder. Nothing reaches GitHub.
Needs bash, timeout and sort (Git Bash on Windows, set PAGES_RETRY_BASH
to its bash.exe if another bash comes first on PATH).

Run: python3 -I tests/check_pages_retry.py
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "pages-retry.yml"
TITLE = "Pages deploy failed after retries"

# Stands in for gh. Issues live in $STATE/issues/<n>.{title,state}.
# The first `issue list` call of each racer waits until every racer
# has made one, so all of them search before any creates: the
# interleaving of #30.
FAKE_GH = r"""#!/usr/bin/env bash
set -u
issues=$STATE/issues
mkdir -p "$issues"
printf '%s\n' "$RACER: $*" >> "$STATE/calls"
lock() { until mkdir "$STATE/lock" 2>/dev/null; do sleep 0.05; done; }
unlock() { rmdir "$STATE/lock"; }
open_issues() {
  local f n
  for f in "$issues"/*.state; do
    [ -e "$f" ] || continue
    n=$(basename "$f" .state)
    if [ "$(cat "$f")" = open ]; then
      printf '%s\t%s\n' "$n" "$(cat "$issues/$n.title")"
    fi
  done | sort -rn
}
arg() { # arg NAME ARGS...: the value after --NAME
  local name=$1; shift
  while [ $# -gt 0 ]; do
    if [ "$1" = "--$name" ]; then printf '%s' "$2"; return; fi
    shift
  done
}
case "$1 $2" in
  "issue list")
    if [ ! -e "$STATE/first.$RACER" ]; then
      touch "$STATE/first.$RACER"
      for _ in $(seq 400); do
        [ "$(ls "$STATE" | grep -c '^first\.')" -ge "$RACERS" ] && break
        sleep 0.05
      done
    fi
    open_issues ;;
  "issue create")
    lock
    n=$(( $(cat "$STATE/counter" 2>/dev/null || echo 0) + 1 ))
    echo "$n" > "$STATE/counter"
    arg title "$@" > "$issues/$n.title"
    echo open > "$issues/$n.state"
    unlock
    echo "https://github.com/o/r/issues/$n" ;;
  "issue comment")
    printf '%s\n' "$RACER" >> "$issues/$3.comments" ;;
  "issue close")
    lock
    if [ "$(cat "$issues/$3.state")" = closed ]; then
      unlock
      echo "Issue #$3 is already closed" >&2
      exit 0
    fi
    echo closed > "$issues/$3.state"
    unlock ;;
  *)
    echo "fake gh: unexpected call: $*" >&2
    exit 1 ;;
esac
"""

# Puts the fake gh first on PATH, in the form bash wants.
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


@unittest.skipIf(bash() is None, "needs bash")
class AlertIssueRaceTest(unittest.TestCase):
    """Alerts posted at the same moment leave one open alert issue (#30)."""

    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        gh = self.bin / "gh"
        gh.write_bytes(FAKE_GH.encode())
        gh.chmod(0o755)
        self.state = self.tmp / "state"
        self.state.mkdir()

    def race(self, scripts):
        """Runs scripts at once, as GitHub would; returns their codes."""
        procs = []
        for n, script in enumerate(scripts):
            path = self.tmp / f"step{n}.sh"
            path.write_bytes((PREAMBLE + script).encode())
            out = self.tmp / f"out{n}"
            out.write_bytes(b"")
            env = dict(
                os.environ,
                FAKE_BIN=str(self.bin),
                STATE=self.state.as_posix(),
                RACER=str(n),
                RACERS=str(len(scripts)),
                GH_TIMEOUT="30",
                ISSUE_TITLE=TITLE,
                HEAD_SHA="0123456789abcdef0123456789abcdef01234567",
                COMMIT_MSG=f"Add episode {n}\n\nBody",
                SERVER_URL="https://github.com",
                GH_REPO="o/r",
                RUN_URL=f"https://github.com/o/r/actions/runs/{n}",
                GITHUB_RUN_ID=str(100 + n),
                GITHUB_OUTPUT=(self.tmp / f"output{n}").as_posix(),
                GITHUB_STEP_SUMMARY=out.as_posix(),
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
            out, _ = proc.communicate(timeout=120)
            codes.append(proc.returncode)
            sys.stderr.write(out.decode(errors="replace"))
        return codes

    def open_alerts(self):
        issues = self.state / "issues"
        return sorted(
            int(f.stem) for f in issues.glob("*.state")
            if f.read_text().strip() == "open"
            and (issues / f"{f.stem}.title").read_text() == TITLE
        )

    def created(self):
        return len(list((self.state / "issues").glob("*.title")))

    def test_two_alert_jobs(self):
        self.race([script_of("alert")] * 2)
        self.assertEqual(self.open_alerts(), [1])

    def test_two_retry_steps(self):
        codes = self.race([script_of("retry")] * 2)
        # The step still fails the run, as before.
        self.assertEqual(codes, [1, 1])
        self.assertEqual(self.open_alerts(), [1])
        # Each posted, so the alert job stays out.
        for n in (0, 1):
            output = (self.tmp / f"output{n}").read_text()
            self.assertIn("alerted=true", output)

    def test_retry_step_and_alert_job(self):
        self.race([script_of("retry"), script_of("alert")])
        self.assertEqual(self.open_alerts(), [1])

    def test_three_at_once(self):
        self.race([script_of("alert")] * 3)
        self.assertEqual(self.open_alerts(), [1])

    def test_duplicates_say_where_the_alert_went(self):
        self.race([script_of("alert")] * 2)
        calls = (self.state / "calls").read_text()
        if self.created() > 1:
            self.assertIn("issue close 2", calls)
            self.assertIn("Duplicate of #1", calls)

    def test_open_alert_gets_a_comment_not_a_new_issue(self):
        issues = self.state / "issues"
        issues.mkdir()
        (issues / "7.title").write_text(TITLE)
        (issues / "7.state").write_text("open\n")
        (self.state / "counter").write_text("7\n")
        self.race([script_of("alert")])
        self.assertEqual(self.open_alerts(), [7])
        self.assertEqual(self.created(), 1)
        self.assertTrue((issues / "7.comments").exists())

    def test_other_open_issues_are_left_alone(self):
        issues = self.state / "issues"
        issues.mkdir()
        (issues / "1.title").write_text(TITLE + " (old)")
        (issues / "1.state").write_text("open\n")
        (self.state / "counter").write_text("1\n")
        self.race([script_of("alert")] * 2)
        self.assertEqual(self.open_alerts(), [2])
        self.assertEqual((issues / "1.state").read_text(), "open\n")


class WorkflowTextTest(unittest.TestCase):

    def test_both_jobs_post_through_the_same_code(self):
        # The two copies of post_alert must not drift apart.
        def post_alert(job):
            script = script_of(job)
            start = script.index("# BEGIN post_alert")
            return script[start:script.index("# END post_alert")]

        self.assertEqual(post_alert("retry"), post_alert("alert"))

    def test_alert_issue_is_found_without_search(self):
        # Issue search lags creation by seconds or more, which is the
        # window #30 is about; listing open issues does not.
        for job in ("retry", "alert"):
            self.assertNotIn("--search", script_of(job), job)


if __name__ == "__main__":
    unittest.main(verbosity=2)
