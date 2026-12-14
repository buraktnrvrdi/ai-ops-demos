# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""Gerçek kullanım sayfaları: kayıtlı firmalar, öğrenilen kurallar, entegrasyonlar (aktarım/bildirim/klasör)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import companies, folderwatch, learning, mailbox, orders, outbox
from .db import EXPORTABLE, Company, Document, LearnedRule, MailboxState, OutboxJob, PurchaseOrder
from .doctypes import REGISTRY
from .integrations import ServiceUnavailable
from .settings import Settings

MAX_CSV_BYTES = 1024 * 1024
MAX_ORDER_BYTES = 5 * 1024 * 1024


def _go(path: str, **params) -> RedirectResponse:
    query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return RedirectResponse(f"{path}?{query}" if query else path, status_code=303)


def add_feature_routes(
    app: FastAPI,
    *,
    templates: Jinja2Templates,
    get_session: Callable,
    api_auth: Callable,
    ui_auth: Callable,
    ui_write: Callable,
    ui_admin: Callable,
    settings: Settings,
    email_client=None,
) -> None:
    # ---- API: onaylı belgeleri muhasebe/ERP için JSON olarak ver ---------------------------------
    @app.get("/export.json")
    def export_json(
        after_id: int = 0,
        limit: int = 200,
        _: str = Depends(api_auth),
        session: Session = Depends(get_session),
    ):
        """Onaylı ve otomatik onaylı belgeler (``after_id`` sonrası); webhook gövdesiyle aynı biçim."""
        limit = min(max(limit, 1), 1000)
        docs = session.scalars(
            select(Document)
            .where(Document.status.in_(EXPORTABLE), Document.id > after_id)
            .order_by(Document.id)
            .limit(limit)
        )
        items = [outbox.export_payload(d) for d in docs]
        return JSONResponse(
            {
                "count": len(items),
                "next_after_id": items[-1]["document"]["id"] if items else after_id,
                "documents": items,
            }
        )

    # ---- kayıtlı firmalar -------------------------------------------------------------------------
    @app.get("/firmalar")
    def companies_page(
        request: Request,
        notice: str | None = None,
        error: str | None = None,
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        return templates.TemplateResponse(
            request,
            "firmalar.html",
            {
                "page": "firmalar", "rows": companies.listing(session), "notice": notice, "error": error,
                "unlinked": len(list(session.scalars(select(Document.id).where(Document.company_id.is_(None), Document.seller_name.is_not(None))))),
                "require_known": settings.require_known_supplier,
                "can_edit": request.state.role != "viewer",
            },
        )  # fmt: skip

    def _company(session: Session, cid: int) -> Company:
        c = session.get(Company, cid)
        if c is None:
            raise HTTPException(404, "Firma bulunamadı")
        return c

    @app.post("/firmalar")
    def company_add(
        name: str = Form(""),
        tax_id: str = Form(""),
        aliases: str = Form(""),
        _: str = Depends(ui_write),
        session: Session = Depends(get_session),
    ):
        try:
            c = companies.create(session, name, tax_id, aliases)
            linked = companies.relink_documents(session)
            session.commit()
        except companies.CompanyError as exc:
            session.rollback()
            return _go("/firmalar", error=str(exc))
        return _go("/firmalar", notice=f"Firma eklendi: {c.name} ({linked} belge eşlendi)")

    @app.post("/firmalar/{cid}/kaydet")
    def company_save(
        cid: int,
        name: str = Form(""),
        tax_id: str = Form(""),
        aliases: str = Form(""),
        _: str = Depends(ui_write),
        session: Session = Depends(get_session),
    ):
        c = _company(session, cid)
        try:
            companies.update(session, c, name, tax_id, aliases)
            companies.relink_documents(session)
            session.commit()
        except companies.CompanyError as exc:
            session.rollback()
            return _go("/firmalar", error=str(exc))
        return _go("/firmalar", notice=f"Firma güncellendi: {c.name}")

    @app.post("/firmalar/{cid}/sil")
    def company_delete(cid: int, _: str = Depends(ui_admin), session: Session = Depends(get_session)):
        c = _company(session, cid)
        for d in session.scalars(select(Document).where(Document.company_id == c.id)):
            d.company_id = None
        name = c.name
        session.delete(c)
        session.commit()
        return _go("/firmalar", notice=f"Firma silindi: {name} (belgeleri silinmedi)")

    # ---- satın alma siparişleri ---------------------------------------------------------------------
    @app.get("/siparisler")
    def orders_page(
        request: Request,
        notice: str | None = None,
        error: str | None = None,
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        return templates.TemplateResponse(
            request,
            "siparisler.html",
            {
                "page": "siparisler", "rows": orders.listing(session), "notice": notice, "error": error,
                "can_edit": request.state.role != "viewer", "price_alert_pct": settings.price_alert_pct,
            },
        )  # fmt: skip

    @app.get("/siparisler/ornek.csv")
    def orders_sample(_: str = Depends(ui_auth)):
        return Response(
            orders.SAMPLE_CSV.encode("utf-8-sig"),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="ornek-siparisler.csv"'},
        )

    @app.post("/siparisler/ice-aktar")
    def orders_import(
        file: UploadFile = File(...), _: str = Depends(ui_write), session: Session = Depends(get_session)
    ):
        data = file.file.read(MAX_ORDER_BYTES + 1)
        if len(data) > MAX_ORDER_BYTES:
            return _go("/siparisler", error="Dosya 5 MB sınırını aşıyor.")
        if not data.strip():
            return _go("/siparisler", error="Dosya seçilmedi veya boş.")
        try:
            added, lines, problems = orders.import_file(session, data, file.filename or "")
        except orders.OrderError as exc:
            session.rollback()
            return _go("/siparisler", error=str(exc))
        session.commit()
        return _go(
            "/siparisler",
            notice=f"{added} sipariş ({lines} satır) eklendi.",
            error=" · ".join(problems[:3]) + (f" (+{len(problems) - 3})" if len(problems) > 3 else ""),
        )

    @app.post("/siparisler/{oid}/sil")
    def order_delete(oid: int, _: str = Depends(ui_write), session: Session = Depends(get_session)):
        o = session.get(PurchaseOrder, oid)
        if o is None:
            raise HTTPException(404, "Sipariş bulunamadı")
        no = o.order_no
        orders.delete(session, o)
        session.commit()
        return _go("/siparisler", notice=f"Sipariş silindi: {no} (faturalar silinmedi)")

    @app.post("/firmalar/birlestir")
    def company_merge(
        keep: int = Form(...),
        drop: int = Form(...),
        _: str = Depends(ui_write),
        session: Session = Depends(get_session),
    ):
        try:
            moved = companies.merge(session, _company(session, keep), _company(session, drop))
            session.commit()
        except companies.CompanyError as exc:
            session.rollback()
            return _go("/firmalar", error=str(exc))
        return _go("/firmalar", notice=f"Firmalar birleştirildi ({moved} belge taşındı)")

    @app.post("/firmalar/ice-aktar")
    def company_import(
        file: UploadFile = File(...), _: str = Depends(ui_write), session: Session = Depends(get_session)
    ):
        data = file.file.read(MAX_CSV_BYTES + 1)
        if len(data) > MAX_CSV_BYTES:
            return _go("/firmalar", error="Dosya 1 MB sınırını aşıyor.")
        if not data.strip():
            return _go("/firmalar", error="Dosya seçilmedi veya boş.")
        added, problems = companies.import_csv(session, data)
        linked = companies.relink_documents(session)
        session.commit()
        msg = f"{added} firma eklendi, {linked} belge eşlendi."
        return _go(
            "/firmalar",
            notice=msg,
            error=" · ".join(problems[:3]) + (f" (+{len(problems) - 3})" if len(problems) > 3 else ""),
        )

    @app.post("/firmalar/yeniden-esle")
    def company_relink(_: str = Depends(ui_write), session: Session = Depends(get_session)):
        linked = companies.relink_documents(session)
        session.commit()
        return _go("/firmalar", notice=f"{linked} belge kayıtlı firmalarla eşlendi.")

    # ---- öğrenilen düzeltmeler --------------------------------------------------------------------
    @app.get("/ogrenilen")
    def learned_page(
        request: Request,
        notice: str | None = None,
        _: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        rules = list(
            session.scalars(
                select(LearnedRule)
                .order_by(LearnedRule.active.desc(), LearnedRule.seen.desc(), LearnedRule.id.desc())
                .limit(500)
            )
        )
        return templates.TemplateResponse(
            request,
            "ogrenilen.html",
            {
                "page": "ogrenilen", "rules": rules, "describe": learning.describe_key, "notice": notice,
                "enabled": settings.learning_enabled, "min_count": settings.learn_min_count,
                "can_edit": request.state.role != "viewer",
            },
        )  # fmt: skip

    @app.post("/ogrenilen/{rid}/degistir")
    def learned_toggle(rid: int, _: str = Depends(ui_write), session: Session = Depends(get_session)):
        rule = session.get(LearnedRule, rid)
        if rule is None:
            raise HTTPException(404, "Kural bulunamadı")
        rule.active = not rule.active
        session.commit()
        return _go("/ogrenilen", notice="Kural açıldı." if rule.active else "Kural kapatıldı.")

    @app.post("/ogrenilen/{rid}/sil")
    def learned_delete(rid: int, _: str = Depends(ui_write), session: Session = Depends(get_session)):
        rule = session.get(LearnedRule, rid)
        if rule is not None:
            session.delete(rule)
            session.commit()
        return _go("/ogrenilen", notice="Kural silindi.")

    # ---- yazım üslubu: öğrenilen hitap/ton/kapanış, ayarlar, silme --------------------------------------
    def _style_call(name: str, *args):
        client = email_client
        fn = getattr(client, name, None)
        if fn is None:
            return None, "E-posta servisi bu özelliği desteklemiyor."
        try:
            return fn(*args), None
        except ServiceUnavailable as exc:
            return None, str(exc)

    @app.get("/uslup")
    def style_page(
        request: Request,
        notice: str | None = None,
        error: str | None = None,
        _: str = Depends(ui_admin),
    ):
        data, err = _style_call("style_overview")
        return templates.TemplateResponse(
            request,
            "uslup.html",
            {
                "page": "uslup", "owners": (data or {}).get("owners", []), "min_samples": (data or {}).get("min_samples", 3),
                "notice": notice, "error": error or err, "sent_on": bool(settings.imap_sent_folder),
                "imap_on": bool(settings.imap_host and settings.imap_user),
            },
        )  # fmt: skip

    @app.post("/uslup/ayar")
    def style_save(
        owner: str = Form(...),
        enabled: str = Form("0"),
        greeting: str = Form(""),
        closing: str = Form(""),
        signature: str = Form(""),
        _: str = Depends(ui_admin),
    ):
        payload = {
            "owner": owner, "enabled": enabled == "1", "greeting_override": greeting.strip() or None,
            "closing_override": closing.strip() or None, "signature_override": signature.strip() or None,
        }  # fmt: skip
        _res, err = _style_call("style_settings", payload)
        return _go("/uslup", error=err, notice=None if err else "Üslup ayarları kaydedildi.")

    @app.post("/uslup/sil")
    def style_delete(owner: str = Form(...), _: str = Depends(ui_admin)):
        res, err = _style_call("delete_style", owner)
        return _go(
            "/uslup", error=err, notice=None if err else f"{(res or {}).get('deleted', 0)} örnek silindi."
        )

    # ---- ayarlar: sık kullanılmayan her şeyin tek yerde, ne işe yaradığıyla birlikte ------------------------
    @app.get("/ayarlar")
    def settings_hub(request: Request, _: str = Depends(ui_auth)):
        users_mode = request.app.state.auth_mode == "users"
        admin = (not users_mode) or request.state.role == "admin"
        demo = request.app.state.demo_mode
        groups = []
        if admin:
            ai = [
                (
                    "/sirket",
                    "Şirket bilgileri",
                    "Şirket adı, ne iş yaptığınız ve yanıt imzanız. Yapay zekâ e-postaları buna göre anlar.",
                ),
                (
                    "/bilgi-tabani",
                    "Bilgi tabanı",
                    "Ödeme, iade, teslimat gibi koşullarınız. Yanıt taslakları fiyat ve süreyi yalnızca buradan alır.",
                ),
                ("/uslup", "Yazım üslubu", "Sistemin sizin gibi yazması: hitap, ton, kapanış ve imza."),
            ]
            if not users_mode or demo:
                ai = [
                    x for x in ai if x[0] != "/sirket"
                ]  # şirket bilgisi yalnızca kullanıcı hesaplı kurulumda var
            if demo:
                ai = [x for x in ai if x[0] != "/bilgi-tabani"]
            groups.append(("Yapay zekâ sizin gibi çalışsın", ai))
        groups.append(
            (
                "Kalite",
                [
                    (
                        "/dogruluk",
                        "Doğruluk",
                        "Yapay zekânın kararlarından ne kadarını düzeltmek zorunda kaldığınızı gösterir.",
                    ),
                    (
                        "/ogrenilen",
                        "Öğrenilen kurallar",
                        "Tekrar eden düzeltmelerinizden sistemin öğrendiği kurallar; yanlışsa kapatabilirsiniz.",
                    ),
                    (
                        "/geri-bildirim",
                        "Geri bildirim",
                        "Yanlış okunan bir belge ya da eksik bir özellik varsa buraya yazın.",
                    ),
                ],
            )
        )
        if users_mode and not demo:
            groups.append(
                (
                    "Hesabım",
                    [
                        (
                            "/hesabim",
                            "Hesabım ve güvenlik",
                            "Şifre değiştirme, iki adımlı doğrulama ve son giriş denemeleri.",
                        )
                    ],
                )
            )
        if admin:
            conn = [
                (
                    "/entegrasyonlar",
                    "Entegrasyonlar",
                    "Posta kutusu, muhasebe aktarımı ve bildirimlerin bağlantı durumu.",
                ),
                ("/sistem", "Sistem", "Servislerin durumu, yapay zekâ kullanımı ve sınırlar."),
            ]
            if users_mode and request.app.state.team_enabled:
                conn.append(
                    ("/yonetim/kullanicilar", "Kullanıcılar", "Ekip arkadaşlarını ve rollerini yönetin.")
                )
            groups.append(("Bağlantılar ve sistem", conn))
        return templates.TemplateResponse(request, "ayarlar.html", {"page": "ayarlar", "groups": groups})

    # ---- bilgi tabanı: şirketin politikaları (taslaklar fiyat/süre/koşulu yalnızca buradan alır) ------------
    @app.get("/bilgi-tabani")
    def knowledge_page(
        request: Request,
        duzenle: int | None = None,
        notice: str | None = None,
        error: str | None = None,
        _: str = Depends(ui_admin),
    ):
        items, err = _style_call("knowledge_list")
        items = items or []
        editing = next((i for i in items if i["id"] == duzenle), None)
        return templates.TemplateResponse(
            request,
            "bilgi_tabani.html",
            {"page": "bilgi", "items": items, "editing": editing, "notice": notice, "error": error or err},
        )

    @app.post("/bilgi-tabani")
    def knowledge_save(
        baslik: str = Form(""),
        metin: str = Form(""),
        madde: str = Form(""),
        _: str = Depends(ui_admin),
    ):
        payload = {"title": baslik.strip(), "body": metin.strip()}
        if len(payload["title"]) < 2 or len(payload["body"]) < 5:
            return _go("/bilgi-tabani", error="Başlık ve metin boş olamaz.")
        if madde.isdigit():
            _res, err = _style_call("knowledge_update", int(madde), payload)
        else:
            _res, err = _style_call("knowledge_add", payload)
        return _go("/bilgi-tabani", error=err, notice=None if err else "Madde kaydedildi.")

    @app.post("/bilgi-tabani/{item_id}/sil")
    def knowledge_remove(item_id: int, _: str = Depends(ui_admin)):
        _res, err = _style_call("knowledge_delete", item_id)
        return _go("/bilgi-tabani", error=err, notice=None if err else "Madde silindi.")

    # ---- entegrasyonlar: durum, deneme gönderimi, yeniden deneme ---------------------------------------
    def _watch_info() -> dict | None:
        if not settings.watch_dir:
            return None
        p = Path(settings.watch_dir)
        waiting = [
            f
            for f in (p.iterdir() if p.is_dir() else [])
            if f.is_file() and f.suffix.lower() in (".pdf", ".xml", ".zip")
        ]
        return {
            "path": str(p), "exists": p.is_dir(), "waiting": len(waiting), "every": settings.watch_interval_seconds,
            "done": len(list((p / folderwatch.DONE_DIR).glob("*"))) if (p / folderwatch.DONE_DIR).is_dir() else 0,
            "errors": len(list((p / folderwatch.ERROR_DIR).glob("*"))) if (p / folderwatch.ERROR_DIR).is_dir() else 0,
        }  # fmt: skip

    def _mail_info(session: Session) -> dict | None:
        cfg = mailbox.MailboxConfig.from_settings(settings)
        if not cfg.configured:
            return None
        st = session.scalar(select(MailboxState).where(MailboxState.key == cfg.key))
        return {
            "user": cfg.user, "host": cfg.host, "folder": cfg.folder, "every": cfg.poll_seconds,
            "since_days": cfg.since_days, "st": st,
        }  # şifre asla şablona gitmez  # fmt: skip

    @app.post("/entegrasyonlar/posta-test")
    def mailbox_test(_: str = Depends(ui_admin)):
        if settings.demo_mode:
            return _go("/entegrasyonlar", error="Herkese açık demoda kapalıdır.")
        ok, message = mailbox.test_connection(mailbox.MailboxConfig.from_settings(settings))
        return _go("/entegrasyonlar", notice=message if ok else None, error=None if ok else message)

    @app.get("/entegrasyonlar")
    def integrations_page(
        request: Request,
        notice: str | None = None,
        error: str | None = None,
        _: str = Depends(ui_admin),
        session: Session = Depends(get_session),
    ):
        cfg = outbox.CONFIG
        jobs = list(session.scalars(select(OutboxJob).order_by(OutboxJob.id.desc()).limit(25)))
        worker = request.app.state.worker_ref.get("w")
        return templates.TemplateResponse(
            request,
            "entegrasyonlar.html",
            {
                "page": "entegrasyon", "notice": notice, "error": error, "jobs": jobs,
                "backlog": outbox.backlog(session),
                "export": {"url": cfg.export_url, "signed": bool(cfg.export_secret)},
                "channels": {
                    "Telegram": bool(cfg.telegram_token and cfg.telegram_chat), "Slack": bool(cfg.slack_url),
                    "Webhook": bool(cfg.notify_url),
                },
                "events": sorted(cfg.events), "daily_at": cfg.daily_at, "due_days": cfg.due_days,
                "mail": _mail_info(session), "watch": _watch_info(), "worker_running": bool(worker and worker._thread),
                "doc_types": REGISTRY.types, "types_source": REGISTRY.source,
                "base_url": cfg.base_url, "demo": settings.demo_mode,
            },
        )  # fmt: skip

    @app.post("/entegrasyonlar/test")
    def integrations_test(_: str = Depends(ui_admin), session: Session = Depends(get_session)):
        if settings.demo_mode:
            return _go("/entegrasyonlar", error="Herkese açık demoda kapalıdır.")
        if not outbox.CONFIG.notify_channels():
            return _go(
                "/entegrasyonlar", error="Hiçbir bildirim kanalı ayarlı değil (Telegram, Slack veya webhook)."
            )
        outbox.enqueue_notice(session, "test", "✅ Deneme bildirimi: kanal çalışıyor.")
        session.commit()
        res = outbox.process_due(session)
        if res["sent"]:
            return _go("/entegrasyonlar", notice=f"Deneme bildirimi gönderildi ({res['sent']} kanal).")
        return _go(
            "/entegrasyonlar", error="Gönderilemedi; ayrıntı aşağıdaki listede. Sistem yeniden deneyecek."
        )

    @app.post("/entegrasyonlar/gecmisi-aktar")
    def integrations_backfill(_: str = Depends(ui_admin), session: Session = Depends(get_session)):
        if not outbox.CONFIG.export_url:
            return _go("/entegrasyonlar", error="Muhasebe aktarım adresi (EXPORT_WEBHOOK_URL) ayarlı değil.")
        n = outbox.requeue_all_exports(session)
        return _go("/entegrasyonlar", notice=f"{n} belge aktarım kuyruğuna alındı.")

    @app.post("/entegrasyonlar/{job_id}/tekrar")
    def integrations_retry(job_id: int, _: str = Depends(ui_admin), session: Session = Depends(get_session)):
        ok = outbox.retry(session, job_id)
        return _go(
            "/entegrasyonlar",
            notice="Yeniden denenecek." if ok else None,
            error=None if ok else "İş bulunamadı veya başarısız değil.",
        )

    @app.get("/entegrasyonlar/durum.json")
    def integrations_status(_: str = Depends(ui_admin), session: Session = Depends(get_session)):
        return {"outbox": outbox.backlog(session), "active": outbox.CONFIG.active, "watch": _watch_info()}
