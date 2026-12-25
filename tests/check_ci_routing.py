"""Checks which machine the workflows run on, with the stdlib only.

Run: python3 -I tests/check_ci_routing.py

CI_RUNNER may choose the runner only while this repo is private. Every
workflow in .github/workflows is held to that, a new one too, except those
in EXEMPT. The text is matched strictly, as there is no YAML parser in the
stdlib: a layout this file does not know fails.
"""

import pathlib
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"

RUNS_ON = (
    ">- ${{ github.event.repository.private && vars.CI_RUNNER ||"
    " 'ubuntu-24.04' }}"
)
# The tools each workflow must name when they are missing. Both files must
# be here, so a checkout without one fails.
TOOLS = {
    "badge.yml": ("python3", "curl", "python3-venv"),
    "metadata.yml": ("python3", "timeout"),
}
EXEMPT = {
    # Always on a hosted runner, never CI_RUNNER, and it goes when Pages is
    # turned off. tests/check_pages_retry.py checks it.
    "pages-retry.yml",
}


def workflows():
    """Returns the text of each workflow that is not exempt, by name."""
    paths = [p for p in WORKFLOWS.glob("*") if p.suffix in (".yml", ".yaml")]
    return {
        p.name: p.read_text(encoding="utf-8")
        for p in paths
        if p.name not in EXEMPT
    }


def jobs(text):
    """Returns each job's lines by name; raises ValueError if unsure."""
    parts = re.split(r"^jobs:\n", text, flags=re.MULTILINE)
    if len(parts) != 2:
        raise ValueError("expected one plain 'jobs:' line")
    found = {}
    for line in parts[1].splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        if indent == 0:
            break
        if indent <= 2:
            if not re.fullmatch(r"  [\w-]+:", line):
                raise ValueError(f"not a plain job name: {line!r}")
            job = found.setdefault(line.strip(" :"), [])
        else:
            job.append(line)
    if not found:
        raise ValueError("no jobs")
    return found


def values(lines, key):
    """Returns each value of a job's own key, folded onto one line."""
    out, inside = [], False
    for line in lines:
        if re.match(r"    \S", line):
            name, _, value = line.strip().partition(":")
            inside = name.strip("\"'") == key
            if inside:
                out.append(value.strip())
        elif inside:
            out[-1] += " " + line.strip()
    return out


def steps(lines):
    """Returns the text of each of a job's steps."""
    body = "\n".join(lines).split("\n    steps:\n")
    if len(body) != 2:
        raise ValueError("expected one plain 'steps:' line")
    return re.split(r"^      - ", body[1], flags=re.MULTILINE)[1:]


class RoutingTest(unittest.TestCase):
    def setUp(self):
        self.workflows = workflows()

    def each_job(self):
        for name, text in self.workflows.items():
            for job, lines in jobs(text).items():
                yield name, job, lines

    def test_the_workflows_are_here(self):
        self.assertLessEqual(set(TOOLS), set(self.workflows))

    def test_every_job_uses_ci_runner_only_while_private(self):
        for name, job, lines in self.each_job():
            with self.subTest(workflow=name, job=job):
                self.assertEqual(values(lines, "runs-on"), [RUNS_ON])

    def test_no_pull_request_target(self):
        for name, text in self.workflows.items():
            with self.subTest(workflow=name):
                self.assertNotIn("pull_request_target", text)

    def test_tools_are_required_right_after_the_checkout(self):
        for name, job, lines in self.each_job():
            with self.subTest(workflow=name, job=job):
                found = steps(lines)
                self.assertGreaterEqual(len(found), 3)
                self.assertRegex(
                    found[0], r"\Auses: actions/checkout@[0-9a-f]{40}\n"
                )
                # Nothing but a name and a script: no `if`, for one.
                self.assertRegex(
                    found[1],
                    r"\Aname: Require tools\n        run: \|\n"
                    r"(?: {10}.*\n?)+\Z",
                )

    def test_a_missing_tool_fails_and_is_named(self):
        for name, job, lines in self.each_job():
            with self.subTest(workflow=name, job=job):
                script = steps(lines)[1].split("run: |\n")[-1]
                with tempfile.TemporaryDirectory() as empty:
                    result = subprocess.run(  # noqa: S603 -- our own workflow
                        [shutil.which("bash"), "-e", "-c",
                         textwrap.dedent(script)],
                        env={"PATH": empty}, capture_output=True, text=True,
                        check=False,
                    )  # fmt: skip
                self.assertEqual(result.returncode, 1)
                for tool in TOOLS.get(name, ()):
                    self.assertIn(
                        f"::error::{tool} is not installed", result.stdout
                    )

    def test_pip_leaves_no_cache(self):
        for name, text in self.workflows.items():
            for line in re.findall(r".*\bpip install\b.*", text):
                with self.subTest(workflow=name):
                    self.assertIn(" --no-cache-dir ", line)


if __name__ == "__main__":
    unittest.main()
