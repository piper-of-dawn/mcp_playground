from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP


mcp = FastMCP("string-searchers")


DEFAULT_GLOBS = [
    "**/*.py",
    "**/*.pyi",
    "**/*.js",
    "**/*.jsx",
    "**/*.ts",
    "**/*.tsx",
    "**/*.mjs",
    "**/*.cjs",
    "**/*.vue",
    "**/*.svelte",
    "**/*.go",
    "**/*.rs",
    "**/*.java",
    "**/*.kt",
    "**/*.kts",
    "**/*.c",
    "**/*.h",
    "**/*.cc",
    "**/*.cpp",
    "**/*.hpp",
    "**/*.cs",
    "**/*.rb",
    "**/*.php",
]

SYMBOL_DEFINITION_PATTERNS = [
    r"^\s*(async\s+def|def|class)\s+{symbol}\b",
    r"^\s*(export\s+)?(async\s+)?function\s+{symbol}\b",
    r"^\s*(export\s+)?(const|let|var)\s+{symbol}\s*=\s*(async\s*)?(\([^)]*\)|[^=]+)\s*=>",
    r"^\s*(export\s+)?(class|interface|type|enum)\s+{symbol}\b",
    r"^\s*(public|private|protected|internal|static|\s)*\s*(class|interface|enum|record)\s+{symbol}\b",
    r"^\s*func\s+(\([^)]*\)\s*)?{symbol}\b",
    r"^\s*(pub\s+)?(async\s+)?(fn|struct|enum|trait|impl)\s+{symbol}\b",
    r"^\s*(public|private|protected)?\s*(static\s+)?\w[\w<>\[\], ?]*\s+{symbol}\s*\(",
]


def _repo_root(repo_path: str) -> Path:
    path = Path(repo_path).expanduser().resolve()
    if not path.exists():
        raise ValueError(f"repo_path does not exist: {path}")
    if not path.is_dir():
        raise ValueError(f"repo_path must be a directory: {path}")
    return path


def _require_rg() -> str:
    rg = shutil.which("rg")
    if not rg:
        raise RuntimeError("ripgrep is required but was not found on PATH")
    return rg


def _bounded(value: str, max_chars: int) -> str:
    max_chars = max(100, min(max_chars, 200000))
    if len(value) <= max_chars:
        return value
    return value[:max_chars] + f"\n...[truncated {len(value) - max_chars} chars]"


def _safe_relative(repo: Path, path: str) -> Path:
    candidate = (repo / path).resolve()
    if not candidate.is_relative_to(repo):
        raise ValueError(f"path escapes repo_path: {path}")
    if not candidate.is_file():
        raise ValueError(f"path is not a readable file: {path}")
    return candidate


