import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="session")
def email_generator():
    path = ROOT / "sample-data" / "generate_emails.py"
    spec = importlib.util.spec_from_file_location("sample_generate_emails", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def email_set(tmp_path_factory, email_generator):
    """Yeni üretilmiş e-posta seti: (e-postalar, id -> ground truth)."""
    out = tmp_path_factory.mktemp("emails")
    email_generator.generate(out, seed=42)
    emails = json.loads((out / "emails.json").read_text(encoding="utf-8"))
    truth = json.loads((out / "ground_truth.json").read_text(encoding="utf-8"))
    return emails, {t["id"]: t for t in truth}
