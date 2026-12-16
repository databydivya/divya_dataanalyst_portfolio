"""Minimal Gemini REST client (stdlib only) with pacing, backoff and a disk cache.

- The API key is read from the GEMINI_API_KEY environment variable or the
  repo-root .env. It is sent only in the x-goog-api-key header. It is never
  printed, logged, cached or put in an exception message.
- Calls are paced by a 60 s sliding window: at most 14 calls and 200K tokens per minute
  (estimated before the call, corrected after). Per-minute 429s get exponential backoff.
  A daily-quota 429 raises DailyQuotaExceeded so the caller can stop, keep the
  cache, and resume after the reset.
- Every call's token usage goes to the cache (per case) and to calls.jsonl.
"""
from __future__ import annotations

import hashlib
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = Path(__file__).resolve().parents[1] / "cache"
API = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

MAIN_MODEL = "gemini-3.5-flash-lite"   # 15 RPM / 500 RPD
JUDGE_MODEL = "gemini-3.8-flash"       # 5 RPM / 20 RPD, final evaluation run only
RPM = {MAIN_MODEL: 15, JUDGE_MODEL: 5}
# Our own ceilings, kept under the published limits (15 RPM, 250K TPM) with headroom.
CALLS_PER_MIN = {MAIN_MODEL: 14, JUDGE_MODEL: 4}
TOKENS_PER_MIN = 200_000
IMAGE_TOKENS = 260          # per inline image up to 768 px (Gemini counts 258)
OUTPUT_RESERVE = 2_000      # expected output tokens per call, until the real count is known


def estimate_tokens(system: str, prompt: str, n_images: int) -> int:
    """Conservative pre-call estimate: ~4 characters per text token, plus images and output."""
    return (len(system) + len(prompt)) // 4 + n_images * (IMAGE_TOKENS + 10) + OUTPUT_RESERVE


class Pacer:
    """Sliding 60-second window over calls and tokens. wait(estimate) blocks until one more
    call AND `estimate` more tokens both fit; record() replaces the estimate with the real count.
    clock/sleep are injectable for tests."""

    def __init__(self, calls_per_min: int, tokens_per_min: int, clock=time.monotonic, sleep=time.sleep,
                 window: float = 60.0):
        self.calls_per_min, self.tokens_per_min = calls_per_min, tokens_per_min
        self.clock, self.sleep, self.window = clock, sleep, window
        self.events: list[list] = []   # [timestamp, tokens]
        self.waited = 0.0

    def _trim(self, now: float) -> None:
        self.events = [e for e in self.events if e[0] > now - self.window]

    def wait(self, estimate: int) -> list:
        estimate = min(estimate, self.tokens_per_min)   # a single oversized call still gets to run alone
        while True:
            now = self.clock()
            self._trim(now)
            used = sum(e[1] for e in self.events)
            if len(self.events) < self.calls_per_min and used + estimate <= self.tokens_per_min:
                ev = [now, estimate]
                self.events.append(ev)
                return ev
            # sleep until enough of the oldest events leave the window
            need_calls = len(self.events) - self.calls_per_min + 1
            need_tokens = used + estimate - self.tokens_per_min
            freed, until = 0, self.events[0][0]
            for i, (t, tok) in enumerate(self.events):
                freed += tok
                until = t
                if i + 1 >= need_calls and freed >= need_tokens:
                    break
            delay = max(until + self.window - now, 0.0) + 0.05
            self.waited += delay
            self.sleep(delay)

    @staticmethod
    def record(ev: list, actual_tokens: int | None) -> None:
        if actual_tokens:
            ev[1] = actual_tokens


class LLMError(Exception):
    pass


class MissingKey(LLMError):
    pass


class DailyQuotaExceeded(LLMError):
    pass


def _ssl_context() -> ssl.SSLContext:
    """Verified TLS using certifi's CA bundle, so it works on any machine
    (some Python installs ship without CA certificates). Verification stays on."""
    import certifi
    return ssl.create_default_context(cafile=certifi.where())


def load_api_key() -> str:
    key = os.environ.get("GEMINI_API_KEY")
    env = REPO_ROOT / ".env"
    if not key and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if sep and name.strip() == "GEMINI_API_KEY":
                key = value.strip().strip('"').strip("'")
    if not key:
        raise MissingKey("GEMINI_API_KEY not set")
    return key


