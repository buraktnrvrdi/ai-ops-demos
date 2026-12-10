# ruff: noqa: E501  (uzun Türkçe iletiler bilerek bölünmedi)
"""İlk kurulum sihirbazı ve şirket bilgileri sayfası (``AUTH_MODE=users``).

İlk açılışta hiç kullanıcı yoksa ``/kurulum``: şirket + ilk yönetici hesabı tek formda oluşturulur. Bu sayfa
sunucuya ilk ulaşana açık kalmasın diye, yerel (127.0.0.1) olmayan erişimde sunucu günlüğüne yazılan
**tek kullanımlık kurulum kodu** istenir (servis anahtarı ``API_TOKEN`` müşteriye verilmez). Kurulum bitince kod
geçersizdir. Sonradan şirket bilgileri ``/sirket`` sayfasından (yönetici) düzenlenir. Unutulan şifre için
``python -m docproc.sifre_sifirla`` tek kullanımlık bağlantı üretir (``/sifre-sifirla/<kod>``).
"""

from __future__ import annotations

import re
import secrets
import unicodedata
from collections.abc import Callable

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from . import accounts, company
from .settings import Settings

_TR = str.maketrans("çğıöşüÇĞİÖŞÜ", "cgiosuCGIOSU")
EXEMPT = (
    "/kurulum",
    "/sifre-sifirla",
    "/dil/",
    "/health",
    "/login",
    "/logout",
    "/static",
    "/docs",
    "/openapi.json",
)


def username_from(full_name: str) -> str:
    """ "Burak Tanrıverdi" -> "burak.tanriverdi" (kullanıcı adı boş bırakılırsa önerilir)."""
    ascii_name = unicodedata.normalize("NFKD", full_name.translate(_TR)).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", ".", ascii_name.lower()).strip(".")[:40]


MAX_CODE_FAILURES = 10


def new_setup_code() -> str:
    """Okunaklı tek kullanımlık kod: ``A1B2-C3D4-E5F6`` (48 bit)."""
    raw = secrets.token_hex(6).upper()
    return "-".join(raw[i : i + 4] for i in range(0, 12, 4))


