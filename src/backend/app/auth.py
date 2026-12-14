"""Accounts: email + password, or Google / GitHub sign-in (OAuth 2). A signed-in browser holds a random session
token in an HttpOnly cookie; apps without cookies can send the same token as "Authorization: Bearer <token>".
Only a SHA-256 hash of each token is stored, and passwords are hashed with scrypt."""
import base64
import hashlib
import hmac
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from . import db, mail
from .config import Settings, get_settings

COOKIE = "studyai_session"
STATE_COOKIE = "studyai_oauth"

router = APIRouter(prefix="/api/auth", tags=["auth"])


# ---------- passwords and sessions ----------

# scrypt cost: N = 2^17, r = 8, p = 1 (OWASP's recommended minimum; about 128 MB and a fraction of a second
# per hash). Each stored hash records its own parameters, so older, cheaper hashes still verify and are
# upgraded the next time that person signs in (needs_rehash).
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 17, 8, 1


# Each hash needs about 128 MB, so only a few run at once; the rest wait their turn. Without this, a burst of
# sign-in attempts could use gigabytes of memory.
_hashing = threading.BoundedSemaphore(2)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _hashing:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32,
                              maxmem=2 * 128 * r * n + 2 ** 20)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = SCRYPT_N, SCRYPT_R, SCRYPT_P
    digest = _scrypt(password, salt, n, r, p)
    return f"scrypt${n}${r}${p}${base64.b64encode(salt).decode()}${base64.b64encode(digest).decode()}"


def check_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        _, n, r, p, salt, digest = stored.split("$")
        got = _scrypt(password, base64.b64decode(salt), int(n), int(r), int(p))
    except ValueError:
        return False
    return hmac.compare_digest(got, base64.b64decode(digest))


_dummy_hash: str | None = None


def _waste_time_like_a_real_check(password: str) -> None:
    """Unknown email: hash anyway, so the response takes as long as for a real account and doesn't reveal
    which emails have one."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password(secrets.token_hex(8))
    check_password(password, _dummy_hash)


def needs_rehash(stored: str) -> bool:
    try:
        _, n, r, p, _, _ = stored.split("$")
        return (int(n), int(r), int(p)) < (SCRYPT_N, SCRYPT_R, SCRYPT_P)
    except ValueError:
        return True


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def new_session(conn: db.Conn, user_id: int, s: Settings) -> str:
    token = secrets.token_urlsafe(32)
    expires = (_now() + timedelta(days=s.session_days)).isoformat()
    conn.execute("INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                 (_hash_token(token), user_id, expires))
    conn.execute("DELETE FROM sessions WHERE expires_at < ?", (_now().isoformat(),))  # tidy up old ones
    conn.commit()
    return token


def _set_cookie(response: Response, request: Request, token: str, s: Settings) -> None:
    response.set_cookie(COOKIE, token, max_age=s.session_days * 86400, httponly=True, samesite="lax",
                        secure=_is_https(request, s), path="/")


def _is_https(request: Request, s: Settings) -> bool:
    return (s.public_url or str(request.base_url)).startswith("https://")


def _user_out(u) -> dict:
    guest = bool(u["is_guest"])
    return {"id": u["id"], "email": "" if guest else u["email"], "name": u["name"], "avatar_url": u["avatar_url"],
            "has_password": bool(u["password_hash"]), "guest": guest}


# ---------- who is signed in ----------

def _token_from(request: Request, authorization: str) -> str:
    if authorization.startswith("Bearer "):
        return authorization[7:].strip()
    return request.cookies.get(COOKIE, "")


def get_db(s: Settings = Depends(get_settings)):
    conn = db.connect(s.db_target, s.db_pool_size)
    try:
        yield conn
    finally:
        conn.close()


def _session_user(conn: db.Conn, token: str):
    if not token:
        return None
    return conn.execute(
        """SELECT u.*, s.expires_at AS session_expires FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = ? AND s.expires_at > ?""", (_hash_token(token), _now().isoformat())).fetchone()


def current_user(request: Request, authorization: str = Header(default=""), conn: db.Conn = Depends(get_db),
                 s: Settings = Depends(get_settings)):
    """The signed-in account, or this browser's guest. Everything a route touches is checked against its id."""
    token = _token_from(request, authorization)
    row = _session_user(conn, token)
    if not row:
        raise HTTPException(401, "Please sign in")
    # Sliding expiry: a session in use is renewed once half its life is gone, so regular use never logs you out.
    if row["session_expires"] < (_now() + timedelta(days=s.session_days / 2)).isoformat():
        conn.execute("UPDATE sessions SET expires_at = ? WHERE token_hash = ?",
                     ((_now() + timedelta(days=s.session_days)).isoformat(), _hash_token(token)))
        conn.commit()
    return row


