"""E-posta analizini sentetik etiketlerle karşılaştırır ve email-agent/EVAL.md yazar.

    python -m emailagent.evaluate        (``make eval-email``)

Sayılar yalnızca onları üreten sağlayıcı için anlamlıdır; rapor hangisi olduğunu belirtir.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from datetime import date
from pathlib import Path

from shared.llm import LLMClient, get_llm

from .analyze import analyze_email
from .schemas import CATEGORIES, AnalyzeRequest

ROOT = Path(__file__).resolve().parents[2]
ENTITY_KEYS = ["firma", "urun", "miktar", "tarih", "siparis_no"]


def _norm(values: list[str]) -> set[str]:
    return {v.strip().casefold() for v in values if v.strip()}


def _pct(a: float, b: float) -> str:
    return f"%{100 * a / b:.1f}" if b else "—"


def evaluate(emails: list[dict], truth: dict[str, dict], llm: LLMClient) -> dict:
    rows = []
    seconds = 0.0
    for e in emails:
        started = time.perf_counter()
        r = analyze_email(
            AnalyzeRequest(
                subject=e["subject"], body=e["body"], sender=e["from"],
                attachments=[a["filename"] for a in e["attachments"]],
            ),
            llm,
        )  # fmt: skip
        seconds += time.perf_counter() - started
        rows.append((e, truth[e["id"]], r))

    n = len(rows)
    per_cat = {}
    for c in CATEGORIES:
        tp = sum(1 for _, g, r in rows if g["category"] == c and r.category == c)
        fp = sum(1 for _, g, r in rows if g["category"] != c and r.category == c)
        fn = sum(1 for _, g, r in rows if g["category"] == c and r.category != c)
        per_cat[c] = {"tp": tp, "fp": fp, "fn": fn, "support": tp + fn}

    ent = {}
    for k in ENTITY_KEYS:
        tp = fp = fn = 0
        for _, g, r in rows:
            want, got = _norm(g["entities"][k]), _norm(getattr(r.entities, k))
            tp, fp, fn = tp + len(want & got), fp + len(got - want), fn + len(want - got)
        ent[k] = {"tp": tp, "fp": fp, "fn": fn}

    expected_h = [(g["needs_human_expected"], r.needs_human) for _, g, r in rows]
    two = [(g, r) for _, g, r in rows if "two_topics" in g["tags"]]
    confusion = Counter((g["category"], r.category) for _, g, r in rows if g["category"] != r.category)
    return {
        "provider": llm.name,
        "model": getattr(llm, "model", "heuristic"),
        "n": n,
        "category_ok": sum(1 for _, g, r in rows if g["category"] == r.category),
        "priority_ok": sum(1 for _, g, r in rows if g["priority"] == r.priority),
        "language_ok": sum(1 for _, g, r in rows if g["language"] == r.language),
        "per_category": per_cat,
        "entities": ent,
        "needs_human": sum(1 for _, h in expected_h if h),
        "needs_human_expected": sum(1 for e_, _ in expected_h if e_),
        "needs_human_hit": sum(1 for e_, h in expected_h if e_ and h),
        "spam_drafts": sum(1 for _, g, r in rows if g["category"] == "spam" and r.draft_reply),
        "two_topic_secondary_ok": sum(1 for g, r in two if r.secondary_category == g["secondary_category"]),
        "two_topic_total": len(two),
        "confusions": [{"beklenen": a, "tahmin": b, "adet": c} for (a, b), c in confusion.most_common()],
        "avg_seconds": round(seconds / n, 4) if n else 0.0,
        "avg_tokens": (
            (
                round(sum(r.usage.input_tokens for _, _, r in rows) / n),
                round(sum(r.usage.output_tokens for _, _, r in rows) / n),
            )
            if n and all(r.usage and r.usage.measured for _, _, r in rows)
            else None
        ),
    }


def render_markdown(m: dict) -> str:
    note = ""
    if m["provider"] == "mock":
        note = (
            '\n> **Önemli:** Bu sonuçlar `LLM_PROVIDER=mock` ile üretildi. "Model", `mock_llm.py` içindeki '
            "anahtar kelime tabanlı sezgiseldir ve kelime listeleri **bu veri setine bakılarak yazıldı**. "
            "Bu yüzden sayılar iyimserdir ve gerçek bir LLM'in başarımını göstermez. Gerçek model için "
            "`LLM_PROVIDER=openai make eval-email` çalıştırın.\n"
        )
    lines = [
        "# Değerlendirme — E-posta Analiz Ajanı",
        "",
        f"- Tarih: {date.today().isoformat()}",
        f"- Sağlayıcı / model: `{m['provider']}` / `{m['model']}`",
        f"- E-posta sayısı: {m['n']} (sentetik, `sample-data/emails/`)",
        "- Komut: `make eval-email`",
        note,
        "## Özet",
        "",
        "| Ölçüt | Değer |",
        "|---|---|",
        f"| Kategori doğruluğu | {_pct(m['category_ok'], m['n'])} ({m['category_ok']}/{m['n']}) |",
        f"| Öncelik doğruluğu | {_pct(m['priority_ok'], m['n'])} ({m['priority_ok']}/{m['n']}) |",
        f"| Dil tespiti doğruluğu | {_pct(m['language_ok'], m['n'])} ({m['language_ok']}/{m['n']}) |",
        f"| `needs_human` oranı | {_pct(m['needs_human'], m['n'])} ({m['needs_human']}/{m['n']}) |",
        f"| İnsana gitmesi gereken zor e-postaları yakalama | {_pct(m['needs_human_hit'], m['needs_human_expected'])} ({m['needs_human_hit']}/{m['needs_human_expected']}) |",
        f"| İki konulu e-postada ikinci konuyu bulma | {m['two_topic_secondary_ok']}/{m['two_topic_total']} |",
        f"| Spam için üretilen taslak | {m['spam_drafts']} |",
        f"| Ortalama analiz süresi | {m['avg_seconds']} sn/e-posta |",
        *(
            [f"| Ortalama token (giriş / çıkış) | {m['avg_tokens'][0]} / {m['avg_tokens'][1]} |"]
            if m.get("avg_tokens")
            else []
        ),
        "",
        "## Kategori bazında precision / recall",
        "",
        "| Kategori | Destek | Precision | Recall |",
        "|---|---|---|---|",
    ]
    for c, s in m["per_category"].items():
        lines.append(
            f"| `{c}` | {s['support']} | {_pct(s['tp'], s['tp'] + s['fp'])} | {_pct(s['tp'], s['tp'] + s['fn'])} |"
        )
    lines += ["", "## Varlık çıkarımı (tam eşleşme, büyük/küçük harf duyarsız)", "",
              "| Varlık | Precision | Recall |", "|---|---|---|"]  # fmt: skip
    for k, s in m["entities"].items():
        lines.append(f"| `{k}` | {_pct(s['tp'], s['tp'] + s['fp'])} | {_pct(s['tp'], s['tp'] + s['fn'])} |")
    lines += ["", "## Karıştırılan kategoriler", ""]
    if m["confusions"]:
        lines += ["| Beklenen | Tahmin | Adet |", "|---|---|---|"]
        lines += [f"| `{c['beklenen']}` | `{c['tahmin']}` | {c['adet']} |" for c in m["confusions"]]
    else:
        lines.append("Yok.")
    lines += [
        "",
        "## Notlar",
        "",
        "- `needs_human` nedenleri: güven < 0,70, iki konu, şikayet + acil, taslakta doğrulanamayan bilgi.",
        "- Zor e-postalar: belirsiz (3), iki konulu (3), kızgın müşteri (4) — etiketlerde "
        "`needs_human_expected` olarak işaretli.",
        "- Veri seti küçük ve sentetiktir (60 e-posta); sonuçlar gerçek gelen kutusu dağılımını temsil etmez.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    from . import mock_llm  # noqa: F401  (mock işleyiciyi kaydeder)

    folder = ROOT / "sample-data" / "emails"
    emails = json.loads((folder / "emails.json").read_text(encoding="utf-8"))
    truth = {t["id"]: t for t in json.loads((folder / "ground_truth.json").read_text(encoding="utf-8"))}
    m = evaluate(emails, truth, get_llm())
    out = ROOT / "email-agent" / "EVAL.md"
    out.write_text(render_markdown(m), encoding="utf-8")
    print(f"Sağlayıcı: {m['provider']}/{m['model']}")
    print(f"Kategori doğruluğu: {_pct(m['category_ok'], m['n'])}, needs_human: {m['needs_human']}/{m['n']}")
    print(f"Yazıldı: {out}")


if __name__ == "__main__":
    main()