def _rg_json(repo: Path, pattern: str, args: list[str] | None = None) -> list[dict[str, Any]]:
    rg = _require_rg()
    command = [
        rg,
        "--json",
        "--line-number",
        "--column",
        "--no-heading",
        "--color",
        "never",
    ]
    if args:
        command.extend(args)
    command.extend(["--", pattern, "."])

    completed = subprocess.run(
        command,
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if completed.returncode not in (0, 1):
        raise RuntimeError(completed.stderr.strip() or f"rg failed with exit code {completed.returncode}")

    matches: list[dict[str, Any]] = []
    for line in completed.stdout.splitlines():
        event = json.loads(line)
        if event.get("type") != "match":
            continue
        data = event["data"]
        submatches = data.get("submatches", [])
        matches.append(
            {
                "path": data["path"]["text"].removeprefix("./"),
                "line_number": data["line_number"],
                "absolute_offset": data["absolute_offset"],
                "lines": data["lines"]["text"].rstrip("\n"),
                "submatches": [
                    {
                        "match": item["match"]["text"],
                        "start": item["start"],
                        "end": item["end"],
                    }
                    for item in submatches
                ],
            }
        )
    return matches


def _glob_args(globs: list[str] | None, include_default_code_globs: bool) -> list[str]:
    patterns = DEFAULT_GLOBS if include_default_code_globs and not globs else globs or []
    args: list[str] = []
    for pattern in patterns:
        args.extend(["--glob", pattern])
    return args


def _extension_glob_args(extension_globs: list[str] | None) -> list[str]:
    args: list[str] = []
    for extension in extension_globs or []:
        value = extension.strip()
        if not value:
            continue
        if value.startswith("**/"):
            pattern = value
        elif value.startswith("*."):
            pattern = f"**/{value}"
        elif value.startswith("."):
            pattern = f"**/*{value}"
        else:
            pattern = f"**/*.{value}"
        args.extend(["--glob", pattern])
    return args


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
    """Search repo text with ripgrep and return structured matches.

    extension_globs can narrow the search to extensions, e.g. ["*.py"], [".py"], or ["py"].
    """
    repo = _repo_root(repo_path)
    args = _glob_args(globs, include_default_code_globs=False)
    args.extend(_extension_glob_args(extension_globs))
    if fixed_string:
        args.append("--fixed-strings")
    if not case_sensitive:
        args.append("--ignore-case")
    matches = _rg_json(repo, query, args=args)[: max(1, min(max_results, 500))]
    result = {
        "repo_path": str(repo),
        "query": query,
        "extension_globs": extension_globs,
        "result_count": len(matches),
        "matches": matches,
    }
    print(f"[string-searchers] search_text -> {len(matches)} matches", file=sys.stderr)
    return result


@mcp.tool()
def find_symbol_definitions(
    repo_path: str,
    symbol_name: str,
    globs: list[str] | None = None,
    max_results: int = 50,
) -> dict[str, Any]:
    """Find likely function, class, type, and method definitions for a symbol name."""
    repo = _repo_root(repo_path)
    if not symbol_name.replace("_", "").replace("-", "").isalnum():
        raise ValueError("symbol_name must be a simple identifier-like string")

    escaped = re.escape(symbol_name)
    pattern = "|".join(item.format(symbol=escaped) for item in SYMBOL_DEFINITION_PATTERNS)
    args = _glob_args(globs, include_default_code_globs=True)
    matches = _rg_json(repo, pattern, args=args)[: max(1, min(max_results, 500))]
    result = {
        "repo_path": str(repo),
        "symbol_name": symbol_name,
        "result_count": len(matches),
        "matches": matches,
    }
    print(f"[string-searchers] find_symbol_definitions -> {symbol_name} matches={len(matches)}", file=sys.stderr)
    return result


@mcp.tool()
def find_symbol_references(
    repo_path: str,
    symbol_name: str,
    globs: list[str] | None = None,
    max_results: int = 100,
) -> dict[str, Any]:
    """Find likely references to a symbol using word-boundary text search."""
    repo = _repo_root(repo_path)
    if not symbol_name.replace("_", "").replace("-", "").isalnum():
        raise ValueError("symbol_name must be a simple identifier-like string")

    pattern = rf"\b{re.escape(symbol_name)}\b"
    args = _glob_args(globs, include_default_code_globs=True)
    matches = _rg_json(repo, pattern, args=args)[: max(1, min(max_results, 1000))]
    result = {
        "repo_path": str(repo),
        "symbol_name": symbol_name,
        "result_count": len(matches),
        "matches": matches,
    }
    print(f"[string-searchers] find_symbol_references -> {symbol_name} matches={len(matches)}", file=sys.stderr)
    return result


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
    repo = _repo_root(repo_path)
    path = _safe_relative(repo, file_path)
    before = max(0, min(before, 500))
    after = max(0, min(after, 500))
    line_number = max(1, line_number)

    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    start = max(1, line_number - before)
    end = min(len(lines), line_number + after)
    numbered = [
        {
            "line_number": index,
            "text": lines[index - 1],
            "is_target": index == line_number,
        }
        for index in range(start, end + 1)
    ]
    text = "\n".join(f"{item['line_number']:>5} {'>' if item['is_target'] else ' '} {item['text']}" for item in numbered)
    result = {
        "repo_path": str(repo),
        "file_path": file_path,
        "target_line": line_number,
        "start_line": start,
        "end_line": end,
        "context": numbered,
        "numbered_text": _bounded(text, max_chars),
    }
    print(f"[string-searchers] get_file_context -> {file_path}:{line_number}", file=sys.stderr)
    return result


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
    definitions = find_symbol_definitions(
        repo_path=repo_path,
        symbol_name=symbol_name,
        globs=globs,
        max_results=max_definitions,
    )
    contexts = []
    for match in definitions["matches"]:
        contexts.append(
            get_file_context(
                repo_path=repo_path,
                file_path=match["path"],
                line_number=match["line_number"],
                before=context_before,
                after=context_after,
            )
        )
    result = {
        "repo_path": definitions["repo_path"],
        "symbol_name": symbol_name,
        "definition_count": definitions["result_count"],
        "definitions": definitions["matches"],
        "contexts": contexts,
    }
    print(f"[string-searchers] inspect_symbol -> {symbol_name} contexts={len(contexts)}", file=sys.stderr)
    return result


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
    search = search_text(
        repo_path=repo_path,
        query=query,
        fixed_string=fixed_string,
        globs=globs,
        extension_globs=extension_globs,
        max_results=max(max_files * 20, max_files),
    )
    files = []
    seen = set()
    for match in search["matches"]:
        if match["path"] in seen:
            continue
        seen.add(match["path"])
        files.append(match["path"])
        if len(files) >= max(1, min(max_files, 1000)):
            break
    result = {"repo_path": search["repo_path"], "query": query, "file_count": len(files), "files": files}
    print(f"[string-searchers] list_files_matching -> files={len(files)}", file=sys.stderr)
    return result


if __name__ == "__main__":
    mcp.run("stdio")
