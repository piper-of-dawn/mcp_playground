import json

from call_llm import LLMAPIError, call_llm_api

PROJECT_PURPOSE = (
    "This project is a Git diff explainer. The user provides a local repo path "
    "and two Git refs such as branches, commit IDs, or tags. The agent uses "
    "read-only MCP tools to inspect commits, changed files, structured diffs, "
    "symbol definitions, references, and source context, then explains the "
    "difference in plain English in a casual, simple way."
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
        "You are the controller for a read-only Git diff explainer agent. "
        "The user will usually provide a repo path and two refs. Use the MCP "
        "tools to gather enough evidence to explain what changed and why it "
        "matters. If the user gives a repo path and two refs, your first tool "
        "call should be compare_branches with base_branch as the older/source "
        "ref and head_branch as the newer/target ref. Treat phrases like "
        "'latest commit' as HEAD. Prefer this flow: repository overview or "
        "branch listing if refs/repo are unclear; compare_branches for the summary; "
        "get_structured_diff for important files; inspect_symbol or "
        "get_file_context when a changed function/class needs explanation. "
        "Do not write the final answer from compare_branches alone unless the "
        "diff is empty or tiny; inspect at least one structured diff so the "
        "answer can say what exactly happened. Keep tool calls focused and "
        "bounded.\n\n"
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
