"""E-posta için prompt injection savunması. Ortak mantık ``shared/injection.py`` içindedir."""

from __future__ import annotations

from shared.injection import EMAIL, REMOVED, clean_subject

is_suspicious = EMAIL.is_suspicious
neutralize = EMAIL.neutralize

__all__ = ["REMOVED", "clean_subject", "is_suspicious", "neutralize"]
