"""Doğruluk raporu (insan düzeltmelerinden ölçülür) ve kullanıcı geri bildirimi."""

from __future__ import annotations

import csv
import io
from collections import Counter
from collections.abc import Callable
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .db import APPROVED, AUTO_APPROVED, REJECTED, AuditLog, Document, Feedback
from .edits import FIELD_LABELS
from .exports import safe_cell

KINDS = {"hata": "Hata bildirimi", "oneri": "Öneri", "soru": "Soru"}
MAX_MESSAGE = 2000


def accuracy_report(session: Session) -> dict:
    """Karara bağlanan belgelerde insanın düzeltmek zorunda kaldığı alanlar.

    Düzeltme sayısı, modelin o alanı yanlış çıkardığının doğrudan ölçüsüdür; belge sayısı küçükse
    oranlar tek başına bir şey söylemez, bu yüzden her zaman ham sayılar da verilir.
    """
    decided = {
        d.id: d.status
        for d in session.scalars(
            select(Document).where(Document.status.in_((APPROVED, AUTO_APPROVED, REJECTED)))
        )
    }
    edits = session.execute(
        select(AuditLog.document_id, AuditLog.field)
        .where(AuditLog.action == "field_edited", AuditLog.document_id.in_(decided or [-1]))
        .distinct()
    ).all()
    per_field: Counter[str] = Counter()
    edited_docs: set[int] = set()
    for doc_id, field in edits:
        per_field[(field or "").split(".")[0].split("[")[0] or "?"] += 1
        edited_docs.add(doc_id)
    total = len(decided)
    auto = [i for i, st in decided.items() if st == AUTO_APPROVED]
    approved_after_review = [i for i, st in decided.items() if st == APPROVED]
    rows = [
        {"alan": k, "etiket": FIELD_LABELS.get(k, k), "duzeltme": n, "oran": n / total if total else 0.0}
        for k, n in per_field.most_common()
    ]
    return {
        "karara_baglanan": total,
        "otomatik_onay": len(auto),
        "incelenip_onaylanan": len(approved_after_review),
        "reddedilen": sum(st == REJECTED for st in decided.values()),
        "duzeltilen_belge": len(edited_docs),
        "duzeltilen_oran": len(edited_docs) / total if total else 0.0,
        "otomatik_onay_sonradan_duzeltilen": len(edited_docs & set(auto)),
        "alanlar": rows,
        "yeterli_veri": total >= 30,
    }


def report_csv(report: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Alan", "Düzeltme sayısı", "Karara bağlanan belgeye oranı"])
    for r in report["alanlar"]:
        w.writerow([safe_cell(r["etiket"]), r["duzeltme"], f"{r['oran']:.3f}"])
    return buf.getvalue().encode("utf-8-sig")


def _go(path: str, **params) -> RedirectResponse:
    query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return RedirectResponse(f"{path}?{query}" if query else path, status_code=303)


def add_quality_routes(
    app: FastAPI,
    *,
    templates: Jinja2Templates,
    get_session: Callable,
    ui_auth: Callable,
    ui_write: Callable,
    ui_admin: Callable,
) -> None:
    @app.get("/dogruluk")
    def accuracy(request: Request, _: str = Depends(ui_auth), session: Session = Depends(get_session)):
        return templates.TemplateResponse(
            request, "accuracy.html", {"page": "dogruluk", "r": accuracy_report(session)}
        )

    @app.get("/dogruluk.csv")
    def accuracy_csv(_: str = Depends(ui_auth), session: Session = Depends(get_session)):
        return Response(
            report_csv(accuracy_report(session)),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="dogruluk-raporu.csv"'},
        )

    @app.get("/geri-bildirim")
    def feedback_page(
        request: Request,
        notice: str | None = None,
        sayfa: str | None = None,
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        items = []
        if request.state.role == "admin":
            items = list(
                session.scalars(select(Feedback).order_by(Feedback.done, Feedback.id.desc()).limit(200))
            )
        return templates.TemplateResponse(
            request,
            "feedback.html",
            {"page": "geri", "kinds": KINDS, "items": items, "notice": notice, "sayfa": (sayfa or "")[:200]},
        )

    @app.post("/geri-bildirim")
    def feedback_send(
        kind: str = Form("oneri"),
        message: str = Form(...),
        page: str = Form(""),
        actor: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        text = message.strip()
        if not text:
            return _go("/geri-bildirim", notice="Mesaj boş olamaz.")
        if session.scalar(select(func.count()).select_from(Feedback).where(Feedback.actor == actor)) >= 500:
            return _go("/geri-bildirim", notice="Çok fazla geri bildirim gönderdiniz; lütfen bekleyin.")
        session.add(
            Feedback(
                actor=actor,
                kind=kind if kind in KINDS else "oneri",
                page=page[:200] or None,
                message=text[:MAX_MESSAGE],
            )  # fmt: skip
        )
        session.commit()
        return _go("/geri-bildirim", notice="Teşekkürler, geri bildiriminiz kaydedildi.")

    @app.post("/geri-bildirim/{fid}/tamam")
    def feedback_done(fid: int, _: str = Depends(ui_admin), session: Session = Depends(get_session)):
        item = session.get(Feedback, fid)
        if item is not None:
            item.done = not item.done
            session.commit()
        return _go("/geri-bildirim")
