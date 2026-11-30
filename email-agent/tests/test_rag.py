import json
from pathlib import Path

import pytest

from emailagent import rag
from emailagent.analyze import analyze_email
from emailagent.evaluate_rag import _answer_ok, retrieval_metrics
from emailagent.guard import guard_draft
from emailagent.prompts import KB_MARKER, build_user_message
from emailagent.rag import Chunk, Retriever, load_knowledge, tokenize
from emailagent.schemas import AnalyzeRequest, Entities, LLMAnalysis

ROOT = Path(__file__).resolve().parents[2]
KNOWLEDGE = ROOT / "email-agent" / "knowledge"
QUESTIONS = json.loads((ROOT / "sample-data" / "kb_questions.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def chunks():
    return load_knowledge(KNOWLEDGE)


@pytest.fixture(scope="module")
def retriever(chunks):
    return Retriever(chunks)


# -- parçalama ---------------------------------------------------------------------------------
def test_knowledge_is_split_into_numbered_sections(chunks):
    ids = [c.id for c in chunks]
    assert len(ids) == len(set(ids)) >= 25
    assert "iade-ve-hasar#1" in ids and "odeme-kosullari#5" in ids
    first = next(c for c in chunks if c.id == "iade-ve-hasar#1")
    assert first.title.startswith("İade, Hasar ve Şikayet Politikası — ")
    assert "7 gün" in first.text and "## " not in first.text


def test_every_gold_chunk_in_question_set_exists(chunks):
    ids = {c.id for c in chunks}
    for q in QUESTIONS:
        assert set(q["gold"]) <= ids, q["id"]
    assert any(not q["answerable"] for q in QUESTIONS)


# -- anahtar kelime araması ----------------------------------------------------------------------
def test_tokenizer_folds_turkish_letters_and_stems():
    assert tokenize("İŞ GÜNÜ Gecikme") == tokenize("is gunu gecikme")
    assert "hasar" in tokenize("Hasarlı koliler")  # kök: hasar


def test_keyword_search_finds_right_policy(retriever):
    assert (
        retriever.search("Hasarlı kolilerin bildirimi için kaç günümüz var?")[0].chunk.id == "iade-ve-hasar#1"
    )
    assert retriever.search("Gecikme faizi uygulanıyor mu?")[0].chunk.id == "odeme-kosullari#3"
    assert retriever.mode == "keyword"


def test_search_returns_nothing_for_empty_or_unrelated_query(retriever):
    assert retriever.search("   ") == []
    assert retriever.search("xqzv wplk") == []


def test_keyword_retrieval_quality_on_question_set(retriever):
    m = retrieval_metrics(QUESTIONS, retriever)
    assert m["hit3"] / m["n"] >= 0.8  # regresyon çıtası; gerçek sayılar RAG_EVAL.md'de


# -- hibrit: sahte embedding ile birleştirme --------------------------------------------------------
class FakeEmbedder:
    """Her metni, belirli bir anahtar sözcüğün varlığına göre 2 boyutlu bir vektöre çevirir."""

    model = "fake"

    def __init__(self, fail_on_query=False):
        self.fail_on_query = fail_on_query
        self.calls = 0

    def embed(self, texts):
        self.calls += 1
        if self.fail_on_query and len(texts) == 1:
            raise RuntimeError("ağ hatası")
        return [[1.0, 0.0] if "uçak" in t.lower() else [0.0, 1.0] for t in texts]


def test_hybrid_uses_semantic_signal_keyword_cannot_see():
    chunks = [
        Chunk("a#1", "a", "A — Kargo", "Kargo ücretleri müşteriye aittir."),
        Chunk("b#1", "b", "B — Uçak", "Uçak ile taşımada ek ücret yoktur."),
    ]
    q = "air freight surcharge uçak"  # anahtar kelime eşleşmesi zayıf, anlamsal sinyal güçlü
    hybrid = Retriever(chunks, FakeEmbedder())
    assert hybrid.mode == "hybrid"
    top = hybrid.search(q, k=2)[0]
    assert top.chunk.id == "b#1" and top.semantic_rank == 1


def test_query_embedding_failure_falls_back_to_keyword(chunks):
    r = Retriever(chunks, FakeEmbedder(fail_on_query=True))
    hits = r.search("Gecikme faizi uygulanıyor mu?")
    assert hits[0].chunk.id == "odeme-kosullari#3"
    assert hits[0].semantic_rank is None  # anlamsal kısım atlandı, hata fırlatılmadı


def test_index_embedding_failure_disables_semantic_part(chunks):
    class Broken:
        model = "broken"

        def embed(self, texts):
            raise RuntimeError("anahtar geçersiz")

    r = Retriever(chunks, Broken())
    assert r.mode == "keyword"
    assert r.search("Demuraj ücretsiz bekleme süresi")[0].chunk.id == "teslimat-ve-sevkiyat#5"


def test_embedding_cache_avoids_repeat_calls(tmp_path, monkeypatch):
    calls = []

    class FakeResp:
        def __init__(self, n):
            self.data = [type("D", (), {"embedding": [0.1, 0.2]})() for _ in range(n)]

    class FakeClient:
        class embeddings:
            @staticmethod
            def create(model, input):
                calls.append(list(input))
                return FakeResp(len(input))

    emb = rag.OpenAICompatEmbedder.__new__(rag.OpenAICompatEmbedder)
    emb.model, emb._client, emb._cache = "m", FakeClient, {}
    emb._cache_file = tmp_path / "c.json"
    emb.embed(["bir", "iki"])
    emb.embed(["bir", "iki", "üç"])
    assert calls == [["bir", "iki"], ["üç"]]
    assert json.loads(emb._cache_file.read_text())  # diske yazıldı


def test_no_embedder_for_mock_provider(tmp_path):
    assert rag.build_embedder("mock", tmp_path) is None
    assert rag.build_embedder("anthropic", tmp_path) is None


# -- ajana entegrasyon ---------------------------------------------------------------------------
class FakeLLM:
    name = "fake"

    def __init__(self, draft, sources):
        self.user = None
        self.result = LLMAnalysis(
            category="sikayet", confidence=0.9, secondary_category=None, priority="normal",
            summary="Bir. İki.", suggested_action="İncele.", language="tr", draft_reply=draft,
            entities=Entities(firma=[], urun=[], miktar=[], tarih=[], siparis_no=[]),
            sources_used=sources,
        )  # fmt: skip

    def complete(self, *, system, user, schema, images=None):
        self.user = user
        return self.result


REQ = AnalyzeRequest(
    subject="Hasarlı koliler",
    body="Merhaba, dün gelen konteynerde 4 koli ezilmiş çıktı. Bildirim için kaç günümüz var?",
    sender="Ali <ali@x.example>",
)


def test_context_goes_before_email_and_sources_are_returned(retriever):
    llm = FakeLLM("Merhaba, hasar bildirimi 7 gün içinde yapılmalıdır.", ["iade-ve-hasar#1"])
    r = analyze_email(REQ, llm, retriever=retriever)
    assert llm.user.index(KB_MARKER) < llm.user.index("=== E-POSTA ===")
    assert "[iade-ve-hasar#1]" in llm.user
    assert [s.id for s in r.sources] == ["iade-ve-hasar#1"]
    assert r.rag_mode == "keyword"
    assert "7 gün" in r.draft_reply and not r.draft_placeholders  # atıf yapıldığı için rakam korunur


def test_uncited_knowledge_figures_are_replaced_by_placeholder(retriever):
    llm = FakeLLM("Merhaba, hasar bildirimi 7 gün içinde yapılmalıdır.", [])  # atıf yok
    r = analyze_email(REQ, llm, retriever=retriever)
    assert "7 gün" not in r.draft_reply
    assert r.draft_placeholders and r.needs_human
    assert "taslakta_dogrulanamayan_bilgi" in r.needs_human_reasons


def test_invented_source_ids_are_dropped(retriever):
    llm = FakeLLM("Merhaba.", ["uydurma#9", "iade-ve-hasar#1", "odeme-kosullari#1"])
    r = analyze_email(REQ, llm, retriever=retriever)
    assert [s.id for s in r.sources] == ["iade-ve-hasar#1"]  # odeme-kosullari#1 getirilmedi, atıf geçersiz


def test_use_rag_false_sends_no_context(retriever):
    llm = FakeLLM("Merhaba.", [])
    r = analyze_email(REQ, llm, retriever=retriever, use_rag=False)
    assert KB_MARKER not in llm.user
    assert r.sources == [] and r.rag_mode == "off"


def test_context_built_from_masked_text(retriever):
    class Spy(Retriever):
        def search(self, query, k=3):
            self.query = query
            return super().search(query, k)

    spy = Spy(retriever.chunks)
    req = AnalyzeRequest(
        subject="Ödeme", body="IBAN TR330006100519786457841326 hesabına gecikme faizi ne kadar?"
    )
    analyze_email(req, FakeLLM("Merhaba.", []), retriever=spy)
    assert "TR33" not in spy.query and "[IBAN]" in spy.query


def test_build_user_message_without_context_is_unchanged():
    assert KB_MARKER not in build_user_message("Ali", "Konu", "Gövde", [])
    assert build_user_message("Ali", "Konu", "Gövde", [], context=["[x#1] T\nmetin"]).startswith(KB_MARKER)


# -- güvenlik ağı: dil bağımsız süre karşılaştırması --------------------------------------------------
def test_guard_accepts_english_duration_supported_by_turkish_source():
    kaynak = "Hasar bildirimleri teslimden itibaren 7 gün içinde yapılmalıdır. Eksik ürün 5 iş günü içinde."
    draft, changed = guard_draft(
        "Please report damage within 7 days and missing items within 5 business days.", kaynak
    )
    assert not changed and "7 days" in draft


def test_guard_still_blocks_wrong_number_or_unit_class():
    kaynak = "Bildirim 7 gün içinde yapılmalıdır."
    draft, changed = guard_draft("Bildirim 14 gün içinde yapılabilir. Teslimat 7 iş günü sürer.", kaynak)
    assert changed and "14 gün" not in draft and "7 iş günü" not in draft  # sayı farklı / birim sınıfı farklı


# -- değerlendirici ---------------------------------------------------------------------------------
def test_answer_check_requires_all_fact_groups_and_accepts_inflections():
    q = next(x for x in QUESTIONS if x["id"] == "q10")
    assert _answer_ok(q, "Soğuk zincir ürünlerde iade kabul edilmemektedir.")
    q1 = next(x for x in QUESTIONS if x["id"] == "q01")
    assert _answer_ok(q1, "7 gün içinde, fotoğraflı bildirin.")
    assert not _answer_ok(q1, "7 gün içinde bildirin.")  # fotoğraf eksik
    unans = next(x for x in QUESTIONS if not x["answerable"])
    assert _answer_ok(unans, "Fiyat: [ONAY GEREKLİ: fiyat]") and not _answer_ok(unans, "Fiyat 5 EUR")
