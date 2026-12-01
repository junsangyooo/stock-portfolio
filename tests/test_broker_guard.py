"""The conftest guard: no test may reach a live API, the gateway, Discord or claude CLI."""
import socket

import pytest

from src.core import notify
from src.core.llm import ClaudeCliBackend
from src.market.source import stockinfo_source
from tests.fake_gateway import FakeGateway


@pytest.fixture(autouse=True)
def _no_socket(monkeypatch):
    """Belt and braces: were the guard under test broken, these requests would
    fail here with another error instead of leaving the machine."""
    def _refuse(*a, **k):
        raise OSError("socket blocked in test_broker_guard")

    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse)


def test_outside_http_is_blocked(monkeypatch):
    """DART answers with the live key on a laptop."""
    from src.market.source import dart_source
    monkeypatch.setattr(dart_source, "_api_key", lambda: "k")
    with pytest.raises(RuntimeError, match="test reached the live broker: GET"):
        dart_source.DartSource()._finstate("00126380", 2025, "11011", "CFS")


def test_the_gateway_is_a_fake():
    """The real client reads the server's files and calls its address."""
    assert isinstance(stockinfo_source.client(), FakeGateway)


def test_discord_is_unplugged(monkeypatch):
    posted = []
    monkeypatch.setattr(notify.httpx, "post",
                        lambda *a, **k: posted.append(a) or None)
    assert notify.send("x") is False
    assert notify.send_embed("t") is False
    assert posted == []


def test_claude_cli_is_blocked(monkeypatch):
    monkeypatch.setattr(ClaudeCliBackend, "__init__", lambda self, *a, **k: None)
    with pytest.raises(RuntimeError, match="test reached claude CLI"):
        ClaudeCliBackend().call("system", "user")
