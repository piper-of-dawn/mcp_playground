import ast
import re
import shutil
import subprocess
import sys
from collections import deque
from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from cli_tools import execute_cli_tool as _execute_cli_tool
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

_NOISE_NODE_PARTS = {
    "<builtin>",
    "__builtins__",
    "builtins",
    "typing",
    "collections",
    "dataclasses",
    "pathlib",
    "os",
    "sys",
    "re",
    "json",
}


def _repo_path(repo_path: str) -> Path:
    path = Path(repo_path).expanduser().resolve()
    if not path.is_dir():
        raise ValueError(f"repo_path must be an existing directory: {path}")
    return path


def _python_files(repo: Path) -> list[Path]:
    return sorted(
        path
        for path in repo.rglob("*.py")
        if ".git" not in path.parts and "__pycache__" not in path.parts
    )


def _module_name(repo: Path, file_path: Path) -> str:
    relative = file_path.relative_to(repo).with_suffix("")
    parts = [part for part in relative.parts if part != "__init__"]
    return ".".join(parts)


def _symbol_name(repo: Path, file_path: Path, parents: list[str], name: str) -> str:
    module = _module_name(repo, file_path)
    suffix = ".".join([*parents, name])
    return f"{module}.{suffix}" if module else suffix


def _repo_symbols(repo: Path) -> set[str]:
    symbols: set[str] = set()
    for file_path in _python_files(repo):
        try:
            tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue

        def visit(node: ast.AST, parents: list[str]) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.ClassDef):
                    symbols.add(_symbol_name(repo, file_path, parents, child.name))
                    visit(child, [*parents, child.name])
                elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.add(_symbol_name(repo, file_path, parents, child.name))
                    visit(child, [*parents, child.name])

        visit(tree, [])
    return symbols


def _clean_node_name(name: Any) -> str:
    text = str(name).strip().strip('"')
    text = text.replace("\\n", "\n")
    if text.startswith("\\N"):
        text = text[2:]
    return text.strip()


def _is_noise_symbol(name: str, repo_symbols: set[str]) -> bool:
    if not name or name in {"node", "graph", "edge"}:
        return True
    lowered = name.lower()
    if any(part == lowered or lowered.startswith(f"{part}.") for part in _NOISE_NODE_PARTS):
        return True
    if name in repo_symbols:
        return False
    return "." not in name


