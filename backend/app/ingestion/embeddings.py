"""Embedding providers and the data-egress policy around them.

Embedding text is a *disclosure*: with a hosted API the (already masked) chunk text leaves
this host. So:

* the default provider is **local** (ONNX via ``fastembed``) and may not download anything at
  runtime (``EMBEDDING_LOCAL_FILES_ONLY=true``) -- provision the model in an image/volume;
* an **external** provider is refused unless ``EMBEDDING_ALLOW_EXTERNAL=true`` *and* its
  host is in ``EMBEDDING_ALLOWED_HOSTS`` *and* it is reached over HTTPS -- checked when the
  embedder is built, before any text exists to send;
* nothing but masked text ever reaches ``embed`` (the pipeline masks and verifies first), and
  search queries get the same masking (:meth:`IngestionPipeline.query_vector`);
* ``hashing`` is a deterministic non-semantic stand-in for tests / development.
"""

import hashlib
import math
from collections.abc import Sequence
from typing import Any, Protocol
from urllib.parse import urlparse

from app.core import Settings


class EmbedderUnavailable(RuntimeError):
    """The configured embedder cannot start (missing model, library, key)."""


class EgressDenied(RuntimeError):
    """Sending text to this embedder would leave the trust boundary without authorisation."""


class Embedder(Protocol):
    name: str  # recorded in every payload: vectors from different models must not be mixed
    dimension: int
    external: bool  # True when text leaves this host

    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class RequestEmbeddingCache:
    """An embedder that embeds each distinct text once, for the life of one request.

    The multi-document chat asks the same question of up to 25 documents and the same sentence can come
    back from several of them; without this the question would be embedded once per document. Vectors are
    keyed by the exact text the inner embedder receives (already masked), returned as copies, and kept only
    as long as this object: make one per request, never share it between requests or tenants. Everything
    else (``name``, ``dimension``, ``semantic``, ``external``...) is the inner embedder's.
    """

    inner: Embedder

    def __init__(self, inner: Embedder) -> None:
        # One cache level however often it is wrapped (a cache never holds another cache, so one step is enough).
        self.inner = inner.inner if isinstance(inner, RequestEmbeddingCache) else inner
        self.name, self.dimension = self.inner.name, self.inner.dimension
        self.external = bool(getattr(self.inner, "external", False))
        self._vectors: dict[str, list[float]] = {}

    def __getattr__(self, attribute: str) -> Any:
        # Only called for what this object lacks (``semantic``, ``base_url``...). Before ``__init__`` ran (a copy)
        # ``inner`` itself is missing: refuse instead of recursing.
        if attribute in ("inner", "_vectors"):
            raise AttributeError(attribute)
        return getattr(self.inner, attribute)

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        missing = [t for t in dict.fromkeys(texts) if t not in self._vectors]
        if missing:
            self._vectors.update(zip(missing, self.inner.embed(missing), strict=True))
        return [list(self._vectors[t]) for t in texts]


class HashingEmbedder:
    """Bag-of-words hashing. **Not semantic.** Tests and local development only."""

    external = False
    semantic = False  # cosine here is word overlap: /ask must not read it as meaning

    def __init__(self, dimension: int = 256) -> None:
        self.dimension = dimension
        self.name = f"hashing-{dimension}"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for t in texts:
            vec = [0.0] * self.dimension
            for word in t.lower().split():
                vec[int(hashlib.md5(word.encode(), usedforsecurity=False).hexdigest(), 16) % self.dimension] += 1.0
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            out.append([v / norm for v in vec])
        return out


class LocalEmbedder:
    """On-host ONNX embeddings (``fastembed``). ``model`` may be injected (tests)."""

    external = False
    semantic = True

    def __init__(self, model_name: str, *, cache_dir: str | None = None, local_files_only: bool = True,
                 model: Any = None) -> None:
        self.name = f"local:{model_name}"
        if model is None:
            try:
                from fastembed import TextEmbedding
            except ImportError:
                raise EmbedderUnavailable("fastembed is not installed (pip install fastembed)") from None
            try:
                model = TextEmbedding(model_name, cache_dir=cache_dir, local_files_only=local_files_only)
            except Exception as exc:  # fastembed raises ValueError / ONNX errors for a missing model
                hint = "; pre-provision it or set EMBEDDING_LOCAL_FILES_ONLY=false" if local_files_only else ""
                raise EmbedderUnavailable(f"embedding model {model_name!r} cannot be loaded{hint}") from exc
        self._model = model
        self.dimension = len(self.embed(["dimension probe"])[0])

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(x) for x in v] for v in self._model.embed(list(texts))]


