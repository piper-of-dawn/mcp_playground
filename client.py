import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from llm import PROJECT_PURPOSE, LLMJSONError, choose_action, write_final_answer


MAX_TOOL_STEPS = 8


def log(message: str) -> None:
    """Print an agent log line."""
    print(f"[agent] {message}", file=sys.stderr)


def log_json(label: str, value: Any) -> None:
    """Print readable JSON logs with separators."""
    print(f"\n======= {label} =======", file=sys.stderr)
    print(json.dumps(value, indent=2, default=str), file=sys.stderr)
    print("======= END =======\n", file=sys.stderr)


def tool_schema(tool) -> dict:
    """Convert an MCP tool object into LLM-readable metadata."""
    return {
        "name": tool.name,
        "description": tool.description,
        "input_schema": getattr(tool, "inputSchema", getattr(tool, "input_schema", {})),
    }


def validated_action(action: dict, tools: list[dict]) -> dict:
    """Validate the model-selected tool call."""
    tool_names = {tool["name"] for tool in tools}
    if action.get("action") == "final" and isinstance(action.get("answer"), str):
        return action
    if action.get("name") in tool_names and isinstance(action.get("arguments", {}), dict):
        return {"action": "tool", "name": action["name"], "arguments": action.get("arguments", {})}
    if action.get("action") != "tool" or action.get("name") not in tool_names:
        return {
            "action": "final",
            "answer": "I could not choose a valid read-only Git/code-search tool for that request.",
        }
    if not isinstance(action.get("arguments", {}), dict):
        return {"action": "final", "answer": "The tool arguments were not valid."}
    return action


def needs_more_diff_context(observations: list[dict]) -> bool:
    """Require at least one structured diff before accepting broad diff explanations."""
    saw_compare = False
    saw_structured_diff = False
    for observation in observations:
        if observation.get("tool") == "get_structured_diff":
            saw_structured_diff = True
        if observation.get("tool") != "compare_branches":
            continue
        result = observation.get("result", {})
        changed_count = result.get("changed_file_count_returned", 0)
        commit_count = result.get("commit_count_returned", 0)
        saw_compare = changed_count > 0 or commit_count > 0
    return saw_compare and not saw_structured_diff


def summarize_tool_result(tool_name: str, result: dict) -> str:
    """Return a short one-line summary for the final flow chart."""
    if result.get("ok") is False:
        return "error"
    if tool_name == "compare_branches":
        return (
            f"{result.get('commit_count_returned', 0)} commits, "
            f"{result.get('changed_file_count_returned', 0)} files"
        )
    if tool_name == "get_structured_diff":
        return f"{result.get('file_count_returned', 0)} diff files"
    if tool_name == "get_commit_history":
        return f"{len(result.get('commits', []))} commits"
    if tool_name in {"search_text", "find_symbol_definitions", "find_symbol_references"}:
        return f"{result.get('result_count', 0)} matches"
    if tool_name == "inspect_symbol":
        return f"{result.get('definition_count', 0)} definitions"
    if tool_name == "list_files_matching":
        return f"{result.get('file_count', 0)} files"
    if tool_name == "blame_file":
        return f"{len(result.get('lines', []))} blamed lines"
    if tool_name == "execute_cli_tool":
        return f"exit {result.get('returncode')}"
    return "ok"


def ascii_flow_chart(trace: list[dict]) -> str:
    """Render the LLM/server path as a compact ASCII flow chart."""
    lines = ["", "## Execution Flow", "", "```text", "USER PROMPT"]
    for event in trace:
        kind = event["kind"]
        if kind == "list_tools":
            lines.extend(["  |", f"  v", f"SERVER: listed {event['tool_count']} tools"])
        elif kind == "llm_action":
            action = event["action"]
            if action.get("action") == "tool":
                lines.extend(["  |", "  v", f"LLM: chose tool {action.get('name')}"])
            else:
                lines.extend(["  |", "  v", "LLM: drafted final answer"])
        elif kind == "tool_result":
            lines.extend(
                [
                    "  |",
                    "  v",
                    f"SERVER: {event['tool']} returned {event['summary']}",
                ]
            )
        elif kind == "controller_note":
            lines.extend(["  |", "  v", "CLIENT: requested deeper structured diff"])
        elif kind == "final_format":
            lines.extend(["  |", "  v", "LLM: formatted final Markdown response"])
    lines.extend(["  |", "  v", "FINAL RESPONSE", "```"])
    return "\n".join(lines)