@dataclass
class Usage:
    prompt_tokens: int = 0
    output_tokens: int = 0
    thoughts_tokens: int = 0
    total_tokens: int = 0

    @classmethod
    def from_response(cls, body: dict) -> "Usage":
        u = body.get("usageMetadata", {})
        return cls(u.get("promptTokenCount", 0), u.get("candidatesTokenCount", 0),
                   u.get("thoughtsTokenCount", 0), u.get("totalTokenCount", 0))


class GeminiClient:
    def __init__(self, model: str = MAIN_MODEL, rpm: int | None = None, max_retries: int = 5,
                 enabled: bool = True):
        if model == JUDGE_MODEL and not os.environ.get("ALLOW_JUDGE_MODEL"):
            # Decision: gemini-3.8-flash stays off until the one final evaluation run.
            raise LLMError("judge model is disabled until the final evaluation run (set ALLOW_JUDGE_MODEL=1)")
        self.model = model
        self.interval = 60.0 / (rpm or RPM.get(model, 15))
        self.max_retries = max_retries
        self.pacer = Pacer(rpm or CALLS_PER_MIN.get(model, 14), TOKENS_PER_MIN)
        self._key = load_api_key() if enabled else None
        self.calls_log = CACHE_DIR / "calls.jsonl"
        self._ctx = _ssl_context()

    def _post(self, body: dict) -> dict:
        req = urllib.request.Request(
            API.format(model=self.model), data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": self._key}, method="POST")
        with urllib.request.urlopen(req, timeout=180, context=self._ctx) as resp:
            return json.loads(resp.read())

    def generate_json(self, system: str, prompt: str, tag: str,
                      images: list[tuple[str, str]] | None = None) -> tuple[object, Usage, str]:
        """Return (parsed JSON, usage, call_id). `images` = [(label, jpeg_base64)],
        each sent after a text part naming it. Raises LLMError subclasses."""
        if self._key is None:
            raise MissingKey("client disabled")
        parts = [{"text": prompt}]
        for label, b64 in images or []:
            parts += [{"text": f"[{label}]"}, {"inline_data": {"mime_type": "image/jpeg", "data": b64}}]
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": parts}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"},
        }
        delay = self.interval
        estimate = estimate_tokens(system, prompt, len(images or []))
        for attempt in range(self.max_retries + 1):
            ev = self.pacer.wait(estimate)
            try:
                out = self._post(body)
                self.pacer.record(ev, (out.get("usageMetadata") or {}).get("totalTokenCount"))
                break
            except urllib.error.HTTPError as e:
                detail = e.read().decode(errors="replace")[:2000]
                if e.code == 429:
                    if "PerDay" in detail or "per day" in detail.lower():
                        raise DailyQuotaExceeded(f"daily quota reached for {self.model}") from None
                    if attempt < self.max_retries:
                        time.sleep(delay)
                        delay *= 2
                        continue
                if e.code >= 500 and attempt < self.max_retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise LLMError(f"HTTP {e.code} from {self.model}: {detail[:300]}") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt < self.max_retries:
                    time.sleep(delay)
                    delay *= 2
                    continue
                raise LLMError(f"network error: {type(e).__name__}: {getattr(e, 'reason', '')}") from None
        usage = Usage.from_response(out)
        call_id = hashlib.sha1(f"{tag}{time.time()}".encode()).hexdigest()[:12]
        try:
            text = "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"])
            parsed = json.loads(text)
            ok = True
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            ok, err = False, type(e).__name__
        # Log every billed call, including ones whose answer cannot be parsed.
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        with open(self.calls_log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"call_id": call_id, "model": self.model, "tag": tag,
                                 "time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 **usage.__dict__, **({} if ok else {"unparseable": True})}) + "\n")
        if not ok:
            raise LLMError(f"unparseable response: {err}")
        return parsed, usage, call_id


def cache_path(namespace: str, case_id: str) -> Path:
    return CACHE_DIR / namespace / f"{case_id}.json"


def read_cache(namespace: str, case_id: str, input_hash: str) -> dict | None:
    p = cache_path(namespace, case_id)
    if not p.exists():
        return None
    entry = json.loads(p.read_text(encoding="utf-8"))
    return entry if entry.get("input_hash") == input_hash else None


def write_cache(namespace: str, case_id: str, entry: dict) -> None:
    p = cache_path(namespace, case_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(entry, indent=1, ensure_ascii=False), encoding="utf-8")


def stable_hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]
