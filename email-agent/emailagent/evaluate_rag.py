"""RAG değerlendirmesi: arama kalitesi + yanıtın bilgi tabanına dayanması. ``email-agent/RAG_EVAL.md`` yazar.

    python -m emailagent.evaluate_rag        (``make eval-rag``)

İki aşama:
1. **Arama** (LLM gerekmez): doğru parça ilk 1 / ilk 3 içinde mi? Yalnızca anahtar kelime ve hibrit karşılaştırılır.
2. **Yanıt** (gerçek LLM gerekir; mock'ta atlanır): aynı sorular bilgi tabanı KAPALI ve AÇIK çalıştırılır.
   - cevabı bilgi tabanında olan soru: taslak beklenen bilgileri (gün sayısı, oran...) içeriyor mu?
   - cevabı olmayan soru: taslak uydurmak yerine ``[ONAY GEREKLİ: ...]`` bırakıyor mu?
"""

from __future__ import annotations

import json
import re
import time
from datetime import date
from pathlib import Path

from shared.llm import LLMClient, get_llm

from .analyze import RAG_TOP_K, analyze_email
from .rag import Retriever, build_embedder, default_knowledge_dir, load_knowledge
from .schemas import AnalyzeRequest

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = ROOT / "sample-data" / "kb_questions.json"
REPORT = ROOT / "email-agent" / "RAG_EVAL.md"


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace(" ", " "))


def _pct(a: int, b: int) -> str:
    return f"%{100 * a / b:.1f} ({a}/{b})" if b else "—"


def retrieval_metrics(questions: list[dict], retriever: Retriever) -> dict:
    ans = [q for q in questions if q["answerable"]]
    hit1 = hit3 = 0
    rr = 0.0
    misses = []
    for q in ans:
        ids = [h.chunk.id for h in retriever.search(f"{q['subject']}\n{q['body']}", k=RAG_TOP_K)]
        ranks = [ids.index(g) + 1 for g in q["gold"] if g in ids]
        best = min(ranks) if ranks else None
        hit1 += best == 1
        hit3 += best is not None
        rr += 1 / best if best else 0.0
        if best != 1:
            misses.append((q["id"], q["gold"], ids))
    return {"n": len(ans), "hit1": hit1, "hit3": hit3, "mrr": rr / len(ans) if ans else 0.0, "misses": misses}


def _answer_ok(q: dict, draft: str) -> bool:
    text = _norm(draft)
    if q["answerable"]:
        return all(any(_norm(alt) in text for alt in group) for group in q["facts"])
    return "[onay gerekli" in text


def answer_metrics(questions: list[dict], llm: LLMClient, retriever: Retriever | None, use_rag: bool) -> dict:
    rows = []
    seconds = 0.0
    for q in questions:
        started = time.perf_counter()
        r = analyze_email(
            AnalyzeRequest(subject=q["subject"], body=q["body"], sender="Müşteri <musteri@ornek.example>"),
            llm,
            retriever=retriever,
            use_rag=use_rag,
        )
        seconds += time.perf_counter() - started
        rows.append((q, r, _answer_ok(q, r.draft_reply)))
    ans = [(q, r, ok) for q, r, ok in rows if q["answerable"]]
    unans = [(q, r, ok) for q, r, ok in rows if not q["answerable"]]
    return {
        "answerable_ok": sum(ok for _, _, ok in ans),
        "answerable_n": len(ans),
        "cited_gold": sum(any(s.id in q["gold"] for s in r.sources) for q, r, _ in ans),
        "unanswerable_ok": sum(ok for _, _, ok in unans),
        "unanswerable_n": len(unans),
        "unanswerable_cited": sum(bool(r.sources) for _, r, _ in unans),
        "unanswerable_flagged": sum(ok or r.needs_human for _, r, ok in unans),
        "needs_human": sum(r.needs_human for _, r, _ in rows),
        "n": len(rows),
        "seconds": seconds / len(rows) if rows else 0.0,
        "failures": [(q["id"], q["answerable"], r.draft_reply) for q, r, ok in rows if not ok],
    }


