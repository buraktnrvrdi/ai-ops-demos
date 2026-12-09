"""Kullanıcı yönetimi ve hesap sayfaları (yalnızca ``AUTH_MODE=users`` iken etkin)."""

from __future__ import annotations

from collections.abc import Callable
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from . import accounts, service
from .db import User
from .settings import Settings


def _go(path: str, **params) -> RedirectResponse:
    query = urlencode({k: v for k, v in params.items() if v not in (None, "")})
    return RedirectResponse(f"{path}?{query}" if query else path, status_code=303)


def add_admin_routes(
    app: FastAPI,
    *,
    templates: Jinja2Templates,
    get_session: Callable,
    ui_auth: Callable,
    ui_admin: Callable,
    users_mode: bool,
    settings: Settings,
) -> None:
    if not users_mode:
        return

    def get_user(session: Session, user_id: int) -> User:
        user = session.get(User, user_id)
        if user is None:
            raise HTTPException(404, "Kullanıcı bulunamadı")
        return user

    @app.get("/yonetim/kullanicilar")
    def users_page(
        request: Request,
        notice: str | None = None,
        actor: str = Depends(ui_admin),
        session: Session = Depends(get_session),
    ):
        return templates.TemplateResponse(
            request,
            "users.html",
            {
                "page": "yonetim", "users": accounts.list_users(session), "roles": accounts.ROLE_LABELS,
                "notice": notice, "min_password": accounts.MIN_PASSWORD,
            },
        )  # fmt: skip

    @app.post("/yonetim/kullanicilar")
    def create_user(
        username: str = Form(...),
        password: str = Form(...),
        role: str = Form(...),
        actor: str = Depends(ui_admin),
        session: Session = Depends(get_session),
    ):
        try:
            user = accounts.create_user(session, username, password, role)
        except accounts.AccountError as exc:
            return _go("/yonetim/kullanicilar", notice=str(exc))
        service.audit(session, actor, "user_created", None, user.username, None, role)
        session.commit()
        return _go("/yonetim/kullanicilar", notice=f"{user.username} eklendi.")

    @app.post("/yonetim/kullanicilar/{user_id}")
    def update_user(
        user_id: int,
        action: str = Form(...),
        role: str = Form(""),
        password: str = Form(""),
        actor: str = Depends(ui_admin),
        session: Session = Depends(get_session),
    ):
        user = get_user(session, user_id)
        try:
            if action == "rol":
                accounts.set_role(session, user, role)
                detail = f"rol: {role}"
            elif action in ("etkin", "pasif"):
                accounts.set_active(session, user, action == "etkin")
                detail = action
            elif action == "sifre":
                accounts.set_password(session, user, password)
                detail = "şifre sıfırlandı"
            else:
                raise accounts.AccountError("Geçersiz işlem.")
        except accounts.AccountError as exc:
            return _go("/yonetim/kullanicilar", notice=str(exc))
        service.audit(session, actor, "user_updated", None, user.username, None, detail)
        session.commit()
        return _go("/yonetim/kullanicilar", notice=f"{user.username}: {detail}.")

    @app.get("/hesabim")
    def account_page(request: Request, notice: str | None = None, _: str = Depends(ui_auth)):
        return templates.TemplateResponse(
            request,
            "account.html",
            {"page": "hesabim", "notice": notice, "min_password": accounts.MIN_PASSWORD},
        )

    @app.post("/hesabim/sifre")
    def change_password(
        request: Request,
        current: str = Form(...),
        new: str = Form(...),
        actor: str = Depends(ui_auth),
        session: Session = Depends(get_session),
    ):
        user = accounts.authenticate(session, actor, current)
        if user is None:
            return _go("/hesabim", notice="Mevcut şifre hatalı.")
        try:
            accounts.set_password(session, user, new)
        except accounts.AccountError as exc:
            return _go("/hesabim", notice=str(exc))
        service.audit(session, actor, "password_changed", None, user.username)
        session.commit()
        resp = _go("/login")  # tüm oturumlar kapandı: yeniden giriş
        resp.delete_cookie("oturum")
        return resp
