import hashlib
import json
import os
import re
import socket
import time
from pathlib import Path

_orig_getaddrinfo = socket.getaddrinfo
socket.getaddrinfo = lambda *args, **kwargs: [
    ai for ai in _orig_getaddrinfo(*args, **kwargs) if ai[0] == socket.AF_INET
] or _orig_getaddrinfo(*args, **kwargs)

from contextvars import ContextVar
from datetime import datetime
from typing import Literal, Any, List
from dotenv import load_dotenv
from pydantic import BaseModel, Field
from langchain_core.messages import AIMessage
from langchain_google_genai import ChatGoogleGenerativeAI

load_dotenv(override=True)
os.environ.pop("GOOGLE_API_KEY", None)

GEMINI_KEY = os.getenv("GEMINI_API_KEY", "").strip().strip('"').strip("'")
if not GEMINI_KEY:
    raise ValueError("GEMINI_API_KEY is missing or empty in your .env file!")
os.environ["GEMINI_API_KEY"] = GEMINI_KEY

USE_CLAUDE_BLOG = os.getenv("USE_CLAUDE_BLOG", "true").lower() == "true"
FREE_TIER_MODE = os.getenv("FREE_TIER_MODE", "true").lower() == "true"
SKIP_MEDIA = False
DRY_RUN = False

CACHE_DIR = Path(".cache")
_PROMPT_CACHE = {}


def _cache_file(model: str, prompt: str) -> Path:
    digest = hashlib.sha256(f"{model}\n{prompt}".encode("utf-8")).hexdigest()
    return CACHE_DIR / f"{digest}.json"

CURRENT_AGENT: ContextVar[str] = ContextVar("CURRENT_AGENT", default="Pre-Graph/Triage")
LAST_ACTIVE_AGENT: str = "Pre-Graph/Triage"

DEFAULT_FALLBACK_MODELS: List[str] = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3-flash",
]

# Top free-tier models from Google AI Studio (Gemini Free API)
FREE_TIER_MODELS: List[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-2.5-flash-lite",
]

FALLBACK_MODELS: List[str] = FREE_TIER_MODELS if FREE_TIER_MODE else DEFAULT_FALLBACK_MODELS
PRIMARY_MODEL = FALLBACK_MODELS[0] 

def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S")

def pace_call(seconds: float = 15.0):
    time.sleep(seconds)

def get_text_content(res) -> str:
    if isinstance(res.content, list):
        return "".join(
            part["text"] if isinstance(part, dict) and "text" in part else str(part)
            for part in res.content
        ).strip()
    return str(res.content).strip()

