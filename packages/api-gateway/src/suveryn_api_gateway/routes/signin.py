"""Sign-in: the OIDC login with the local Keycloak (``auth.py``), who is signed in, their interface language, and
logout.

Public (no session needed): these are how one gets a session. The middleware that gates ``/v1``
is in ``app.py``.

``/auth/login`` and ``/auth/callback`` are addresses a browser goes to, not ones a page asks: a sign-in that
fails on the way back from the sign-in service sends the person on (to a new sign-in, or to the sign-in screen)
instead of answering with a problem to read (suveryn-tracker#94). Two answers still are a problem, as on every
address: too many attempts (429) and the sign-in service down or answering what can't be read (503, 500).
"""

import logging
import re
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel
from suveryn_harness.messages import Problem
from fastapi.responses import JSONResponse, RedirectResponse
from suveryn_playbooks import LANGUAGES

from ..auth import LOGIN_COOKIE, LOGIN_COOKIE_S, Authenticator, AuthError, LanguageRefused, LoginExpired
from ..sessions import SessionsUnavailable
from ..cases import KeepPeriod
from ..description import Answer
from ..problems import refusals
from .common import ADMIN_ROLE, LOCAL_OWNER, case_settings
from suveryn_limits import limits

UI_LANGUAGES = set(LANGUAGES)  # the interface languages (docs/translations.md), passed on to Keycloak's login page
Language = Literal[LANGUAGES]  # type: ignore[valid-type]  # the same, as a type for what is asked and answered
# Set while a login that came back too late is started again by itself: a second one in a row isn't (no loop).
AGAIN_COOKIE = "suveryn_sign_in_again"
AGAIN_S = limits.signin.again_seconds
# Where a sign-in that failed on the way back lands: the chat UI's sign-in screen, which says so and waits for the
# person (lib/signin.ts reads ``sign_in=failed``).
SIGN_IN_FAILED = "/?sign_in=failed"

log = logging.getLogger("suveryn.gateway")

router = APIRouter(tags=["auth"])  # the group its operations are in, in the description (description.py)


class Me(Answer):
    """The signed-in user, for the UI."""

    username: str
    name: str
    sub: str = ""        # the Keycloak id: what owns documents and conversations, and whom a shared one names
    admin: bool = False  # may open the administration page (realm role ``suveryn-admin``)
    office_wide: bool = False  # the appliance's default access for cases (SUVERYN_CASES_DEFAULT_ACCESS=office)
    cases_keep: KeepPeriod = "manual"  # how long a closed case is kept before deletion (SUVERYN_CASES_KEEP)
    avatar: str | None = None   # the ETag of the user's picture, None without one (initials are shown)
    account_url: str | None = None  # Keycloak's account console (password, second factor): the settings dialog links to it
    office_name: str | None = None  # the office's name (Administration › Settings), after the person's name in the column
    admin_console_url: str | None = None  # administrators: the sign-in service's own console (Users, "Advanced")
    # The interface language kept on the account (suveryn-tracker#128): the page opens in it on any computer. None
    # while the person has chosen none, and with sign-in off.
    language: Language | None = None


def _auth(request: Request) -> Authenticator:
    return request.app.state.auth


def _cookie(request: Request, response: Response, name: str, value: str, max_age: int | None) -> None:
    response.set_cookie(name, value, max_age=max_age, path="/", httponly=True, samesite="lax",
                        secure=_auth(request).settings.secure_cookies)


@router.get("/auth/login", include_in_schema=False)
async def login(request: Request, return_to: str = "/", lang: str | None = None):
    """Start signing in: redirect to the Keycloak login page, in the UI's language (``lang``, one of LANGUAGES)."""
    url, login_cookie = await _auth(request).start_login(return_to)  # AuthUnavailable: 503 (app.py)
    if lang in UI_LANGUAGES:
        url += f"&ui_locales={lang}"  # OIDC: Keycloak shows its login page in this language
    response = RedirectResponse(url, status_code=303)
    _cookie(request, response, LOGIN_COOKIE, login_cookie, LOGIN_COOKIE_S)
    return response


def _failed(why: str) -> RedirectResponse:
    """To the sign-in screen, which says signing in didn't work; the log says why (never the code or the state)."""
    log.warning("sign-in failed on the way back: %s", why)
    response = RedirectResponse(SIGN_IN_FAILED, status_code=303)
    # The login cookie is left alone: a link to this address, opened beside a sign-in under way, doesn't end it.
    response.delete_cookie(AGAIN_COOKIE, path="/")
    return response


