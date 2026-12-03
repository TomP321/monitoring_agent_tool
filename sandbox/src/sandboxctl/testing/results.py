"""Execute a fixture job and validate its result."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from enum import Enum

from .jobs import Job
from .remote import Remote, call_tool, close_session, open_session, start_session

TASK_ID = re.compile(r"\bt-\d{8}-\d{6}-[0-9a-f]{4}\b")


FILE_LINE = re.compile(r"^  (\S.*?)  ([\d.]+ (?:bytes|KB|MB|GB))  \S+$")


def test_message(test: Job, *, desktop: bool) -> str:
    """Render the test job prompt."""
    return "\n".join(p for p in (test.text, test.desktop if desktop else test.headless, test.end) if p)


def check_result(test: Job, text: str) -> tuple[str, list[tuple[str, str]], list[str]]:
    """Extract and validate the answer and output files.

    Returns:
        Answer text, (file, size) pairs and problems found.
    """
    import fnmatch

    lines = text.splitlines()
    head = lines[0] if lines else ""
    cut = next(
        (i for i, line in enumerate(lines) if line.startswith(("Files in out/", "No files in out/"))), len(lines)
    )
    answer = "\n".join(lines[1:cut]).strip()
    files = [(m.group(1), m.group(2)) for m in map(FILE_LINE.match, lines[cut:]) if m]
    problems = []
    if " · answer" not in head:
        problems.append(
            "the agent did not answer: " + (head.split(" · ")[-1] if " · " in head else head[:200] or "empty result")
        )
    names = [(re.sub(r"^out/", "", f).lower(), size) for f, size in files]
    for want in test.files:
        pattern, count = want if isinstance(want, tuple) else (want, 1)
        got = [
            n
            for n, size in names
            if size != "0 bytes"
            and (fnmatch.fnmatch(n, pattern.lower()) or fnmatch.fnmatch(n.rsplit("/", 1)[-1], pattern.lower()))
        ]
        if len(got) < count:
            problems.append(f"out/{pattern}: " + ("missing or empty" if count == 1 else f"{len(got)} of {count} files"))
    if not problems and test.check:
        wrong = test.check(answer)
        if wrong:
            problems.append(wrong)
    return answer, files, problems


class ResultStatus(Enum):
    """Result status values."""

    OK = "ok"
    FAILED = "FAILED"


@dataclass
class TestResult:
    """The observed result of a test job."""

    name: str
    status: ResultStatus = ResultStatus.FAILED
    problems: list[str] = field(default_factory=list)
    answer: str = ""
    files: list[tuple[str, str]] = field(default_factory=list)
    session: str | None = None
    task: str | None = None
    minutes: float = 0.0
    head: str = ""

    @property
    def ok(self) -> bool:
        """Return whether the test passed."""
        return self.status is ResultStatus.OK


def run_test(
    remote: Remote, test: Job, agent: str, model: str | None, *, desktop: bool, timeout_s: int, wait_s: int = 300
) -> TestResult:
    """Execute and check a job in an MCP session."""
    res = TestResult(test.name)
    t0, s = time.time(), open_session(remote)
    try:
        start_session(s)
        res.session = s.id
        args: dict[str, object] = {
            "action": "start",
            "agent": agent,
            "message": test_message(test, desktop=desktop),
            "wait_s": wait_s,
            "files_inline": False,
        }
        if model:
            args["model"] = model
        if test.attach:
            args["files"] = test.attach()
        while True:
            text, unused_images, err = call_tool(s, "task", timeout=wait_s + 120, **args)
            if not (err and "wait until one is done" in text and time.time() - t0 < timeout_s):
                break
            time.sleep(20)
        m = TASK_ID.search(text)
        res.task = m.group(0) if m else None
        errors = 0
        while not err and "Still working" in text and res.task:
            if time.time() - t0 > timeout_s:
                res.problems.append(
                    f"still working after {timeout_s / 60:.0f} minutes (it goes on in the sandbox: task {res.task})"
                )
                break
            try:
                text, unused_images, err = call_tool(
                    s, "task", timeout=wait_s + 120, action="result", id=res.task, wait_s=wait_s, files_inline=False
                )
                errors = 0
            except (OSError, ValueError):  # a dropped connection: the task goes on, ask again
                errors += 1
                if errors > 5:
                    raise
                time.sleep(10)
        if err:
            res.problems.append("the sandbox refused the task: " + text.strip()[:300])
        elif not res.problems:
            res.head = text.splitlines()[0] if text else ""
            res.answer, res.files, res.problems = check_result(test, text)
    except Exception as e:
        res.problems.append(f"{type(e).__name__}: {e}")
    close_session(s)
    res.minutes = (time.time() - t0) / 60
    res.status = ResultStatus.FAILED if res.problems else ResultStatus.OK
    return res
