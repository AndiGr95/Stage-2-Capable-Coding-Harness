"""Model clients. All have the same method: ask(messages) -> reply text."""

import json
import urllib.request

import anthropic


class OllamaModel:
    """A local model served by Ollama (https://ollama.com). No API key needed."""

    def __init__(self, name, url="http://localhost:11434", timeout=600):
        self.name = name
        self.url = url
        self.timeout = timeout

    def ask(self, messages):
        body = {
            "model": self.name,
            "messages": messages,
            "stream": False,
            "format": "json",               # Ollama forces the reply to be valid JSON
            "think": False,                 # "thinking" models (qwen3) are much faster without it
            "options": {"temperature": 0, "num_ctx": 8192},
        }
        request = urllib.request.Request(
            self.url + "/api/chat",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            return json.loads(response.read())["message"]["content"]


class ClaudeModel:
    """Claude through the Anthropic API. Needs credentials: the SDK reads the
    ANTHROPIC_API_KEY environment variable (or a login made with `ant auth login`)."""

    def __init__(self, name="claude-opus-5-5", effort="high"):
        self.name = name
        self.effort = effort
        self.client = anthropic.Anthropic()

    def ask(self, messages):
        # Claude takes the system prompt as its own parameter, not as a message.
        system = messages[0]["content"]
        rest = messages[1:]
        options = {
            "model": self.name,
            "max_tokens": 16000,
            "system": system,
            "messages": rest,
            "output_config": {"effort": self.effort},  # how hard the model thinks: low ... max
        }
        # If Claude declines a request, the API can retry it on a fallback model automatically.
        # Haiku has no fallback model (the API rejects the setting), so only add it for the others.
        if "haiku" not in self.name:
            options["betas"] = ["server-side-fallback-2026-07-01"]
            options["fallbacks"] = "default"
        response = self.client.beta.messages.create(**options)
        # The reply can contain thinking blocks and text blocks: keep only the text.
        text = "".join(block.text for block in response.content if block.type == "text")
        # Claude sometimes wraps the JSON in ```json fences: keep only the {...} part.
        start, end = text.find("{"), text.rfind("}")
        return text[start:end + 1] if start != -1 else text


def make_model(model_config):
    """Pick the model from config.json: "provider" is "ollama" or "claude"."""
    if model_config.get("provider", "ollama") == "claude":
        return ClaudeModel(model_config["name"], model_config.get("effort", "high"))
    return OllamaModel(model_config["name"], model_config["url"])


class ScriptedModel:
    """Returns prepared replies in order. Used by the tests (no model or API key needed)."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.received = []  # every list of messages the controller sent

    def ask(self, messages):
        self.received.append(messages)
        if not self.replies:
            return json.dumps({"tool": "finish", "args": {"summary": "script ended"}})
        reply = self.replies.pop(0)
        return reply if isinstance(reply, str) else json.dumps(reply)
