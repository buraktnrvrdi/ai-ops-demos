"""Bilgi tabanı araması (RAG): dokümanları parçalar, hibrit (anahtar kelime + anlamsal) arama yapar.

- Parçalama: her ``## `` başlığı bir parça (``dosya#n`` kimliğiyle); başlık metne eklenir.
- Anahtar kelime: BM25, Türkçe'ye uygun normalizasyon (aksan atma, ı/İ, kaba kök bulma).
- Anlamsal: embedding (Gemini/OpenAI uyumlu uç nokta), disk önbelleği ile. Embedding yoksa veya
  hata verirse arama yalnızca BM25 ile **sessizce çalışmaya devam eder** (log'a uyarı yazılır).
- Birleştirme: Reciprocal Rank Fusion (RRF); iki sıralamayı skor ölçeklerinden bağımsız birleştirir.

Bilgi tabanı güvenilir iç kaynaktır; e-posta içeriği ise güvenilmez girdidir (bkz. prompts.py).
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

log = logging.getLogger("emailagent.rag")

RRF_K = 60
STEM_LEN = 5  # Türkçe ekleri kabaca atmak için: ilk 5 harf
_STOP = {
    "ve", "ile", "bir", "bu", "su", "icin", "de", "da", "mi", "mu", "ne", "kadar", "olarak", "gibi",
    "the", "and", "for", "are", "you", "your", "our", "with", "that", "this", "from", "have", "can",
    "merhaba", "sayin", "dear", "hello", "regards", "iyi", "gunler", "tesekkurler", "thanks",
}  # fmt: skip
_TR_FOLD = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")


@dataclass(frozen=True)
class Chunk:
    id: str  # ör. "iade-ve-hasar#1"
    source: str  # dosya adı (uzantısız)
    title: str  # "Doküman başlığı — Bölüm başlığı"
    text: str

    def as_context(self) -> str:
        return f"[{self.id}] {self.title}\n{self.text}"


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float  # RRF skoru (yalnızca sıralama içindir, mutlak anlamı yoktur)
    keyword_rank: int | None
    semantic_rank: int | None


# -- parçalama ---------------------------------------------------------------------------------
_SECTION_RE = re.compile(r"^##\s+(\d+)\.\s+(.+?)\s*$", re.MULTILINE)


def load_knowledge(directory: Path) -> list[Chunk]:
    """``directory`` altındaki ``*.md`` dosyalarını bölümlere ayırır."""
    chunks: list[Chunk] = []
    for path in sorted(Path(directory).glob("*.md")):
        text = path.read_text(encoding="utf-8")
        title_m = re.search(r"^#\s+(.+?)\s*$", text, re.MULTILINE)
        doc_title = title_m.group(1) if title_m else path.stem
        matches = list(_SECTION_RE.finditer(text))
        for i, m in enumerate(matches):
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            body = text[m.end() : end].strip()
            if body:
                chunks.append(
                    Chunk(
                        id=f"{path.stem}#{m.group(1)}",
                        source=path.stem,
                        title=f"{doc_title} — {m.group(2)}",
                        text=body,
                    )
                )
    return chunks


# -- anahtar kelime (BM25) ---------------------------------------------------------------------
def tokenize(text: str) -> list[str]:
    folded = unicodedata.normalize("NFKD", text.translate(_TR_FOLD).lower())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    tokens = re.findall(r"[a-z0-9]+", folded)
    return [t[:STEM_LEN] for t in tokens if t not in _STOP and len(t) > 1]


class BM25:
    def __init__(self, docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
        self.k1, self.b = k1, b
        self.docs = [Counter(d) for d in docs]
        self.lengths = [len(d) for d in docs]
        self.avg = sum(self.lengths) / len(docs) if docs else 0.0
        df: Counter[str] = Counter()
        for d in self.docs:
            df.update(d.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def scores(self, query: list[str]) -> list[float]:
        out = []
        for tf, length in zip(self.docs, self.lengths, strict=True):
            s = 0.0
            for t in set(query):
                if t in tf:
                    denom = tf[t] + self.k1 * (1 - self.b + self.b * length / (self.avg or 1.0))
                    s += self.idf[t] * tf[t] * (self.k1 + 1) / denom
            out.append(s)
        return out


# -- anlamsal (embedding) ----------------------------------------------------------------------
class Embedder(Protocol):
    model: str

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class OpenAICompatEmbedder:
    """OpenAI uyumlu ``/embeddings`` uç noktası (OpenAI, Gemini, Ollama). Sonuçlar diskte önbelleklenir."""

    def __init__(self, model: str, api_key: str, base_url: str | None, cache_dir: Path | None):
        from openai import OpenAI

        self.model = model
        self._client = OpenAI(api_key=api_key, base_url=base_url, max_retries=4, timeout=60)
        self._cache_file = (cache_dir / f"embeddings-{model}.json") if cache_dir else None
        self._cache: dict[str, list[float]] = {}
        if self._cache_file and self._cache_file.exists():
            try:
                self._cache = json.loads(self._cache_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                self._cache = {}

    @staticmethod
    def _key(text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def embed(self, texts: list[str]) -> list[list[float]]:
        missing = [t for t in dict.fromkeys(texts) if self._key(t) not in self._cache]
        for i in range(0, len(missing), 50):
            batch = missing[i : i + 50]
            resp = self._client.embeddings.create(model=self.model, input=batch)
            for text, item in zip(batch, resp.data, strict=True):
                self._cache[self._key(text)] = item.embedding
        if missing and self._cache_file:
            self._cache_file.parent.mkdir(parents=True, exist_ok=True)
            self._cache_file.write_text(json.dumps(self._cache), encoding="utf-8")
        return [self._cache[self._key(t)] for t in texts]


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def build_embedder(provider: str | None, cache_dir: Path | None) -> Embedder | None:
    """Sağlayıcıya uygun embedding istemcisi; mock/anthropic için ``None`` (yalnızca anahtar kelime).

    Yerel modelde (ollama) yalnızca ``OLLAMA_EMBED_MODEL`` verilirse açılır (metin sunucuda kalır)."""
    provider = (provider or os.environ.get("LLM_PROVIDER") or "mock").lower()
    try:
        if provider == "gemini" and os.environ.get("GEMINI_API_KEY"):
            from shared.llm import GEMINI_BASE_URL

            return OpenAICompatEmbedder(
                "gemini-embedding-001", os.environ["GEMINI_API_KEY"], GEMINI_BASE_URL, cache_dir
            )
        if provider == "ollama" and os.environ.get("OLLAMA_EMBED_MODEL"):
            from shared.llm import OLLAMA_BASE_URL

            base = os.environ.get("OLLAMA_BASE_URL") or OLLAMA_BASE_URL
            return OpenAICompatEmbedder(os.environ["OLLAMA_EMBED_MODEL"], "ollama", base, cache_dir)
        if provider == "openai" and os.environ.get("OPENAI_API_KEY"):
            return OpenAICompatEmbedder(
                "text-embedding-3-small", os.environ["OPENAI_API_KEY"], None, cache_dir
            )
    except Exception as exc:  # noqa: BLE001 - embedding olmadan da çalışmalı
        log.warning("embedding istemcisi kurulamadı: %s", type(exc).__name__)
    return None


# -- hibrit arama --------------------------------------------------------------------------------
class Retriever:
    def __init__(self, chunks: list[Chunk], embedder: Embedder | None = None):
        self.chunks = chunks
        self.embedder = embedder
        self._by_id = {c.id: c for c in chunks}
        self._bm25 = BM25([tokenize(f"{c.title} {c.text}") for c in chunks])
        self._vectors: list[list[float]] | None = None
        if embedder and chunks:
            try:
                self._vectors = embedder.embed([f"{c.title}\n{c.text}" for c in chunks])
            except Exception as exc:  # noqa: BLE001
                log.warning(
                    "bilgi tabanı embedding'i alınamadı, yalnızca anahtar kelime: %s", type(exc).__name__
                )

    @property
    def mode(self) -> str:
        return "hybrid" if self._vectors is not None else "keyword"

    def get(self, chunk_id: str) -> Chunk | None:
        return self._by_id.get(chunk_id)

    def search(self, query: str, k: int = 3) -> list[Hit]:
        if not self.chunks or not query.strip():
            return []
        kw_scores = self._bm25.scores(tokenize(query))
        kw_order = [i for i in sorted(range(len(kw_scores)), key=lambda i: -kw_scores[i]) if kw_scores[i] > 0]
        kw_rank = {i: r for r, i in enumerate(kw_order, 1)}

        sem_rank: dict[int, int] = {}
        if self._vectors is not None and self.embedder is not None:
            try:
                qv = self.embedder.embed([query])[0]
                sims = [_cosine(qv, v) for v in self._vectors]
                sem_rank = {i: r for r, i in enumerate(sorted(range(len(sims)), key=lambda i: -sims[i]), 1)}
            except Exception as exc:  # noqa: BLE001 - ağ hatasında anahtar kelimeye düş
                log.warning("sorgu embedding'i alınamadı, yalnızca anahtar kelime: %s", type(exc).__name__)

        fused: dict[int, float] = {}
        for ranks in (kw_rank, sem_rank):
            for i, r in ranks.items():
                fused[i] = fused.get(i, 0.0) + 1.0 / (RRF_K + r)
        top = sorted(fused, key=lambda i: -fused[i])[:k]
        return [Hit(self.chunks[i], round(fused[i], 5), kw_rank.get(i), sem_rank.get(i)) for i in top]


# -- varsayılan örnek -----------------------------------------------------------------------------
_DEFAULT: Retriever | None = None
_DEFAULT_LOADED = False


def default_knowledge_dir() -> Path:
    return Path(os.environ.get("KNOWLEDGE_DIR") or Path(__file__).resolve().parents[1] / "knowledge")


def get_default_retriever() -> Retriever | None:
    """Ortam değişkenlerine göre bir kez kurulan retriever. ``RAG_ENABLED=0`` veya doküman yoksa ``None``."""
    global _DEFAULT, _DEFAULT_LOADED
    if _DEFAULT_LOADED:
        return _DEFAULT
    _DEFAULT_LOADED = True
    if os.environ.get("RAG_ENABLED", "1").lower() in ("0", "false", "no"):
        return None
    directory = default_knowledge_dir()
    chunks = load_knowledge(directory) if directory.is_dir() else []
    if not chunks:
        return None
    cache = Path(os.environ.get("RAG_CACHE_DIR", "./data/rag-cache"))
    _DEFAULT = Retriever(chunks, build_embedder(None, cache))
    log.info("bilgi tabanı yüklendi: %d parça, mod=%s", len(chunks), _DEFAULT.mode)
    return _DEFAULT


def reset_default_retriever() -> None:
    """Testler ve ortam değişikliği sonrası için."""
    global _DEFAULT, _DEFAULT_LOADED
    _DEFAULT, _DEFAULT_LOADED = None, False
