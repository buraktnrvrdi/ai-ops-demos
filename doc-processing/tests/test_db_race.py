"""Boş veritabanında iki sürecin aynı anda tablo yaratması (Render açılışında konteyneri düşüren yarış)."""

import pytest
from sqlalchemy.exc import OperationalError

from docproc import db as doc_db
from emailagent import db as email_db


@pytest.mark.parametrize("mod", [doc_db, email_db])
def test_table_creation_survives_a_concurrent_creator(mod, monkeypatch, tmp_path):
    real = mod.Base.metadata.create_all
    calls = []

    def flaky(engine, *a, **k):
        calls.append(1)
        if len(calls) == 1:
            real(engine)  # öteki süreç tabloları şimdi yarattı
            raise OperationalError("CREATE TABLE x", {}, Exception("table x already exists"))
        return real(engine, *a, **k)

    monkeypatch.setattr(mod.Base.metadata, "create_all", flaky)
    engine, _ = mod.make_session_factory(f"sqlite:///{tmp_path / 'r.db'}")
    assert len(calls) == 2 and engine is not None


@pytest.mark.parametrize("mod", [doc_db, email_db])
def test_other_database_errors_are_not_swallowed(mod, monkeypatch, tmp_path):
    def broken(engine, *a, **k):
        raise OperationalError("SELECT", {}, Exception("disk I/O error"))

    monkeypatch.setattr(mod.Base.metadata, "create_all", broken)
    with pytest.raises(OperationalError):
        mod.make_session_factory(f"sqlite:///{tmp_path / 'r.db'}")