def _norm(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def _local(request: Request) -> bool:
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1") and "x-forwarded-for" not in request.headers


def add_setup_routes(
    app: FastAPI,
    *,
    templates: Jinja2Templates,
    get_session: Callable,
    session_factory: Callable,
    ui_admin: Callable,
    settings: Settings,
    users_mode: bool,
    session_cookie: str,
    cookie_secure: Callable,
) -> None:
    def company_name() -> str:
        if settings.company_name:
            return settings.company_name
        if settings.demo_mode:
            return "Marmara Gıda İthalat A.Ş."
        with session_factory() as s:
            row = company.get(s)
            return row.name if row else ""

    app.state.company_name = company_name()
    app.state.company_ai = None  # e-posta ajanına gönderilen şirket bilgisi (kayıttan sonra güncellenir)

    def refresh() -> None:
        with session_factory() as s:
            row = company.get(s)
            app.state.company_ai = company.ai_payload(row) or (
                {"name": settings.company_name} if settings.company_name else None
            )
            app.state.company_name = settings.company_name or (
                row.name if row else ("Marmara Gıda İthalat A.Ş." if settings.demo_mode else "")
            )

    refresh()
    app.state.refresh_company = refresh
    if not users_mode or settings.demo_mode:
        return  # sihirbaz yalnızca gerçek (kullanıcı hesaplı) kullanımda

    code_state = {"code": None, "failures": 0}
    base_url = settings.public_base_url or "http://localhost:8000"

    def issue_code() -> None:
        """Yeni kurulum kodu üretir ve sunucu günlüğüne yazar (docker compose logs ... | grep KURULUM)."""
        code_state.update(code=new_setup_code(), failures=0)
        app.state.setup_code = code_state["code"]
        print(
            f"\n=== KURULUM KODU ===\nAdres: {base_url}/kurulum\nKod:   {code_state['code']}\n"
            "Bu kodu yalnızca kurulumu yapacak kişiye verin; kurulum bitince geçersiz olur.\n"
            "====================\n",
            flush=True,
        )

    def code_ok(given: str) -> bool:
        if not code_state["code"]:
            return False
        if secrets.compare_digest(_norm(given), _norm(code_state["code"])):
            return True
        code_state["failures"] += 1
        if code_state["failures"] >= MAX_CODE_FAILURES:  # kaba kuvvet: kod yenilenir, eskisi ölür
            issue_code()
        return False

    with session_factory() as boot:
        if accounts.count_users(boot) == 0:
            issue_code()

    def stage(session: Session) -> str:
        """'account' (hiç kullanıcı yok) | 'company' (hesap var, şirket bilgisi yok) | 'done'."""
        if accounts.count_users(session) == 0:
            return "account"
        return "done" if (settings.company_name or company.get(session)) else "company"

    @app.middleware("http")
    async def setup_gate(request: Request, call_next):
        """Kurulum bitene kadar sayfa isteklerini sihirbaza yönlendirir (API/servis çağrılarına dokunmaz)."""
        path = request.url.path
        if (
            request.method != "GET"
            or "authorization" in request.headers
            or path.startswith(EXEMPT)
            or getattr(app.state, "setup_done", False)
        ):
            return await call_next(request)
        with session_factory() as s:
            current = stage(s)
            if current == "done":
                app.state.setup_done = True
            elif current == "account":
                return RedirectResponse("/kurulum", status_code=303)
            elif path != "/sirket":
                user = accounts.user_for_session(s, request.cookies.get(session_cookie))
                if user and user.role == "admin":
                    return RedirectResponse("/sirket?ilk=1", status_code=303)
        return await call_next(request)

    def form_values(**kw) -> dict:
        return {k: (v or "").strip() for k, v in kw.items()}

    def key_needed(request: Request) -> bool:
        return not _local(request)

    @app.get("/kurulum")
    def setup_page(request: Request, session: Session = Depends(get_session)):
        if stage(session) != "account":
            return RedirectResponse("/", status_code=303)
        return templates.TemplateResponse(
            request, "kurulum.html",
            {"first_run": True, "v": {}, "error": None, "key_needed": key_needed(request), "min_password": accounts.MIN_PASSWORD},
        )  # fmt: skip

    @app.post("/kurulum")
    def setup_submit(
        request: Request,
        sirket: str = Form(""),
        faaliyet: str = Form(""),
        ad_soyad: str = Form(""),
        unvan: str = Form(""),
        eposta: str = Form(""),
        kullanici: str = Form(""),
        sifre: str = Form(""),
        sifre2: str = Form(""),
        anahtar: str = Form(""),
        session: Session = Depends(get_session),
    ):
        if stage(session) != "account":
            return RedirectResponse("/", status_code=303)
        v = form_values(
            sirket=sirket,
            faaliyet=faaliyet,
            ad_soyad=ad_soyad,
            unvan=unvan,
            eposta=eposta,
            kullanici=kullanici,
        )

        def again(message: str, status: int = 400):
            return templates.TemplateResponse(
                request, "kurulum.html",
                {"first_run": True, "v": v, "error": message, "key_needed": key_needed(request), "min_password": accounts.MIN_PASSWORD},
                status_code=status,
            )  # fmt: skip

        if key_needed(request) and not code_ok(anahtar):
            return again("Kurulum kodu hatalı. Kodu, sunucuyu kuran kişiden alın.", 403)
        if not v["ad_soyad"]:
            return again("Adınızı ve soyadınızı yazın.")
        if sifre != sifre2:
            return again("Şifreler aynı değil.")
        username = v["kullanici"] or username_from(v["ad_soyad"])
        try:
            data = {
                "name": v["sirket"],
                "about": v["faaliyet"],
                "sender_name": v["ad_soyad"],
                "sender_title": v["unvan"],
                "sender_email": v["eposta"],
            }
            company.clean(data)  # hesap oluşmadan önce doğrula
            accounts.validate_username(username)
            accounts.validate_password(sifre, username)
            if stage(session) != "account":  # eşzamanlı ikinci kurulum
                return RedirectResponse("/", status_code=303)
            user = accounts.create_user(session, username, sifre, "admin")
            company.save(session, data)
        except (accounts.AccountError, company.ProfileError) as exc:
            return again(str(exc))
        refresh()
        code_state["code"] = None  # tek kullanımlık: kurulum bitti, kod artık geçersiz
        app.state.setup_code = None
        raw = accounts.start_session(session, user, settings.session_hours)
        resp = RedirectResponse("/?hosgeldin=1", status_code=303)
        resp.set_cookie(
            session_cookie,
            raw,
            httponly=True,
            samesite="strict",
            secure=cookie_secure(request),
            max_age=settings.session_hours * 3600,
        )
        return resp

    @app.get("/sirket")
    def company_page(
        request: Request,
        ilk: str | None = None,
        notice: str | None = None,
        _: str = Depends(ui_admin),
        session: Session = Depends(get_session),
    ):
        row = company.get(session)
        v = (
            {"sirket": row.name, "faaliyet": row.about, "ad_soyad": row.sender_name, "unvan": row.sender_title, "eposta": row.sender_email}
            if row else {}
        )  # fmt: skip
        return templates.TemplateResponse(
            request,
            "kurulum.html",
            {"first_run": False, "page": "sirket", "ilk": bool(ilk), "v": v, "error": None, "notice": notice},
        )

    @app.post("/sirket")
    def company_save(
        request: Request,
        sirket: str = Form(""),
        faaliyet: str = Form(""),
        ad_soyad: str = Form(""),
        unvan: str = Form(""),
        eposta: str = Form(""),
        _: str = Depends(ui_admin),
        session: Session = Depends(get_session),
    ):
        v = form_values(sirket=sirket, faaliyet=faaliyet, ad_soyad=ad_soyad, unvan=unvan, eposta=eposta)
        try:
            company.save(
                session,
                {
                    "name": v["sirket"],
                    "about": v["faaliyet"],
                    "sender_name": v["ad_soyad"],
                    "sender_title": v["unvan"],
                    "sender_email": v["eposta"],
                },
            )
        except company.ProfileError as exc:
            return templates.TemplateResponse(
                request,
                "kurulum.html",
                {
                    "first_run": False,
                    "page": "sirket",
                    "ilk": False,
                    "v": v,
                    "error": str(exc),
                    "notice": None,
                },
                status_code=400,
            )
        refresh()
        return RedirectResponse(
            "/sirket?notice=Kaydedildi.+Yapay+zek%C3%A2+bu+bilgileri+bundan+sonraki+analizlerde+kullanacak.",
            status_code=303,
        )

    # ---- şifre belirleme/sıfırlama (tek kullanımlık bağlantı) -----------------------------------------
    @app.get("/sifre-sifirla/{token}")
    def reset_page(request: Request, token: str, session: Session = Depends(get_session)):
        user = accounts.reset_target(session, token)
        return templates.TemplateResponse(
            request, "sifre_sifirla.html",
            {"valid": user is not None, "username": user.username if user else "", "error": None, "min_password": accounts.MIN_PASSWORD},
            status_code=200 if user else 410,
        )  # fmt: skip

    @app.post("/sifre-sifirla/{token}")
    def reset_submit(
        request: Request,
        token: str,
        sifre: str = Form(""),
        sifre2: str = Form(""),
        session: Session = Depends(get_session),
    ):
        user = accounts.reset_target(session, token)

        def again(message: str, status: int):
            return templates.TemplateResponse(
                request, "sifre_sifirla.html",
                {"valid": user is not None, "username": user.username if user else "", "error": message, "min_password": accounts.MIN_PASSWORD},
                status_code=status,
            )  # fmt: skip

        if user is None:
            return again("", 410)
        if sifre != sifre2:
            return again("Şifreler aynı değil.", 400)
        try:
            user = accounts.consume_reset(session, token, sifre)
        except accounts.AccountError as exc:
            return again(str(exc), 400)
        raw = accounts.start_session(session, user, settings.session_hours)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(
            session_cookie,
            raw,
            httponly=True,
            samesite="strict",
            secure=cookie_secure(request),
            max_age=settings.session_hours * 3600,
        )
        return resp
