# Security

This project is an early-stage local gateway, not a hardened multi-tenant
service. The single gateway token grants access to all configured models.
Bind to loopback by default; isolate networks and terminate TLS if exposing
it beyond that boundary. Apply appropriate rate limits, budgets and monitoring
outside this gateway. The operator controls trusted upstream destinations.
Requests and generated results go to those upstream providers.

Keep keys in a secret store or environment, use strong unique gateway tokens,
and rotate any exposed credential promptly. Do not post secrets or vulnerability
details in public issues. Ask the maintainers for a private reporting channel
or use GitHub private vulnerability reporting if it is enabled. We do not
promise a specific response time or a security audit.
