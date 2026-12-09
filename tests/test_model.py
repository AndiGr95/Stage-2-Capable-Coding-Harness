"""The provider switch and the Claude reply handling (no real API call)."""

from types import SimpleNamespace

from harness.model import ClaudeModel, OllamaModel, make_model


def test_provider_switch(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")  # a fake key: nothing is sent
    assert isinstance(make_model({"provider": "ollama", "name": "qwen3:8b", "url": "http://x"}), OllamaModel)
    assert isinstance(make_model({"name": "qwen3:8b", "url": "http://x"}), OllamaModel)  # default
    claude = make_model({"provider": "claude", "name": "claude-opus-5-5"})
    assert isinstance(claude, ClaudeModel)


def test_claude_reply_keeps_only_the_json(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    model = ClaudeModel()
    sent = {}

    def fake_create(**kwargs):
        sent.update(kwargs)
        blocks = [SimpleNamespace(type="thinking", thinking=""),
                  SimpleNamespace(type="text", text='```json\n{"tool": "git_status", "args": {}}\n```')]
        return SimpleNamespace(content=blocks)

    monkeypatch.setattr(model.client.beta.messages, "create", fake_create)
    reply = model.ask([{"role": "system", "content": "RULES"}, {"role": "user", "content": "context"}])
    assert reply == '{"tool": "git_status", "args": {}}'
    assert sent["system"] == "RULES"
    assert sent["messages"] == [{"role": "user", "content": "context"}]
