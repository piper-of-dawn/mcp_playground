import sys
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from git_related_mcp import (
    blame_file as _blame_file,
    compare_branches as _compare_branches,
    get_commit_history as _get_commit_history,
    get_file_diff as _get_file_diff,
    get_repository_overview as _get_repository_overview,
    get_structured_diff as _get_structured_diff,
    list_branches as _list_branches,
)
from string_searchers import (
    find_symbol_definitions as _find_symbol_definitions,
    find_symbol_references as _find_symbol_references,
    get_file_context as _get_file_context,
    inspect_symbol as _inspect_symbol,
    list_files_matching as _list_files_matching,
    search_text as _search_text,
)


mcp = FastMCP("git-diff-explainer")

CompareMode = Literal["merge_base", "direct"]


@mcp.tool()
def get_repository_overview(repo_path: str) -> dict[str, Any]:
    """Return read-only repository identity, branch, remotes, and dirty-state summary."""
    return _get_repository_overview(repo_path)


@mcp.tool()
def list_branches(repo_path: str, include_remote: bool = True) -> dict[str, Any]:
    """List local branches and optionally remote branches for a repository."""
    return _list_branches(repo_path, include_remote)


@mcp.tool()
def get_commit_history(
    repo_path: str,
    ref: str = "HEAD",
    max_count: int = 20,
    include_stats: bool = False,
) -> dict[str, Any]:
    """Return recent commits with author names and optional file-level stats."""
    return _get_commit_history(repo_path, ref, max_count, include_stats)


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
    return _blame_file(repo_path, file_path, ref, start_line, end_line, max_lines)


@mcp.tool()
def compare_branches(
    repo_path: str,
    base_branch: str,
    head_branch: str,
    mode: CompareMode = "merge_base",
    max_commits: int = 50,
    max_files: int = 200,
) -> dict[str, Any]:
    """Compare two refs and return LLM-friendly changed files, commits, authors, and summary text."""
    return _compare_branches(repo_path, base_branch, head_branch, mode, max_commits, max_files)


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
    return _get_structured_diff(
        repo_path,
        base_ref,
        head_ref,
        mode,
        pathspec,
        max_files,
        max_hunks_per_file,
        max_patch_chars_per_file,
    )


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
    return _get_file_diff(repo_path, file_path, base_ref, head_ref, mode, max_chars)


@mcp.tool()
def search_text(
    repo_path: str,
    query: str,
    fixed_string: bool = True,
    case_sensitive: bool = True,
    globs: list[str] | None = None,
    extension_globs: list[str] | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Search repo text with ripgrep and return structured matches."""
    return _search_text(repo_path, query, fixed_string, case_sensitive, globs, extension_globs, max_results)


@mcp.tool()
def find_symbol_definitions(
    repo_path: str,
    symbol_name: str,
    globs: list[str] | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Find likely function, class, type, and method definitions for a symbol name."""
    return _find_symbol_definitions(repo_path, symbol_name, globs, max_results)


@mcp.tool()
def find_symbol_references(
    repo_path: str,
    symbol_name: str,
    globs: list[str] | None = None,
    max_results: int = 100,
) -> dict[str, Any]:
    """Find likely references to a symbol using word-boundary text search."""
    return _find_symbol_references(repo_path, symbol_name, globs, max_results)


@mcp.tool()
def get_file_context(
    repo_path: str,
    file_path: str,
    line_number: int,
    before: int = 20,
    after: int = 40,
    max_chars: int = 20000,
) -> dict[str, Any]:
    """Return numbered source context around a specific file line."""
    return _get_file_context(repo_path, file_path, line_number, before, after, max_chars)


@mcp.tool()
def inspect_symbol(
    repo_path: str,
    symbol_name: str,
    globs: list[str] | None = None,
    context_before: int = 5,
    context_after: int = 80,
    max_definitions: int = 10,
) -> dict[str, Any]:
    """Find symbol definitions and include nearby source context for each likely definition."""
    return _inspect_symbol(repo_path, symbol_name, globs, context_before, context_after, max_definitions)


@mcp.tool()
def list_files_matching(
    repo_path: str,
    query: str,
    fixed_string: bool = True,
    globs: list[str] | None = None,
    extension_globs: list[str] | None = None,
    max_files: int = 100,
) -> dict[str, Any]:
    """Return unique files containing a query, useful before asking for narrower context."""
    return _list_files_matching(repo_path, query, fixed_string, globs, extension_globs, max_files)


if __name__ == "__main__":
    print("[server] git diff explainer MCP server starting", file=sys.stderr)
    mcp.run("stdio")
