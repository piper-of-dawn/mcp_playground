from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from git import InvalidGitRepositoryError, Repo
from git.exc import BadName, GitCommandError, NoSuchPathError
from mcp.server.fastmcp import FastMCP


mcp = FastMCP("git-related")

CompareMode = Literal["merge_base", "direct"]


def _repo(repo_path: str) -> Repo:
    path = Path(repo_path).expanduser().resolve()
    try:
        return Repo(path, search_parent_directories=True)
    except (InvalidGitRepositoryError, NoSuchPathError) as exc:
        raise ValueError(f"{path} is not a readable Git repository") from exc


def _commit_ref(repo: Repo, ref: str):
    try:
        return repo.commit(ref)
    except (BadName, ValueError) as exc:
        raise ValueError(f"Unknown Git ref: {ref}") from exc


def _head_sha(repo: Repo) -> str | None:
    try:
        return repo.head.commit.hexsha
    except ValueError:
        return None


def _active_branch_name(repo: Repo) -> str | None:
    try:
        return None if repo.head.is_detached else repo.active_branch.name
    except (TypeError, ValueError):
        return None


def _comparison_base(repo: Repo, base_ref: str, head_ref: str, mode: CompareMode) -> str:
    _commit_ref(repo, base_ref)
    _commit_ref(repo, head_ref)
    if mode == "direct":
        return base_ref
    if mode != "merge_base":
        raise ValueError("mode must be 'merge_base' or 'direct'")
    merge_bases = repo.merge_base(base_ref, head_ref)
    if not merge_bases:
        raise ValueError(f"No merge base found for {base_ref} and {head_ref}")
    return merge_bases[0].hexsha


def _bounded_text(value: str, limit: int) -> str:
    if len(value) <= limit:
        return value
    return value[:limit] + f"\n...[truncated {len(value) - limit} chars]"


def _status_name(change_type: str | None) -> str:
    return {
        "A": "added",
        "D": "deleted",
        "M": "modified",
        "R": "renamed",
        "C": "copied",
        "T": "type_changed",
        "U": "unmerged",
    }.get(change_type or "", "changed")


def _numstat(repo: Repo, start_ref: str, end_ref: str) -> dict[str, dict[str, int | None]]:
    stats: dict[str, dict[str, int | None]] = {}
    output = repo.git.diff("--numstat", start_ref, end_ref)
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        added, deleted, path = parts[0], parts[1], parts[-1]
        stats[path] = {
            "additions": None if added == "-" else int(added),
            "deletions": None if deleted == "-" else int(deleted),
        }
    return stats


def _diff_entries(repo: Repo, start_ref: str, end_ref: str) -> list[dict[str, Any]]:
    diff_index = _commit_ref(repo, start_ref).diff(_commit_ref(repo, end_ref), create_patch=False)
    stats = _numstat(repo, start_ref, end_ref)
    entries: list[dict[str, Any]] = []
    for item in diff_index:
        path = item.b_path or item.a_path or ""
        old_path = item.a_path if item.renamed_file else None
        path_stats = stats.get(path, stats.get(item.a_path or "", {}))
        entries.append(
            {
                "path": path,
                "old_path": old_path,
                "change_type": _status_name(item.change_type),
                "raw_change_type": item.change_type,
                "additions": path_stats.get("additions"),
                "deletions": path_stats.get("deletions"),
                "is_binary": bool(item.diff and b"\0" in item.diff),
            }
        )
    return entries


def _parse_patch(patch: str, max_hunks_per_file: int, max_patch_chars_per_file: int) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    current_hunk: dict[str, Any] | None = None
    skipping_hunks = False
    patch_chars = 0

    for line in patch.splitlines():
        if line.startswith("diff --git "):
            current = {"header": line, "metadata": [], "hunks": []}
            current_hunk = None
            skipping_hunks = False
            patch_chars = 0
            files.append(current)
            continue

        if current is None:
            continue

        if line.startswith("@@"):
            if len(current["hunks"]) >= max_hunks_per_file:
                current_hunk = None
                skipping_hunks = True
                current["hunks_truncated"] = True
                continue
            current_hunk = {"header": line, "lines": []}
            current["hunks"].append(current_hunk)
            continue

        if skipping_hunks:
            continue

        if current_hunk is None:
            current["metadata"].append(line)
            continue

        patch_chars += len(line) + 1
        if patch_chars <= max_patch_chars_per_file:
            current_hunk["lines"].append(line)
        else:
            current_hunk["truncated"] = True

    return files


