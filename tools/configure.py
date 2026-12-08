#!/usr/bin/env python3
"""Copy unified PP-OCRv6 small model from assets/MaaCommonAssets into base resource."""

from __future__ import annotations

import shutil
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
OCR_SRC = ASSETS_DIR / "MaaCommonAssets" / "OCR" / "ppocr_v6" / "small"
OCR_DST = ASSETS_DIR / "resource" / "base" / "model" / "ocr"


def configure_ocr_model() -> None:
    if not OCR_SRC.is_dir():
        raise FileNotFoundError(
            f"PP-OCRv6 small model not found at {OCR_SRC}. "
            "Run: git submodule update --init --recursive"
        )
    if OCR_DST.exists():
        shutil.rmtree(OCR_DST)
    OCR_DST.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(OCR_SRC, OCR_DST)
    print(f"Configured PP-OCRv6 small OCR model -> {OCR_DST}")


if __name__ == "__main__":
    configure_ocr_model()
