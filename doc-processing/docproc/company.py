"""Şirket profili: ilk kurulumda sorulur, panelde ve yapay zekâ yanıtlarında kullanılır."""

from __future__ import annotations

import re

from sqlalchemy.orm import Session

from .db import CompanyProfile

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
LIMITS = {"name": 120, "about": 600, "sender_name": 80, "sender_title": 80, "sender_email": 200}


class ProfileError(ValueError):
    """Kullanıcıya gösterilebilecek (Türkçe) hata."""


def get(session: Session) -> CompanyProfile | None:
    return session.get(CompanyProfile, 1)


def clean(values: dict[str, str]) -> dict[str, str]:
    """Alanları kırpar ve doğrular; şirket adı zorunludur."""
    out = {k: " ".join((values.get(k) or "").split()) for k in LIMITS}  # satır sonu/fazla boşluk yok
    out["about"] = (values.get("about") or "").strip()
    if not out["name"]:
        raise ProfileError("Şirket adı gerekli.")
    for key, limit in LIMITS.items():
        if len(out[key]) > limit:
            raise ProfileError(f"Alan çok uzun (en fazla {limit} karakter): {key}")
    if out["sender_email"] and not _EMAIL.match(out["sender_email"]):
        raise ProfileError("E-posta adresi geçerli görünmüyor.")
    return out


def save(session: Session, values: dict[str, str]) -> CompanyProfile:
    data = clean(values)
    row = get(session)
    if row is None:
        row = CompanyProfile(id=1, **data)
        session.add(row)
    else:
        for key, value in data.items():
            setattr(row, key, value)
    session.commit()
    return row


def ai_payload(profile: CompanyProfile | None) -> dict | None:
    """E-posta ajanına gönderilen şirket bilgisi (kişisel veri değil: şirket adı, faaliyet, imza)."""
    if profile is None:
        return None
    return {
        "name": profile.name,
        "about": profile.about,
        "sender_name": profile.sender_name,
        "sender_title": profile.sender_title,
        "sender_email": profile.sender_email,
    }
