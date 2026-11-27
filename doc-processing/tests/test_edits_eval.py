import pytest

from docproc.edits import EditError, apply_changes, format_value
from docproc.evaluate import evaluate, render_markdown, same
from docproc.mock_llm import mock_extract
from docproc.schemas import Extraction
from shared.llm import get_llm


def blank() -> Extraction:
    return mock_extract("", "")


def test_apply_changes_parses_comma_decimal_and_sets_full_confidence():
    ex = blank()
    applied = apply_changes(ex, {"subtotal": "12,5"})
    assert applied == [("subtotal", "", "12.5")]
    assert ex.subtotal.value == 12.5 and ex.subtotal.confidence == 1.0


def test_apply_changes_empty_string_clears_value():
    ex = blank()
    apply_changes(ex, {"seller_name": "A"})
    assert apply_changes(ex, {"seller_name": ""}) == [("seller_name", "A", "")]
    assert ex.seller_name.value is None


def test_apply_changes_is_atomic_on_error():
    ex = blank()
    with pytest.raises(EditError):
        apply_changes(ex, {"seller_name": "A", "subtotal": "abc"})
    assert ex.seller_name.value is None


def test_apply_changes_rejects_unknown_and_out_of_range_item_keys():
    ex = blank()
    for key in ("items", "items[0].unit", "foo", "items[x].unit"):
        with pytest.raises(EditError):
            apply_changes(ex, {key: "1"})


def test_format_value():
    assert format_value(None) == "" and format_value(5467.0) == "5467"
    assert format_value(12.5) == "12.5" and format_value("x") == "x"


def test_same_compares_numbers_with_tolerance_and_none_strictly():
    assert same(10.001, 10.0) and not same(10.1, 10.0)
    assert same(None, None) and not same(None, "a") and not same("a", None)
    assert same(" A ", "A")


def test_evaluate_reports_consistent_metrics(corpus):
    out, docs = corpus
    m = evaluate(out, get_llm("mock"))
    assert m["n_docs"] == 30 and m["provider"] == "mock"
    assert 0 < m["cells_ok"] <= m["cells_total"]
    assert m["wrong_auto_approvals"] == 0  # mock modda hatalı hiçbir şey otomatik onaylanmamalı
    assert m["defects"]["total_mismatch"] == [3, 3]
    assert m["defects"]["scanned"] == [3, 3]
    assert 0 < m["auto_pass"] < 30


def test_markdown_report_labels_mock_results(corpus):
    out, _ = corpus
    md = render_markdown(evaluate(out, get_llm("mock")))
    assert "LLM_PROVIDER=mock" in md and "göstermez" in md
    assert "Hatalı otomatik onay" in md and "| `subtotal` |" in md
