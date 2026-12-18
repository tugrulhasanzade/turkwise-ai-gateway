import copy
import json
import unittest

from fastapi.testclient import TestClient
import httpx

from turkwise_ai_gateway.config import ConfigurationError, Settings, validate_base_url
from turkwise_ai_gateway.gateway import create_app

ENV = {
    "TW_GATEWAY_TOKEN": "local-test-token-for-unit-tests",
    "TEST_PROVIDER_KEY": "mock-upstream-key",
    "TEST_MESSAGES_KEY": "mock-messages-key",
}
HEADER = {"Authorization": "Bearer " + ENV["TW_GATEWAY_TOKEN"]}
RAW = {
    "server": {"max_request_bytes": 1024},
    "providers": {
        "a": {"base_url": "https://example.invalid/openai/v1",
              "auth": "api-key", "api_key_env": "TEST_PROVIDER_KEY"},
        "b": {"base_url": "https://example.invalid/v1",
              "auth": "x-api-key", "api_key_env": "TEST_MESSAGES_KEY"},
    },
    "models": {
        "chat": {"provider": "a", "upstream_model": "test-deployment",
                 "protocols": ["chat", "responses"]},
        "message": {"provider": "b", "upstream_model": "test-messages",
                    "protocols": ["messages"]},
    },
}


