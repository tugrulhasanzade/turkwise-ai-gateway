# TurkWise AI Gateway

A small, self-hosted Python gateway for teams that use more than one model API.
Configure local aliases once, keep provider credentials on the gateway, and use
native OpenAI-compatible Chat Completions, Responses, or Anthropic Messages
routes. An optional local MCP bridge exposes configured models as tools to an
MCP client.

**Status:** early development (0.1.0, unreleased). Not production-audited.
Provider behavior is tested against simulated HTTP endpoints; real deployments
need their own compatibility, security, cost and latency tests.

## What it does

- Maps an explicit model alias to an operator-configured provider and model ID.
- Supports JSON request/response forwarding and server-sent event streams.
- Keeps provider credentials separate from client credentials, reads secrets
  from environment variables, and rejects unknown model aliases.
- Provides model discovery and two local stdio MCP tools.
- Does not store conversations or deliberately log request bodies.
- Does not translate API protocols, execute model tools, issue subscriptions,
  increase model quota, or avoid provider billing. Use only authorized APIs.

## Quick start

Python 3.11 or newer is required.

```sh
python -m venv .venv
source .venv/bin/activate
pip install -e '.[mcp]'
cp config.example.toml gateway.toml
export TW_GATEWAY_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
```

Edit `gateway.toml` with the actual Azure resource URL and deployment name.
Set `AZURE_OPENAI_API_KEY` securely in your environment or secret manager.
Enable other providers only if you have credentials and compatible endpoints.
Never commit real configuration or secrets.

```sh
tw-gateway check
tw-gateway serve
```

In another terminal with the same gateway token securely loaded:

```sh
curl -s http://127.0.0.1:8200/health
curl -s http://127.0.0.1:8200/gateway/routes \
  -H "Authorization: Bearer $TW_GATEWAY_TOKEN"
curl -s http://127.0.0.1:8200/v1/chat/completions \
  -H "Authorization: Bearer $TW_GATEWAY_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"model":"azure-chat","messages":[{"role":"user","content":"Hello"}],"stream":false}'
```

The last command invokes a real upstream model and can incur charges.

To use another provider, set its base URL **including the required API prefix**
(e.g. a v1 prefix), credential environment variable, authentication header
format, and one or more aliases. Native request schemas must match the
provider's chosen protocol. Chat Completions and Responses are different
protocols even when offered by the same endpoint.

| Route | Purpose |
| --- | --- |
| GET /health | Unauthenticated process health; no upstream check |
| GET /v1/models | Authenticated alias discovery |
| GET /gateway/routes | Authenticated protocol discovery |
| POST /v1/chat/completions | Chat Completions request forwarding |
| POST /v1/responses | Responses request forwarding |
| POST /v1/messages | Messages request forwarding |

Use the alias in the JSON model field. For Messages, either Bearer or x-api-key
authenticates to the gateway; configure the upstream independently. The gateway
passes compatible native fields through, including tool definitions and images,
but does not guarantee support for every upstream feature. In-stream provider
errors may appear in the provider's SSE format.

## MCP

Install the optional extra, run the gateway, and register the
`tw-gateway-mcp` command as a local **stdio** MCP server in your client.
Set `TW_GATEWAY_URL` (defaults to http://127.0.0.1:8200) and supply
`TW_GATEWAY_TOKEN` through the client's secure environment configuration.
The tools are `list_models` and `ask_chat(model, prompt)`. The latter uses
Chat Completions and can incur API charges. This is an MCP tool integration;
it is not a drop-in provider for every coding agent or its subscription.

## Docker (optional)

Build the image, configure your secrets in the environment file locally
(with restricted permissions), and mount your configuration read-only:

```sh
docker build -t turkwise-ai-gateway .
docker run --rm -p 127.0.0.1:8200:8200 --env-file .env \
  -v "$(pwd)/gateway.toml:/app/gateway.toml:ro" turkwise-ai-gateway
```

A container must bind internally to all interfaces for the published local
port. Do not expose it directly to the public internet. See
[architecture](docs/architecture.md) for the security boundary.

## Tests (no live API keys or charges)

```sh
python -m unittest discover -s tests -v
```

HTTP tests use an in-process mock provider, including validation, authentication,
routing, error sanitization and SSE. No external account is required.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), and
[CHANGELOG.md](CHANGELOG.md). MIT license.
