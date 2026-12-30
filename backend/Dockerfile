# Same interpreter as CI (actions/setup-python 3.12) and requires-python: the image runs what is tested.
FROM python:3.12-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-spa poppler-utils && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --shell /usr/sbin/nologin appuser
COPY --chown=appuser:appuser . .
# qdrant: the vector index behind POST /api/v1/ask (inert unless QDRANT_URL is set).
# embeddings: fastembed (ONNX) for EMBEDDING_PROVIDER=local, the staging/production default, and RERANK_MODEL.
# Model files are not baked in: provision them once into EMBEDDING_CACHE_DIR (scripts/fetch_models.py,
# docs/DEPLOYMENT.md). requirements-lock.txt pins every version and its hashes (the same ones CI
# tests), pip itself included: the base image's pip has published advisories, so the lock replaces
# it, and pip refuses any file that does not match. The app goes in last, without pulling anything.
RUN pip install --no-cache-dir --require-hashes -r requirements-lock.txt \
    && pip install --no-cache-dir --no-deps --no-build-isolation .
ENV EMBEDDING_CACHE_DIR=/opt/models
# Documents are mostly in Spanish. The tesseract-ocr package brings only English; every language
# listed here needs its tesseract-ocr-<code> package above. An environment variable overrides it.
ENV OCR_LANGUAGES=spa+eng
RUN mkdir -p /opt/models && chown appuser:appuser /opt/models
USER appuser
