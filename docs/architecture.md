# Architecture and boundaries

```text
API client (gateway token)  --->  FastAPI gateway
                                      |
Local MCP client  --->  stdio bridge  |
                                      v
                            allowlisted alias and protocol
                                      |
                                      v
                           operator-configured provider URL
                             (provider-specific API key)
```

The operator configures destination URLs, key references and API protocols.
Clients select only from known model aliases. The gateway changes the model
identifier, constructs provider-specific headers and sends the request to the
native provider path. It does not forward arbitrary client headers or follow
redirects. A bounded request body and HTTP timeout reduce some resource risks.
Responses are forwarded in JSON or event streams; non-success HTTP bodies are
replaced with a generic error. No conversation datastore is included.

The operator trusts the upstream URL and the upstream provider's handling of
inputs, outputs and tool-related features. This is not a general SSRF defense
against malicious operators, a data-loss prevention tool, a content filter, or
a billing cap. A single shared gateway token is not tenant isolation. Streaming
duration, concurrency, response volume, provider quotas and distributed rate
limits need controls in the deployment layer. Test model capabilities and
provider contracts separately. An upstream may itself call tools or fetch
remote resources as part of its supported API, so configure those capabilities
appropriately. No protocol conversion or automatic provider fallback is done.
