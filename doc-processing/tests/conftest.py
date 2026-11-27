import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_generator():
    spec = importlib.util.spec_from_file_location(
        "sample_generate", ROOT / "sample-data" / "generate.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses needs the module registered
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def generator():
    return _load_generator()


@pytest.fixture(scope="session")
def corpus(tmp_path_factory, generator):
    """Freshly generated sample corpus: (directory, docs)."""
    out = tmp_path_factory.mktemp("samples")
    docs = generator.generate(out, seed=42)
    return out, docs


@pytest.fixture(scope="session")
def ground_truth(corpus):
    out, docs = corpus
    return {d.stem: json.loads((out / "ground_truth" / f"{d.stem}.json").read_text()) for d in docs}
