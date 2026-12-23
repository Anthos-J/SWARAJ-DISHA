"""Sign-in, sign-out and "who am I" routes."""

from __future__ import annotations

from typing import Annotated, Any, Optional

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import RedirectResponse

from backend import audit, auth

router = APIRouter(prefix="/api/auth", tags=["auth"])

ProviderText = Annotated[Optional[str], Query(max_length=4000)]


def _set_cookie(response: Response, name: str, value: str, max_age: int, path: str) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        path=path,
        httponly=True,
        secure=auth.settings.secure_cookies,
        samesite="lax",
    )


def _back_to_app(path: str) -> RedirectResponse:
    response = RedirectResponse(f"{auth.settings.app_url}{path}", status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.delete_cookie(auth.LOGIN_COOKIE, path="/api/auth")
    return response


@router.get("/me")
def who_am_i(request: Request, response: Response) -> dict[str, Any]:
    """Return the sign-in mode and the current user, or null when signed out."""
    response.headers["Cache-Control"] = "no-store"
    principal = request.state.principal
    return {"mode": auth.settings.mode, "user": principal.public() if principal else None}


@router.get("/login")
def login(return_to: Optional[str] = Query(default=None, max_length=300)) -> Response:
    """Send the browser to the identity provider."""
    if auth.settings.is_demo:
        return RedirectResponse("/api/auth/me", status_code=303)
    try:
        url, binding = auth.begin_login(return_to)
    except auth.SignInError as exc:
        auth.log.warning("Sign-in could not start: %s", exc)
        return _back_to_app(f"/?auth_error={exc.code}")
    response = RedirectResponse(url, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    _set_cookie(response, auth.LOGIN_COOKIE, binding, auth.LOGIN_MINUTES * 60, "/api/auth")
    return response


@router.get("/callback")
def callback(
    request: Request,
    state: ProviderText = None,
    code: ProviderText = None,
    iss: ProviderText = None,
    error: ProviderText = None,
) -> Response:
    """Finish sign-in after the identity provider sends the browser back."""
    if auth.settings.is_demo:
        return RedirectResponse("/api/auth/me", status_code=303)
    if error or not state or not code:
        return _back_to_app("/?auth_error=cancelled")
    try:
        secret, return_to, user = auth.finish_login(
            state, code, request.cookies.get(auth.LOGIN_COOKIE), iss
        )
    except auth.SignInError as exc:
        auth.log.warning("Sign-in refused: %s", exc)
        return _back_to_app(f"/?auth_error={exc.code}")
    auth.end_session(request.cookies.get(auth.SESSION_COOKIE))  # never keep an older session alive
    response = _back_to_app(return_to)
    _set_cookie(response, auth.SESSION_COOKIE, secret, auth.settings.session_hours * 3600, "/")
    audit.record_now(user, "sign_in", "user", user.user_id)
    return response


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, str]:
    """End this session here. The person may still be signed in at the identity provider."""
    auth.end_session(request.cookies.get(auth.SESSION_COOKIE))
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"status": "signed_out"}