class OpenAIEmbedder:
    """OpenAI-compatible hosted embeddings. External: guarded by :class:`EgressPolicy`."""

    external = True
    semantic = True

    def __init__(self, *, model: str, api_key: str, base_url: str, dimension: int | None = None,
                 client: Any = None, batch_size: int = 64) -> None:
        self.name = f"openai:{model}"
        self.base_url = base_url
        self._model, self._batch = model, batch_size
        if client is None:
            try:
                from openai import OpenAI
            except ImportError:
                raise EmbedderUnavailable("openai is not installed") from None
            client = OpenAI(api_key=api_key, base_url=base_url, timeout=30, max_retries=2)
        self._client = client
        self.dimension = dimension or len(self.embed(["dimension probe"])[0])

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), self._batch):
            response = self._client.embeddings.create(model=self._model, input=list(texts[i : i + self._batch]))
            out.extend([float(x) for x in item.embedding] for item in response.data)
        return out


class EgressPolicy:
    def __init__(self, *, allow_external: bool, allowed_hosts: Sequence[str]) -> None:
        self.allow_external = allow_external
        self.allowed_hosts = frozenset(h.strip().lower() for h in allowed_hosts if h.strip())

    @classmethod
    def from_settings(cls, cfg: Settings) -> "EgressPolicy":
        return cls(allow_external=cfg.embedding_allow_external, allowed_hosts=cfg.embedding_allowed_hosts.split(","))

    def check_url(self, url: str) -> None:
        parsed = urlparse(url)
        if not self.allow_external:
            raise EgressDenied("EMBEDDING_EXTERNAL_NOT_ALLOWED")
        if parsed.scheme != "https" or (parsed.hostname or "").lower() not in self.allowed_hosts:
            raise EgressDenied("EMBEDDING_HOST_NOT_ALLOWED")

    def check(self, embedder: Embedder) -> None:
        if getattr(embedder, "external", False):
            self.check_url(str(getattr(embedder, "base_url", "")))


def build_embedder(cfg: Settings) -> Embedder:
    production = cfg.environment.lower() in {"staging", "production"}
    provider = cfg.embedding_provider
    if provider == "hashing":
        if production:
            raise EmbedderUnavailable("EMBEDDING_PROVIDER=hashing is for development only")
        return HashingEmbedder()
    if provider == "local":
        from app import model_lock

        # The folder fastembed would use anyway, made explicit so the check and the load see the same files.
        cache_dir = str(cfg.embedding_cache_dir or model_lock.default_cache_dir())

        def check() -> None:
            try:
                model_lock.verify(cache_dir, cfg.embedding_model, cfg.model_lock_policy)
            except ValueError as exc:  # MODEL_LOCK_POLICY=enforce and the files differ from the lock
                raise EmbedderUnavailable(str(exc)) from exc

        # A model that is already on disk is checked before it is loaded. One that fastembed is allowed to
        # download (EMBEDDING_LOCAL_FILES_ONLY=false, empty cache) is checked right after the download.
        before = cfg.embedding_local_files_only or model_lock.is_cached(cache_dir, cfg.embedding_model)
        if before:
            check()
        embedder = LocalEmbedder(cfg.embedding_model, cache_dir=cache_dir,
                                 local_files_only=cfg.embedding_local_files_only)
        if not before:
            check()
        return embedder
    if provider == "openai":
        EgressPolicy.from_settings(cfg).check_url(cfg.embedding_base_url)  # before any client exists
        if not cfg.openai_api_key:
            raise EmbedderUnavailable("OPENAI_API_KEY is required for EMBEDDING_PROVIDER=openai")
        return OpenAIEmbedder(model=cfg.embedding_model, api_key=cfg.openai_api_key, base_url=cfg.embedding_base_url)
    raise EmbedderUnavailable(f"unknown embedding provider {provider!r}")
