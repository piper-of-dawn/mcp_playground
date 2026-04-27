from __future__ import annotations

import os

import requests

MODEL = "gemini-2.0-flash-lite"


class LLMAPIError(RuntimeError):
    """Raised when the LLM API request fails."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def call_llm_api(
    prompt: str,
    provider: str = "gemini",
    base_url: str = "http://localhost:8000",
    temperature: float = 0,
    response_mime_type: str | None = None,
) -> str:
    """Send one LLM request using requests and return response text."""
    provider = provider.lower()
    headers = None

    if provider == "gemini":
        api_key = os.environ.get("LLM_API_KEY")
        if not api_key:
            raise RuntimeError("Set LLM_API_KEY before running the client.")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent?key={api_key}"
        generation_config = {"temperature": temperature}
        if response_mime_type:
            generation_config["responseMimeType"] = response_mime_type
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }
    elif provider == "openai":
        api_key = os.environ.get("LLM_API_KEY")
        if not api_key:
            raise RuntimeError("Set LLM_API_KEY before running the client.")
        url = "https://api.openai.com/v1/chat/completions"
        headers = {"Authorization": f"Bearer {api_key}"}
        body = {
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
        }
        if response_mime_type == "application/json":
            body["response_format"] = {"type": "json_object"}
    elif provider == "vllm":
        url = f"{base_url.rstrip('/')}/v1/chat/completions"
        body = {
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
        }
        if response_mime_type == "application/json":
            body["response_format"] = {"type": "json_object"}
    else:
        raise ValueError("provider must be 'gemini', 'openai', or 'vllm'")

    response = requests.post(url, json=body, headers=headers, timeout=90)
    if response.status_code >= 400:
        raise LLMAPIError(response.text, status_code=response.status_code)
    data = response.json()
    if provider == "gemini":
        return data["candidates"][0]["content"]["parts"][0]["text"]
    return data["choices"][0]["message"]["content"]