async def run_agent(user_prompt: str, provider: str, base_url: str) -> str:
    """Run a bounded MCP tool-use loop until the LLM can answer."""
    server_path = Path(__file__).with_name("server.py")
    server = StdioServerParameters(command=sys.executable, args=[str(server_path)])

    log("starting MCP server over stdio")
    async with stdio_client(server) as (read, write):
        async with ClientSession(read, write) as session:
            log("client -> server: initialize")
            await session.initialize()

            log("client -> server: list_tools")
            tools_result = await session.list_tools()
            tools = [tool_schema(tool) for tool in tools_result.tools]
            log_json("server -> client: tools", tools)

            observations: list[dict] = []
            trace: list[dict] = [{"kind": "list_tools", "tool_count": len(tools)}]
            for step in range(1, MAX_TOOL_STEPS + 1):
                log(f"agent -> llm: choose next action step={step}")
                log(f"agent -> llm: project_purpose={PROJECT_PURPOSE}")
                try:
                    action = choose_action(user_prompt, tools, observations, provider, base_url)
                except LLMJSONError as exc:
                    log_json("llm -> agent: invalid_json_response", {"text": exc.text})
                    action = {
                        "action": "final",
                        "answer": (
                            "The model did not return valid JSON for tool selection, "
                            "so I could not safely choose a tool. Try a model with stronger "
                            "JSON instruction following, or use the Gemini/OpenAI JSON mode."
                        ),
                    }
                except Exception as exc:
                    log(f"llm error: {exc}")
                    raise
                log_json("llm -> agent: raw_action", action)
                action = validated_action(action, tools)
                log_json("llm -> agent: action", action)
                trace.append({"kind": "llm_action", "action": action})

                if action["action"] == "final":
                    if needs_more_diff_context(observations) and step < MAX_TOOL_STEPS:
                        observations.append(
                            {
                                "step": step,
                                "tool": "controller_note",
                                "arguments": {},
                                "result": {
                                    "message": (
                                        "Before finalizing, inspect actual changed code with "
                                        "get_structured_diff for the most important files."
                                    )
                                },
                            }
                        )
                        log("agent -> llm: requesting structured diff before final answer")
                        trace.append({"kind": "controller_note"})
                        continue
                    observations.append(
                        {
                            "step": step,
                            "tool": "llm_final_draft",
                            "arguments": {},
                            "result": {"answer": action["answer"]},
                        }
                    )
                    log("agent -> llm: format final answer")
                    answer = write_final_answer(user_prompt, observations, provider, base_url)
                    trace.append({"kind": "final_format"})
                    return answer + ascii_flow_chart(trace)

                tool_name = action["name"]
                tool_args = action.get("arguments", {})
                log_json(f"client -> server: call_tool {tool_name}", tool_args)
                try:
                    tool_response = await session.call_tool(tool_name, tool_args)
                    tool_result = tool_response.structuredContent or {}
                except Exception as exc:
                    tool_result = {"ok": False, "error": str(exc)}
                observation = {
                    "step": step,
                    "tool": tool_name,
                    "arguments": tool_args,
                    "result": tool_result,
                }
                observations.append(observation)
                log_json(f"server -> client: tool_result {tool_name}", tool_result)
                trace.append(
                    {
                        "kind": "tool_result",
                        "tool": tool_name,
                        "summary": summarize_tool_result(tool_name, tool_result),
                    }
                )

    log("agent -> llm: write final answer after tool budget")
    try:
        answer = write_final_answer(user_prompt, observations, provider, base_url)
        return answer + ascii_flow_chart(trace)
    except Exception as exc:
        log(f"llm error: {exc}")
        raise


def parse_args() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(description="Run an MCP-backed Git diff explainer.")
    parser.add_argument("prompt", nargs="+")
    parser.add_argument("--provider", choices=["gemini", "openai", "vllm", "anthropic"], default="gemini")
    parser.add_argument("--base-url", default="http://localhost:8000")
    return parser.parse_args()


def main() -> None:
    """Run the command-line client."""
    args = parse_args()
    print(asyncio.run(run_agent(" ".join(args.prompt), args.provider, args.base_url)))


if __name__ == "__main__":
    main()
