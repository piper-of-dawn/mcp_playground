from __future__ import annotations

import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any


CLI_TOOLS = [
    {
        "name": "rg",
        "description": "Search file contents quickly with ripgrep; useful for finding symbols, text, and references.",
        "example": "rg -n \"function_name\" /path/to/repo",
        "call_example": 'execute_cli_tool(repo_path="/path/to/repo", tool_name="rg", args=["-n", "function_name", "."])',
        "execution_example": {
            "repo_path": "/path/to/repo",
            "tool_name": "rg",
            "args": ["-n", "function_name", "."],
        },
    },
    {
        "name": "fd",
        "description": "Find files and directories quickly by name or pattern.",
        "example": "fd \"\\.py$\" /path/to/repo",
        "call_example": 'execute_cli_tool(repo_path="/path/to/repo", tool_name="fd", args=["\\\\.py$", "."])',
        "execution_example": {
            "repo_path": "/path/to/repo",
            "tool_name": "fd",
            "args": ["\\.py$", "."],
        },
    },
    {
        "name": "git",
        "description": "Inspect repository history, refs, diffs, blame, and status.",
        "example": "git -C /path/to/repo diff base..head",
        "call_example": 'execute_cli_tool(repo_path="/path/to/repo", tool_name="git", args=["diff", "base..head"])',
        "execution_example": {
            "repo_path": "/path/to/repo",
            "tool_name": "git",
            "args": ["diff", "base..head"],
        },
    },
    {
        "name": "sed",
        "description": "Print selected line ranges from files for lightweight source context.",
        "example": "sed -n '20,80p' /path/to/file.py",
        "call_example": 'execute_cli_tool(repo_path="/path/to/repo", tool_name="sed", args=["-n", "20,80p", "path/to/file.py"])',
        "execution_example": {
            "repo_path": "/path/to/repo",
            "tool_name": "sed",
            "args": ["-n", "20,80p", "path/to/file.py"],
        },
    },
    {
        "name": "awk",
        "description": "Extract and reshape structured line-oriented text.",
        "example": "awk '{print $1}' file.txt",
        "call_example": 'execute_cli_tool(repo_path="/path/to/repo", tool_name="awk", args=["{print $1}", "file.txt"])',
        "execution_example": {
            "repo_path": "/path/to/repo",
            "tool_name": "awk",
            "args": ["{print $1}", "file.txt"],
        },
    },
    {
        "name": "jq",
        "description": "Inspect and filter JSON output from commands or files.",
        "example": "jq '.items[] | .name' data.json",
        "call_example": 'execute_cli_tool(repo_path="/path/to/repo", tool_name="jq", args=[".items[] | .name", "data.json"])',
        "execution_example": {
            "repo_path": "/path/to/repo",
            "tool_name": "jq",
            "args": [".items[] | .name", "data.json"],
        },
    },
    {
        "name": "python",
        "description": "Run small read-only scripts for parsing, summarizing, or validating structured data.",
        "example": "python -c 'import json,sys; print(json.load(sys.stdin))'",
        "call_example": 'execute_cli_tool(repo_path="/path/to/repo", tool_name="python", args=["-c", "from pathlib import Path; print(Path(\'pyproject.toml\').read_text()[:200])"])',
        "execution_example": {
            "repo_path": "/path/to/repo",
            "tool_name": "python",
            "args": ["-c", "from pathlib import Path; print(Path('pyproject.toml').read_text()[:200])"],
        },
    },
]


ALLOWED_CLI_TOOLS = {tool["name"] for tool in CLI_TOOLS}
MISSING_EXECUTABLES = {
    "fd": "fd is unavailable on PATH; use list_files_matching or search_text instead.",
    "rg": "ripgrep is unavailable on PATH; install rg or use another MCP search tool.",
}


def _repo_root(repo_path: str) -> Path:
    path = Path(repo_path).expanduser().resolve()
    if not path.exists():
        raise ValueError(f"repo_path does not exist: {path}")
    if not path.is_dir():
        raise ValueError(f"repo_path must be a directory: {path}")
    return path


def _command_for(tool_name: str) -> str:
    if tool_name == "python":
        return sys.executable
    command = shutil.which(tool_name)
    if not command:
        raise RuntimeError(MISSING_EXECUTABLES.get(tool_name, f"{tool_name} is unavailable on PATH."))
    return command


def _bounded_text(value: str, max_chars: int) -> str:
    max_chars = max(500, min(max_chars, 50000))
    if len(value) <= max_chars:
        return value
    return value[:max_chars] + f"\n...[truncated {len(value) - max_chars} chars]"


def execute_cli_tool(
    repo_path: str,
    tool_name: str,
    args: list[str],
    stdin: str | None = None,
    timeout_seconds: int = 15,
    max_output_chars: int = 20000,
) -> dict[str, Any]:
    """Run one allowlisted CLI tool with subprocess and return bounded output."""
    repo = _repo_root(repo_path)
    if tool_name not in ALLOWED_CLI_TOOLS:
        raise ValueError(f"tool_name must be one of: {', '.join(sorted(ALLOWED_CLI_TOOLS))}")
    if not isinstance(args, list) or not all(isinstance(item, str) for item in args):
        raise ValueError("args must be a list of strings; do not send one shell string")

    timeout_seconds = max(1, min(timeout_seconds, 60))
    command = [_command_for(tool_name), *args]
    try:
        completed = subprocess.run(
            command,
            cwd=repo,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "repo_path": str(repo),
            "tool_name": tool_name,
            "argv": [tool_name, *args],
            "command_display": shlex.join([tool_name, *args]),
            "returncode": None,
            "stdout": _bounded_text(exc.stdout or "", max_output_chars),
            "stderr": _bounded_text(exc.stderr or "", max_output_chars),
            "error": f"command timed out after {timeout_seconds} seconds",
        }

    return {
        "ok": completed.returncode == 0,
        "repo_path": str(repo),
        "tool_name": tool_name,
        "argv": [tool_name, *args],
        "command_display": shlex.join([tool_name, *args]),
        "returncode": completed.returncode,
        "stdout": _bounded_text(completed.stdout, max_output_chars),
        "stderr": _bounded_text(completed.stderr, max_output_chars),
        "error": None if completed.returncode == 0 else "command exited non-zero",
    }
