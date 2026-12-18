"""A transparent HTTP inference router; no protocol translation or model fallback."""

from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import json
import re
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
import httpx

from .config import Settings

_ENDPOINTS = {"chat": "chat/completions", "responses": "responses", "messages": "messages"}
_BETA = re.compile(r"^[A-Za-z0-9_., /-]{1,512}$")


class GatewayError(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status, self.code, self.message = status, code, message
        super().__init__(message)


def _authorized(request: Request, settings: Settings) -> None:
    authorization = request.headers.get("authorization")
    x_api_key = request.headers.get("x-api-key")
    if authorization and x_api_key:
        raise GatewayError(401, "unauthorized", "Send exactly one gateway credential.")
    if authorization:
        scheme, separator, token = authorization.partition(" ")
        if not separator or scheme.lower() != "bearer":
            token = ""
    else:
        token = x_api_key or ""
    if not hmac.compare_digest(token.encode("utf-8"), settings.token.encode("utf-8")):
        raise GatewayError(401, "unauthorized", "Invalid gateway credential.")


async def _read_json(request: Request, max_bytes: int) -> dict:
    # Limit before joining chunks; Content-Length is not trusted.
    length = request.headers.get("content-length")
    if length is not None:
        try:
            declared = int(length)
        except ValueError:
            raise GatewayError(400, "invalid_request", "Invalid Content-Length.") from None
        if declared < 0:
            raise GatewayError(400, "invalid_request", "Invalid Content-Length.")
        if declared > max_bytes:
            raise GatewayError(413, "request_too_large", "Request exceeds the configured size limit.")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > max_bytes:
            raise GatewayError(413, "request_too_large", "Request exceeds the configured size limit.")
        data.extend(chunk)
    def reject_nonfinite(_value: str):
        raise ValueError("Non-finite JSON")
    try:
        body = json.loads(data, parse_constant=reject_nonfinite)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise GatewayError(400, "invalid_request", "Expected valid JSON.") from None
    if not isinstance(body, dict):
        raise GatewayError(400, "invalid_request", "Expected a JSON object.")
    if "stream" in body and type(body["stream"]) is not bool:
        raise GatewayError(400, "invalid_request", "stream must be a boolean.")
    return body


async def _relay_stream(response: httpx.Response) -> AsyncIterator[bytes]:
    try:
        async for chunk in response.aiter_bytes():
            yield chunk
    finally:
        await response.aclose()


def create_app(settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # No proxy environment, redirects, or retries: each invocation stays on its configured route.
        timeout = httpx.Timeout(settings.timeout_seconds, connect=min(15, settings.timeout_seconds))
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=False, trust_env=False, transport=transport
        ) as client:
            app.state.upstream = client
            yield

    app = FastAPI(
        title="TurkWise AI Gateway", version="0.1.0", lifespan=lifespan,
        docs_url=None, redoc_url=None, openapi_url=None,
    )

    @app.exception_handler(GatewayError)
    async def handle_gateway_error(request: Request, exc: GatewayError) -> JSONResponse:
        if request.url.path == "/v1/messages":
            kind = (
                "authentication_error" if exc.status == 401 else
                "rate_limit_error" if exc.status == 429 else
                "invalid_request_error" if 400 <= exc.status < 500 else "api_error"
            )
            body = {"type": "error", "error": {"type": kind, "message": exc.message}}
        else:
            body = {"error": {"message": exc.message, "type": exc.code, "code": exc.code}}
        return JSONResponse(body, status_code=exc.status)

    @app.get("/health")
    async def health():
        return {"status": "ok"}

    @app.get("/v1/models")
    async def list_models(request: Request):
        _authorized(request, settings)
        return {
            "object": "list",
            "data": [
                {"id": name, "object": "model", "created": 0, "owned_by": "gateway"}
                for name in sorted(settings.models)
            ],
        }

    @app.get("/gateway/routes")
    async def list_routes(request: Request):
        _authorized(request, settings)
        return {
            "models": [
                {"id": name, "protocols": sorted(model.protocols)}
                for name, model in sorted(settings.models.items())
            ]
        }

    async def forward(request: Request, protocol: str) -> Response:
        _authorized(request, settings)
        body = await _read_json(request, settings.max_request_bytes)
        alias = body.get("model")
        if not isinstance(alias, str) or alias not in settings.models:
            raise GatewayError(400, "unknown_model", "Use a configured model alias.")
        model = settings.models[alias]
        if protocol not in model.protocols:
            raise GatewayError(400, "unsupported_protocol", "Model does not support this API route.")
        provider = settings.providers[model.provider]
        # Never use a client-supplied upstream URL, headers, API key, or model ID.
        body["model"] = model.upstream_model
        beta = request.headers.get("anthropic-beta") if protocol == "messages" else None
        if beta and not _BETA.fullmatch(beta):
            raise GatewayError(400, "invalid_request", "Invalid anthropic-beta header.")
        headers = provider.headers(protocol, beta=beta)
        client: httpx.AsyncClient = request.app.state.upstream
        wants_stream = body.get("stream", False)
        try:
            outgoing = client.build_request(
                "POST", f"{provider.base_url}/{_ENDPOINTS[protocol]}", headers=headers, json=body
            )
            upstream = await client.send(outgoing, stream=True)
        except (ValueError, RecursionError):
            raise GatewayError(400, "invalid_request", "Request contains unsupported JSON values.") from None
        except httpx.TransportError:
            raise GatewayError(502, "upstream_unavailable", "Could not reach the model provider.") from None

        if not 200 <= upstream.status_code < 300:
            status = upstream.status_code
            await upstream.aclose()
            # Avoid returning raw provider errors; they can contain private project identifiers.
            if 400 <= status < 500:
                raise GatewayError(status, "upstream_rejected", f"Model provider returned HTTP {status}.")
            raise GatewayError(502, "upstream_failure", "Model provider returned an unsuccessful response.")

        media_type = upstream.headers.get("content-type", "").split(";", 1)[0].lower()
        if wants_stream and media_type == "text/event-stream":
            return StreamingResponse(_relay_stream(upstream), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        try:
            content = await upstream.aread()
        except httpx.TransportError:
            raise GatewayError(502, "upstream_unavailable", "Provider response could not be read.") from None
        finally:
            await upstream.aclose()
        if media_type != "application/json" and not media_type.endswith("+json"):
            raise GatewayError(502, "upstream_failure", "Expected a JSON model response.")
        return Response(content, status_code=upstream.status_code, media_type="application/json")

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request):
        return await forward(request, "chat")

    @app.post("/v1/responses")
    async def responses(request: Request):
        return await forward(request, "responses")

    @app.post("/v1/messages")
    async def messages(request: Request):
        return await forward(request, "messages")

    return app