# ---------- creating and finding users ----------

def _allowed(email: str, s: Settings) -> bool:
    allow = {e.strip().lower() for e in s.allowed_emails.split(",") if e.strip()}
    return not allow or email.lower() in allow


def create_user(conn: db.Conn, email: str, name: str = "", avatar_url: str = "", password: str | None = None,
                guest: bool = False, verified: bool = False):
    """A new account. It starts with no courses, apart from the ones its browser made as a guest (adopt_guest).
    verified: Google or GitHub vouched for the email. Email + password sign-ups are not verified (no email is sent)."""
    cur = conn.execute("""INSERT INTO users (email, name, avatar_url, password_hash, is_guest, email_verified)
                          VALUES (?, ?, ?, ?, ?, ?)""",
                       (email.lower(), name, avatar_url, hash_password(password) if password else None, int(guest),
                        int(verified)))
    uid = cur.lastrowid
    conn.commit()
    return conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


def adopt_guest(conn: db.Conn, request: Request, authorization: str, user_id: int) -> None:
    """Signing up or in from a browser that has been using StudyAI as a guest: the guest's courses (and so
    everything in them) move to the account, and the guest is removed. Only the guest session this very browser
    holds is looked at, so courses never move between browsers, or from one real account to another."""
    guest = _session_user(conn, _token_from(request, authorization))
    if not guest or not guest["is_guest"] or guest["id"] == user_id:
        return
    conn.execute("UPDATE courses SET user_id = ? WHERE user_id = ?", (user_id, guest["id"]))
    # How the guest was learning comes along too (their own signals and settings, never anyone else's).
    conn.execute("UPDATE learning_events SET user_id = ? WHERE user_id = ?", (user_id, guest["id"]))
    if not conn.execute("SELECT 1 FROM learner_profiles WHERE user_id = ?", (user_id,)).fetchone():
        conn.execute("UPDATE learner_profiles SET user_id = ? WHERE user_id = ?", (user_id, guest["id"]))
    conn.execute("DELETE FROM users WHERE id = ?", (guest["id"],))  # its sessions go with it
    conn.commit()


def _signed_in(conn: db.Conn, request: Request, authorization: str, user_id: int) -> None:
    """What happens on every successful sign-up or sign-in: this browser's guest courses join the account."""
    adopt_guest(conn, request, authorization, user_id)


def _guests_allowed(s: Settings) -> bool:
    """A server limited to approved emails has no guests (each guest could use the AI quota)."""
    return not s.allowed_emails.strip()


def _user_by_email(conn: db.Conn, email: str):
    return conn.execute("SELECT * FROM users WHERE email = ?", (email.lower(),)).fetchone()


# ---------- email + password ----------

class SignupIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(default="", max_length=100)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


# ---------- slowing down guessing and floods ----------

WINDOW_S = 900  # 15 minutes
PER_IP = 30     # sign-up / sign-in / reset requests from one address per window
PER_EMAIL = 10  # failed sign-ins for one email per window

# In this process's memory: fine for one server. Several servers behind a load balancer each count separately,
# so put a rate limit at the proxy as well when you get there.
_hits: dict[str, list[float]] = {}


def _over_limit(key: str, limit: int, record: bool = True) -> bool:
    now = time.time()
    recent = [t for t in _hits.get(key, []) if t > now - WINDOW_S]
    if record:
        recent.append(now)
    if recent:
        _hits[key] = recent
    else:
        _hits.pop(key, None)
    if len(_hits) > 50_000:  # forget idle keys so the table can't grow without end
        for k in [k for k, v in _hits.items() if v[-1] < now - WINDOW_S]:
            del _hits[k]
    return len(recent) > limit if record else len(recent) >= limit


def _client_ip(request: Request) -> str:
    # Behind the host's proxy, uvicorn --proxy-headers puts the visitor's address here.
    return request.client.host if request.client else "unknown"


