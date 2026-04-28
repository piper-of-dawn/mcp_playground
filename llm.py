import json

from call_llm import LLMAPIError, call_llm_api
from cli_tools import CLI_TOOLS

PROJECT_PURPOSE = (
    "This project is a capability-aware Git and source-code explainer. The "
    "LLM's first task is to inspect the available MCP tools, read each tool's "
    "one-line description and input schema, and decide whether the user's "
    "request can be completed with those read-only capabilities. If it can, "
    "the LLM should choose the smallest useful sequence of tools to inspect "
    "repositories, commits, diffs, files, symbols, or text matches, then write "
    "a plain-English Markdown explanation. If it cannot, the LLM should say "
    "which missing input or missing capability blocks the request."
)


class LLMJSONError(ValueError):
    """Raised when planner output is not parseable JSON."""

    def __init__(self, text: str) -> None:
        super().__init__("LLM did not return valid JSON for tool selection")
        self.text = text


def parse_json(text: str) -> dict:
    """Parse a small JSON object from model output."""
    raw_text = text
    text = text.strip()
    if not text:
        raise LLMJSONError(raw_text)
    if text.startswith("```"):
        text = text.split("```", 2)[1].removeprefix("json").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                pass
        raise LLMJSONError(raw_text) from None


def generate_content_with_fallback(
    prompt: str,
    provider: str = "gemini",
    base_url: str = "http://localhost:8000",
    temperature: float = 0,
    response_mime_type: str | None = None,
) -> str:
    """Call the configured LLM API."""
    try:
        return call_llm_api(
            prompt=prompt,
            provider=provider,
            base_url=base_url,
            temperature=temperature,
            response_mime_type=response_mime_type,
        )
    except LLMAPIError as exc:
        raise RuntimeError(f"LLM request failed: {exc}") from exc


def choose_action(
    user_prompt: str,
    tools: list[dict],
    observations: list[dict],
    provider: str = "gemini",
    base_url: str = "http://localhost:8000",
) -> dict:
    """Ask the LLM to choose the next MCP tool or finish."""
    prompt = (
        "You are the controller for a read-only MCP agent. First inspect the "
        "available tools, their one-line descriptions, and their input schemas. "
        "Decide whether the user prompt can be done with the available tools. "
        "If not, return a final answer naming the exact missing input or "
        "missing capability. If yes, choose the smallest useful next tool call. "
        "For Git diff prompts with a repo path and two refs, call "
        "compare_branches first, using the older/source ref as base_branch and "
        "the newer/target ref as head_branch; treat 'latest commit' as HEAD. "
        "For broad non-empty diffs, inspect at least one get_structured_diff "
        "before finalizing so the response can say what exactly happened. "
        "Use source-search tools when a changed function, class, or text match "
        "needs explanation. If you need one of the listed CLI tools, call the "
        "execute_cli_tool MCP tool with repo_path, tool_name, and args. Follow "
        "the CLI tool's execution_example exactly: args must be a JSON array of "
        "tokens, not one shell command string.\n\n"
        "Return only JSON. To call a tool, use: "
        '{"action":"tool","name":"tool_name","arguments":{}}. '
        "When you have enough context, use: "
        '{"action":"final","answer":"plain English answer"}. '
        "A final answer must be Markdown with newlines and major-change "
        "sections shaped as ## CHANGE HEADER, ### INTENT, ### FILES MODIFIED, "
        "and ### IMPACT. "
        "If required inputs are missing, return a final answer asking for the "
        "specific missing repo path or refs. Do not invent refs or paths.\n\n"
        f"Project purpose: {PROJECT_PURPOSE}\n"
        f"User prompt: {user_prompt}\n"
        f"Available MCP tools: {json.dumps(tools)}\n"
        f"Available CLI tools: {json.dumps(CLI_TOOLS)}\n"
        f"Tool observations so far: {json.dumps(observations)}"
    )
    text = generate_content_with_fallback(
        prompt=prompt,
        provider=provider,
        base_url=base_url,
        response_mime_type="application/json",
        temperature=0,
    )
    return parse_json(text)


def write_final_answer(
    user_prompt: str,
    observations: list[dict],
    provider: str = "gemini",
    base_url: str = "http://localhost:8000",
) -> str:
    """Ask the LLM to write the final Git diff explanation from all observations."""
    prompt = (
        "Write the final answer for the user in Markdown with clear newlines. "
        "Explain the Git difference in plain English, casually and simply. "
        "Group the explanation into sensible major-change sections. Each major "
        "change must use this exact shape:\n\n"
        "## CHANGE HEADER\n"
        "### INTENT\n"
        "Explain why this change appears to exist.\n\n"
        "### FILES MODIFIED\n"
        "List the relevant files and what changed in each.\n\n"
        "### IMPACT\n"
        "Explain what this means for behavior, users, developers, or risk.\n\n"
        "Start with a short top-level summary before the change sections. "
        "If a prior observation contains an llm_final_draft, treat it only as "
        "rough notes and rewrite it into the required Markdown structure. "
        "Mention notable authors or commits only if available. Do not mention "
        "MCP, JSON, tool calls, or implementation details. If the observations "
        "show an error or missing input, ask for exactly what is needed.\n\n"
        f"Project purpose: {PROJECT_PURPOSE}\n"
        f"User prompt: {user_prompt}\n"
        f"Tool observations: {json.dumps(observations)}"
    )

    text = generate_content_with_fallback(
        prompt=prompt,
        provider=provider,
        base_url=base_url,
        temperature=0.7,
    )
    return text.strip()
