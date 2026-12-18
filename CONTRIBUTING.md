# Contributing

Issues and pull requests are welcome once the project is published. Describe
the use case and how to reproduce a problem with synthetic data. Check for
existing issues and never include provider keys, private URLs, customer data,
or confidential model responses.

1. Create a branch for a focused change.
2. Install the project with `pip install -e '.[mcp]'`.
3. Add tests for changed behavior and run
   `python -m unittest discover -s tests -v`.
4. Update documentation as needed.
5. Submit a pull request explaining behavior, tests and tradeoffs.

Keep protocol boundaries explicit. No real provider credentials, network calls,
telemetry, automatic retries or fallbacks in tests. Contributions are under the
project's MIT license unless explicitly agreed otherwise.