def rate_limit(request: Request) -> None:
    """For the sign-in, sign-up and email-link routes."""
    if _over_limit(f"ip:{_client_ip(request)}", PER_IP):
        raise HTTPException(429, "Too many attempts from your network. Try again in 15 minutes.")


def reset_limits() -> None:
    _hits.clear()


# ---------- email links ----------

VERIFY_HOURS = 72
RESET_HOURS = 1


def _new_email_token(conn: db.Conn, user_id: int, purpose: str, hours: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute("DELETE FROM email_tokens WHERE user_id = ? AND purpose = ?", (user_id, purpose))
    conn.execute("INSERT INTO email_tokens (token_hash, user_id, purpose, expires_at) VALUES (?, ?, ?, ?)",
                 (_hash_token(token), user_id, purpose, (_now() + timedelta(hours=hours)).isoformat()))
    conn.commit()
    return token


def _use_email_token(conn: db.Conn, token: str, purpose: str):
    """The user a link belongs to, or None if it's unknown, used or expired. A link works once."""
    h = _hash_token(token or "")
    row = conn.execute("SELECT user_id FROM email_tokens WHERE token_hash = ? AND purpose = ? AND expires_at > ?",
                       (h, purpose, _now().isoformat())).fetchone()
    conn.execute("DELETE FROM email_tokens WHERE token_hash = ?", (h,))
    conn.commit()
    return row["user_id"] if row else None


def _base_url(request: Request, s: Settings) -> str:
    return (s.public_url.strip() or str(request.base_url)).rstrip("/")


def _send_verification(conn: db.Conn, request: Request, s: Settings, user) -> None:
    token = _new_email_token(conn, user["id"], "verify", VERIFY_HOURS)
    link = f"{_base_url(request, s)}/api/auth/verify?{urlencode({'token': token})}"
    mail.send(s, user["email"], "Confirm your email for StudyAI",
              f"Hi {user['name'] or 'there'},\n\nOpen this link to confirm your email and finish creating your "
              f"StudyAI account:\n\n{link}\n\nThe link works once and expires in {VERIFY_HOURS // 24} days. "
              "If you didn't sign up, ignore this email and nothing happens.\n")


def _send_reset(conn: db.Conn, request: Request, s: Settings, user) -> None:
    token = _new_email_token(conn, user["id"], "reset", RESET_HOURS)
    link = f"{_base_url(request, s)}/reset?{urlencode({'token': token})}"
    mail.send(s, user["email"], "Reset your StudyAI password",
              f"Hi {user['name'] or 'there'},\n\nOpen this link to choose a new password:\n\n{link}\n\n"
              "It works once and expires in an hour. If you didn't ask for this, ignore this email; "
              "your password stays the same.\n")


def must_verify(s: Settings) -> bool:
    """Email + password accounts must prove they own their address before they work: when email can be sent,
    and always on a server limited to approved emails (otherwise anyone could register an approved address
    that hasn't signed up yet)."""
    return mail.available(s) or not _guests_allowed(s)


def _password_signup_open(s: Settings) -> bool:
    """A server limited to approved emails that can't send email has no way to check the address you type,
    so new accounts come through Google or GitHub only."""
    return mail.available(s) or _guests_allowed(s)


# ---------- email + password ----------

class SignupIn(BaseModel):
    email: str = Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=200)
    name: str = Field(default="", max_length=100)


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


CHECK_EMAIL = {"verify_sent": True,
               "message": "Check your email for a link to confirm your address, then sign in."}


@router.post("/signup", status_code=201, dependencies=[Depends(rate_limit)])
def signup(body: SignupIn, request: Request, response: Response, conn: db.Conn = Depends(get_db),
           s: Settings = Depends(get_settings), authorization: str = Header(default="")):
    email = body.email.strip().lower()
    if not _allowed(email, s):
        raise HTTPException(403, "This server only accepts sign-ups from approved email addresses.")
    if not _password_signup_open(s):
        raise HTTPException(403, "New accounts on this server use Google or GitHub sign-in.")
    existing = _user_by_email(conn, email)
    if must_verify(s):
        # The account only works once its owner opens the emailed link. The answer is the same whether or not
        # the email already has an account, so this form can't be used to find out who uses StudyAI.
        response.status_code = 202
        if existing and not existing["is_guest"]:
            if not existing["email_verified"] and existing["password_hash"]:
                _send_verification(conn, request, s, existing)
            return CHECK_EMAIL
        user = create_user(conn, email, body.name.strip() or email.split("@")[0], password=body.password)
        _send_verification(conn, request, s, user)
        return CHECK_EMAIL
    if existing:
        raise HTTPException(409, "An account with this email already exists. Sign in instead.")
    user = create_user(conn, email, body.name.strip() or email.split("@")[0], password=body.password)
    _signed_in(conn, request, authorization, user["id"])
    _set_cookie(response, request, new_session(conn, user["id"], s), s)
    return _user_out(user)


