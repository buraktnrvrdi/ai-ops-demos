import json
from collections import Counter

import pdfplumber


def test_generates_thirty_documents(corpus):
    out, docs = corpus
    assert len(docs) == 30
    assert len(list((out / "documents").glob("*.pdf"))) == 30
    assert len(list((out / "ground_truth").glob("*.json"))) == 30


def test_document_type_mix(corpus):
    _, docs = corpus
    assert Counter(d.doc_type for d in docs) == {
        "commercial_invoice": 12,
        "packing_list": 9,
        "proforma_invoice": 9,
    }


def test_languages_and_currencies_are_mixed(corpus):
    _, docs = corpus
    assert {d.lang for d in docs} == {"tr", "en"}
    assert {d.currency for d in docs} == {"EUR", "USD", "TRY"}


def test_scanned_documents_have_no_text_layer(corpus):
    out, docs = corpus
    scanned = [d for d in docs if d.scanned]
    assert len(scanned) == 3
    for d in docs:
        with pdfplumber.open(out / "documents" / f"{d.stem}.pdf") as pdf:
            text = (pdf.pages[0].extract_text() or "").strip()
        assert (len(text) < 20) == d.scanned, d.stem


def test_duplicate_pairs_share_number_and_seller(corpus):
    _, docs = corpus
    pairs = Counter((d.number, d.seller["name"]) for d in docs)
    assert sorted(pairs.values()).count(2) == 2


def test_total_mismatch_is_really_printed(corpus, ground_truth):
    _, docs = corpus
    flagged = [d for d in docs if "total_mismatch" in d.defects]
    assert len(flagged) == 3
    for d in flagged:
        gt = ground_truth[d.stem]
        assert abs(sum(i["total"] for i in gt["items"]) - gt["subtotal"]) > 1.0


def test_clean_documents_have_consistent_totals(corpus, ground_truth):
    _, docs = corpus
    for d in docs:
        if d.is_invoice and "total_mismatch" not in d.defects:
            gt = ground_truth[d.stem]
            assert abs(sum(i["total"] for i in gt["items"]) - gt["subtotal"]) < 0.05
            assert abs(gt["subtotal"] + gt["vat_amount"] - gt["total_amount"]) < 0.05


def test_missing_fields_are_null_in_ground_truth(corpus, ground_truth):
    _, docs = corpus
    missing = {
        d.stem: d.defects for d in docs if any(x.startswith("missing_field") for x in d.defects)
    }
    assert len(missing) == 3
    kinds = {x.split(":")[1] for v in missing.values() for x in v if x.startswith("missing_field")}
    assert kinds == {"incoterms", "seller_tax_id", "payment_due_date"}
    for stem, defects in missing.items():
        field = next(x.split(":")[1] for x in defects if x.startswith("missing_field"))
        assert ground_truth[stem][field] is None


def test_generation_is_deterministic(tmp_path, generator):
    generator.generate(tmp_path, seed=7)
    again = tmp_path / "again"
    generator.generate(again, seed=7)
    for f in sorted((tmp_path / "ground_truth").glob("*.json")):
        assert json.loads(f.read_text()) == json.loads(
            (again / "ground_truth" / f.name).read_text()
        )


def test_all_data_is_fictional(corpus, ground_truth):
    for gt in ground_truth.values():
        assert gt["buyer_name"] == "Marmara Gıda İthalat A.Ş."
        assert gt["buyer_tax_id"].startswith("999")