def _casual_change_summary(files: list[dict[str, Any]], commits: list[dict[str, Any]]) -> str:
    if not files and not commits:
        return "No branch changes found."

    counts = Counter(file["change_type"] for file in files)
    file_bits = []
    for label in ("added", "modified", "deleted", "renamed", "type_changed"):
        if counts[label]:
            file_bits.append(f"{counts[label]} {label}")
    file_text = ", ".join(file_bits) if file_bits else f"{len(files)} changed"

    authors = Counter(commit["author_name"] for commit in commits)
    top_authors = ", ".join(name for name, _count in authors.most_common(3))
    author_text = f" Main contributors: {top_authors}." if top_authors else ""
    return f"This branch has {len(commits)} new commits and {file_text} files.{author_text}"


@mcp.tool()
def get_repository_overview(repo_path: str) -> dict[str, Any]:
    """Return read-only repository identity, branch, remotes, and dirty-state summary."""
    repo = _repo(repo_path)
    result = {
        "repo_path": str(Path(repo.working_tree_dir or repo_path).resolve()),
        "git_dir": str(Path(repo.git_dir).resolve()),
        "active_branch": _active_branch_name(repo),
        "head": _head_sha(repo),
        "has_commits": _head_sha(repo) is not None,
        "is_dirty": repo.is_dirty(untracked_files=True),
        "untracked_files_count": len(repo.untracked_files),
        "remotes": [{"name": remote.name, "urls": list(remote.urls)} for remote in repo.remotes],
    }
    print(f"[git-related] get_repository_overview -> {result['repo_path']}", file=sys.stderr)
    return result


@mcp.tool()
def list_branches(repo_path: str, include_remote: bool = True) -> dict[str, Any]:
    """List local branches and optionally remote branches for a repository."""
    repo = _repo(repo_path)
    local = [head.name for head in repo.heads]
    remote = [ref.name for ref in repo.remote().refs] if include_remote and repo.remotes else []
    result = {
        "repo_path": str(Path(repo.working_tree_dir or repo_path).resolve()),
        "active_branch": _active_branch_name(repo),
        "local_branches": local,
        "remote_branches": remote,
    }
    print(f"[git-related] list_branches -> local={len(local)} remote={len(remote)}", file=sys.stderr)
    return result


@mcp.tool()
def get_commit_history(
    repo_path: str,
    ref: str = "HEAD",
    max_count: int = 20,
    include_stats: bool = False,
) -> dict[str, Any]:
    """Return recent commits with author names and optional file-level stats."""
    repo = _repo(repo_path)
    max_count = max(1, min(max_count, 100))
    commits = []
    for commit in repo.iter_commits(ref, max_count=max_count):
        item: dict[str, Any] = {
            "sha": commit.hexsha,
            "short_sha": commit.hexsha[:7],
            "summary": commit.summary,
            "message": commit.message.strip(),
            "author_name": commit.author.name,
            "author_email": commit.author.email,
            "authored_datetime": commit.authored_datetime.isoformat(),
            "committer_name": commit.committer.name,
            "committer_email": commit.committer.email,
            "committed_datetime": commit.committed_datetime.isoformat(),
            "parents": [parent.hexsha for parent in commit.parents],
        }
        if include_stats:
            item["stats"] = commit.stats.total
            item["file_stats"] = commit.stats.files
        commits.append(item)
    print(f"[git-related] get_commit_history -> {len(commits)} commits", file=sys.stderr)
    return {"repo_path": str(Path(repo.working_tree_dir or repo_path).resolve()), "ref": ref, "commits": commits}


@mcp.tool()
def blame_file(
    repo_path: str,
    file_path: str,
    ref: str = "HEAD",
    start_line: int = 1,
    end_line: int | None = None,
    max_lines: int = 200,
) -> dict[str, Any]:
    """Return Git blame details for a file range, including people names and commit summaries."""
    repo = _repo(repo_path)
    start_line = max(1, start_line)
    max_lines = max(1, min(max_lines, 500))
    line_args = [f"-L{start_line},{end_line or start_line + max_lines - 1}"]
    try:
        groups = repo.blame(ref, file_path, rev_opts=line_args)
    except GitCommandError as exc:
        raise ValueError(exc.stderr or str(exc)) from exc

    lines = []
    line_number = start_line
    for commit, blamed_lines in groups:
        for text in blamed_lines:
            if len(lines) >= max_lines:
                break
            lines.append(
                {
                    "line": line_number,
                    "text": text,
                    "sha": commit.hexsha,
                    "short_sha": commit.hexsha[:7],
                    "summary": commit.summary,
                    "author_name": commit.author.name,
                    "author_email": commit.author.email,
                    "authored_datetime": commit.authored_datetime.isoformat(),
                }
            )
            line_number += 1
    print(f"[git-related] blame_file -> {file_path} lines={len(lines)}", file=sys.stderr)
    return {"repo_path": str(Path(repo.working_tree_dir or repo_path).resolve()), "file_path": file_path, "ref": ref, "lines": lines}


