import importlib.util
import json
import sys
from datetime import datetime
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import pytest
from conftest import ROOT

from emailagent.evaluate import evaluate, render_markdown
from emailagent.seed_mail import build_messages
from shared.llm import get_llm

N8N_DIR = ROOT / "email-agent" / "n8n"
FILES = [
    "01-email-triage.json",
    "02-daily-digest.json",
    "03-attachment-to-doc-processing.json",
    "04-error-handler.json",
]
TZ = ZoneInfo("Europe/Istanbul")


@pytest.fixture(scope="module")
def workflows():
    return {f: json.loads((N8N_DIR / f).read_text(encoding="utf-8")) for f in FILES}


def test_committed_workflows_match_builder(workflows):
    spec = importlib.util.spec_from_file_location("build_workflows", N8N_DIR / "build_workflows.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert module.triage() == workflows["01-email-triage.json"]
    assert module.digest() == workflows["02-daily-digest.json"]
    assert module.attachments() == workflows["03-attachment-to-doc-processing.json"]
    assert module.errors() == workflows["04-error-handler.json"]


def test_connections_point_to_existing_nodes(workflows):
    for name, wf in workflows.items():
        names = {n["name"] for n in wf["nodes"]}
        assert len(names) == len(wf["nodes"]), name
        for src, outs in wf["connections"].items():
            assert src in names, (name, src)
            for target in outs["main"][0]:
                assert target["node"] in names, (name, target)


def test_node_names_are_turkish_and_ids_unique(workflows):
    ids = [n["id"] for wf in workflows.values() for n in wf["nodes"]]
    assert len(ids) == len(set(ids))
    turkish = set("çğıöşüÇĞİÖŞÜ")
    assert sum(any(c in turkish for c in n["name"]) for wf in workflows.values() for n in wf["nodes"]) > 10


def test_no_workflow_can_send_email_to_customers(workflows):
    forbidden = {"n8n-nodes-base.emailSend", "n8n-nodes-base.gmail", "n8n-nodes-base.microsoftOutlook"}
    for wf in workflows.values():
        for n in wf["nodes"]:
            assert n["type"] not in forbidden
            url = str(n["parameters"].get("url", ""))
            if url.endswith("/api/v1/send"):
                # tek istisna: günlük rapor, yerel Mailpit'e şirket içi adrese bırakılır
                assert (
                    "mailpit:8025" in url and "operasyon@marmaragida.example" in n["parameters"]["jsonBody"]
                )


def test_flows_use_error_workflow_and_token_from_env(workflows):
    for name in FILES[:3]:
        assert workflows[name]["settings"]["errorWorkflow"] == workflows["04-error-handler.json"]["id"]
    text = json.dumps(workflows)
    assert "$env.API_TOKEN" in text and "change-me" not in text


def test_triage_skips_internal_mail(workflows):
    q = json.dumps(workflows["01-email-triage.json"])
    assert "-from:marmaragida.example" in q


def test_seed_messages_stay_within_today_and_keep_ids():
    emails = json.loads((ROOT / "sample-data" / "emails" / "emails.json").read_text(encoding="utf-8"))
    now = datetime(2026, 11, 29, 1, 5, tzinfo=TZ)  # gece yarısından hemen sonra
    msgs = build_messages(emails, keep_dates=False, now=now)
    dates = [parsedate_to_datetime(m["Date"]).astimezone(TZ) for m in msgs]
    assert all(d.date() == now.date() and d <= now for d in dates)
    assert [m["Message-ID"] for m in msgs] == [e["message_id"] for e in emails]
    assert sum(1 for m in msgs if any(p.get_filename() for p in m.iter_attachments())) == 4


def test_seed_messages_can_keep_original_dates():
    emails = json.loads((ROOT / "sample-data" / "emails" / "emails.json").read_text(encoding="utf-8"))[:2]
    msgs = build_messages(emails, keep_dates=True, now=datetime.now(TZ))
    assert parsedate_to_datetime(msgs[0]["Date"]).strftime("%Y-%m-%d") == emails[0]["received_at"][:10]


def test_email_eval_report(email_set):
    emails, truth = email_set
    m = evaluate(emails, truth, get_llm("mock"))
    assert m["n"] == 60 and m["spam_drafts"] == 0
    assert sum(s["support"] for s in m["per_category"].values()) == 60
    md = render_markdown(m)
    assert "LLM_PROVIDER=mock" in md and "iyimser" in md and "| `sikayet` |" in md
