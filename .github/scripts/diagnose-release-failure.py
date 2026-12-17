"""Summarize release-related HTTP failures without changing the source run."""

import json
import os
import re
from collections.abc import Iterable
from html import escape
from http.client import HTTPException
from typing import NamedTuple, TypedDict
from urllib.request import Request, urlopen


class Step(TypedDict):
    name: str
    number: int
    conclusion: str
    started_at: str | None
    completed_at: str | None


class Job(TypedDict):
    name: str
    id: int
    conclusion: str
    steps: list[Step]


class Finding(NamedTuple):
    status: str
    operation: str
    location: str


RELEASE_ASSET = r"github\.com/[^/\s]+/[^/\s]+/releases/(?:latest/)?download/[^\s?:]+"
BUILD_FAILURE = re.compile(
    r" - ERROR - Failed [^:]+: Failed to download (?:resource )?(?:https?://)?"
    rf"(?P<asset>{RELEASE_ASSET})(?:\?\S*?)?: (?:HTTP )?(?P<status>403|504)\b"
    r"(?: from (?P<host>[a-zA-Z0-9.-]+))?"
)
ARTIFACT_STATUS = re.compile(
    r"(?:\bHTTP(?: (?:error|response|status(?: code)?))?|\bstatus(?: code)?)[: ]+(403|504)\b",
    re.I,
)
MAKESELF_LOOKUP = "api.github.com/repos/megastep/makeself/releases/latest"
MAKESELF_DOWNLOAD = (
    "Downloading from: https://github.com/megastep/makeself/releases/download/"
)
MAKESELF_STATUS = re.compile(
    r"^curl: \(22\) The requested URL returned error: (403|504)$"
)
JUST_STATUS = re.compile(r"^##\[error\]Unexpected HTTP response: (403|504)$")
ANSI_COLOR = re.compile(r"\x1b\[[0-9;]*m")
DOWNLOAD_STEPS = {"Setup makeself", "Setup just", "Build", "Download release artifact"}
STATUS_LABELS = {"403": "access denied", "504": "gateway timeout"}


def github_get(path: str):
    url = f"{os.environ['GITHUB_API_URL']}{path}"
    if not url.startswith("https://"):
        raise ValueError("The GitHub API URL must use HTTPS")
    request = Request(url, headers={"Accept": "application/vnd.github+json"})  # noqa: S310 - checked above.
    # Log downloads redirect to signed storage URLs that do not need the Actions token.
    request.add_unredirected_header("Authorization", f"Bearer {os.environ['GH_TOKEN']}")
    return urlopen(request, timeout=30)  # noqa: S310 - HTTPS GitHub API URL from the runner.


def attempt_jobs(repository_api: str, run_id: int, attempt: int) -> list[Job]:
    path = f"{repository_api}/actions/runs/{run_id}/attempts/{attempt}/jobs"
    jobs = []
    page = 1
    while True:
        with github_get(f"{path}?per_page=100&page={page}") as response:
            batch = json.load(response)["jobs"]
        jobs.extend(batch)
        if len(batch) < 100:
            return jobs
        page += 1


def classify_download(step: str, line: str, makeself_location: str) -> Finding | None:
    if step == "Build" and (match := BUILD_FAILURE.search(line)):
        location = match["asset"]
        if match["host"] and match["host"] != "github.com":
            location += f" via {match['host']}"
        return Finding(match["status"], "GitHub release asset download", location)
    if (
        step == "Setup makeself"
        and makeself_location
        and (match := MAKESELF_STATUS.fullmatch(line))
    ):
        operation = (
            "Makeself release lookup"
            if makeself_location == MAKESELF_LOOKUP
            else "Makeself release download"
        )
        return Finding(match[1], operation, makeself_location)
    if step == "Setup just" and (match := JUST_STATUS.fullmatch(line)):
        return Finding(match[1], "just release setup", "casey/just")
    if step == "Download release artifact" and line.startswith("##[error]"):
        if match := ARTIFACT_STATUS.search(line):
            return Finding(
                match[1], "Actions release artifact download", "release-artifact"
            )
    return None


def inspect_log(lines: Iterable[bytes], steps: list[Step]) -> dict[int, set[Finding]]:
    findings: dict[int, set[Finding]] = {step["number"]: set() for step in steps}
    makeself_location = ""
    for raw_line in lines:
        line = raw_line.decode("utf-8", errors="replace")
        timestamp, _, message = line.partition(" ")
        # The jobs API reports whole seconds; job log timestamps also include fractional seconds.
        second = timestamp[:19]
        message = ANSI_COLOR.sub("", message).strip()
        for step in steps:
            start, end = step["started_at"], step["completed_at"]
            if not start or not end or not start[:19] <= second <= end[:19]:
                continue
            name = step["name"]
            if name == "Setup makeself":
                if message == "Fetching latest makeself version...":
                    makeself_location = MAKESELF_LOOKUP
                elif message.startswith(MAKESELF_DOWNLOAD):
                    url = message.removeprefix("Downloading from: https://")
                    makeself_location = url.partition("?")[0]
            if finding := classify_download(name, message, makeself_location):
                findings[step["number"]].add(finding)
    return findings


