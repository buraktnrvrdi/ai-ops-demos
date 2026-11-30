"""Tek bir PDF'in uçtan uca işlenmesi: çıkarım -> doğrulama -> inceleme kararı."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from shared.llm import LLMClient, get_llm

from . import mock_llm  # noqa: F401  (LLM_PROVIDER=mock için mock işleyiciyi kaydeder)
from .extract import extract_document
from .schemas import Extraction, ValidatedDocument
from .validation import IsDuplicate, validate


@dataclass
class ProcessResult:
    raw: Extraction  # LLM'in döndürdüğü hâli; doğrulama cezalarından önce
    document: ValidatedDocument
    source: str  # "text" | "vision"
    provider: str
    seconds: float
    text: str = ""  # kaynak PDF'in görünen metni (kaynak doğrulaması için; veritabanına yazılmaz)
    hidden_chars: int = 0
    injection_hits: int = 0


def process_document(
    path: Path,
    llm: LLMClient | None = None,
    is_duplicate: IsDuplicate | None = None,
) -> ProcessResult:
    llm = llm or get_llm()
    started = time.perf_counter()
    result = extract_document(Path(path), llm)
    validated = validate(
        result.extraction,
        is_duplicate=is_duplicate,
        source=result.source,
        source_text=result.text,
        hidden_chars=result.hidden_chars,
        injection_hits=result.injection_hits,
    )
    return ProcessResult(
        raw=result.extraction,
        document=validated,
        source=result.source,
        provider=result.provider,
        seconds=round(time.perf_counter() - started, 3),
        text=result.text,
        hidden_chars=result.hidden_chars,
        injection_hits=result.injection_hits,
    )
