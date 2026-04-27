# MCP Playground

Minimal MCP server/client example for explaining Git diffs with read-only tools.

The server exposes Git and source-search tools. The client discovers those MCP
tools, gives their definitions and the project purpose to the configured LLM API,
executes selected tool calls, then asks the model for a Markdown explanation.

## Run

```bash
export LLM_API_KEY="..."
uv run python client.py "Look at /home/karma/ats_python and compare HEAD to 458a95c"
```

Choose another provider if needed:

```bash
uv run python client.py "Look at /home/karma/ats_python and compare HEAD to 458a95c" --provider vllm --base-url http://localhost:8000
```

For an unrelated request, the LLM controller should reject it:

```bash
uv run python client.py "Explain quantum physics"
```

Expected final output:

```text
A funny time-aware rejection written by Gemini.
```

For an OS fact:

```bash
uv run python client.py "Tell me an interesting fact about my OS"
```

This requires `neofetch` on PATH. If it is missing, the MCP tool returns a
structured failure and Gemini explains that cleanly.

## What Students Should Notice

1. `server.py` is the tool/data plane. It owns deterministic capabilities and
   does not know about Gemini or user prompts.
2. `client.py` is the agent control plane. It initializes MCP, discovers tools,
   validates the model-selected tool call, executes it, and passes the result
   back to the model.
3. `llm.py` is the model boundary. It sends the project purpose and tool list
   through `call_llm.py`, uses JSON mode for tool selection, then asks the model
   to write final text from the selected tool results.

The important idea: MCP does not replace the LLM. MCP gives the agent a standard
way to ask external tools for context, and the agent feeds that context into the
LLM.

## Frontier Design Notes

- Treat MCP as the capability plane, not a prompt formatting trick.
- Treat the LLM as a planner and writer, not as trusted executor.
- Tool discovery is runtime state: the agent asks `list_tools()` and passes the
  returned names, descriptions, and schemas to the model.
- Tool calls are validated by the agent before execution.
- The final response is grounded in tool output, not hidden global state.

The logs show the communication:

```text
[agent] client -> server: initialize
[agent] client -> server: list_tools
[agent] agent -> llm: project_purpose=...
[agent] llm -> agent: {'action': 'tool', ...}
[agent] client -> server: call_tool get_time_of_day {}
[server] get_time_of_day -> {...}
```

You can also inspect the server with the MCP dev tools:

```bash
uv run mcp dev server.py
```