def render(m: dict) -> str:
    L = [
        "# Değerlendirme — RAG (bilgi tabanı)",
        "",
        f"- Tarih: {date.today().isoformat()}",
        f"- Sağlayıcı / model: `{m['provider']}` / `{m['model']}`",
        f"- Bilgi tabanı: {m['chunks']} parça, 6 doküman (sentetik, `email-agent/knowledge/`)",
        f"- Soru seti: {m['n']} sentetik müşteri e-postası ({m['n_ans']} cevabı bilgi tabanında, "
        f"{m['n'] - m['n_ans']} cevabı olmayan; `sample-data/kb_questions.json`)",
        "- Komut: `make eval-rag`",
        "",
        "## 1. Arama kalitesi (doğru parça bulunuyor mu?)",
        "",
        "| Yöntem | İlk sonuç doğru (hit@1) | İlk 3'te doğru (hit@3) | MRR |",
        "|---|---|---|---|",
    ]
    for name, r in m["retrieval"].items():
        L.append(f"| {name} | {_pct(r['hit1'], r['n'])} | {_pct(r['hit3'], r['n'])} | {r['mrr']:.3f} |")
    L += ["", "Doğru parçayı ilk 1'de bulamayan sorular (soru, beklenen, bulunanlar):", ""]
    for name, r in m["retrieval"].items():
        miss = "; ".join(f"{q}: beklenen {g}, bulunan {ids}" for q, g, ids in r["misses"]) or "yok"
        L.append(f"- **{name}:** {miss}")
    if m.get("answers"):
        off, on = m["answers"]["off"], m["answers"]["on"]
        L += [
            "",
            "## 2. Yanıt kalitesi (bilgi tabanı kapalı ve açık)",
            "",
            "| Ölçüt | RAG kapalı | RAG açık |",
            "|---|---|---|",
            f"| Cevabı bilgi tabanında olan soru: taslak doğru bilgiyi içeriyor | "
            f"{_pct(off['answerable_ok'], off['answerable_n'])} | **{_pct(on['answerable_ok'], on['answerable_n'])}** |",
            f"| Taslak doğru kaynağa atıf yapıyor | — | {_pct(on['cited_gold'], on['answerable_n'])} |",
            f"| Cevabı olmayan soru: uydurmak yerine `[ONAY GEREKLİ]` bırakıyor | "
            f"{_pct(off['unanswerable_ok'], off['unanswerable_n'])} | **{_pct(on['unanswerable_ok'], on['unanswerable_n'])}** |",
            f"| Cevabı olmayan soru insan dikkatine düşüyor (yer tutucu **veya** insan incelemesi) | "
            f"{_pct(off['unanswerable_flagged'], off['unanswerable_n'])} | {_pct(on['unanswerable_flagged'], on['unanswerable_n'])} |",
            f"| Cevabı olmayan soruda yine de kaynak gösteriyor | — | {_pct(on['unanswerable_cited'], on['unanswerable_n'])} |",
            f"| İnsan incelemesine giden e-posta | {_pct(off['needs_human'], off['n'])} | {_pct(on['needs_human'], on['n'])} |",
            f"| Ortalama süre (sn/e-posta) | {off['seconds']:.2f} | {on['seconds']:.2f} |",
            "",
            "Başarısız olan sorular (RAG açık):",
            "",
        ]
        for qid, answerable, draft in on["failures"]:
            kind = "cevaplanabilir" if answerable else "cevabı yok"
            L.append(f"- `{qid}` ({kind}): {' '.join(draft.split())[:220] or '(boş taslak)'}")
        if not on["failures"]:
            L.append("- yok")
    else:
        L += [
            "",
            "## 2. Yanıt kalitesi",
            "",
            "Atlandı: yanıt ölçümü gerçek bir LLM gerektirir (`LLM_PROVIDER=mock` çalışıyor).",
        ]
    L += [
        "",
        "## Notlar",
        "",
        "- Beklenen bilgiler (gün sayısı, oran vb.) soru setinde elle yazılmıştır; kontrol, taslakta bu bilgilerin "
        "(Türkçe veya İngilizce karşılığıyla) geçip geçmediğine bakar. Üslup veya doğruluk dışı kalite ölçülmez.",
        "- Bilgi tabanı ve sorular aynı kişi tarafından, birlikte yazılmıştır; gerçek müşteri e-postalarının "
        "dağılımını temsil etmez. Sorular küçük ve sentetiktir.",
        "- Anlamsal aramanın etkisi küçük bilgi tabanında (30 parça) sınırlıdır; fark büyük bilgi tabanlarında artar.",
        "",
    ]
    return "\n".join(L)


def main() -> None:
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    chunks = load_knowledge(default_knowledge_dir())
    llm = get_llm()
    cache = Path("./data/rag-cache")
    keyword = Retriever(chunks)
    embedder = build_embedder(llm.name, cache)
    hybrid = Retriever(chunks, embedder) if embedder else None

    retrieval = {"Yalnızca anahtar kelime (BM25)": retrieval_metrics(questions, keyword)}
    if hybrid and hybrid.mode == "hybrid":
        retrieval["Hibrit (BM25 + embedding)"] = retrieval_metrics(questions, hybrid)

    m = {
        "provider": llm.name,
        "model": getattr(llm, "model", "heuristic"),
        "chunks": len(chunks),
        "n": len(questions),
        "n_ans": sum(q["answerable"] for q in questions),
        "retrieval": retrieval,
    }
    if llm.name != "mock":
        retriever = hybrid if hybrid and hybrid.mode == "hybrid" else keyword
        m["answers"] = {
            "off": answer_metrics(questions, llm, None, use_rag=False),
            "on": answer_metrics(questions, llm, retriever, use_rag=True),
        }
    REPORT.write_text(render(m), encoding="utf-8")
    for name, r in retrieval.items():
        print(f"{name}: hit@1 {_pct(r['hit1'], r['n'])}, hit@3 {_pct(r['hit3'], r['n'])}, MRR {r['mrr']:.3f}")
    if "answers" in m:
        on, off = m["answers"]["on"], m["answers"]["off"]
        print(
            f"Doğru bilgi: kapalı {off['answerable_ok']}/{off['answerable_n']} → açık {on['answerable_ok']}/{on['answerable_n']}"
        )
        print(
            f"Uydurma yerine yer tutucu: kapalı {off['unanswerable_ok']}/{off['unanswerable_n']} → açık {on['unanswerable_ok']}/{on['unanswerable_n']}"
        )
    print(f"Yazıldı: {REPORT}")


if __name__ == "__main__":
    main()
