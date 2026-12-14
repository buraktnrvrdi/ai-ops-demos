"""İş kurallarının çalışma zamanı ayarları (``create_app`` ortam değişkenlerinden doldurur)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Policy:
    learning_enabled: bool = True
    learn_min_count: int = 2
    require_known_supplier: bool = False
    price_alert_pct: float = 10.0


POLICY = Policy()


def configure(settings) -> None:
    POLICY.learning_enabled = settings.learning_enabled
    POLICY.learn_min_count = settings.learn_min_count
    POLICY.require_known_supplier = settings.require_known_supplier
    POLICY.price_alert_pct = settings.price_alert_pct
