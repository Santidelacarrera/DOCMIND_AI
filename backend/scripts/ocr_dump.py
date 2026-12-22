"""Temporary (not for merge): print the OCR text of one corpus PDF."""

import os
import sys
import tempfile

work = tempfile.mkdtemp()
os.environ.update(ENVIRONMENT="development", DATABASE_URL=f"sqlite:///{work}/x.db", LOCAL_STORAGE_PATH=work,
                  STORAGE_PROVIDER="local", ANTIVIRUS_PROVIDER="disabled", COOKIE_SECURE="false",
                  JWT_SECRET="evaluation-secret-evaluation-secret-123", LLM_PROVIDER="mock")

from app.core import settings  # noqa: E402
from app.ocr import TesseractProvider  # noqa: E402

print("OCRLANG", settings().ocr_languages)
for i, page in enumerate(TesseractProvider().extract_pages(open(sys.argv[1], "rb").read()), 1):
    for line in page.splitlines():
        print(f"OCR p{i} | {line!r}")
