import pytest
from unittest.mock import patch, MagicMock
from src.daily_digest.pusher import TelegramPusher


def test_send_disabled_returns_false():
    p = TelegramPusher(enabled=False)
    assert p.send("test") is False


def test_send_success(monkeypatch):
    calls = []
    def fake_post(url, json=None, timeout=None):
        calls.append((url, json))
        r = MagicMock()
        r.status_code = 200
        r.json.return_value = {"ok": True}
        return r
    monkeypatch.setattr("src.daily_digest.pusher.requests.post", fake_post)
    p = TelegramPusher(bot_token="fake_token", chat_id="12345", enabled=True, max_length=4000)
    assert p.send("hello") is True
    assert len(calls) == 1


def test_send_long_message_splits(monkeypatch):
    calls = []
    def fake_post(url, json=None, timeout=None):
        calls.append(url)
        r = MagicMock()
        r.status_code = 200
        r.json.return_value = {"ok": True}
        return r
    monkeypatch.setattr("src.daily_digest.pusher.requests.post", fake_post)
    p = TelegramPusher(bot_token="fake_token", chat_id="12345", enabled=True, max_length=10)
    long_msg = "A" * 50
    assert p.send(long_msg) is True
    assert len(calls) == 5


def test_send_retry_on_failure(monkeypatch):
    attempt = [0]
    def fake_post(url, json=None, timeout=None):
        attempt[0] += 1
        r = MagicMock()
        if attempt[0] < 3:
            r.status_code = 500
            raise Exception("timeout")
        r.status_code = 200
        r.json.return_value = {"ok": True}
        return r
    monkeypatch.setattr("src.daily_digest.pusher.requests.post", fake_post)
    p = TelegramPusher(bot_token="fake_token", chat_id="12345", enabled=True, max_length=4000, retry_count=3, retry_interval=0)
    assert p.send("test") is True
    assert attempt[0] == 3
