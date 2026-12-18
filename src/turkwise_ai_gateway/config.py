"""Read an explicitly supplied TOML routing table; credentials stay in env."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import re
import tomllib
from types import MappingProxyType
from typing import Mapping
from urllib.parse import urlsplit

PROTOCOLS = frozenset({"chat", "responses", "messages"})
_AUTH = {"bearer", "api-key", "x-api-key"}
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,159}$")
_ENV = re.compile(r"^[A-Z_][A-Z0-9_]*$")


class ConfigurationError(ValueError):
    """A configuration is invalid; messages never echo credentials."""


def validate_base_url(value: str) -> str:
    """Require HTTPS, except that HTTP loopback is allowed for local use."""
    try:
        parsed = urlsplit(value)
        _ = parsed.port  # Validate ports.
    except (TypeError, ValueError) as exc:
        raise ConfigurationError("Invalid upstream base URL") from exc
    if (
        not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or any(ord(ch) < 33 or ord(ch) == 127 for ch in value)
        or "\\" in value
    ):
        raise ConfigurationError("Upstream base URL must not contain credentials, query, or fragment")
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
    ):
        raise ConfigurationError("Upstream URLs must use HTTPS unless they point to loopback")
    return value.rstrip("/")


def _env_secret(env: Mapping[str, str], name: str, *, min_length: int = 1) -> str:
    if not isinstance(name, str) or not _ENV.fullmatch(name):
        raise ConfigurationError("Credential reference must be an environment variable name")
    value = env.get(name, "")
    if len(value) < min_length or any(not 33 <= ord(char) <= 126 for char in value):
        raise ConfigurationError(f"Missing or invalid credential environment variable: {name}")
    return value


@dataclass(frozen=True)
class Provider:
    base_url: str
    auth: str
    key: str = field(repr=False)
    anthropic_version: str = "2023-06-01"

    def headers(self, protocol: str, *, beta: str | None = None) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept-Encoding": "identity"}
        if self.auth == "bearer":
            headers["Authorization"] = f"Bearer {self.key}"
        else:
            headers[self.auth] = self.key
        if protocol == "messages":
            headers["anthropic-version"] = self.anthropic_version
            if beta:
                headers["anthropic-beta"] = beta
        return headers


@dataclass(frozen=True)
class Model:
    provider: str
    upstream_model: str
    protocols: frozenset[str]


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    providers: Mapping[str, Provider]
    models: Mapping[str, Model]
    max_request_bytes: int = 2 * 1024 * 1024
    timeout_seconds: float = 180.0

    @classmethod
    def load(cls, path: str | Path, environ: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if environ is None else environ
        try:
            with open(path, "rb") as stream:
                raw = tomllib.load(stream)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigurationError("Unable to read routing configuration") from exc
        return cls.from_mapping(raw, env)

    @classmethod
    def from_mapping(cls, raw: Mapping, env: Mapping[str, str]) -> "Settings":
        server = raw.get("server", {})
        if not isinstance(server, dict):
            raise ConfigurationError("server must be a table")
        token = _env_secret(env, server.get("token_env", "TW_GATEWAY_TOKEN"), min_length=24)
        limit = server.get("max_request_bytes", 2 * 1024 * 1024)
        timeout = server.get("timeout_seconds", 180)
        if type(limit) is not int or not 1024 <= limit <= 32 * 1024 * 1024:
            raise ConfigurationError("max_request_bytes must be between 1 KiB and 32 MiB")
        if type(timeout) not in (int, float) or not 1 <= timeout <= 600:
            raise ConfigurationError("timeout_seconds must be between one and 600 seconds")

        raw_providers = raw.get("providers")
        raw_models = raw.get("models")
        if not isinstance(raw_providers, dict) or not raw_providers:
            raise ConfigurationError("Configure at least one provider")
        if not isinstance(raw_models, dict) or not raw_models:
            raise ConfigurationError("Configure at least one model")
        providers: dict[str, Provider] = {}
        for name, item in raw_providers.items():
            if not isinstance(item, dict) or not _NAME.fullmatch(name):
                raise ConfigurationError("Provider entry must be a named table")
            url = item.get("base_url")
            if not isinstance(url, str):
                raise ConfigurationError("Provider requires a base URL")
            auth = item.get("auth", "bearer")
            if not isinstance(auth, str) or auth not in _AUTH:
                raise ConfigurationError("auth must be bearer, api-key, or x-api-key")
            version = item.get("anthropic_version", "2023-06-01")
            if not isinstance(version, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", version):
                raise ConfigurationError("anthropic_version must be a date")
            key = _env_secret(env, item.get("api_key_env", ""))
            providers[name] = Provider(validate_base_url(url), auth, key, version)
        models: dict[str, Model] = {}
        for alias, item in raw_models.items():
            if not isinstance(item, dict) or not _NAME.fullmatch(alias):
                raise ConfigurationError("Model alias must be a non-empty identifier")
            provider, model = item.get("provider"), item.get("upstream_model")
            protocols = item.get("protocols")
            if not isinstance(provider, str) or provider not in providers:
                raise ConfigurationError("Model refers to an unknown provider")
            if not isinstance(model, str) or not _NAME.fullmatch(model):
                raise ConfigurationError("Model requires a valid upstream model identifier")
            if not isinstance(protocols, list) or not protocols or not all(
                isinstance(p, str) and p in PROTOCOLS for p in protocols
            ):
                raise ConfigurationError("Model protocols must be chat, responses, or messages")
            models[alias] = Model(provider, model, frozenset(protocols))
        return cls(token, MappingProxyType(providers), MappingProxyType(models), limit, float(timeout))
