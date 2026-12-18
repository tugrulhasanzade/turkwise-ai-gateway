"""Local stdio MCP adapter. The adapter calls only a configured gateway."""

from __future__ import annotations

import os
from typing import Any

import httpx

from .config import validate_base_url


def _client() -> httpx.AsyncClient:
    token = os.environ.get("TW_GATEWAY_TOKEN")
    if not token:
        raise RuntimeError("Set TW_GATEWAY_TOKEN before starting the MCP bridge.")
    base = validate_base_url(os.environ.get("TW_GATEWAY_URL", "http://127.0.0.1:8200"))
    return httpx.AsyncClient(base_url=base, headers={"Authorization": f"Bearer {token}"},
                             timeout=180, follow_redirects=False, trust_env=False)


async def _request(method: str, path: str, payload: dict | None = None) -> dict:
    async with _client() as client:
        try:
            response = await client.request(method, path, json=payload)
        except httpx.TransportError:
            raise RuntimeError("The configured gateway could not be reached.") from None
        if not response.is_success:
            raise RuntimeError(f"Gateway returned HTTP {response.status_code}.")
        try:
            result = response.json()
        except ValueError:
            raise RuntimeError("The gateway did not return JSON.") from None
        if not isinstance(result, dict):
            raise RuntimeError("Unexpected gateway response.")
        return result


def create_mcp() -> Any:
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        raise RuntimeError("Install the optional MCP extra: pip install '.[mcp]'.") from None
    mcp = FastMCP("TurkWise AI Gateway")

    @mcp.tool()
    async def list_models() -> dict:
        """Return configured model aliases and their supported API protocols."""
        return await _request("GET", "/gateway/routes")

    @mcp.tool()
    async def ask_chat(model: str, prompt: str) -> str:
        """Send a single text prompt to a configured chat-compatible model."""
        if not prompt.strip() or len(prompt) > 200_000:
            raise ValueError("Provide a non-empty prompt of at most 200,000 characters.")
        result = await _request("POST", "/v1/chat/completions", {
            "model": model, "messages": [{"role": "user", "content": prompt}], "stream": False
        })
        try:
            content = result["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("The model did not return a text response.") from None
        if not isinstance(content, str):
            raise RuntimeError("The model did not return plain text.")
        return content

    return mcp


def main() -> None:
    create_mcp().run(transport="stdio")


if __name__ == "__main__":
    main()
