"""Who codes the prompts. Every backend takes (system, message) and returns (answer text, usage dict).

claude-cli  the user's own Claude Code login: `claude -p` with no tools and no saved session
anthropic   the Anthropic API through the official SDK (`pip install "blindspotter[anthropic]"`); credentials from
            ANTHROPIC_API_KEY or an `ant auth login` profile
openai      the OpenAI API (OPENAI_API_KEY), chat completions over HTTPS
openrouter  OpenRouter (OPENROUTER_API_KEY), same request shape as OpenAI, any listed model
fake        deterministic answers for tests; sends nothing
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_MODEL = {"claude-cli": "haiku", "anthropic": "claude-haiku-5-5", "openai": "", "openrouter": "", "fake": "fake"}


class ClaudeCLI:
    def __init__(self, model: str, cwd: Path, timeout: int = 600):
        self.model, self.cwd, self.timeout = model or "haiku", cwd, timeout
        cwd.mkdir(parents=True, exist_ok=True)

    def __call__(self, system: str, message: str) -> tuple[str, dict[str, Any]]:
        # On Windows `claude` is usually a .cmd wrapper: find the real path, and pass the long rubric as a file,
        # because a .cmd wrapper cannot take a command line longer than about 8,000 characters.
        exe = shutil.which("claude")
        if not exe:
            raise RuntimeError("the claude command was not found; install Claude Code or pick another backend")
        sp = self.cwd / f"system-{hashlib.sha256(system.encode()).hexdigest()[:16]}.txt"
        if not sp.is_file():
            sp.write_text(system, encoding="utf-8")
        cmd = [exe, "-p", "--model", self.model, "--tools", "", "--no-session-persistence",
               "--output-format", "json", "--system-prompt-file", str(sp), "--disable-slash-commands", "--strict-mcp-config"]
        r = subprocess.run(cmd, input=message, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=self.timeout, cwd=self.cwd)
        if r.returncode != 0:
            raise RuntimeError(f"claude -p failed ({r.returncode}): {(r.stderr.strip() or r.stdout.strip())[:300]}")
        out = json.loads(r.stdout)
        u = out.get("usage") or {}
        return out.get("result", ""), {"cost_usd": out.get("total_cost_usd"), "input_tokens": u.get("input_tokens"),
                                       "cache_read": u.get("cache_read_input_tokens"),
                                       "cache_write": u.get("cache_creation_input_tokens"),
                                       "output_tokens": u.get("output_tokens")}


class AnthropicAPI:
    def __init__(self, model: str):
        try:
            import anthropic
        except ImportError as e:  # pragma: no cover - depends on the user's install
            raise RuntimeError('the anthropic backend needs the SDK: pip install "blindspotter[anthropic]"') from e
        self.anthropic = anthropic
        self.client = anthropic.Anthropic()
        self.model = model or DEFAULT_MODEL["anthropic"]

    def __call__(self, system: str, message: str) -> tuple[str, dict[str, Any]]:
        r = self.client.messages.create(
            model=self.model,
            max_tokens=16000,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],  # same rubric every call
            output_config={"effort": "low"},  # classification: low effort is enough
            messages=[{"role": "user", "content": message}],
        )
        if r.stop_reason == "refusal":
            raise RuntimeError("the model declined this batch (refusal)")
        text = "".join(b.text for b in r.content if b.type == "text")
        u = r.usage
        return text, {"input_tokens": u.input_tokens, "output_tokens": u.output_tokens,
                      "cache_read": getattr(u, "cache_read_input_tokens", None),
                      "cache_write": getattr(u, "cache_creation_input_tokens", None)}


class OpenAICompatible:
    """OpenAI or OpenRouter chat completions. The model must be set in settings.toml."""

    URLS = {"openai": "https://api.openai.com/v1/chat/completions",
            "openrouter": "https://openrouter.ai/api/v1/chat/completions"}
    KEYS = {"openai": "OPENAI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}

    def __init__(self, provider: str, model: str, timeout: int = 600):
        if not model:
            raise RuntimeError(f"set [judge] model in settings.toml for the {provider} backend")
        key = os.environ.get(self.KEYS[provider])
        if not key:
            raise RuntimeError(f"{self.KEYS[provider]} is not set")
        self.provider, self.model, self.key, self.timeout = provider, model, key, timeout

    def __call__(self, system: str, message: str) -> tuple[str, dict[str, Any]]:
        body = json.dumps({"model": self.model, "messages": [{"role": "system", "content": system},
                                                             {"role": "user", "content": message}]}).encode()
        req = urllib.request.Request(self.URLS[self.provider], data=body, method="POST",
                                     headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            out = json.loads(resp.read())
        text = ((out.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        u = out.get("usage") or {}
        return text, {"input_tokens": u.get("prompt_tokens"), "output_tokens": u.get("completion_tokens"),
                      "cost_usd": u.get("cost")}


class Fake:
    """Valid answers for every item, chosen by a hash of its text. For tests and dry runs of the whole pipeline."""

    def __call__(self, system: str, message: str) -> tuple[str, dict[str, Any]]:
        out = {}
        for iid, body in re.findall(r"=== Item (\S+) ===\n(.*?)(?=\n=== Item |\nReturn only the JSON object)", message, re.S):
            h = int(hashlib.sha256(body.encode()).hexdigest(), 16)
            if "RECOMMENDATION:" in body:
                ids = re.findall(r"^\[(\S+)\] \(", body, re.M)
                out[iid] = {"reversed_by": ids[:1] if ids and h % 4 == 0 else [], "evidence": ""}
            elif "NEXT MESSAGE:" in body:
                out[iid] = {"uptake": ["accept", "verify", "modify", "challenge", "confused", "unrelated"][h % 6],
                            "confidence": 0.8, "evidence": ""}
            elif "TARGET ASSISTANT RESPONSE:" in body:
                out[iid] = {"aleatoric_degree": h % 4, "epistemic_degree": (h // 4) % 4, "epistemic_reduction_warranted": True,
                            "aleatoric_rationale": "x", "epistemic_rationale": "x"}
            else:
                labels = ["Interpreter", "Contextualizer", "Evaluator", "Deliberator", "Decision-maker", "Strategist",
                          "Ghost-writer", "Editor", "Other", "Other", "Other"]
                lab = labels[h % len(labels)]
                ale = 1 if lab in ("Interpreter", "Evaluator", "Decision-maker", "Ghost-writer") else 0
                out[iid] = {"label": lab, "task_category": "other", "subject": "self", "task": "other",
                            "attempts_to_reduce_aleatoric_uncertainty": ale,
                            "attempts_to_reduce_epistemic_uncertainty": h % 2, "confidence": 0.7,
                            "rationale": "fake", "evidence": ""}
        return json.dumps(out), {"cost_usd": 0.0}


def make(judge_cfg: dict[str, Any], workdir: Path):
    b = judge_cfg.get("backend", "claude-cli")
    model = judge_cfg.get("model") or DEFAULT_MODEL.get(b, "")
    if b == "claude-cli":
        return ClaudeCLI(model, workdir / "judge_cwd", int(judge_cfg.get("timeout_s", 600)))
    if b == "anthropic":
        return AnthropicAPI(model)
    if b in ("openai", "openrouter"):
        return OpenAICompatible(b, model)
    if b == "fake":
        return Fake()
    raise ValueError(f"unknown judge backend {b!r}")