@mcp.tool()
def compare_branches(
    repo_path: str,
    base_branch: str,
    head_branch: str,
    mode: CompareMode = "merge_base",
    max_commits: int = 50,
    max_files: int = 200,
) -> dict[str, Any]:
    """Compare two branches and return LLM-friendly changed files, commits, authors, and summary text."""
    repo = _repo(repo_path)
    start_ref = _comparison_base(repo, base_branch, head_branch, mode)
    max_commits = max(1, min(max_commits, 200))
    max_files = max(1, min(max_files, 1000))
    commits = []
    for commit in repo.iter_commits(f"{start_ref}..{head_branch}", max_count=max_commits):
        commits.append(
            {
                "sha": commit.hexsha,
                "short_sha": commit.hexsha[:7],
                "summary": commit.summary,
                "author_name": commit.author.name,
                "author_email": commit.author.email,
                "authored_datetime": commit.authored_datetime.isoformat(),
            }
        )
    files = _diff_entries(repo, start_ref, head_branch)[:max_files]
    result = {
        "repo_path": str(Path(repo.working_tree_dir or repo_path).resolve()),
        "base_branch": base_branch,
        "head_branch": head_branch,
        "mode": mode,
        "comparison_start": start_ref,
        "comparison_end": _commit_ref(repo, head_branch).hexsha,
        "casual_summary": _casual_change_summary(files, commits),
        "commit_count_returned": len(commits),
        "changed_file_count_returned": len(files),
        "commits": commits,
        "changed_files": files,
    }
    print(f"[git-related] compare_branches -> files={len(files)} commits={len(commits)}", file=sys.stderr)
    return result


@mcp.tool()
def get_structured_diff(
    repo_path: str,
    base_ref: str,
    head_ref: str,
    mode: CompareMode = "merge_base",
    pathspec: str | None = None,
    max_files: int = 50,
    max_hunks_per_file: int = 20,
    max_patch_chars_per_file: int = 12000,
) -> dict[str, Any]:
    """Return a structured patch between refs, split by file and hunk for LLM/tool consumption."""
    repo = _repo(repo_path)
    start_ref = _comparison_base(repo, base_ref, head_ref, mode)
    args = ["--find-renames", "--find-copies", "--unified=3", start_ref, head_ref]
    if pathspec:
        args.extend(["--", pathspec])
    patch = repo.git.diff(*args)
    files = _parse_patch(
        patch,
        max_hunks_per_file=max(1, min(max_hunks_per_file, 100)),
        max_patch_chars_per_file=max(1000, min(max_patch_chars_per_file, 100000)),
    )[: max(1, min(max_files, 200))]
    result = {
        "repo_path": str(Path(repo.working_tree_dir or repo_path).resolve()),
        "base_ref": base_ref,
        "head_ref": head_ref,
        "mode": mode,
        "comparison_start": start_ref,
        "comparison_end": _commit_ref(repo, head_ref).hexsha,
        "pathspec": pathspec,
        "file_count_returned": len(files),
        "files": files,
    }
    print(f"[git-related] get_structured_diff -> files={len(files)}", file=sys.stderr)
    return result


@mcp.tool()
def get_file_diff(
    repo_path: str,
    file_path: str,
    base_ref: str,
    head_ref: str,
    mode: CompareMode = "merge_base",
    max_chars: int = 30000,
) -> dict[str, Any]:
    """Return a bounded unified diff for one file between two refs."""
    repo = _repo(repo_path)
    start_ref = _comparison_base(repo, base_ref, head_ref, mode)
    patch = repo.git.diff("--find-renames", "--unified=5", start_ref, head_ref, "--", file_path)
    result = {
        "repo_path": str(Path(repo.working_tree_dir or repo_path).resolve()),
        "file_path": file_path,
        "base_ref": base_ref,
        "head_ref": head_ref,
        "mode": mode,
        "comparison_start": start_ref,
        "comparison_end": _commit_ref(repo, head_ref).hexsha,
        "diff": _bounded_text(patch, max(1000, min(max_chars, 200000))),
    }
    print(f"[git-related] get_file_diff -> {file_path}", file=sys.stderr)
    return result


if __name__ == "__main__":
    mcp.run("stdio")