WRONG = "Wrong email or password. If you signed up with Google or GitHub, use that button instead."


@router.post("/login", dependencies=[Depends(rate_limit)])
def login(body: LoginIn, request: Request, response: Response, conn: db.Conn = Depends(get_db),
          s: Settings = Depends(get_settings), authorization: str = Header(default="")):
    email = body.email.strip().lower()
    if _over_limit(f"email:{email}", PER_EMAIL, record=False):
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
    user = _user_by_email(conn, email)
    if user and (user["is_guest"] or not user["password_hash"]):
        user = None
    if not user:
        _waste_time_like_a_real_check(body.password)
    if not user or not check_password(body.password, user["password_hash"]):
        _over_limit(f"email:{email}", PER_EMAIL)
        raise HTTPException(401, WRONG)
    _hits.pop(f"email:{email}", None)
    if must_verify(s) and not user["email_verified"]:
        # Right password, but nobody has shown they own this email yet.
        if mail.available(s):
            _send_verification(conn, request, s, user)
            raise HTTPException(403, "Confirm your email first. We've sent you a new link.")
        raise HTTPException(403, "This account's email hasn't been confirmed. Sign in with Google or GitHub "
                                 "using the same email, or ask the server's owner to confirm it.")
    if needs_rehash(user["password_hash"]):  # stored with older, cheaper settings: upgrade now we have the password
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(body.password), user["id"]))
        conn.commit()
    _signed_in(conn, request, authorization, user["id"])
    _set_cookie(response, request, new_session(conn, user["id"], s), s)
    return _user_out(user)


@router.get("/verify")
def verify_email(token: str = "", conn: db.Conn = Depends(get_db)):
    """The link in the confirmation email. It confirms the address and sends you to sign in. It doesn't sign
    you in by itself, so a link someone else sends you can't put you in their account."""
    uid = _use_email_token(conn, token, "verify")
    if not uid:
        return _signin_error("That confirmation link has expired or was already used. Sign in to get a new one.")
    conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (uid,))
    conn.commit()
    return RedirectResponse("/signin?" + urlencode({"notice": "Email confirmed. Sign in to continue."}),
                            status_code=302)


class EmailIn(BaseModel):
    email: str = Field(max_length=254)


@router.post("/forgot", status_code=204, dependencies=[Depends(rate_limit)])
def forgot_password(body: EmailIn, request: Request, conn: db.Conn = Depends(get_db),
                    s: Settings = Depends(get_settings)):
    """Email a link to choose a new password. Answers the same whether or not the email has an account."""
    if not mail.available(s):
        raise HTTPException(503, "This server can't send email. Sign in with Google or GitHub, "
                                 "or ask the server's owner to reset your password.")
    email = body.email.strip().lower()
    if _over_limit(f"forgot:{email}", 3):  # don't let anyone flood someone's inbox
        return
    user = _user_by_email(conn, email)
    if user and not user["is_guest"]:
        _send_reset(conn, request, s, user)


class ResetIn(BaseModel):
    token: str = Field(max_length=200)
    password: str = Field(min_length=8, max_length=200)


@router.post("/reset", dependencies=[Depends(rate_limit)])
def reset_password(body: ResetIn, request: Request, response: Response, conn: db.Conn = Depends(get_db),
                   s: Settings = Depends(get_settings), authorization: str = Header(default="")):
    """Set a new password from an emailed link. Every device signed in to the account is signed out, the
    email counts as confirmed (the link reached its inbox), and this browser is signed in."""
    uid = _use_email_token(conn, body.token, "reset")
    if not uid:
        raise HTTPException(400, "That reset link has expired or was already used. Ask for a new one.")
    conn.execute("UPDATE users SET password_hash = ?, email_verified = 1 WHERE id = ?",
                 (hash_password(body.password), uid))
    conn.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
    conn.execute("DELETE FROM email_tokens WHERE user_id = ?", (uid,))
    conn.commit()
    _signed_in(conn, request, authorization, uid)
    _set_cookie(response, request, new_session(conn, uid, s), s)
    return _user_out(conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())


