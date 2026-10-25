"""Browser sign-in and administrator-managed accounts."""
from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse

from living_evidence.webapp.auth import PasswordRejected, password_rule_text, temporary_password

router = APIRouter()


def safe_next(value: str | None) -> str:
    candidate = value or "/"
    parts = urlsplit(candidate)
    if parts.scheme or parts.netloc or not candidate.startswith("/") or candidate.startswith("//"):
        return "/"
    if candidate.startswith("/login"):
        return "/"
    return candidate


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


def _templates(request: Request):
    return request.app.state.templates


def _store(request: Request):
    return request.app.state.auth_store


@router.get("/login")
def login_page(request: Request, next: str | None = None):
    if getattr(request.state, "user", None):
        return RedirectResponse(safe_next(next), status_code=303)
    return _templates(request).TemplateResponse(request, "login.html", {
        "next": safe_next(next), "auth_page": True,
    })


@router.post("/login")
def login(request: Request, email: str = Form(""), password: str = Form(""),
          next: str = Form("/")):
    result = _store(request).authenticate(email, password, _client_ip(request))
    if result.user is None:
        messages = {
            "invalid": "Email or password is incorrect.",
            "disabled": "This account is disabled. Contact an administrator.",
            "locked": "Sign-in is temporarily paused after repeated failed attempts.",
        }
        response = _templates(request).TemplateResponse(request, "login.html", {
            "next": safe_next(next), "email": email, "error": messages.get(result.reason, "Sign-in failed."),
            "retry_after": result.retry_after, "auth_page": True,
        }, status_code=429 if result.reason == "locked" else 403 if result.reason == "disabled" else 401)
        if result.retry_after:
            response.headers["Retry-After"] = str(result.retry_after)
        return response
    token = _store(request).create_session(result.user["id"], ip=_client_ip(request),
                                            user_agent=request.headers.get("user-agent", ""))
    destination = "/account/password" if result.user["must_change_password"] else safe_next(next)
    response = RedirectResponse(destination, status_code=303)
    response.set_cookie(request.app.state.auth_cookie_name, token,
                        max_age=7 * 24 * 60 * 60, httponly=True,
                        secure=request.app.state.auth_cookie_secure,
                        samesite="lax", path="/")
    return response


@router.post("/logout")
def logout(request: Request):
    token = request.cookies.get(request.app.state.auth_cookie_name)
    if token:
        _store(request).end_session(token)
    response = RedirectResponse("/login", status_code=303)
    response.delete_cookie(request.app.state.auth_cookie_name, path="/")
    return response


@router.get("/account/password")
def password_page(request: Request):
    return _templates(request).TemplateResponse(request, "change_password.html", {
        "password_rule": password_rule_text(), "auth_page": True,
    })


@router.post("/account/password")
def change_password(request: Request, current_password: str = Form(""),
                    new_password: str = Form(""), confirm_password: str = Form("")):
    user = request.state.user
    error = None
    if new_password != confirm_password:
        error = "The two new passwords differ."
    else:
        try:
            _store(request).change_password(user["id"], current_password, new_password)
        except (ValueError, PasswordRejected) as exc:
            error = str(exc)
    if error:
        return _templates(request).TemplateResponse(request, "change_password.html", {
            "error": error, "password_rule": password_rule_text(), "auth_page": True,
        }, status_code=400)
    response = RedirectResponse("/login?password_changed=1", status_code=303)
    response.delete_cookie(request.app.state.auth_cookie_name, path="/")
    return response


def _admin(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user or user["role"] != "admin":
        raise HTTPException(403, "Administrator access is required.")
    return user


def _admin_page(request: Request, **extra):
    context = {"users": _store(request).list_users(), "active": "admin-users", **extra}
    return _templates(request).TemplateResponse(request, "admin_users.html", context)


@router.get("/admin/users")
def users_page(request: Request):
    _admin(request)
    return _admin_page(request)


@router.post("/admin/users")
def create_user(request: Request, email: str = Form(""), name: str = Form(""),
                role: str = Form("reviewer")):
    admin = _admin(request)
    password = temporary_password()
    try:
        user = _store(request).create_user(email, name, password, role=role,
                                           must_change_password=True, actor=admin["id"])
    except (ValueError, PasswordRejected) as exc:
        return _admin_page(request, error=str(exc))
    return _admin_page(request, created_user=user, temporary_password=password)


@router.post("/admin/users/{user_id}/status")
def user_status(request: Request, user_id: str, disabled: str = Form("0")):
    admin = _admin(request)
    try:
        _store(request).set_user(user_id, disabled=disabled == "1", actor=admin["id"])
    except ValueError as exc:
        return _admin_page(request, error=str(exc))
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/admin/users/{user_id}/role")
def user_role(request: Request, user_id: str, role: str = Form("reviewer")):
    admin = _admin(request)
    try:
        _store(request).set_user(user_id, role=role, actor=admin["id"])
    except ValueError as exc:
        return _admin_page(request, error=str(exc))
    return RedirectResponse("/admin/users", status_code=303)


@router.post("/admin/users/{user_id}/password")
def reset_password(request: Request, user_id: str):
    admin = _admin(request)
    try:
        password = _store(request).reset_password(user_id, actor=admin["id"])
    except ValueError as exc:
        return _admin_page(request, error=str(exc))
    user = _store(request).get_user(user_id)
    return _admin_page(request, created_user=user, temporary_password=password,
                       notice="Temporary password reset")


@router.post("/admin/users/{user_id}/unlock")
def unlock_user(request: Request, user_id: str):
    admin = _admin(request)
    try:
        _store(request).unlock(user_id, actor=admin["id"])
    except ValueError as exc:
        return _admin_page(request, error=str(exc))
    return RedirectResponse("/admin/users", status_code=303)
