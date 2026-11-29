import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from dpe.errors import DPEError
from dpe.runtime.providers import select_provider


@pytest.mark.parametrize("name", ["anthropic", "openai_compatible"])
def test_111_provider_requests(name, monkeypatch):
    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append((self.path, self.headers, json.loads(
                self.rfile.read(int(self.headers["Content-Length"]))
            )))
            status = [429, 200, 401][len(requests) - 1]
            self.send_response(status)
            self.end_headers()
            body = {"error": {"message": "invalid test-secret"}}
            if status == 200:
                body = ({"content": [{"type": "text", "text": "ok"}]} if name == "anthropic"
                        else {"choices": [{"message": {"content": "ok"}}]})
            self.wfile.write(json.dumps(body).encode())

    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.delenv("DPE_MODEL", raising=False)
    with pytest.raises(DPEError, match="DPE_MODEL"):
        select_provider(name)
    monkeypatch.setenv("DPE_MODEL", "test")
    for key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "DPE_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    with pytest.raises(DPEError, match="missing API key"):
        select_provider(name)
    monkeypatch.setenv("ANTHROPIC_API_KEY" if name == "anthropic" else "DPE_API_KEY",
                       "test-secret")
    monkeypatch.setattr("dpe.runtime.providers.time.sleep", lambda seconds: None)
    provider = select_provider(name)
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        path = "/v1/messages" if name == "anthropic" else "/v1/chat/completions"
        assert provider.url.endswith(path)
        provider.url = f"http://127.0.0.1:{server.server_port}{path}"
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            messages = [{"role": "user", "content": "hello"}]
            assert provider.generate("rules", messages, 50, 0) == "ok"
            with pytest.raises(DPEError, match=r"401: invalid \[redacted\]"):
                provider.generate("rules", messages, 50, 0)
        finally:
            server.shutdown()
            worker.join()
    route, headers, body = requests[1]
    assert route == path and body["model"] == "test"
    assert body["max_tokens"] == 50 and body["temperature"] == 0
    if name == "anthropic":
        assert headers["x-api-key"] == "test-secret"
        assert headers["anthropic-version"] == "2023-06-01"
        assert body["system"] == "rules" and body["messages"] == messages
    else:
        assert headers["Authorization"] == "Bearer test-secret"
        assert body["messages"] == [{"role": "system", "content": "rules"}, *messages]


def test_112_external_network_blocked():
    with pytest.raises(AssertionError, match="external network disabled"):
        socket.getaddrinfo("example.invalid", 443)
    with socket.socket() as sock, pytest.raises(AssertionError, match="external network disabled"):
        sock.connect(("192.0.2.1", 443))
