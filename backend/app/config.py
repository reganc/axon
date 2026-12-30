"""config.py — all runtime knobs via env (prefix AXON_). No hardcoded secrets."""

from __future__ import annotations

import logging
import secrets
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


log = logging.getLogger("axon.config")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="AXON_",
        env_file=".env",
        extra="ignore",
        protected_namespaces=(),  # we use model_reason / model_cheap fields
    )

    # app
    app_name: str = "axon"
    env: str = "dev"
    api_port: int = (
        8100  # container-internal bind; host maps via AXON_API_PORT (default 4100)
    )
    cors_origins: list[str] = ["http://localhost:4101", "http://localhost:3000"]
    # Optional regex of additional allowed origins, for reaching the app over a
    # LAN / Tailscale IP without pinning each one. Passed to CORSMiddleware's
    # allow_origin_regex; the specific matched origin is echoed back, so this is
    # credential-safe (unlike a "*" wildcard). Empty = strict list-only default.
    cors_origin_regex: str = ""

    # data / cache
    database_url: str = "postgresql+asyncpg://axon:axon@db:5432/axon"
    redis_url: str = "redis://cache:6379/0"
    db_use_nullpool: bool = (
        False  # tests set this: no pooled conns to cross event loops
    )

    # auth (real impl in Phase 1, lifted from carecore/havencore)
    # A short or published value is replaced at startup by a random one (below).
    jwt_secret: str = "change-me-dev-only"
    jwt_alg: str = "HS256"
    jwt_expire_min: int = 720
    # Household profiles (name + PIN). The passwordless POST /auth/token is for
    # development: it closes by itself once a profile exists, because it hands any
    # role to anyone who can reach the port. True keeps it open (tests, E2E).
    open_tokens: bool = False
    profile_token_expire_min: int = 30 * 24 * 60
    pin_max_attempts: int = 5
    pin_lockout_min: int = 5

    # inference (Phase 2)
    # fast/local tier -> the centralized llm-app gateway (OpenAI-compatible).
    # Every app on this host shares it; use the stable "default" alias and NEVER
    # hardcode a concrete local model/gguf tag. See CLAUDE.md > LLM access.
    llm_base_url: str = "http://host.docker.internal:8030/v1"
    llm_api_key: str = ""  # Bearer token for the gateway (set in .env)
    llm_model: str = "default"  # gateway resolves the alias to the active model
    # Per-call ceiling for the local gateway. A local draft with search
    # injection legitimately runs ~40s; beyond ~90s the host is wedged and the
    # turn should degrade to the FakeLLM instead of hanging.
    llm_timeout_s: float = 90.0
    # embeddings -> the same box's Ollama (the gateway has no embeddings endpoint)
    ollama_base_url: str = "http://host.docker.internal:11434"
    ollama_embed_model: str = "nomic-embed-text"  # 768-dim
    embed_dim: int = 768
    embed_backend: str = (
        "ollama"  # "ollama" (real, falls back) | "deterministic" (offline)
    )
    # Degrade fast when Ollama embeddings are wedged (e.g. the embed model can't
    # load alongside the chat model). A short per-call timeout makes a single
    # call fall back quickly; the breaker then skips the primary entirely after a
    # run of failures so a whole seed/session doesn't pay the timeout per node.
    embed_timeout: float = 5.0  # seconds per embed call before falling back
    embed_breaker_threshold: int = 3  # consecutive failures before tripping (<=0 off)
    embed_breaker_cooldown: float = 60.0  # seconds to skip primary while tripped
    # reason tier -> Anthropic API (off-box, opt-in via key)
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-6"
    # Output cap per Anthropic call. 1024 visibly truncates deep-dives; 2048
    # covers a rich spoken explanation without inviting runaway spend.
    anthropic_max_tokens: int = 2048

    # canonicalization thresholds (tune empirically once generation flows)
    canon_merge_threshold: float = 0.92
    canon_related_threshold: float = 0.80

    # companion / agents (Phase 2)
    llm_reason_fallback_to_fast: bool = (
        True  # no Anthropic key -> route reason via Ollama
    )
    companion_reuse_threshold: float = (
        0.85  # Tutor: search hit >= this -> reuse, don't generate
    )
    companion_confidence_floor: float = (
        0.55  # Researcher: below -> flag, don't publish as fact
    )
    companion_max_steps: int = 8  # cap nodes generated per turn
    companion_dive_cache_ttl_s: int = (
        7 * 24 * 3600  # cached deep-dive lifetime; 0 disables the cache
    )
    companion_generate_concurrency: int = (
        3  # nodes materialized in parallel per turn (generate ∥ ground pipeline)
    )
    companion_max_dive_depth: int = (
        3  # go-deeper ladder rungs beyond the first pass (each is a reason call)
    )
    librarian_merge_threshold: float = (
        0.93  # background dedup of near-duplicate AI nodes
    )
    librarian_interval_sec: float = (
        300.0  # seconds between background curation passes (the worker loop)
    )

    # transcript miner (Phase 3)
    miner_segment_threshold: float = (
        0.6  # consecutive-message cosine below -> topic boundary
    )
    miner_min_span_chars: int = (
        140  # drop spans shorter than this (debugging churn / dead-ends)
    )
    miner_max_spans: int = 40  # safety cap on spans mined per source

    # cost control (specs/06): tiered routing + budgets + circuit breaker
    model_reason: str = "claude-sonnet-4-6"  # accuracy-critical cloud reasoning
    model_cheap: str = "claude-haiku-4-5"  # cheap cloud tasks (extract/classify/plan)
    model_ground: str = "claude-haiku-4-5"  # research grounding — Haiku is plenty
    # Where the fast tier (node drafts + streamed narration/explanations) runs.
    # "local" = the shared 14B gateway (free, ~24s/draft). "cloud" = model_cheap
    # (Haiku, ~2s) — far faster at trivial cost; requires an Anthropic key. The
    # budget breaker still degrades cloud fast-work to local when over budget.
    fast_tier: str = "local"  # "local" | "cloud"
    escalate_floor: float = (
        0.6  # local draft below this confidence -> escalate to cloud
    )
    budget_session_usd: float = 0.50
    budget_user_daily_usd: float = 2.00
    budget_global_daily_usd: float = 50.00
    budget_soft_fraction: float = 0.8  # degrade to local at this fraction of a budget
    batch_enabled: bool = (
        True  # route latency-tolerant cloud work through the Batch API
    )

    # assistant (specs/07): the voice front door for everything outside a lesson
    home_timezone: str = "America/Chicago"  # used when a device doesn't send its own
    # Optional: enables the weather tool (Open-Meteo gets these coordinates).
    home_latitude: float | None = None
    home_longitude: float | None = None
    # Reminders to the phone, through llm-app's Telegram bot (workers/phone.py).
    phone_poll_s: float = 3.0
    phone_grace_s: float = 10.0  # how long an open Jarvis has to say it first
    phone_give_up_h: float = 24.0
    model_assistant: str = "claude-haiku-5-5"  # conversation + tools, cloud lane
    model_document: str = "claude-sonnet-5-6"  # written documents, cloud lane
    assistant_max_rounds: int = 4  # tool rounds per spoken request
    assistant_history_turns: int = 16  # messages of context
    assistant_history_hours: int = 6  # older talk is a new conversation
    # The shared search engine (SearXNG, part of llm-app). Asked directly because
    # the gateway's /v1/search also mixes in fixed news sites and stores pages.
    searxng_url: str = "http://host.docker.internal:8025"
    cloud_probe_ok_s: float = 300.0  # trust a working Claude key this long
    cloud_probe_down_s: float = 60.0  # re-check a failing one this often

    # voice I/O (self-hosted, no external services): Piper TTS + faster-whisper
    # STT. Models lazy-load to voice_model_dir (a mounted volume) on first use.
    # Whisper defaults to CPU/int8 so it never contends with the shared Ollama
    # model on the host GPU; flip stt_device="cuda" if you have headroom.
    voice_enabled: bool = True
    voice_model_dir: str = "/models/voice"
    # Warm the TTS engine in a background thread at startup so the first spoken
    # sentence never pays the cold model load (Kokoro: ~310MB + session init).
    tts_warm_on_start: bool = True
    tts_engine: str = "kokoro"  # "kokoro" (natural prosody) | "piper" (fallback)
    # Kokoro (the default Jarvis voice): kokoro-onnx on CPU, British male.
    kokoro_voice: str = "bm_george"  # bm_lewis is the alternative
    kokoro_speed: float = 1.0  # >1 faster, <1 slower
    kokoro_lang: str = "en-gb"
    kokoro_model_url: str = (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
        "model-files-v1.0/kokoro-v1.0.onnx"
    )
    kokoro_voices_url: str = (
        "https://github.com/thewh1teagle/kokoro-onnx/releases/download/"
        "model-files-v1.0/voices-v1.0.bin"
    )
    # Piper (fallback engine, AXON_TTS_ENGINE=piper):
    tts_voice: str = "en_GB-alan-medium"  # calm British male ~ "Jarvis"
    tts_piper_bin: str = "/opt/piper/piper"  # standalone binary (set in Dockerfile)
    tts_length_scale: float = 1.05  # >1 slower/calmer, <1 faster; <0.9 slurs words
    tts_sentence_silence: float = 0.25  # seconds of pause appended per sentence
    stt_model: str = "base.en"  # faster-whisper size: tiny.en|base.en|small.en
    stt_device: str = "cpu"  # "cpu" | "cuda"
    stt_compute_type: str = "int8"  # "int8" (cpu) | "float16" (cuda)
    stt_beam_size: int = 1
    stt_language: str = "en"
    # The ear (app/voice/ear.py): wake word and end of speech, on this machine.
    vad_silence_ms: int = 900  # a request ends after this much silence
    vad_no_speech_ms: int = 6000  # close the window if nothing is said
    wake_threshold: float = 0.5  # wake-word score that counts; raise if it misfires
    vad_speech_probability: float = 0.5  # Silero score that counts as speech
    ear_max_ms: int = 60000  # longest single spoken request
    wake_model_base_url: str = (
        "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1"
    )


MIN_SECRET_CHARS = 32


@lru_cache
def get_settings() -> Settings:
    s = Settings()
    if len(s.jwt_secret) >= MIN_SECRET_CHARS:
        return s
    # The default is in a public repo: anyone could sign themselves an adult's
    # token with it. Random is safe, and the only cost is signing in again.
    log.warning("AXON_JWT_SECRET is missing or too short: sign-ins end on restart")
    return s.model_copy(update={"jwt_secret": secrets.token_urlsafe(48)})