class CachedGemini(ChatGoogleGenerativeAI):
    def __init__(self, **kwargs: Any):
        kwargs.setdefault("timeout", 45)
        super().__init__(**kwargs)
    def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        agent_name = CURRENT_AGENT.get()

        if isinstance(input, str):
            clean = re.sub(r"\n\s+", "\n", input).strip()
            clean += "\nFORMAT RULE: Never use LaTeX math delimiters ($...$) or backslashes (\\sim, \\text). Write plain text like p95, ~15ms, <50ms, and 5xx."
        else:
            clean = input

        key = (self.model, clean)
        if isinstance(clean, str):
            if key in _PROMPT_CACHE:
                print(f"[{_ts()}] ⚡ CACHE HIT [{agent_name}] - 0 tokens", flush=True)
                return _PROMPT_CACHE[key]
            cache_path = _cache_file(self.model, clean)
            if cache_path.exists():
                try:
                    cached = json.loads(cache_path.read_text(encoding="utf-8"))
                    msg = AIMessage(content=cached["content"])
                    _PROMPT_CACHE[key] = msg
                    print(f"[{_ts()}] ⚡ DISK CACHE HIT [{agent_name}] - 0 tokens", flush=True)
                    return msg
                except Exception:
                    pass

        word_len = len(str(clean).split())
        if FREE_TIER_MODE:
            # Respect Google AI Studio free-tier RPM limits (5 RPM flagship / 15 RPM lite)
            is_lite = "lite" in self.model.lower()
            wait_sec = 4.5 if is_lite else (14.0 if word_len > 4000 else 12.2)
        else:
            wait_sec = 10.0 if word_len > 5000 else (6.0 if word_len > 3000 else 4.0)

        print(f"[{_ts()}] ⏳ LLM CALL [{agent_name}] | Model: {self.model} | Input: ~{word_len} words | Pacing: {wait_sec}s", flush=True)
        time.sleep(wait_sec)

        active_fallbacks = FREE_TIER_MODELS if FREE_TIER_MODE else FALLBACK_MODELS
        model_chain = [self.model] + [m for m in active_fallbacks if m != self.model]
        retryable = ["404", "NOT_FOUND", "429", "503", "504", "DEADLINE_EXCEEDED", "UNAVAILABLE", "overloaded", "timeout", "timed out"]
        last_err = None

        for idx, candidate_model in enumerate(model_chain):
            is_fallback = idx > 0
            if is_fallback:
                print(f"[{_ts()}] 🔄 FAILOVER [{agent_name}] -> Switching to backup model: {candidate_model}", flush=True)

            for attempt in range(2):
                t_req = time.time()
                try:
                    if not is_fallback:
                        res = super().invoke(clean, config=config, **kwargs)
                    else:
                        backup_client = ChatGoogleGenerativeAI(
                            model=candidate_model,
                            google_api_key=GEMINI_KEY,
                            max_output_tokens=self.max_output_tokens,
                            timeout=self.timeout,
                            max_retries=2,
                        )
                        res = backup_client.invoke(clean, config=config, **kwargs)

                    used_label = f"{candidate_model} (fallback)" if is_fallback else candidate_model

                    if isinstance(getattr(res, "content", None), list):
                        res.content = "".join(
                            p["text"] if isinstance(p, dict) and "text" in p else str(p)
                            for p in res.content
                        ).strip()
                    if isinstance(clean, str):
                        _PROMPT_CACHE[key] = res
                        try:
                            CACHE_DIR.mkdir(parents=True, exist_ok=True)
                            _cache_file(self.model, clean).write_text(
                                json.dumps({"model": used_label, "content": res.content}, ensure_ascii=False),
                                encoding="utf-8",
                            )
                        except Exception:
                            pass

                    print(f"[{_ts()}] ✅ LLM DONE [{agent_name}] via {used_label} in {round(time.time() - t_req, 1)}s", flush=True)
                    return res
                except Exception as e:
                    last_err = e
                    err_msg = str(e)
                    if any(code in err_msg for code in retryable):
                        wait = (15 if FREE_TIER_MODE else 5) * (attempt + 1)
                        print(
                            f"[{_ts()}] ⚠️ API BUSY [{agent_name}] on {candidate_model} (try {attempt + 1}/2) -> waiting {wait}s | {err_msg[:90]}",
                            flush=True,
                        )
                        time.sleep(wait)
                    else:
                        print(f"[{_ts()}] ❌ NON-RETRYABLE ERROR [{agent_name}]: {err_msg}", flush=True)
                        raise e
        print(f"[{_ts()}]   ❌ ALL MODELS EXHAUSTED [{agent_name}] after trying {model_chain}", flush=True)
        raise last_err

def configure_models(free_tier: bool = False) -> None:
    """Re-binds global LLM clients when --free-tier is toggled via CLI."""
    global FREE_TIER_MODE, FALLBACK_MODELS, PRIMARY_MODEL
    FREE_TIER_MODE = free_tier
    FALLBACK_MODELS = FREE_TIER_MODELS if free_tier else DEFAULT_FALLBACK_MODELS
    PRIMARY_MODEL = FALLBACK_MODELS[0]

    if free_tier:
        lite_llm.model = "gemini-3.5-flash-lite"
        flash_llm.model = "gemini-3.5-flash-lite"
        reflection_llm.model = "gemini-3.1-flash-lite"
        print("🆓 [Config] Free-Tier Mode ENABLED -> reflection: gemini-3.1-flash-lite | flash: gemini-3.5-flash-lite | lite: gemini-3.5-flash-lite", flush=True)
    else:
        lite_llm.model = PRIMARY_MODEL
        flash_llm.model = PRIMARY_MODEL
        reflection_llm.model = PRIMARY_MODEL


lite_llm = CachedGemini(
    model="gemini-3.1-flash-lite" if FREE_TIER_MODE else PRIMARY_MODEL,
    google_api_key=GEMINI_KEY,
    max_output_tokens=4096,
    timeout=60,
    max_retries=1,
)
flash_llm = CachedGemini(
    model="gemini-3.1-flash-lite" if FREE_TIER_MODE else PRIMARY_MODEL,
    google_api_key=GEMINI_KEY,
    max_output_tokens=4096,
    timeout=90,
    max_retries=1,
)
reflection_llm = CachedGemini(
    model="gemini-3.1-flash-lite" if FREE_TIER_MODE else PRIMARY_MODEL,
    google_api_key=GEMINI_KEY,
    max_output_tokens=2048,
    timeout=90,
    max_retries=1,
)

class GateDecision(BaseModel):
    decision: Literal["PASS", "REJECT"]
    reason: str = Field(description="Actionable fix required if REJECT, else 'OK'")

class ArticleRubricScore(BaseModel):
    grounding_score: int = Field(description="1-10: Are all benchmarks/claims strictly faithful to the paper with zero hallucinations?")
    voice_anti_slop_score: int = Field(description="1-10: Is the tone blunt, practitioner-grade, and free of AI filler or leaked sample phrases?")
    depth_tradeoff_score: int = Field(description="1-10: Does it explain the mechanism clearly and state who should NOT use this?")
    critique: str = Field(description="1-sentence specific improvement note or 'Ready to publish'")
