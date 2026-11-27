"""İşleme hattını sentetik ground truth ile karşılaştırır ve EVAL.md yazar.

    python -m docproc.evaluate        (``make eval``)

Sayılar yalnızca onları üreten sağlayıcı için anlamlıdır; EVAL.md hangisi olduğunu belirtir.
``LLM_PROVIDER=mock`` iken "model", ``mock_llm.py`` içindeki sezgisel ayrıştırıcıdır.
"""

from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from shared.llm import LLMClient, get_llm

from .pipeline import process_document
from .schemas import SCALAR_FIELDS, LineItem

ROOT = Path(__file__).resolve().parents[2]
ITEM_FIELDS = list(LineItem.model_fields)
DEFECT_KINDS = ["total_mismatch", "missing_field", "duplicate_number", "scanned", "odd_date_format"]


def same(got, want) -> bool:
    if want is None or got is None:
        return want is None and got is None
    if isinstance(want, int | float) and isinstance(got, int | float):
        return abs(got - want) < 0.005
    return str(got).strip() == str(want).strip()


def evaluate(samples: Path, llm: LLMClient) -> dict:
    docs = sorted((samples / "documents").glob("*.pdf"))
    seen: set[tuple[str, str]] = set()
    field_ok: dict[str, list[int]] = defaultdict(lambda: [0, 0])  # ad -> [doğru, toplam]
    defects: dict[str, list[int]] = {k: [0, 0] for k in DEFECT_KINDS}  # [incelemeye giden, toplam]
    per_doc = []
    wrong_total = 0
    seconds = []

    for pdf in docs:
        gt = json.loads((samples / "ground_truth" / f"{pdf.stem}.json").read_text(encoding="utf-8"))
        res = process_document(pdf, llm, lambda n, s: (n, s) in seen)
        v = res.document
        ex = v.extraction
        seen.add((ex.document_number.value, ex.seller_name.value))
        seconds.append(res.seconds)

        wrong_fields = []
        for name in SCALAR_FIELDS:
            ok = same(getattr(res.raw, name).value, gt[name])
            field_ok[name][0] += ok
            field_ok[name][1] += 1
            if not ok:
                wrong_fields.append(name)
        for i, want in enumerate(gt["items"]):
            got = res.raw.items[i] if i < len(res.raw.items) else None
            for sub in ITEM_FIELDS:
                ok = got is not None and same(getattr(got, sub).value, want[sub])
                field_ok[f"items.{sub}"][0] += ok
                field_ok[f"items.{sub}"][1] += 1
                if not ok:
                    wrong_fields.append(f"items[{i}].{sub}")
        if len(res.raw.items) > len(gt["items"]):
            wrong_fields.append("items[extra]")

        wrong_total += len(wrong_fields)

        for kind in DEFECT_KINDS:
            if any(d.startswith(kind) for d in gt["meta"]["defects"]):
                defects[kind][1] += 1
                defects[kind][0] += v.needs_review
        per_doc.append(
            {
                "file": pdf.name,
                "auto": not v.needs_review,
                "wrong": wrong_fields,
                "confidence": v.overall_confidence,
                "defects": gt["meta"]["defects"],
                "expect_review": gt["meta"]["expect_review"],
            }
        )

    n = len(per_doc)
    auto = [d for d in per_doc if d["auto"]]
    cells_ok = sum(c for c, _ in field_ok.values())
    cells_total = sum(t for _, t in field_ok.values())
    return {
        "n_docs": n,
        "provider": llm.name,
        "model": getattr(llm, "model", "heuristic"),
        "cells_ok": cells_ok,
        "cells_total": cells_total,
        "field_ok": dict(field_ok),
        "auto_pass": len(auto),
        "wrong_auto_approvals": sum(1 for d in auto if d["wrong"]),
        "unneeded_reviews": sum(
            1 for d in per_doc if not d["auto"] and not d["wrong"] and not d["expect_review"]
        ),
        "wrong_docs": sum(1 for d in per_doc if d["wrong"]),
        "wrong_total": wrong_total,
        "defects": defects,
        "avg_seconds": round(sum(seconds) / n, 3) if n else 0.0,
        "per_doc": per_doc,
    }


def _pct(a: int, b: int) -> str:
    return f"%{100 * a / b:.1f}" if b else "—"


