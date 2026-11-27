import json
from collections import Counter

from conftest import ROOT


def test_sixty_emails_with_expected_category_mix(email_set):
    emails, truth = email_set
    assert len(emails) == 60
    assert Counter(t["category"] for t in truth.values()) == {
        "teklif_talebi": 10, "siparis": 10, "sevkiyat_gumruk": 10, "odeme_finans": 9,
        "sikayet": 8, "bilgi": 7, "spam": 6,
    }  # fmt: skip


def test_labels_are_kept_separate_from_mail_content(email_set):
    emails, truth = email_set
    assert {e["id"] for e in emails} == set(truth)
    for e in emails:
        assert "category" not in e and "priority" not in e


def test_both_languages_present(email_set):
    _, truth = email_set
    langs = Counter(t["language"] for t in truth.values())
    assert langs["tr"] > 0 and langs["en"] > 0


def test_hard_cases_present(email_set):
    _, truth = email_set
    tags = Counter(tag for t in truth.values() for tag in t["tags"])
    assert tags["two_topics"] == 3 and tags["ambiguous"] == 3 and tags["attachment"] == 4
    assert tags["angry"] == 4
    assert all(t["secondary_category"] for t in truth.values() if "two_topics" in t["tags"])


def test_attachments_point_to_generated_documents(email_set):
    emails, _ = email_set
    files = [a["filename"] for e in emails for a in e["attachments"]]
    assert len(files) == 4
    for f in files:
        assert (ROOT / "sample-data" / "documents" / f).exists(), f


def test_senders_use_reserved_example_domains(email_set):
    emails, _ = email_set
    assert all(e["from"].rstrip(">").endswith(".example") for e in emails)


def test_some_emails_contain_pii_to_mask(email_set):
    emails, _ = email_set
    bodies = "\n".join(e["body"] for e in emails)
    assert "IBAN" in bodies and "+90 532" in bodies and "10000000146" in bodies


def test_committed_dataset_matches_generator(email_set):
    emails, truth = email_set
    committed = ROOT / "sample-data" / "emails"
    assert json.loads((committed / "emails.json").read_text(encoding="utf-8")) == emails
    committed_truth = json.loads((committed / "ground_truth.json").read_text(encoding="utf-8"))
    assert {t["id"]: t for t in committed_truth} == truth
