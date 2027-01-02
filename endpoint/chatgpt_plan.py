"""Lets agents use the user's own ChatGPT plan, the way OpenAI offers it.

OpenAI lets open-source and locally hosted programs ask a user for permission
to spend their ChatGPT plan on Responses API requests:
https://developers.openai.com/siwc/token-sharing-open-source

The user signs in on OpenAI's own page. Only what is needed to ask for answers
is kept, in the encrypted database, and it is only ever sent to OpenAI.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import threading
import time
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Optional

from secure_db_service import SecureDbService

from .models import ProviderRecord

AUTH_TYPE = "chatgpt_plan"
PROVIDER = "chatgpt"
API_URL = "https://api.openai.com/v1"
USAGE_URL = "https://chatgpt.com/settings/usage"

_ISSUER = "https://auth.openai.com"
_AUTHORIZE_URL = _ISSUER + "/api/accounts/authorize"
_TOKEN_URL = _ISSUER + "/api/accounts/oauth/token"
_REVOKE_URL = _ISSUER + "/api/accounts/oauth/revoke"
_KEYS_URL = _ISSUER + "/.well-known/jwks.json"
_FIRST_CLIENT = "dynamic_agent_client"
_APP_NAME = "Cognithor"
_PLAN_SCOPE = "chatgpt.tokens.use.direct"
_SCOPES = f"openid profile email offline_access resource.invoke {_PLAN_SCOPE}"
_CALLBACK = "/auth/callback"

SIGN_IN_SECONDS = 600
_RENEW_BEFORE = 120
_TIMEOUT = 20.0

# (url, form or None, headers) -> (status, answer)
Send = Callable[[str, Optional[dict], dict], tuple[int, Any]]


class PlanError(RuntimeError):
    """Something the user can read and act on."""


def _send(url: str, form: Optional[dict], headers: dict) -> tuple[int, Any]:
    import httpx
    if form is None:
        answer = httpx.get(url, headers=headers, timeout=_TIMEOUT)
    else:
        answer = httpx.post(url, data=form, headers=headers, timeout=_TIMEOUT)
    try:
        return answer.status_code, answer.json()
    except ValueError:
        return answer.status_code, {}


def explain(status: Optional[int], detail: str) -> str:
    """What a refused request means for the user."""
    if "subscription_sharing_usage_limit_exceeded" in detail:
        return f"The limit of the ChatGPT plan is reached. See {USAGE_URL}"
    if "subscription_sharing_user_not_eligible" in detail:
        return "This ChatGPT account may not use its plan in other programs."
    if status == 401:
        return "ChatGPT did not accept the sign-in. Sign in again in the settings."
    return f"ChatGPT answered HTTP {status}: {detail}" if status else f"ChatGPT stopped: {detail}"


class StreamReader:
    """Turns the events of an answer into the chunks the stream parser knows."""

    def __init__(self) -> None:
        self.finished: dict[str, Any] = {}

    def __call__(self, event: Any) -> dict[str, Any]:
        if not isinstance(event, dict):
            return {}
        kind = event.get("type")
        if kind == "response.output_text.delta":
            return {"choices": [{"delta": {"content": event.get("delta")}}]}
        if kind in ("response.reasoning_summary_text.delta", "response.reasoning_text.delta"):
            return {"choices": [{"delta": {"reasoning_content": event.get("delta")}}]}
        answer = event.get("response")
        answer = answer if isinstance(answer, dict) else {}
        if kind in ("response.completed", "response.incomplete"):
            self.finished = {"usage": answer.get("usage") or {}}
        elif kind in ("response.failed", "error"):
            error = answer.get("error") or event.get("error") or event
            raise PlanError(explain(None, f"{error.get('code')}: {error.get('message')}"))
        return {}


def _challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


class _SignIn:
    """One attempt: what was sent to OpenAI, and the listener for the answer."""

    def __init__(self, client_id: str):
        self.client_id = client_id
        self.state = secrets.token_urlsafe(32)
        self.nonce = secrets.token_urlsafe(32)
        self.verifier = secrets.token_urlsafe(64)
        self.until = time.monotonic() + SIGN_IN_SECONDS
        self.server: Optional[ThreadingHTTPServer] = None
        self.redirect_uri = ""
        self.taken = False


class ChatGptPlan:
    """The sign-in of one ChatGPT account, kept in the provider database."""

    def __init__(self, svc: SecureDbService, send: Optional[Send] = None):
        self._svc = svc
        self._send = send or _send
        self._lock = threading.RLock()
        self._attempt: Optional[_SignIn] = None
        self._problem: Optional[str] = None
        # Called once an account may be used.
        self.on_ready: Optional[Callable[[], None]] = None

    # What is kept ---------------------------------------------------------

    def _table(self) -> None:
        self._svc.execute(
            "CREATE TABLE IF NOT EXISTS plan_sign_ins (plan TEXT PRIMARY KEY, data TEXT NOT NULL)"
        )

    def _load(self) -> dict[str, Any]:
        self._table()
        row = self._svc.query_one("SELECT data FROM plan_sign_ins WHERE plan = ?", (PROVIDER,))
        return json.loads(row["data"]) if row else {}

    def _save(self, data: dict[str, Any]) -> None:
        self._table()
        self._svc.execute(
            "INSERT OR REPLACE INTO plan_sign_ins (plan, data) VALUES (?, ?)",
            (PROVIDER, json.dumps(data)),
        )

    # Signing in -----------------------------------------------------------

    def status(self) -> dict[str, Any]:
        with self._lock:
            kept = self._load()
            attempt = self._attempt
            waiting = attempt is not None and time.monotonic() < attempt.until
            return {
                "signed_in": bool(kept.get("refresh_token")),
                "allowed": _PLAN_SCOPE in str(kept.get("scope") or "").split(),
                "account": kept.get("email") if kept.get("refresh_token") else None,
                "waiting": waiting,
                "problem": self._problem,
                "usage_url": USAGE_URL,
            }

    def start(self, other_account: bool = False) -> dict[str, Any]:
        """Opens a listener on this computer and returns OpenAI's page.

        The browser has to run on this computer too: OpenAI sends it back to
        127.0.0.1.
        """
        with self._lock:
            self._end_attempt()
            self._problem = None
            kept = self._load()
            if not kept.get("host_id"):
                kept["host_id"] = f"urn:uuid:{uuid.uuid4()}"
                self._save(kept)
            known = None if other_account else kept.get("client_id")
            attempt = _SignIn(known or _FIRST_CLIENT)
            attempt.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler(attempt))
            attempt.server.daemon_threads = True
            attempt.redirect_uri = (
                f"http://127.0.0.1:{attempt.server.server_address[1]}{_CALLBACK}"
            )
            self._attempt = attempt
        threading.Thread(target=self._listen, args=(attempt,), daemon=True).start()
        asked = {
            "client_id": attempt.client_id,
            "ext_agent_host_id": kept["host_id"],
            "response_type": "code",
            "redirect_uri": attempt.redirect_uri,
            "scope": _SCOPES,
            "resource": API_URL,
            "state": attempt.state,
            "nonce": attempt.nonce,
            "code_challenge_method": "S256",
            "code_challenge": _challenge(attempt.verifier),
        }
        if not known:
            asked["agent_name_hint"] = _APP_NAME
        return {
            "url": f"{_AUTHORIZE_URL}?{urllib.parse.urlencode(asked)}",
            "expires_in": SIGN_IN_SECONDS,
        }

    @staticmethod
    def open_page(url: str) -> bool:
        """Opens the page here, where the browser has to be; False without one."""
        try:
            return bool(webbrowser.open(url))
        except Exception:
            return False

    def _listen(self, attempt: _SignIn) -> None:
        server = attempt.server
        server.timeout = 0.5
        while time.monotonic() < attempt.until and self._attempt is attempt:
            server.handle_request()
        server.server_close()
        with self._lock:
            if self._attempt is attempt:
                self._attempt = None
                self._problem = "The sign-in was not finished in time."

    def _end_attempt(self) -> None:
        self._attempt = None  # Its listener notices and closes.

    def _handler(self, attempt: _SignIn) -> type[BaseHTTPRequestHandler]:
        plan = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                parts = urllib.parse.urlsplit(self.path)
                asked = {k: v[0] for k, v in urllib.parse.parse_qs(parts.query).items()}
                if parts.path != _CALLBACK or not hmac.compare_digest(
                    asked.get("state", "").encode(), attempt.state.encode()
                ):
                    return self._say(404, "Nothing here.")
                with plan._lock:
                    if attempt.taken or plan._attempt is not attempt:
                        return self._say(410, "This sign-in is over.")
                    attempt.taken = True
                try:
                    plan._finish(attempt, asked)
                    plan._problem = None
                    self._say(200, "Signed in. You can close this page and go back to Cognithor.")
                except Exception as exc:
                    # Never show what OpenAI answered: it may hold secrets.
                    plan._problem = (
                        str(exc) if isinstance(exc, PlanError) else "The sign-in did not work."
                    )
                    self._say(400, plan._problem)
                finally:
                    with plan._lock:
                        if plan._attempt is attempt:
                            plan._attempt = None

            def _say(self, status: int, text: str) -> None:
                body = (
                    "<!doctype html><meta charset=utf-8><title>Cognithor</title>"
                    "<body style='font:16px system-ui;margin:20vh auto;max-width:28em'>"
                    f"<p>{html.escape(text)}</p>"
                ).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_: Any) -> None:
                """The address holds the code, so nothing is logged."""

        return Handler

    def _finish(self, attempt: _SignIn, answer: dict[str, str]) -> None:
        if answer.get("iss") not in (None, _ISSUER):
            raise PlanError("The answer did not come from OpenAI.")
        if answer.get("error"):
            raise PlanError(
                "ChatGPT was not allowed to share the plan."
                if answer["error"] == "access_denied" else "OpenAI refused the sign-in."
            )
        given = answer.get("client_id")
        if attempt.client_id == _FIRST_CLIENT:
            if not given or given == _FIRST_CLIENT:
                raise PlanError("OpenAI did not finish the registration. Try again.")
            client_id = given
        elif given not in (None, attempt.client_id):
            raise PlanError("OpenAI answered for another registration.")
        else:
            client_id = attempt.client_id
        status, tokens = self._send(_TOKEN_URL, {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": answer.get("code", ""),
            "code_verifier": attempt.verifier,
            "redirect_uri": attempt.redirect_uri,
            "resource": API_URL,
        }, {})
        if status != 200 or not tokens.get("refresh_token"):
            raise PlanError("OpenAI did not confirm the sign-in. Try again.")
        who = self._identity(tokens, client_id, attempt.nonce)
        with self._lock:
            kept = self._load()
            if client_id == kept.get("client_id") and who["sub"] != kept.get("sub"):
                raise PlanError("That is another ChatGPT account. Choose “Use another account”.")
            self._save({
                "host_id": kept["host_id"],
                "client_id": client_id,
                "sub": who["sub"],
                "email": who.get("email"),
                **self._tokens(tokens, {}),
            })
        if _PLAN_SCOPE not in str(tokens.get("scope") or "").split():
            raise PlanError("Signed in, but ChatGPT was not allowed to share the plan.")
        if self.on_ready is not None:
            self.on_ready()

    def _identity(self, tokens: dict, client_id: str, nonce: str) -> dict[str, Any]:
        from jose import JWTError, jwt
        status, keys = self._send(_KEYS_URL, None, {})
        if status != 200:
            raise PlanError("OpenAI could not be reached. Try again.")
        try:
            who = jwt.decode(
                tokens.get("id_token") or "", keys, algorithms=["RS256"],
                audience=client_id, issuer=_ISSUER,
                access_token=tokens.get("access_token"), options={"leeway": 60},
            )
        except JWTError as exc:
            raise PlanError("OpenAI's answer could not be checked.") from exc
        if not who.get("sub") or not hmac.compare_digest(
            str(who.get("nonce") or "").encode(), nonce.encode()
        ):
            raise PlanError("OpenAI's answer belongs to another sign-in.")
        return who

    @staticmethod
    def _tokens(answer: dict[str, Any], former: dict[str, Any]) -> dict[str, Any]:
        return {
            "access_token": answer["access_token"],
            "refresh_token": answer.get("refresh_token") or former.get("refresh_token"),
            "scope": answer.get("scope") or former.get("scope"),
            "expires_at": time.time() + float(answer.get("expires_in") or 3600),
        }

    def sign_out(self) -> dict[str, Any]:
        """Ends the sign-in at OpenAI and forgets it here."""
        with self._lock:
            self._end_attempt()
            self._problem = None
            kept = self._load()
            ended = True
            if kept.get("refresh_token"):
                try:
                    status, _ = self._send(_REVOKE_URL, {
                        "token": kept["refresh_token"],
                        "token_type_hint": "refresh_token",
                        "client_id": kept["client_id"],
                    }, {})
                    ended = status == 200
                except Exception:
                    ended = False
            self._save({k: kept[k] for k in ("host_id", "client_id", "sub") if k in kept})
            return {"signed_in": False, "ended_at_openai": ended}

    # Using it -------------------------------------------------------------

    def access_token(self) -> str:
        """A token that is still good for a while; renewed when needed."""
        with self._lock:
            kept = self._load()
            if not kept.get("refresh_token"):
                raise PlanError("Sign in with ChatGPT first.")
            if _PLAN_SCOPE not in str(kept.get("scope") or "").split():
                raise PlanError("ChatGPT was not allowed to share the plan. Sign in again.")
            if kept["expires_at"] - _RENEW_BEFORE > time.time():
                return kept["access_token"]
            status, answer = self._send(_TOKEN_URL, {
                "grant_type": "refresh_token",
                "client_id": kept["client_id"],
                "refresh_token": kept["refresh_token"],
                "resource": API_URL,
            }, {})
            if status == 200 and answer.get("access_token"):
                kept.update(self._tokens(answer, kept))
                self._save(kept)
                return kept["access_token"]
            if status not in (400, 401):
                raise PlanError("ChatGPT could not be reached to renew the sign-in.")
            # Another Cognithor program may have renewed it a moment ago.
            now = self._load()
            if now.get("refresh_token") not in (None, kept["refresh_token"]):
                return now["access_token"]
            self._save({k: kept[k] for k in ("host_id", "client_id", "sub") if k in kept})
            raise PlanError("The ChatGPT sign-in has ended. Sign in again.")

    def models(self) -> list[dict[str, Any]]:
        """The models this account may use, in OpenAI's order."""
        status, answer = self._send(
            API_URL + "/models", None, {"Authorization": f"Bearer {self.access_token()}"}
        )
        if status != 200:
            raise PlanError(explain(status, "the list of models is not available"))
        listed = answer.get("models") if isinstance(answer, dict) else None
        return [
            {
                "id": str(m["slug"]),
                "name": str(m.get("display_name") or m["slug"]),
                "description": str(m.get("description") or ""),
                "context": m["context_window"] if isinstance(m.get("context_window"), int) else None,
            }
            for m in listed or []
            if isinstance(m, dict) and m.get("slug") and m.get("visibility") == "list"
        ]


def provider_record() -> ProviderRecord:
    return ProviderRecord(
        name=PROVIDER,
        base_url=API_URL,
        endpoint_path="/responses",
        auth_type=AUTH_TYPE,
        # Thinking takes its time.
        timeout_seconds=300,
    )