def render_markdown(m: dict) -> str:
    mock_note = ""
    if m["provider"] == "mock":
        mock_note = (
            '\n> **Önemli:** Bu sonuçlar `LLM_PROVIDER=mock` ile üretildi. "Model", '
            "`mock_llm.py` içindeki etiket/regex tabanlı bir ayrıştırıcıdır (görsel okuyamaz). "
            "Gerçek bir LLM'in doğruluğunu **göstermez**; doğrulama kuralları ve inceleme kuyruğu "
            "mantığını ölçer. Gerçek model için `LLM_PROVIDER=openai make eval` çalıştırın.\n"
        )
    lines = [
        "# Değerlendirme — Evrak İşleme",
        "",
        f"- Tarih: {date.today().isoformat()}",
        f"- Sağlayıcı / model: `{m['provider']}` / `{m['model']}`",
        f"- Belge sayısı: {m['n_docs']} (sentetik, `sample-data/`)",
        "- Komut: `make eval`",
        mock_note,
        "## Özet",
        "",
        "| Ölçüt | Değer |",
        "|---|---|",
        f"| Alan bazında doğruluk (ham çıkarım) | {_pct(m['cells_ok'], m['cells_total'])} ({m['cells_ok']}/{m['cells_total']}) |",
        f"| Otomatik geçen belge oranı | {_pct(m['auto_pass'], m['n_docs'])} ({m['auto_pass']}/{m['n_docs']}) |",
        f"| **Hatalı otomatik onay** (otomatik geçti ama en az 1 alan yanlış) | **{m['wrong_auto_approvals']}** |",
        f"| Hatalı alan içeren belgelerin incelemeye gitme oranı | {_pct(m['wrong_docs'] - m['wrong_auto_approvals'], m['wrong_docs'])} ({m['wrong_docs'] - m['wrong_auto_approvals']}/{m['wrong_docs']}) |",
        f"| Gereksiz inceleme (tüm alanlar doğru ve belge kusursuz ama incelemeye düşen) | {m['unneeded_reviews']} |",
        f"| Ortalama işlem süresi | {m['avg_seconds']} sn/belge |",
        "",
        "## Bilinçli zorluklar: incelemeye düşme",
        "",
        "| Zorluk | Belge | İncelemeye giden |",
        "|---|---|---|",
    ]
    for kind, (sent, total) in m["defects"].items():
        lines.append(f"| `{kind}` | {total} | {sent} ({_pct(sent, total)}) |")
    lines += [
        "",
        "## Alan bazında doğruluk",
        "",
        "| Alan | Doğru / Toplam | Oran |",
        "|---|---|---|",
    ]
    for name, (ok, total) in sorted(m["field_ok"].items()):
        lines.append(f"| `{name}` | {ok}/{total} | {_pct(ok, total)} |")
    wrong_docs = [d for d in m["per_doc"] if d["wrong"]]
    lines += ["", "## Hatalı alan içeren belgeler", ""]
    if wrong_docs:
        lines += ["| Belge | Otomatik geçti mi | Yanlış alanlar |", "|---|---|---|"]
        for d in wrong_docs:
            shown = ", ".join(d["wrong"][:6]) + (" …" if len(d["wrong"]) > 6 else "")
            lines.append(f"| {d['file']} | {'evet' if d['auto'] else 'hayır'} | {shown} |")
    else:
        lines.append("Yok.")
    lines += [
        "",
        "## Notlar",
        "",
        "- Doğruluk, doğrulama **öncesi** ham çıkarım üzerinden ölçülür; ground truth belgede "
        "*basılı* değerlerdir (yanlış toplamlı faturada yanlış basılı toplam beklenir).",
        "- Kusurlu belgeler (yanlış toplam, eksik alan, mükerrer) doğru çıkarılsa bile incelemeye "
        '  gitmelidir; bunlar "gereksiz inceleme" sayılmaz. Belirsiz ama doğru okunan değerler '
        "(ör. iki haneli yıl) gereksiz inceleme sayılır.",
        "- Veri sentetik ve küçüktür (30 belge); sonuçlar gerçek dünya dağılımını temsil etmez.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    from . import mock_llm  # noqa: F401  (mock işleyiciyi kaydeder)

    llm = get_llm()
    samples = ROOT / "sample-data"
    if not (samples / "documents").exists():
        raise SystemExit("sample-data/documents yok: önce `make samples` çalıştırın.")
    metrics = evaluate(samples, llm)
    out = ROOT / "doc-processing" / "EVAL.md"
    out.write_text(render_markdown(metrics), encoding="utf-8")
    print(f"Sağlayıcı: {metrics['provider']}/{metrics['model']}")
    print(f"Alan doğruluğu: {_pct(metrics['cells_ok'], metrics['cells_total'])}")
    print(
        f"Otomatik geçen: {metrics['auto_pass']}/{metrics['n_docs']}, hatalı otomatik onay: {metrics['wrong_auto_approvals']}"
    )
    print(f"Yazıldı: {out}")


if __name__ == "__main__":
    main()