@router.get("/auth/callback", include_in_schema=False)
async def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    """Keycloak sends the browser back here with a code; exchange it and start a session.

    A login that comes back after its ten minutes (a two-step code typed late) is started again by itself, once:
    the person has just shown who they are, so the sign-in service lets them through. Any other failure lands on
    the sign-in screen."""
    if error or not code or not state:
        # OAuth's own error names are short lower-case words (``access_denied``); anything else isn't logged
        named = f" ({error})" if error and re.fullmatch(rf"[a-z_]{{1,{limits.signin.error_name_chars}}}", error) else ""
        return _failed(f"the sign-in service sent the person back with an error{named}" if error
                       else "the sign-in service sent the person back without a code or a state")
    try:
        session, return_to = await _auth(request).finish_login(code, state, request.cookies.get(LOGIN_COOKIE))
    except LoginExpired as e:
        if request.cookies.get(AGAIN_COOKIE):
            return _failed("it came back after its ten minutes twice in a row")
        log.info("a sign-in came back after its ten minutes: started again")
        response = RedirectResponse(f"/auth/login?{urlencode({'return_to': e.return_to})}", status_code=303)
        _cookie(request, response, AGAIN_COOKIE, "1", AGAIN_S)
        return response
    except AuthError as e:
        return _failed(str(e))
    except SessionsUnavailable:
        # The sign-in screen then asks /auth/me, which says the database is down (app.py)
        return _failed("the database that keeps the sessions can't be reached")
    response = RedirectResponse(return_to, status_code=303)
    response.delete_cookie(LOGIN_COOKIE, path="/")
    response.delete_cookie(AGAIN_COOKIE, path="/")
    _cookie(request, response, _auth(request).settings.session_cookie, session.id, None)  # a browser-session cookie
    return response


class SignedOut(Answer):
    """What ending the session answers: where the browser goes to end the sign-in service's session too. None with
    sign-in off, while the sign-in service can't be asked, or when it has no address for ending a session."""

    logout_url: str | None


@router.get("/auth/me", response_model=Me, responses=refusals(401, 503, signed_in=False))
async def get_me(request: Request):
    """The signed-in user (username and display name), or 401."""
    authenticator, cases = _auth(request), case_settings(request)
    if not authenticator.enabled:
        return Me(username="dev", name="Development (sign-in off)", sub=LOCAL_OWNER, admin=True, office_wide=cases.office_wide,
                  cases_keep=cases.keep, avatar=await _avatar_etag(request, LOCAL_OWNER), office_name=cases.office_name or None)
    user = await authenticator.session_user(request.cookies.get(authenticator.settings.session_cookie))
    if user is None:
        raise Problem("auth.signed_out", "Sign in to continue.")
    issuer = authenticator.settings.issuer
    admin = ADMIN_ROLE in user.roles
    return Me(username=user.username, name=user.name, sub=user.sub, admin=admin, office_wide=cases.office_wide,
              cases_keep=cases.keep, avatar=await _avatar_etag(request, user.sub),
              account_url=f"{issuer}/account" if issuer else None, office_name=cases.office_name or None,
              admin_console_url=admin_console(issuer) if admin else None, language=user.language)


class LanguageIn(BaseModel):
    """Body of ``PUT /v1/me/language``."""

    language: Language


@router.put("/v1/me/language", status_code=204, responses=refusals(503))
async def set_my_language(body: LanguageIn, request: Request):
    """Keep the caller's interface language on their account (suveryn-tracker#128): Keycloak's ``locale``, which its
    own sign-in page sets too, so a choice in either menu follows the person to any computer (``/auth/me`` says it).
    With sign-in off there is no account: nothing is kept but what the page keeps in its browser.

    ``account.language_refused`` when the sign-in service answers no (a realm imported before this, without the scope it
    needs); ``auth.unavailable`` when it can't be reached. Either way the page has switched for this browser."""
    authenticator = _auth(request)
    if authenticator.enabled:
        try:
            await authenticator.set_language(request.cookies.get(authenticator.settings.session_cookie), body.language)
        except AuthError as e:
            raise Problem("auth.signed_out", "Sign in to continue.") from e
        except LanguageRefused as e:
            log.warning("the language wasn't kept on the account: %s", e)
            raise Problem("account.language_refused", "The sign-in service wouldn't keep the language on your account.") from e
    return Response(status_code=204)


def admin_console(issuer: str) -> str | None:
    """Keycloak's administration console for the realm the issuer names: ``…/realms/suveryn`` gives
    ``…/admin/suveryn/console/`` (the appliance's nginx serves it only to the office's own network)."""
    head, sep, realm = issuer.rpartition("/realms/")
    return f"{head}/admin/{realm}/console/" if sep and realm and "/" not in realm else None


async def _avatar_etag(request: Request, sub: str) -> str | None:
    """The ETag of the user's picture, if the avatar store is there (never an error: initials otherwise)."""
    from fastapi.concurrency import run_in_threadpool

    db = request.app.state.avatars
    store = db.get() if db.configured else None
    return await run_in_threadpool(store.etag, sub) if store is not None else None


@router.post("/auth/logout", response_model=SignedOut, responses=refusals(403, signed_in=False))
async def sign_out(request: Request):
    """End the session; ``logout_url`` ends the Keycloak session too (the UI navigates there)."""
    authenticator = _auth(request)
    origin = request.headers.get("origin")
    if authenticator.enabled and origin is not None and origin != authenticator.settings.public_origin:
        raise Problem("request.forbidden", "Request from another site refused.")
    url = await authenticator.logout(request.cookies.get(authenticator.settings.session_cookie))
    response = JSONResponse({"logout_url": url})
    response.delete_cookie(authenticator.settings.session_cookie, path="/")
    return response