def test_matrix_summary(jobs: list[Job]) -> str:
    test_jobs = [
        job for job in jobs if job["name"] == "Test" or job["name"].startswith("Test (")
    ]
    if not test_jobs:
        return "No test matrix jobs were reported."

    passed = step_failed = did_not_run = unknown = 0
    for job in test_jobs:
        test_step = next(
            (step for step in job["steps"] if step["name"] == "Run tests"), None
        )
        result = test_step["conclusion"] if test_step else None
        if result == "success":
            passed += 1
        elif result == "failure":
            step_failed += 1
        elif result == "skipped" or (
            result is None and job["conclusion"] in {"skipped", "failure"}
        ):
            did_not_run += 1
        else:
            unknown += 1
    summary = f"{passed} passed, {step_failed} failed at `Run tests`, {did_not_run} did not reach `Run tests`"
    if unknown:
        summary += f", {unknown} with no conclusive result"
    return summary + "."


def markdown_text(value: str) -> str:
    text = escape(" ".join(value.splitlines()))
    return text.replace("[", "&#91;").replace("]", "&#93;")


def summarize(
    repository_api: str, run_url: str, run_id: int, attempt: int
) -> tuple[str, bool]:
    lines = [
        "## Release CI failure diagnosis",
        "",
        f"[Source run, attempt {attempt}]({run_url}/attempts/{attempt})",
        "",
    ]
    try:
        jobs = attempt_jobs(repository_api, run_id, attempt)
    except (HTTPException, OSError, ValueError):
        lines.append(
            "Cause undetermined: the source attempt's job list could not be read."
        )
        return "\n".join(lines), False

    lines.extend([f"**Test matrix:** {test_matrix_summary(jobs)}", ""])
    matched = False
    failed_jobs = [job for job in jobs if job["conclusion"] == "failure"]
    for job in failed_jobs:
        failed_steps = [
            step for step in job["steps"] if step["conclusion"] == "failure"
        ]
        download_steps = [
            step for step in failed_steps if step["name"] in DOWNLOAD_STEPS
        ]
        job_url = f"{run_url}/job/{job['id']}"
        lines.append(f"### {markdown_text(job['name'])} ([job log]({job_url}))")
        findings = {}
        logs_available = True
        if download_steps:
            try:
                log_path = f"{repository_api}/actions/jobs/{job['id']}/logs"
                with github_get(log_path) as response:
                    findings = inspect_log(response, download_steps)
            except (HTTPException, OSError, ValueError):
                logs_available = False

        if not failed_steps:
            lines.append("- Cause undetermined: no failed step was reported.")
        for step in failed_steps:
            step_url = f"{job_url}#step:{step['number']}:1"
            step_label = f"[{markdown_text(step['name'])}]({step_url})"
            step_findings = findings.get(step["number"])
            if step_findings:
                matched = True
                for finding in sorted(step_findings):
                    status = f"HTTP {finding.status} ({STATUS_LABELS[finding.status]})"
                    location = markdown_text(finding.location)
                    lines.append(
                        f"- {step_label}: log reports **{status}** during {finding.operation} "
                        f"(<code>{location}</code>)."
                    )
            elif step["name"] in DOWNLOAD_STEPS and not logs_available:
                lines.append(
                    f"- {step_label}: cause undetermined; job log unavailable."
                )
            else:
                lines.append(
                    f"- {step_label}: failed; no matching release-related HTTP 403 or 504 identified."
                )
        lines.append("")
    if not failed_jobs:
        lines.append(
            "Cause undetermined: no failed jobs were reported for this attempt."
        )
    return "\n".join(lines), matched


def main() -> None:
    repository = os.environ["GITHUB_REPOSITORY"]
    run_id = int(os.environ["RELEASE_RUN_ID"])
    attempt = int(os.environ["RELEASE_RUN_ATTEMPT"])
    run_url = f"{os.environ['GITHUB_SERVER_URL']}/{repository}/actions/runs/{run_id}"
    report, matched = summarize(f"/repos/{repository}", run_url, run_id, attempt)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as summary:
        print(report, file=summary)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print(f"http_failure_reported={str(matched).lower()}", file=output)


if __name__ == "__main__":
    main()