@router.post("/logout", status_code=204)
def logout(request: Request, response: Response, authorization: str = Header(default=""),
           conn: db.Conn = Depends(get_db)):
    token = _token_from(request, authorization)
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))
        conn.commit()
    response.delete_cookie(COOKIE, path="/")


@router.post("/guest", status_code=201)
def start_guest(request: Request, response: Response, authorization: str = Header(default=""),
                conn: db.Conn = Depends(get_db), s: Settings = Depends(get_settings)):
    """Use StudyAI without an account. This browser gets its own guest identity; whatever it makes moves into
    the account it later signs up or in with."""
    current = _session_user(conn, _token_from(request, authorization))
    if current:
        return _user_out(current)
    if not _guests_allowed(s):
        raise HTTPException(403, "Sign in to use this server.")
    user = create_user(conn, f"guest-{secrets.token_hex(12)}@guest.invalid", "Guest", guest=True)
    _set_cookie(response, request, new_session(conn, user["id"], s), s)
    return _user_out(user)


@router.get("/me")
def me(user=Depends(current_user)):
    return _user_out(user)


class PasswordIn(BaseModel):
    password: str = Field(min_length=8, max_length=200)
    current: str = Field(default="", max_length=200)


@router.post("/password", status_code=204)
def set_password(body: PasswordIn, request: Request, authorization: str = Header(default=""),
                 user=Depends(current_user), conn: db.Conn = Depends(get_db)):
    """Set a password (e.g. on an account made with Google) or change it. Every other device signed in to the
    account is signed out, so a session someone else got hold of stops working."""
    if user["is_guest"]:
        raise HTTPException(403, "Create an account first.")
    if user["password_hash"] and not check_password(body.current, user["password_hash"]):
        raise HTTPException(401, "Current password is wrong.")
    conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(body.password), user["id"]))
    conn.execute("DELETE FROM sessions WHERE user_id = ? AND token_hash <> ?",
                 (user["id"], _hash_token(_token_from(request, authorization))))
    conn.commit()


# ---------- Google and GitHub ----------

PROVIDERS = {
    "google": {
        "authorize": "https://accounts.google.com/o/oauth2/v2/auth",
        "token": "https://oauth2.googleapis.com/token",
        "scope": "openid email profile",
    },
    "github": {
        "authorize": "https://github.com/login/oauth/authorize",
        "token": "https://github.com/login/oauth/access_token",
        "scope": "read:user user:email",
    },
}


def _client(provider: str, s: Settings) -> tuple[str, str]:
    cid, secret = (s.google_client_id, s.google_client_secret) if provider == "google" else (
        s.github_client_id, s.github_client_secret)
    return cid.strip(), secret.strip()


@router.get("/providers")
def providers(s: Settings = Depends(get_settings)):
    """Which sign-in buttons to show."""
    return {"password": True, "password_signup": _password_signup_open(s), "email": mail.available(s),
            "guests": _guests_allowed(s), **{p: all(_client(p, s)) for p in PROVIDERS}}


def _callback_url(provider: str, request: Request, s: Settings) -> str:
    base = (s.public_url.strip() or str(request.base_url)).rstrip("/")
    return f"{base}/api/auth/{provider}/callback"


@router.get("/{provider}/start")
def oauth_start(provider: str, request: Request, s: Settings = Depends(get_settings)):
    if provider not in PROVIDERS or not all(_client(provider, s)):
        raise HTTPException(404, f"{provider} sign-in isn't set up on this server")
    state = secrets.token_urlsafe(24)
    params = {"client_id": _client(provider, s)[0], "redirect_uri": _callback_url(provider, request, s),
              "scope": PROVIDERS[provider]["scope"], "state": state, "response_type": "code"}
    if provider == "google":
        params["prompt"] = "select_account"
    resp = RedirectResponse(f"{PROVIDERS[provider]['authorize']}?{urlencode(params)}", status_code=302)
    resp.set_cookie(STATE_COOKIE, state, max_age=600, httponly=True, samesite="lax",
                    secure=_is_https(request, s), path="/api/auth")
    return resp