def _run_pyan(repo: Path, files: list[Path]) -> tuple[bool, str]:
    pyan = shutil.which("pyan3")
    if not pyan:
        return False, "pyan3 is unavailable; install with `pip install pyan3 networkx pydot`."
    relative_files = [str(path.relative_to(repo)) for path in files]
    completed = subprocess.run(
        [pyan, *relative_files, "--dot"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    if completed.returncode != 0:
        return False, completed.stderr.strip() or completed.stdout.strip() or "pyan3 failed."
    return True, completed.stdout


def _caller_chains(reverse_graph: Any, symbol: str, max_depth: int) -> list[list[str]]:
    chains: list[list[str]] = []
    queue = deque([(symbol, [symbol])])
    while queue:
        current, chain = queue.popleft()
        callers = sorted(reverse_graph.successors(current))
        if len(chain) > max_depth or not callers:
            chains.append(chain)
            continue
        for caller in callers:
            if caller in chain:
                continue
            queue.append((caller, [*chain, caller]))
    return chains


def _dot_symbol_name(node: Any) -> str:
    tooltip = node.get_attributes().get("tooltip", "")
    if tooltip:
        return _clean_node_name(tooltip).splitlines()[0]
    return _clean_node_name(node.get_name())


def _dot_node_map(graph: Any) -> dict[str, str]:
    mapping: dict[str, str] = {}

    def collect(current: Any) -> None:
        for node in current.get_nodes():
            raw_name = _clean_node_name(node.get_name())
            if raw_name in {"node", "graph", "edge"}:
                continue
            mapping[raw_name] = _dot_symbol_name(node)
        for subgraph in current.get_subgraphs():
            collect(subgraph)

    collect(graph)
    return mapping


def _dot_call_edges(graph: Any, node_map: dict[str, str]) -> list[tuple[str, str]]:
    edges: list[tuple[str, str]] = []

    def collect(current: Any) -> None:
        for edge in current.get_edges():
            if _clean_node_name(edge.get_attributes().get("style", "")) == "dashed":
                continue
            caller = node_map.get(_clean_node_name(edge.get_source()), _clean_node_name(edge.get_source()))
            callee = node_map.get(_clean_node_name(edge.get_destination()), _clean_node_name(edge.get_destination()))
            edges.append((caller, callee))
        for subgraph in current.get_subgraphs():
            collect(subgraph)

    collect(graph)
    return edges


def _changed_line_ranges(diff_text: str) -> dict[str, list[tuple[int, int]]]:
    ranges: dict[str, list[tuple[int, int]]] = {}
    current_file: str | None = None
    hunk_pattern = re.compile(r"@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
    for line in diff_text.splitlines():
        if line.startswith("+++ b/") and line.endswith(".py"):
            current_file = line.removeprefix("+++ b/")
            ranges.setdefault(current_file, [])
            continue
        match = hunk_pattern.search(line)
        if current_file and match:
            start = int(match.group(1))
            count = int(match.group(2) or "1")
            end = start if count == 0 else start + count - 1
            ranges[current_file].append((start, end))
    return ranges


def _intersects(symbol_start: int, symbol_end: int, ranges: list[tuple[int, int]]) -> bool:
    return any(symbol_start <= end and symbol_end >= start for start, end in ranges)


def _changed_symbols_for_file(repo: Path, relative_file: str, ranges: list[tuple[int, int]]) -> list[str]:
    file_path = repo / relative_file
    if not file_path.is_file():
        return []
    try:
        tree = ast.parse(file_path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return []

    changed: list[tuple[int, str]] = []

    def visit(node: ast.AST, parents: list[str]) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                end = getattr(child, "end_lineno", child.lineno)
                if _intersects(child.lineno, end, ranges):
                    changed.append((child.lineno, _symbol_name(repo, file_path, parents, child.name)))
                visit(child, [*parents, child.name])
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = getattr(child, "end_lineno", child.lineno)
                if _intersects(child.lineno, end, ranges):
                    changed.append((child.lineno, _symbol_name(repo, file_path, parents, child.name)))
                visit(child, [*parents, child.name])

    visit(tree, [])
    return [name for _line, name in sorted(changed)]


@mcp.tool()
def get_repository_overview(repo_path: str) -> dict[str, Any]:
    """Use repo_path to read repository identity, HEAD, active branch, remotes, and dirty status."""
    return _get_repository_overview(repo_path)


@mcp.tool()
def list_branches(repo_path: str, include_remote: bool = True) -> dict[str, Any]:
    """Use repo_path to list local branches and optionally remote branches."""
    return _list_branches(repo_path, include_remote)


@mcp.tool()
def get_commit_history(
    repo_path: str,
    ref: str = "HEAD",
    max_count: int = 20,
    include_stats: bool = False,
) -> dict[str, Any]:
    """Use repo_path and ref to list recent commits, authors, dates, messages, and optional stats."""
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
    """Use repo_path, file_path, and ref to blame a line range with commit and author details."""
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
    """Use repo_path, base_branch, and head_branch to summarize changed commits, authors, and files."""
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
    """Use repo_path, base_ref, and head_ref to return per-file patch hunks for code-level analysis."""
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
    """Use repo_path, file_path, base_ref, and head_ref to return one bounded unified file diff."""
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
    """Use repo_path and query to search text with ripgrep and return line-level matches."""
    return _search_text(repo_path, query, fixed_string, case_sensitive, globs, extension_globs, max_results)


@mcp.tool()
def find_symbol_definitions(
    repo_path: str,
    symbol_name: str,
    globs: list[str] | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Use repo_path and symbol_name to find likely function, class, type, or method definitions."""
    return _find_symbol_definitions(repo_path, symbol_name, globs, max_results)


@mcp.tool()
def find_symbol_references(
    repo_path: str,
    symbol_name: str,
    globs: list[str] | None = None,
    max_results: int = 100,
) -> dict[str, Any]:
    """Use repo_path and symbol_name to find likely references with word-boundary text search."""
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
    """Use repo_path, file_path, and line_number to return numbered source context around a line."""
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
    """Use repo_path and symbol_name to find definitions and include nearby source context."""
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
    """Use repo_path and query to return unique files containing a text match."""
    return _list_files_matching(repo_path, query, fixed_string, globs, extension_globs, max_files)


@mcp.tool()
def execute_cli_tool(
    repo_path: str,
    tool_name: str,
    args: list[str],
    stdin: str | None = None,
    timeout_seconds: int = 15,
    max_output_chars: int = 20000,
) -> dict[str, Any]:
    """Use repo_path, tool_name, and args to run one allowlisted CLI command with subprocess."""
    return _execute_cli_tool(repo_path, tool_name, args, stdin, timeout_seconds, max_output_chars)


@mcp.tool()
def get_static_caller_chains(
    repo_path: str,
    max_depth: int = 4,
    target_symbols: list[str] | None = None,
) -> dict:
    """Use repo_path and optional target_symbols to return static reverse Python caller chains."""
    repo = _repo_path(repo_path)
    max_depth = max(1, min(max_depth, 12))
    files = _python_files(repo)
    if not files:
        return {"ok": True, "repo_path": str(repo), "caller_chains": {}, "error": None}

    repo_symbols = _repo_symbols(repo)
    ok, dot_or_error = _run_pyan(repo, files)
    if not ok:
        return {
            "ok": False,
            "repo_path": str(repo),
            "caller_chains": {},
            "error": dot_or_error,
        }

    try:
        import networkx as nx
        import pydot
    except ImportError as exc:
        return {
            "ok": False,
            "repo_path": str(repo),
            "caller_chains": {},
            "error": f"{exc.name} is unavailable; install with `pip install pyan3 networkx pydot`.",
        }

    graphs = pydot.graph_from_dot_data(dot_or_error)
    if not graphs:
        return {"ok": False, "repo_path": str(repo), "caller_chains": {}, "error": "pyan3 returned no DOT graph."}

    dot_graph = graphs[0]
    node_map = _dot_node_map(dot_graph)
    cleaned = nx.DiGraph()
    for caller_name, callee_name in _dot_call_edges(dot_graph, node_map):
        if _is_noise_symbol(caller_name, repo_symbols) or _is_noise_symbol(callee_name, repo_symbols):
            continue
        cleaned.add_edge(caller_name, callee_name)

    reverse_graph = cleaned.reverse(copy=True)
    requested = sorted(target_symbols or repo_symbols)
    caller_chains = {
        symbol: _caller_chains(reverse_graph, symbol, max_depth)
        for symbol in requested
        if symbol in reverse_graph
    }
    return {
        "ok": True,
        "repo_path": str(repo),
        "max_depth": max_depth,
        "target_symbols": target_symbols,
        "caller_chains": caller_chains,
        "error": None,
    }


@mcp.tool()
def get_changed_python_symbols(repo_path: str, base_ref: str = "HEAD~1") -> dict:
    """Use repo_path and base_ref to return Python files and functions/classes changed by git diff."""
    repo = _repo_path(repo_path)
    completed = subprocess.run(
        ["git", "diff", "-U0", base_ref, "--", "*.py"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        return {
            "ok": False,
            "repo_path": str(repo),
            "base_ref": base_ref,
            "changed_files": [],
            "changed_symbols": [],
            "error": completed.stderr.strip() or completed.stdout.strip() or "git diff failed.",
        }

    ranges_by_file = _changed_line_ranges(completed.stdout)
    changed_symbols: list[str] = []
    for relative_file, ranges in sorted(ranges_by_file.items()):
        changed_symbols.extend(_changed_symbols_for_file(repo, relative_file, ranges))

    return {
        "ok": True,
        "repo_path": str(repo),
        "base_ref": base_ref,
        "changed_files": sorted(ranges_by_file),
        "changed_symbols": sorted(set(changed_symbols)),
        "error": None,
    }


if __name__ == "__main__":
    print("[server] git diff explainer MCP server starting", file=sys.stderr)
    mcp.run("stdio")