class ConfigurationTests(unittest.TestCase):
    def test_valid_config_hides_secrets(self):
        settings = Settings.from_mapping(RAW, ENV)
        self.assertNotIn(ENV["TW_GATEWAY_TOKEN"], repr(settings))
        self.assertNotIn(ENV["TEST_PROVIDER_KEY"], repr(settings))
        self.assertEqual(settings.models["chat"].provider, "a")

    def test_missing_secret(self):
        with self.assertRaises(ConfigurationError):
            Settings.from_mapping(RAW, {})

    def test_short_gateway_secret(self):
        with self.assertRaises(ConfigurationError):
            Settings.from_mapping(RAW, {**ENV, "TW_GATEWAY_TOKEN": "short"})

    def test_reject_unsafe_url(self):
        for url in ("http://example.invalid/v1", "https://u:p@example.invalid",
                    "https://example.invalid/v1?q=token", "https://example.invalid/#fragment",
                    "https://example.invalid:bad"):
            with self.subTest(url=url), self.assertRaises(ConfigurationError):
                validate_base_url(url)
        self.assertEqual(validate_base_url("http://127.0.0.1:8200/"), "http://127.0.0.1:8200")

    def test_bad_protocol(self):
        raw = copy.deepcopy(RAW)
        raw["models"]["chat"]["protocols"] = ["unknown"]
        with self.assertRaises(ConfigurationError):
            Settings.from_mapping(raw, ENV)

    def test_missing_provider(self):
        raw = copy.deepcopy(RAW)
        raw["models"]["chat"]["provider"] = "missing"
        with self.assertRaises(ConfigurationError):
            Settings.from_mapping(raw, ENV)


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.response_status = 200
        self.redirect = False
        self.fail_connection = False

        def mock(request):
            self.requests.append(request)
            if self.fail_connection:
                raise httpx.ConnectError("mock connection", request=request)
            if self.redirect:
                return httpx.Response(302, headers={"Location": "https://other.invalid"})
            if self.response_status != 200:
                return httpx.Response(self.response_status, json={"error": ENV["TEST_PROVIDER_KEY"]})
            data = json.loads(request.content)
            if data.get("stream"):
                return httpx.Response(
                    200, headers={"Content-Type": "text/event-stream"},
                    content=b'data: {"delta":"hello"}\n\ndata: [DONE]\n\n'
                )
            return httpx.Response(200, json={"forwarded": data})

        self.client = TestClient(create_app(
            Settings.from_mapping(RAW, ENV), transport=httpx.MockTransport(mock)
        ))
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    def test_health(self):
        self.assertEqual(self.client.get("/health").json(), {"status": "ok"})

    def test_protected_routes(self):
        for path in ["/v1/models", "/gateway/routes"]:
            self.assertEqual(self.client.get(path).status_code, 401)
        self.assertEqual(self.client.post("/v1/chat/completions", json={}).status_code, 401)
        self.assertEqual(len(self.requests), 0)

    def test_model_listing(self):
        result = self.client.get("/v1/models", headers=HEADER).json()
        self.assertEqual([item["id"] for item in result["data"]], ["chat", "message"])

    def test_route_listing(self):
        result = self.client.get("/gateway/routes", headers=HEADER).json()
        self.assertEqual(result["models"][0]["protocols"], ["chat", "responses"])

    def test_chat_route(self):
        payload = {"model": "chat", "messages": [{"role": "user", "content": "hello"}],
                   "tools": [{"type": "function", "function": {"name": "example"}}]}
        result = self.client.post("/v1/chat/completions", json=payload, headers={
            **HEADER, "x-extra-client-header": "never-forward"
        })
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["forwarded"], {**payload, "model": "test-deployment"})
        request = self.requests[0]
        self.assertEqual(str(request.url), "https://example.invalid/openai/v1/chat/completions")
        self.assertEqual(request.headers["api-key"], ENV["TEST_PROVIDER_KEY"])
        self.assertNotIn("authorization", request.headers)
        self.assertNotIn("x-extra-client-header", request.headers)

    def test_responses_route(self):
        result = self.client.post("/v1/responses", json={"model": "chat", "input": "hello"}, headers=HEADER)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(self.requests[0].url.path, "/openai/v1/responses")

    def test_messages_route(self):
        response = self.client.post("/v1/messages", json={"model": "message"}, headers={
            "x-api-key": ENV["TW_GATEWAY_TOKEN"], "anthropic-beta": "test-beta-2026-01-01"
        })
        self.assertEqual(response.status_code, 200)
        req = self.requests[0]
        self.assertEqual(req.url.path, "/v1/messages")
        self.assertEqual(req.headers["x-api-key"], ENV["TEST_MESSAGES_KEY"])
        self.assertEqual(req.headers["anthropic-version"], "2023-06-01")
        self.assertEqual(req.headers["anthropic-beta"], "test-beta-2026-01-01")

    def test_wrong_credential(self):
        result = self.client.post("/v1/chat/completions", json={"model": "chat"},
                                  headers={"Authorization": "Bearer wrong"})
        self.assertEqual(result.status_code, 401)
        self.assertFalse(self.requests)

    def test_dual_credential_rejected(self):
        result = self.client.post("/v1/chat/completions", json={"model": "chat"},
                                  headers={**HEADER, "x-api-key": ENV["TW_GATEWAY_TOKEN"]})
        self.assertEqual(result.status_code, 401)
        self.assertFalse(self.requests)

    def test_unknown_model(self):
        result = self.client.post("/v1/chat/completions", json={"model": "hidden"}, headers=HEADER)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.json()["error"]["code"], "unknown_model")
        self.assertFalse(self.requests)

    def test_protocol_mismatch(self):
        result = self.client.post("/v1/messages", json={"model": "chat"}, headers=HEADER)
        self.assertEqual(result.status_code, 400)
        self.assertEqual(result.json()["type"], "error")
        self.assertFalse(self.requests)

    def test_oversized_request(self):
        result = self.client.post("/v1/chat/completions", json={"model": "chat", "input": "x"*2048},
                                  headers=HEADER)
        self.assertEqual(result.status_code, 413)
        self.assertFalse(self.requests)

    def test_invalid_json(self):
        for payload in ('[]', '{"model":', '{"model":"chat","stream":"true"}',
                        '{"model":"chat","temperature":NaN}', '{"model":"chat","temperature":1e999}'):
            with self.subTest(payload=payload):
                result = self.client.post("/v1/chat/completions", content=payload, headers=HEADER)
                self.assertEqual(result.status_code, 400)
        self.assertFalse(self.requests)

    def test_upstream_error_is_sanitized(self):
        self.response_status = 429
        result = self.client.post("/v1/chat/completions", json={"model": "chat"}, headers=HEADER)
        self.assertEqual(result.status_code, 429)
        self.assertNotIn(ENV["TEST_PROVIDER_KEY"], result.text)

    def test_no_redirects(self):
        self.redirect = True
        result = self.client.post("/v1/chat/completions", json={"model": "chat"}, headers=HEADER)
        self.assertEqual(result.status_code, 502)
        self.assertEqual(len(self.requests), 1)

    def test_transport_error(self):
        self.fail_connection = True
        result = self.client.post("/v1/chat/completions", json={"model": "chat"}, headers=HEADER)
        self.assertEqual(result.status_code, 502)

    def test_stream(self):
        with self.client.stream("POST", "/v1/chat/completions", headers=HEADER,
                                json={"model": "chat", "stream": True}) as result:
            self.assertEqual(result.status_code, 200)
            self.assertIn("text/event-stream", result.headers["content-type"])
            self.assertIn("data: [DONE]", "".join(result.iter_text()))


if __name__ == "__main__":
    unittest.main()