def _fetch_profile(provider: str, code: str, redirect_uri: str, s: Settings) -> dict:
    """Swap the one-time code for the person's id, verified email, name and picture."""
    cid, secret = _client(provider, s)
    with httpx.Client(timeout=15) as http:
        tok = http.post(PROVIDERS[provider]["token"], headers={"Accept": "application/json"}, data={
            "client_id": cid, "client_secret": secret, "code": code, "redirect_uri": redirect_uri,
            "grant_type": "authorization_code"}).json()
        access = tok.get("access_token")
        if not access:
            raise ValueError(tok.get("error_description") or tok.get("error") or "no access token")
        auth = {"Authorization": f"Bearer {access}", "Accept": "application/json"}
        if provider == "google":
            info = http.get("https://openidconnect.googleapis.com/v1/userinfo", headers=auth).json()
            return {"subject": str(info["sub"]), "email": info.get("email", ""),
                    "verified": bool(info.get("email_verified")), "name": info.get("name", ""),
                    "avatar_url": info.get("picture", "")}
        info = http.get("https://api.github.com/user", headers=auth).json()
        emails = http.get("https://api.github.com/user/emails", headers=auth).json()
        verified = [e for e in emails if e.get("verified")] if isinstance(emails, list) else []
        best = next((e for e in verified if e.get("primary")), verified[0] if verified else None)
        return {"subject": str(info["id"]), "email": best["email"] if best else "", "verified": bool(best),
                "name": info.get("name") or info.get("login", ""), "avatar_url": info.get("avatar_url", "")}


def _signin_error(message: str) -> RedirectResponse:
    return RedirectResponse("/signin?" + urlencode({"error": message}), status_code=302)


@router.get("/{provider}/callback")
def oauth_callback(provider: str, request: Request, code: str = "", state: str = "", error: str = "",
                   conn: db.Conn = Depends(get_db), s: Settings = Depends(get_settings)):
    if provider not in PROVIDERS or not all(_client(provider, s)):
        raise HTTPException(404, "Unknown sign-in provider")
    if error:
        return _signin_error("Sign-in was cancelled.")
    expected = request.cookies.get(STATE_COOKIE, "")
    if not code or not expected or not hmac.compare_digest(state, expected):
        return _signin_error("Sign-in expired. Please try again.")
    try:
        p = _fetch_profile(provider, code, _callback_url(provider, request, s), s)
    except (httpx.HTTPError, ValueError, KeyError) as e:
        return _signin_error(f"Couldn't finish signing in with {provider.title()}: {e}")

    ident = conn.execute("SELECT user_id FROM oauth_identities WHERE provider = ? AND subject = ?",
                         (provider, p["subject"])).fetchone()
    if ident:
        user = conn.execute("SELECT * FROM users WHERE id = ?", (ident["user_id"],)).fetchone()
    else:
        if not p["email"] or not p["verified"]:
            return _signin_error(f"Your {provider.title()} account has no verified email address.")
        user = _user_by_email(conn, p["email"])
        if user and not user["email_verified"]:
            # An email + password account nobody has proven owns this address (anyone can type any email at
            # sign-up). Google/GitHub just proved this person owns it, so they get the account, and the unproven
            # password and every session made with it stop working. Without this, someone could register your
            # email first and keep a way into the account you then sign into with Google.
            conn.execute("UPDATE users SET password_hash = NULL, email_verified = 1 WHERE id = ?", (user["id"],))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
            conn.commit()
            user = conn.execute("SELECT * FROM users WHERE id = ?", (user["id"],)).fetchone()
        if not user:
            if not _allowed(p["email"], s):
                return _signin_error("This server only accepts sign-ups from approved email addresses.")
            user = create_user(conn, p["email"], p["name"], p["avatar_url"], verified=True)
        conn.execute("INSERT INTO oauth_identities (provider, subject, user_id, email) VALUES (?, ?, ?, ?)",
                     (provider, p["subject"], user["id"], p["email"].lower()))
        if p["avatar_url"] and not user["avatar_url"]:
            conn.execute("UPDATE users SET avatar_url = ? WHERE id = ?", (p["avatar_url"], user["id"]))
        conn.commit()
    _signed_in(conn, request, "", user["id"])
    resp = RedirectResponse("/", status_code=302)
    _set_cookie(resp, request, new_session(conn, user["id"], s), s)
    resp.delete_cookie(STATE_COOKIE, path="/api/auth")
    return resp
