"""Report the state of every Git worktree attached to a repository."""

import argparse
import json
import os
import subprocess
import sys
from dataclasses import asdict, dataclass


@dataclass
class Status:
    staged: int = 0
    unstaged: int = 0
    untracked: int = 0
    conflicted: int = 0
    upstream: str | None = None
    ahead: int | None = None
    behind: int | None = None


@dataclass
class Worktree:
    path: str
    head: str | None
    branch: str | None
    bare: bool
    detached: bool
    lock_reason: str | None
    prune_reason: str | None
    status: Status | None = None
    error: str | None = None


class GitError(RuntimeError):
    pass


def run_git(path: str, *args: str) -> bytes:
    env = os.environ.copy()
    # Git hooks can set these variables for the invoking checkout.
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE"):
        env.pop(name, None)
    env["GIT_NO_LAZY_FETCH"] = "1"

    try:
        result = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", path, *args],
            env=env,
            capture_output=True,
            check=True,
        )
    except FileNotFoundError as error:
        raise GitError("Git was not found on PATH.") from error
    except subprocess.CalledProcessError as error:
        detail = os.fsdecode(error.stderr).strip()
        raise GitError(detail or f"git {args[0]} exited with code {error.returncode}") from error

    return result.stdout


def parse_worktrees(output: bytes) -> list[Worktree]:
    worktrees = []
    for record in output.split(b"\0\0"):
        if not record:
            continue
        fields = {}
        for line in record.split(b"\0"):
            label, _, value = line.partition(b" ")
            fields[label] = os.fsdecode(value)

        head = fields.get(b"HEAD", "")
        branch = fields.get(b"branch", "")
        worktrees.append(
            Worktree(
                path=fields[b"worktree"],
                head=head if head.strip("0") else None,
                branch=branch.removeprefix("refs/heads/") or None,
                bare=b"bare" in fields,
                detached=b"detached" in fields,
                lock_reason=fields.get(b"locked"),
                prune_reason=fields.get(b"prunable"),
            )
        )
    return worktrees


def update_status(worktree: Worktree, output: bytes) -> None:
    status = Status()
    headers = {}
    records = iter(output.split(b"\0"))
    for record in records:
        kind, _, data = record.partition(b" ")
        if kind == b"#":
            key, _, value = data.partition(b" ")
            headers[key] = value
        elif kind in (b"1", b"2"):
            status.staged += data[:1] != b"."
            status.unstaged += data[1:2] != b"."
            if kind == b"2":
                # The next NUL-delimited entry is the original path of a rename.
                next(records, b"")
        elif kind == b"u":
            status.conflicted += 1
        elif kind == b"?":
            status.untracked += 1

    oid = headers.get(b"branch.oid")
    if oid is not None:
        worktree.head = None if oid == b"(initial)" else os.fsdecode(oid)
    branch = headers.get(b"branch.head")
    if branch is not None:
        worktree.detached = branch == b"(detached)" and worktree.branch != "(detached)"
        worktree.branch = None if worktree.detached else os.fsdecode(branch)
    upstream = headers.get(b"branch.upstream")
    if upstream is not None:
        status.upstream = os.fsdecode(upstream)
    divergence = headers.get(b"branch.ab")
    if divergence is not None:
        ahead, behind = divergence.split()
        status.ahead = int(ahead[1:])
        status.behind = int(behind[1:])
    worktree.status = status


def collect_worktrees(repo: str) -> list[Worktree]:
    worktrees = parse_worktrees(run_git(repo, "worktree", "list", "--porcelain", "-z"))
    for worktree in worktrees:
        if worktree.bare or worktree.prune_reason is not None:
            continue
        try:
            output = run_git(
                worktree.path,
                "status",
                "--porcelain=v2",
                "--branch",
                "--ahead-behind",
                "--untracked-files=all",
                "-z",
            )
        except GitError as error:
            worktree.error = str(error)
        else:
            update_status(worktree, output)
    return worktrees


def code_span(value: str) -> str:
    escaped = "".join(
        character if character.isprintable() else ascii(character)[1:-1]
        for character in value
    )
    fence = "`"
    while fence in escaped:
        fence += "`"
    return f"{fence} {escaped} {fence}"


def format_markdown(worktrees: list[Worktree]) -> str:
    lines = ["# Worktree brief", ""]
    for worktree in worktrees:
        if worktree.bare:
            label = "bare repository"
        elif worktree.detached:
            label = f"detached HEAD {code_span((worktree.head or 'unknown')[:10])}"
        else:
            label = code_span(worktree.branch or "unknown branch")
            if worktree.head is None:
                label += " (unborn)"

        details = []
        if worktree.status is not None:
            status = worktree.status
            counts = (
                (status.staged, "staged"),
                (status.unstaged, "unstaged"),
                (status.untracked, "untracked"),
                (status.conflicted, "conflicted"),
            )
            changes = [f"{count} {kind}" for count, kind in counts if count]
            details.append(", ".join(changes) if changes else "clean")
            if status.upstream is not None:
                tracking = f"tracks {code_span(status.upstream)}"
                if status.ahead is not None:
                    tracking += f" (+{status.ahead}/-{status.behind})"
                details.append(tracking)
            elif worktree.branch is not None:
                details.append("no upstream")
        if worktree.lock_reason is not None:
            reason = f" {code_span(worktree.lock_reason)}" if worktree.lock_reason else ""
            details.append(f"locked{reason}")
        if worktree.prune_reason is not None:
            reason = f" {code_span(worktree.prune_reason)}" if worktree.prune_reason else ""
            details.append(f"prunable{reason}")
        if worktree.error:
            details.append(f"status unavailable {code_span(worktree.error)}")

        suffix = " · " + " · ".join(details) if details else ""
        lines.extend((f"- {label}{suffix}", f"  - {code_span(worktree.path)}"))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".", metavar="PATH", help="path inside the repository")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args(argv)

    try:
        worktrees = collect_worktrees(args.repo)
    except GitError as error:
        print(f"worktree-brief: {error}", file=sys.stderr)
        return 2

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    if args.format == "json":
        print(json.dumps({"worktrees": [asdict(worktree) for worktree in worktrees]}, indent=2))
    else:
        print(format_markdown(worktrees))
    return int(any(worktree.error for worktree in worktrees))


if __name__ == "__main__":
    sys.exit(main())
