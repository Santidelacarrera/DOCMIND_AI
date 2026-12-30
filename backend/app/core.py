from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import EmailStr, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# LLM_PROVIDER values that run on this machine without a model: no network, no cost, and asking twice gives
# the same answer. "mock" returns fixed test values; "rules" reads the document with label rules.
OFFLINE_LLM_PROVIDERS = frozenset({"mock", "rules"})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    environment: str = "development"
    database_url: str | None = None
    # Row-Level Security phase 3 (docs/RLS_DESIGN.md). DATABASE_URL is then the docmind_app role
    # (no SUPERUSER, no BYPASSRLS, not the table owner) and DATABASE_SYSTEM_URL the docmind_system
    # role used only by the cross-organization maintenance tasks. Unset: one connection, as before.
    database_system_url: str | None = None
    rls_enforced: bool = False
    # Connection used by Alembic only (the table owner). Set it on the release step that migrates,
    # never on api/worker/scheduler: it bypasses every policy (docs/rls/ACTIVATION_RAILWAY.md).
    migration_database_url: str | None = None
    redis_url: str | None = None
    local_storage_path: Path = Path("./uploads")
    storage_provider: str = "local"
    s3_bucket: str | None = None
    s3_endpoint_url: str | None = None
    s3_region: str | None = None
    s3_kms_key_id: str | None = None
    aws_access_key_id: SecretStr | None = None
    aws_secret_access_key: SecretStr | None = None
    aws_session_token: SecretStr | None = None
    max_upload_bytes: int = 26_214_400
    max_pdf_pages: int = 100
    max_pdf_text_chars: int = 500_000
    max_ocr_pages: int = 25
    ocr_timeout_seconds: int = 60
    ocr_languages: str = "eng"
    processing_timeout_seconds: int = 300
    stuck_job_seconds: int = 900
    # A QUEUED job older than this has most likely lost its broker message (Redis flush,
    # crash between commit and enqueue); the recovery task re-enqueues it.
    queued_stuck_seconds: int = 300
    # How many times recovery may re-enqueue the same job before failing it for good.
    max_job_recoveries: int = 3
    llm_provider: str = "mock"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_timeout_seconds: int = 30
    openai_max_retries: int = 2
    openai_max_output_tokens: int = 2_000
    openai_max_input_chars: int = 100_000
    openai_max_concurrency: int = 4
    # Google Gemini through its OpenAI-compatible endpoint (LLM_PROVIDER=gemini).
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.1-flash-lite"
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    # Free tier costs nothing; set the real prices when moving to a paid tier or Vertex AI.
    # Gemini on Vertex AI (LLM_PROVIDER=vertex): paid, not used for training, covered by Google
    # Cloud's data processing terms. Credentials: Application Default Credentials, never a key here.
    vertex_project: str | None = None
    vertex_location: str = "us-central1"
    vertex_model: str | None = None  # defaults to GEMINI_MODEL
    gemini_input_price_per_1m: float = 0.0
    gemini_output_price_per_1m: float = 0.0
    cors_origins: str = "http://localhost:3000"
    jwt_secret: str | None = None
    # Optional second layer for /metrics (the ingress must still restrict the network). Unset = open, as before.
    metrics_token: SecretStr | None = None
    jwt_algorithm: str = "HS256"
    access_token_minutes: int = 60
    cookie_secure: bool | None = None
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"
    csrf_enabled: bool = True
    antivirus_provider: str = "disabled"
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    confidence_review_threshold: float = 0.70
    # Fitted map from stated to calibrated confidence (app.calibration). Empty = off: confidence is the
    # model's own. Used only for the provider it was fitted on.
    confidence_calibration_file: str = ""
    # Fields a human must always confirm, whatever confidence the model reports: the
    # evaluation showed the model is confidently wrong on these in contracts.
    always_review_fields: str = "governing_law,counterparty"
    # Mean OCR word confidence (0-1) below which a scanned document is sent to human review.
    ocr_review_threshold: float = 0.80
    # What to do with an LLM answer that violates the tenant's JSON Schema:
    #   review -- keep it but force human review (default; nothing is silently dropped)
    #   reject -- fail the job with LLM_SCHEMA_INVALID and store no extraction
    # A structurally broken answer (not the {"fields","confidence"} envelope) is always rejected.
    schema_violation_policy: Literal["review", "reject"] = "review"
    # Extra LLM calls allowed when an answer is rejected as invalid (0 = fail immediately).
    llm_invalid_output_retries: int = 1
    # Most a single document may spend on LLM calls, in USD (0 = no cap). Checked before each call
    # with a projection from the text length and OPENAI_MAX_OUTPUT_TOKENS. A first extraction, or a
    # re-ask of an unusable answer, that would pass it fails the job with COST_BUDGET_EXCEEDED; a
    # repair re-ask that would pass it is skipped and the document goes to human review.
    # Only applies when the provider's prices are configured.
    max_cost_per_document_usd: float = Field(default=0.0, ge=0.0)
    # Approximate USD price per 1M tokens, used for the cost estimate stored on each run.
    # Pricing changes: set these from your provider's current price list.
    openai_input_price_per_1m: float = 0.15
    openai_output_price_per_1m: float = 0.60

    # ---- Ingestion for vector indexing (app.ingestion) --------------------------
    # Keyed HMAC for PII pseudonyms (stable per tenant). Unset -> numbered placeholders.
    pii_masking_key: SecretStr | None = None
    # Extra PII detectors, comma separated, applied on top of the checksum-validated patterns:
    #   rules -> configurable name/address rules + gazetteer (no dependencies)
    #   spacy -> spaCy NER (needs `pip install spacy` and the model below installed)
    # A listed detector that cannot start is a startup error, never silently skipped.
    pii_detectors: str = "rules"
    pii_spacy_model: str = "en_core_web_sm"
    # Known names / terms to always mask (customers, employees, project code names), comma separated,
    # and/or one per line in a file.
    pii_extra_terms: str = ""
    pii_terms_file: Path | None = None
    # Vector index. Unset QDRANT_URL disables indexing and vector deletion entirely.
    qdrant_url: str | None = None
    qdrant_api_key: SecretStr | None = None
    qdrant_timeout_seconds: int = 15
    # Embeddings: local (on this host, default) | openai (external, needs the egress switches) |
    # hashing (non-semantic, development only).
    embedding_provider: Literal["local", "openai", "hashing"] = "local"
    # Multilingual (Spanish and English documents); its /ask similarity threshold is calibrated (ADR-003).
    embedding_model: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    embedding_cache_dir: Path | None = None
    # Local models may never download at runtime unless this is switched off (air-gap by default).
    embedding_local_files_only: bool = True
    # The local embedding model is checked against backend/models.lock.json the first time it is built
    # in a process (app.model_lock): "warn" logs a mismatch, "enforce" refuses to build the embedder,
    # "off" skips the check. Turn on "enforce" once the deployed cache is known to match the lock.
    model_lock_policy: Literal["warn", "enforce", "off"] = "warn"
    # External embedding APIs receive (masked) document text: opt in explicitly, and only to listed hosts.
    embedding_allow_external: bool = False
    embedding_base_url: str = "https://api.openai.com/v1"
    embedding_allowed_hosts: str = "api.openai.com"
    qdrant_collection: str = "docmind_chunks"
    ingest_chunk_chars: int = 1200
    ingest_chunk_overlap: int = 150
    # Refuse PDFs carrying JavaScript, launch actions, embedded files or XFA (else strip them).
    ingest_reject_active_content: bool = True
    # /ask abstains unless the quoted sentence covers at least this share of the question's
    # (rarity-weighted) terms. Below it, a sentence that merely shares a word is not evidence.
    ask_min_evidence_coverage: float = Field(default=0.5, ge=0.0, le=1.0)
    # A value supported by any OCR word read below this confidence (0-1) goes to review.
    ocr_word_review_threshold: float = Field(default=0.6, ge=0.0, le=1.0)
    # With a semantic embedder, a sentence at least this similar in meaning is also evidence (ADR-003).
    # Empty = use the threshold calibrated for the configured model, or none (lexical rule only).
    ask_min_semantic_similarity: float | None = Field(default=None, ge=0.0, le=1.0)

    # Retrieval for /ask (ADR-005). "dense": vector search only. "hybrid": dense and lexical (BM25)
    # rankings fused with reciprocal rank fusion. Both read the same tenant-filtered chunks. Dense stays
    # the default: on the evaluation corpus hybrid helps the hashing embedder and does not help the
    # default multilingual model (docs/evaluation/hybrid-retrieval-2026-11-12.md).
    retrieval_mode: Literal["dense", "hybrid"] = "dense"
    retrieval_candidates: int = Field(default=20, ge=1, le=200)  # per ranking, before fusion
    retrieval_rrf_k: int = Field(default=60, ge=1, le=1000)
    retrieval_lexical_cache_seconds: float = Field(default=60.0, ge=0.0, le=3600.0)
    retrieval_lexical_max_chunks: int = Field(default=50_000, ge=1)
    # Cross-encoder reranking (app.rag.rerank, fastembed ONNX). Empty = off. A fastembed rerank model,
    # e.g. "BAAI/bge-reranker-v2-m3-int8" (multilingual). Measure before enabling (docs/evaluation).
    rerank_model: str | None = None
    rerank_candidates: int = Field(default=20, ge=2, le=100)
    rerank_timeout_seconds: float = Field(default=5.0, gt=0.0, le=60.0)
    # Answers for /ask (ADR-005). "extractive": quoted sentences, no model. "generative": the LLM_PROVIDER
    # words the answer from the retrieved (masked) passages and every sentence is verified against the
    # passage it cites; unverified sentences are removed. Each question is then one LLM call (cost).
    ask_mode: Literal["extractive", "generative"] = "extractive"
    ask_generation_threshold: float = Field(default=0.95, gt=0.0, le=1.0)
    ask_context_chars: int = Field(default=6000, ge=500, le=50_000)
    ask_generation_max_tokens: int = Field(default=600, ge=50, le=4000)
    # Conversations (ADR-005 delivery 3). Turns are AES-GCM encrypted with a per-organization key derived
    # from this secret; without it conversations are disabled (503), never stored in clear text.
    conversation_encryption_key: SecretStr | None = None
    conversation_previous_encryption_key: SecretStr | None = None
    conversation_retention_days: int = Field(default=90, ge=1, le=3650)
    conversation_memory_turns: int = Field(default=3, ge=0, le=20)  # earlier turns given to the generator

    @field_validator("ocr_languages")
    @classmethod
    def _validate_ocr_languages(cls, value: str) -> str:
        import re

        cleaned = value.strip() or "eng"
        if not re.fullmatch(r"[a-z]{3}(?:\+[a-z]{3})*", cleaned):
            raise ValueError("OCR_LANGUAGES must be 3-letter Tesseract codes separated by '+'")
        return cleaned

    @field_validator("ask_min_semantic_similarity", mode="before")
    @classmethod
    def _empty_means_unset(cls, value: object) -> object:
        # ``ASK_MIN_SEMANTIC_SIMILARITY=`` in an env file means "use the calibrated value".
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("terms_version", "terms_url", "privacy_url", "support_email", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return (value.strip() or None) if isinstance(value, str) else value

    # ---- Retention ---------------------------------------------------------------
    # Soft-deleted documents (and every derived record) are hard-deleted after this
    # many days. 0 = purge on the next retention run.
    retention_deleted_days: int = 30
    # Automatically expire live documents this many days after upload. 0 = keep until
    # a user deletes them (the default; retention is an operator decision).
    retention_document_days: int = 0
    # Automation history (automation_runs) older than this many days is deleted by the retention run. At
    # least 7: a run is also the dedupe record of its occurrence (runs of a document whose processing job
    # has not finished are kept whatever their age).
    automation_run_retention_days: int = Field(default=90, ge=7, le=3650)
    # Storage reconciliation (docs/DATA_RETENTION.md): objects with no database row are reported;
    # deleting them is opt-in. Younger objects are skipped (an upload writes the object first).
    storage_reconcile_grace_hours: int = 24
    storage_reconcile_delete: bool = False
    storage_reconcile_max_delete_fraction: float = 0.5
    free_pages_per_month: int = 20
    plans_config_json: str | None = None
    # Whether each organization gets only the features of its plan (app.plans.FEATURES). Off, every
    # organization has them all: turning it on cuts features of the plans that do not include them.
    plan_features_enforced: bool = False
    billing_provider: Literal["sandbox", "stripe", "mercadopago", "transbank"] = "sandbox"
    billing_live_enabled: bool = False
    billing_webhook_secret: SecretStr | None = None
    # The key Mercado Pago gives for its own notices. Never the same as BILLING_WEBHOOK_SECRET.
    mercadopago_webhook_secret: SecretStr | None = None
    billing_webhook_tolerance_seconds: int = Field(default=300, ge=30, le=3600)
    stripe_secret_key: SecretStr | None = None
    mercadopago_access_token: SecretStr | None = None
    transbank_api_key: SecretStr | None = None
    transbank_commerce_code: str | None = None
    require_explicit_delete_scope: bool = False
    project_creator_auto_grant: bool = True
    rate_limit_login: int = 10
    rate_limit_register: int = 5
    rate_limit_upload: int = 20
    rate_limit_api: int = 120

    # ---- Email (workspace invitations) --------------------------------------
    # Empty SMTP_HOST selects the console/log provider (development only).
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_use_tls: bool = True
    smtp_from: str = "DocMind AI <no-reply@docmind.ai>"
    invitation_expiry_hours: int = 72
    password_reset_expiry_minutes: int = Field(default=30, ge=5, le=1440)
    frontend_base_url: str = "http://localhost:3000"

    # ---- Registration, terms and support -------------------------------------
    # invitation: only someone holding a valid invitation may register, and nobody creates
    # organizations from the app (an operator does, scripts/invite_customer.py).
    registration_mode: Literal["open", "invitation"] = "open"
    # Terms a new person must accept, by version, and where the approved texts are published. The app
    # holds no legal text of its own. Empty version = registration asks for nothing.
    terms_version: str | None = Field(default=None, max_length=64)
    terms_url: str | None = None
    privacy_url: str | None = None
    # Shown in the web app and in the emails. Empty = no support contact.
    support_email: EmailStr | None = None

    # ---- Enterprise Agent & Multimodal Feature Flags ------------------------
    feature_agent_enabled: bool = True
    feature_voice_enabled: bool = True
    feature_realtime_voice_enabled: bool = False
    voice_realtime_max_concurrent_sessions: int = Field(default=3, ge=1, le=50)
    agent_max_steps: int = Field(default=4, ge=1, le=10)
    agent_timeout_seconds: int = Field(default=30, ge=5, le=120)
    # Agent plans (M8): plans one person may have in progress at once (queued, running or waiting
    # for a confirmation), and how long a plan (its order, steps and results) is kept.
    agent_max_active_plans: int = Field(default=3, ge=1, le=50)
    plan_retention_days: int = Field(default=30, ge=1, le=3650)
    audio_provider: Literal["mock", "openai"] = "mock"
    audio_max_upload_bytes: int = Field(default=10_485_760, ge=1024, le=52_428_800)
    audio_max_duration_seconds: int = Field(default=120, ge=10, le=600)
    ai_monthly_budget_usd: float = Field(default=0.0, ge=0.0)
    ai_pricing_json: str | None = None

    # ---- Enterprise OIDC SSO (feature-flagged) ------------------------------
    feature_sso_oidc_enabled: bool = False
    oidc_issuer_url: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_redirect_uri: str | None = None
    oidc_allowed_domains: str = ""

    # ---- Observability --------------------------------------------------------
    log_level: str = "INFO"
    log_format: Literal["json", "text"] = "json"
    otel_service_name: str = "docmind-api"
    # Unset disables tracing entirely (default for local dev/tests).
    otel_exporter_otlp_endpoint: str | None = None

    @model_validator(mode="after")
    def validate_runtime_configuration(self) -> "Settings":
        own, notices = self.billing_webhook_secret, self.mercadopago_webhook_secret
        if own and notices and own.get_secret_value() and own.get_secret_value() == notices.get_secret_value():
            raise ValueError("MERCADOPAGO_WEBHOOK_SECRET and BILLING_WEBHOOK_SECRET must be different")
        production = self.is_production
        if self.rls_enforced and not self.database_system_url:
            raise ValueError("RLS_ENFORCED=true needs DATABASE_SYSTEM_URL (docmind_system) for maintenance tasks")
        links = {"TERMS_URL": self.terms_url, "PRIVACY_URL": self.privacy_url}
        if self.terms_version and not all(links.values()):
            raise ValueError("TERMS_VERSION needs TERMS_URL and PRIVACY_URL")
        schemes = {"https"} if production else {"http", "https"}
        for name, url in links.items():
            if url and (urlsplit(url).scheme not in schemes or not urlsplit(url).hostname):
                raise ValueError(f"{name} must be an absolute URL (https:// in staging/production)")
        if production:
            required = {
                "DATABASE_URL": self.database_url,
                "REDIS_URL": self.redis_url,
                "JWT_SECRET": self.jwt_secret,
            }
            missing = [name for name, value in required.items() if not value]
            if missing:
                raise ValueError("Missing required production settings: " + ", ".join(missing))
            if len(self.jwt_secret or "") < 32:
                raise ValueError("JWT_SECRET must be at least 32 characters in staging/production")
            if self.cookie_samesite == "none" and self.cookie_secure is not True:
                raise ValueError("COOKIE_SAMESITE=none requires COOKIE_SECURE=true")
            if self.cookie_secure is not True:
                raise ValueError("COOKIE_SECURE=true is required in staging/production")
            origins = [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
            if not origins or any(not origin.startswith("https://") for origin in origins):
                raise ValueError(
                    "CORS_ORIGINS must contain explicit HTTPS origins in staging/production"
                )
            if self.llm_provider == "openai" and not self.openai_api_key:
                raise ValueError("OPENAI_API_KEY is required when LLM_PROVIDER=openai")
            if self.llm_provider == "vertex" and not self.vertex_project:
                raise ValueError("VERTEX_PROJECT is required when LLM_PROVIDER=vertex")
            if self.llm_provider == "gemini" and not self.gemini_api_key:
                raise ValueError("GEMINI_API_KEY is required when LLM_PROVIDER=gemini")
            if self.llm_provider == "rules":
                raise ValueError("LLM_PROVIDER=rules is for development and demos only")
            if self.antivirus_provider == "disabled":
                raise ValueError("ANTIVIRUS_PROVIDER must be configured in staging/production")
            if self.qdrant_url:
                if not self.qdrant_url.startswith("https://") or not self.qdrant_api_key:
                    raise ValueError(
                        "QDRANT_URL must be https:// and QDRANT_API_KEY set in staging/production"
                    )
                if self.embedding_provider == "hashing":
                    raise ValueError("EMBEDDING_PROVIDER=hashing is for development only")
                if self.embedding_provider == "openai":
                    from urllib.parse import urlparse

                    host = urlparse(self.embedding_base_url).hostname or ""
                    allowed = {
                        h.strip().lower()
                        for h in self.embedding_allowed_hosts.split(",")
                        if h.strip()
                    }
                    if (
                        not self.embedding_allow_external
                        or host.lower() not in allowed
                        or not self.openai_api_key
                    ):
                        raise ValueError(
                            "EMBEDDING_PROVIDER=openai needs EMBEDDING_ALLOW_EXTERNAL=true, the host in "
                            "EMBEDDING_ALLOWED_HOSTS and OPENAI_API_KEY"
                        )
            if self.storage_provider == "local":
                raise ValueError(
                    "STORAGE_PROVIDER must use private object storage in staging/production"
                )
            if not self.smtp_host:
                raise ValueError("SMTP_HOST is required in staging/production (invitation emails)")
            if not self.frontend_base_url.startswith("https://"):
                raise ValueError(
                    "FRONTEND_BASE_URL must be an explicit HTTPS origin in staging/production"
                )
            if self.storage_provider == "s3":
                s3_required = {"S3_BUCKET": self.s3_bucket, "S3_REGION": self.s3_region}
                missing_s3 = [name for name, value in s3_required.items() if not value]
                if missing_s3:
                    raise ValueError("Missing required S3 settings: " + ", ".join(missing_s3))
                if not self.aws_access_key_id or not self.aws_secret_access_key:
                    raise ValueError(
                        "AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY are required for S3 storage in staging/production"
                    )
            if self.billing_live_enabled:
                if self.billing_provider == "sandbox":
                    raise ValueError("BILLING_LIVE_ENABLED=true cannot use BILLING_PROVIDER=sandbox")
                key = "mercadopago_webhook_secret" if self.billing_provider == "mercadopago" else "billing_webhook_secret"
                secret: SecretStr | None = getattr(self, key)
                if not secret or not secret.get_secret_value():
                    raise ValueError(
                        f"{key.upper()} is required when BILLING_LIVE_ENABLED=true and "
                        f"BILLING_PROVIDER={self.billing_provider}"
                    )
                if self.billing_provider == "stripe" and not self.stripe_secret_key:
                    raise ValueError("STRIPE_SECRET_KEY is required when BILLING_PROVIDER=stripe")
                if self.billing_provider == "mercadopago" and not self.mercadopago_access_token:
                    raise ValueError("MERCADOPAGO_ACCESS_TOKEN is required when BILLING_PROVIDER=mercadopago")
                if self.billing_provider == "transbank" and not self.transbank_api_key:
                    raise ValueError("TRANSBANK_API_KEY is required when BILLING_PROVIDER=transbank")
            if self.audio_provider == "openai" and not self.openai_api_key:
                raise ValueError("OPENAI_API_KEY is required when AUDIO_PROVIDER=openai")
        return self

    @property
    def effective_database_url(self) -> str:
        return self.database_url or "postgresql+psycopg://docmind:docmind@localhost:5432/docmind"

    @property
    def effective_vertex_model(self) -> str:
        return self.vertex_model or self.gemini_model

    @property
    def effective_database_system_url(self) -> str:
        return self.database_system_url or self.effective_database_url

    @property
    def effective_redis_url(self) -> str:
        return self.redis_url or "redis://localhost:6379/0"

    @property
    def is_production(self) -> bool:
        """Fail closed: anything that is not an explicit development or test environment is production.
        A misspelled or new environment name (``prod``, ``live``) must never get the relaxed defaults."""
        return self.environment.lower() not in {"development", "test"}

    @property
    def effective_jwt_secret(self) -> str:
        if self.jwt_secret:
            return self.jwt_secret
        if self.is_production:
            raise RuntimeError("JWT_SECRET is required outside development and test")
        # Local development is deliberately explicit and is never accepted in any other environment.
        return "local-development-only-not-for-deployment"

    @property
    def effective_cookie_secure(self) -> bool:
        return self.cookie_secure if self.cookie_secure is not None else self.is_production


@lru_cache
def settings() -> Settings:
    return Settings()
