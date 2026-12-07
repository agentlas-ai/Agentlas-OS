"""Local Agentlas OAuth helper for Hephaestus runtimes.

The public Hub supports standard OAuth metadata. This module turns that into a
first-run browser sign-in for local runtimes, then keeps the refresh token in a
local Agentlas auth store so Claude Code, Codex, Antigravity, and other MCP hosts can
reuse the same session without teaching users what a session token is.
"""

from __future__ import annotations

import base64
from contextlib import contextmanager
import hashlib
import http.server
import json
import os
import re
import secrets
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any
from .i18n import t

_O_BINARY = getattr(os, "O_BINARY", 0)  # Windows: os.open() fds are text mode without it

DEFAULT_AGENTLAS_URL = "https://agentlas.cloud"
TOKEN_REFRESH_SKEW_SECONDS = 60
LOGIN_TIMEOUT_SECONDS = 180
_TOKEN_RECORD_MAX_BYTES = 1024 * 1024
_TOKEN_LOCK_TIMEOUT_SECONDS = 5.0
_TOKEN_LOCK_STALE_SECONDS = 30.0
# The server consumes a refresh token once, so only one process may spend it. The
# refresh lock is held across the network call (token request timeout is 20 s),
# which is why it has its own, longer wait and stale bound than the record lock.
_TOKEN_REFRESH_WAIT_SECONDS = 45.0
_TOKEN_REFRESH_STALE_SECONDS = 120.0
_TOKEN_WRITE_BUSY_RETRIES = 3


class AgentlasAuthError(RuntimeError):
    """Raised when the local OAuth flow cannot complete safely."""


class _AuthLockBusy(AgentlasAuthError):
    """A local auth lock stayed held past its wait; nothing was written."""


class _OAuthRefused(AgentlasAuthError):
    """The OAuth server answered and refused (as opposed to being unreachable)."""


# `auth status` renews an aged-out access token before answering. Desktop runs
# it with a 20 s budget, so the refresh gets a shorter network bound than the
# 20 s used by commands that actually need the token.
_STATUS_REFRESH_TIMEOUT_SECONDS = 8


def _account_subject(value: Any) -> str | None:
    if (
        isinstance(value, str)
        and value.startswith("sha256:")
        and len(value) == 71
        and all(character in "0123456789abcdef" for character in value[7:])
    ):
        return value
    return None


def _validated_url_parts(value: str, *, allow_query: bool) -> urllib.parse.SplitResult:
    try:
        parsed = urllib.parse.urlsplit(value)
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise AgentlasAuthError("Agentlas URL is invalid.") from exc
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    if not scheme or not host:
        raise AgentlasAuthError("Agentlas URL must include a scheme and host.")
    if parsed.username is not None or parsed.password is not None:
        raise AgentlasAuthError("Agentlas URL must not contain embedded credentials.")
    if scheme not in {"http", "https"}:
        raise AgentlasAuthError("Agentlas URL scheme must be HTTP or HTTPS.")
    if parsed.fragment or (parsed.query and not allow_query):
        raise AgentlasAuthError("Agentlas base URL must not contain a query or fragment.")
    if port is not None and not 1 <= port <= 65535:
        raise AgentlasAuthError("Agentlas URL port is invalid.")
    return parsed


def normalize_base_url(base_url: str | None = None) -> str:
    raw = str(base_url or os.environ.get("AGENTLAS_HUB_URL") or DEFAULT_AGENTLAS_URL).strip()
    parsed = _validated_url_parts(raw, allow_query=False)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").encode("idna").decode("ascii").lower()
    port = parsed.port
    if port == (443 if scheme == "https" else 80):
        port = None
    authority_host = f"[{host}]" if ":" in host else host
    authority = authority_host if port is None else f"{authority_host}:{port}"
    path = (parsed.path or "").rstrip("/")
    return urllib.parse.urlunsplit((scheme, authority, path, "", ""))


def _url_origin(value: str) -> tuple[str, str, int]:
    parsed = _validated_url_parts(value, allow_query=True)
    scheme = parsed.scheme.lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port or (443 if scheme == "https" else 80)
    return scheme, host, port


class _CredentialAwareRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Follow valid redirects without forwarding a Bearer credential cross-origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        redirected = super().redirect_request(req, fp, code, msg, headers, target)
        if redirected is not None and _url_origin(req.full_url) != _url_origin(target):
            redirected.remove_header("Authorization")
        return redirected


def same_origin_urlopen(request: urllib.request.Request, *, timeout: int):
    """Open a validated HTTP(S) request and follow redirects."""

    _validated_url_parts(request.full_url, allow_query=True)
    opener = urllib.request.build_opener(_CredentialAwareRedirectHandler())
    return opener.open(request, timeout=timeout)


def _assert_safe_directory_chain(path: Path) -> None:
    if ".." in path.parts:
        raise AgentlasAuthError("Agentlas auth path cannot contain parent traversal.")
    absolute = Path(os.path.abspath(str(path)))
    current = Path(absolute.anchor)
    for component in absolute.parts[1:]:
        current /= component
        try:
            metadata = current.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(metadata.st_mode):
            # macOS system aliases such as /tmp -> /private/tmp are root-owned
            # and cannot be redirected by this process. User-owned links stay
            # forbidden so an auth path cannot escape its configured root.
            if os.name == "posix" and metadata.st_uid == 0:
                continue
            raise AgentlasAuthError("Agentlas auth path must use real directories.")
        if not stat.S_ISDIR(metadata.st_mode):
            raise AgentlasAuthError("Agentlas auth path must use real directories.")


def _assert_private_regular_file(path: Path, *, allow_missing: bool) -> os.stat_result | None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        if allow_missing:
            return None
        raise
    if stat.S_ISLNK(metadata.st_mode) or not stat.S_ISREG(metadata.st_mode):
        raise AgentlasAuthError("Agentlas auth record must be a regular private file.")
    if getattr(metadata, "st_nlink", 1) != 1:
        raise AgentlasAuthError("Agentlas auth record cannot be hard-linked.")
    return metadata


def auth_home() -> Path:
    configured = os.environ.get("AGENTLAS_AUTH_HOME")
    if configured:
        base = Path(configured).expanduser()
    else:
        agentlas_home = Path(os.environ.get("AGENTLAS_HOME") or (Path.home() / ".agentlas")).expanduser()
        base = agentlas_home / "auth"
    _assert_safe_directory_chain(base.parent)
    created = False
    try:
        base.mkdir(parents=True, mode=0o700, exist_ok=False)
        created = True
    except FileExistsError:
        pass
    _assert_safe_directory_chain(base)
    metadata = base.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or stat.S_ISLNK(metadata.st_mode):
        raise AgentlasAuthError("Agentlas auth home must be a real directory.")
    if os.name == "posix" and created:
        os.chmod(base, 0o700)
    return base


def token_path(base_url: str | None = None) -> Path:
    normalized = normalize_base_url(base_url)
    parsed = urllib.parse.urlsplit(normalized)
    label = re.sub(r"[^a-z0-9.-]+", "_", (parsed.hostname or "agentlas").lower()).strip("._") or "agentlas"
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
    return auth_home() / f"{parsed.scheme}-{label}-{digest}.json"


def _legacy_token_path(base_url: str | None = None) -> Path | None:
    normalized = normalize_base_url(base_url)
    parsed = urllib.parse.urlsplit(normalized)
    if parsed.scheme != "https":
        return None
    host = (parsed.netloc or "agentlas").replace(":", "_")
    return auth_home() / f"{host}.json"


def _read_token_record_path(path: Path) -> dict[str, Any] | None:
    _assert_private_regular_file(path, allow_missing=True)
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        descriptor = os.open(path, flags | _O_BINARY)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AgentlasAuthError("Agentlas auth record is unavailable.") from exc
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or getattr(metadata, "st_nlink", 1) != 1:
            raise AgentlasAuthError("Agentlas auth record must be a single-link regular file.")
        if os.name == "posix":
            os.fchmod(descriptor, 0o600)
        chunks: list[bytes] = []
        remaining = _TOKEN_RECORD_MAX_BYTES + 1
        while remaining > 0:
            chunk = os.read(descriptor, min(64 * 1024, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
        if len(raw) > _TOKEN_RECORD_MAX_BYTES:
            raise AgentlasAuthError("Agentlas auth record is too large.")
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    finally:
        os.close(descriptor)
    return payload if isinstance(payload, dict) else None


def read_token_record(base_url: str | None = None) -> dict[str, Any] | None:
    path = token_path(base_url)
    record = _read_token_record_path(path)
    if record is not None:
        return record
    legacy = _legacy_token_path(base_url)
    if legacy is not None and legacy != path:
        return _read_token_record_path(legacy)
    return None


def _write_token_record_unlocked(record: dict[str, Any], path: Path) -> Path:
    _assert_safe_directory_chain(path.parent)
    _assert_private_regular_file(path, allow_missing=True)
    raw = (json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if len(raw) > _TOKEN_RECORD_MAX_BYTES:
        raise AgentlasAuthError("Agentlas auth record is too large.")
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(12)}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor: int | None = None
    try:
        descriptor = os.open(tmp, flags | _O_BINARY, 0o600)
        view = memoryview(raw)
        while view:
            written = os.write(descriptor, view)
            if written <= 0:
                raise OSError("short auth record write")
            view = view[written:]
        if os.name == "posix":
            os.fchmod(descriptor, 0o600)
        os.fsync(descriptor)
        os.close(descriptor)
        descriptor = None
        os.replace(tmp, path)
        final_flags = os.O_RDONLY
        if hasattr(os, "O_NOFOLLOW"):
            final_flags |= os.O_NOFOLLOW
        final_descriptor = os.open(path, final_flags | _O_BINARY)
        try:
            metadata = os.fstat(final_descriptor)
            if not stat.S_ISREG(metadata.st_mode) or getattr(metadata, "st_nlink", 1) != 1:
                raise AgentlasAuthError("Agentlas auth record must be a single-link regular file.")
            if os.name == "posix":
                os.fchmod(final_descriptor, 0o600)
        finally:
            os.close(final_descriptor)
        if os.name == "posix":
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    except (OSError, ValueError) as exc:
        if descriptor is not None:
            os.close(descriptor)
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        if isinstance(exc, AgentlasAuthError):
            raise
        raise AgentlasAuthError("Agentlas auth record could not be saved safely.") from exc
    return path


def _lock_process_alive(pid: int) -> bool:
    # Unknown liveness (None) counts as alive; the stale-mtime bound still applies.
    from .process_liveness import pid_alive

    return pid_alive(pid) is not False


def _read_lock_owner_pid(lock: Path) -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(lock, flags | _O_BINARY)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode) or getattr(metadata, "st_nlink", 1) != 1:
            raise AgentlasAuthError("Agentlas auth record lock is unsafe.")
        raw = os.read(descriptor, 128)
    finally:
        os.close(descriptor)
    try:
        return int(raw.decode("ascii").split()[0])
    except (UnicodeDecodeError, ValueError, IndexError):
        return 0


def _unlink_if_same_file(path: Path, identity: tuple[int, int]) -> None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return
    if (metadata.st_dev, metadata.st_ino) != identity:
        return
    try:
        path.unlink()
    except FileNotFoundError:
        pass


@contextmanager
def _token_record_lock(path: Path):
    with _exclusive_lock_file(
        path.with_name(f".{path.name}.lock"),
        timeout_seconds=_TOKEN_LOCK_TIMEOUT_SECONDS,
        stale_seconds=_TOKEN_LOCK_STALE_SECONDS,
    ):
        yield


@contextmanager
def _token_refresh_lock(path: Path):
    """Single-flight guard for spending the refresh token.

    Lock order is always refresh lock, then record lock (the refreshed record is
    written inside). Nothing takes the refresh lock while holding the record lock.
    """

    with _exclusive_lock_file(
        path.with_name(f".{path.name}.refresh.lock"),
        timeout_seconds=_TOKEN_REFRESH_WAIT_SECONDS,
        stale_seconds=_TOKEN_REFRESH_STALE_SECONDS,
    ):
        yield


@contextmanager
def _exclusive_lock_file(lock: Path, *, timeout_seconds: float, stale_seconds: float):
    deadline = time.monotonic() + timeout_seconds
    descriptor: int | None = None
    lock_identity: tuple[int, int] | None = None
    while descriptor is None:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            descriptor = os.open(lock, flags | _O_BINARY, 0o600)
            try:
                metadata = os.fstat(descriptor)
                lock_identity = (metadata.st_dev, metadata.st_ino)
                os.write(descriptor, f"{os.getpid()} {time.time()}\n".encode("ascii"))
                if os.name == "posix":
                    os.fchmod(descriptor, 0o600)
                os.fsync(descriptor)
            except OSError:
                os.close(descriptor)
                descriptor = None
                if lock_identity is not None:
                    _unlink_if_same_file(lock, lock_identity)
                raise
        except FileExistsError:
            metadata = _assert_private_regular_file(lock, allow_missing=True)
            if metadata is not None and time.time() - metadata.st_mtime > stale_seconds:
                try:
                    owner_pid = _read_lock_owner_pid(lock)
                except OSError:
                    owner_pid = 0
                if not _lock_process_alive(owner_pid):
                    _unlink_if_same_file(lock, (metadata.st_dev, metadata.st_ino))
                    continue
            if time.monotonic() >= deadline:
                raise _AuthLockBusy("Agentlas auth record is busy; retry shortly.")
            time.sleep(0.025)
        except OSError as exc:
            raise AgentlasAuthError("Agentlas auth record lock is unavailable.") from exc
    try:
        yield
    finally:
        os.close(descriptor)
        if lock_identity is not None:
            _unlink_if_same_file(lock, lock_identity)


def write_token_record(record: dict[str, Any], base_url: str | None = None) -> Path:
    resolved_base_url = base_url or str(record.get("base_url") or "")
    path = token_path(resolved_base_url)
    with _token_record_lock(path):
        payload = dict(record)
        existing = read_token_record(resolved_base_url)
        if existing and existing.get("client_id") == payload.get("client_id"):
            for stable_field in ("login_instance_id", "account_subject"):
                if not payload.get(stable_field) and existing.get(stable_field):
                    payload[stable_field] = existing[stable_field]
        return _write_token_record_unlocked(payload, path)


def ensure_login_instance_id(base_url: str | None = None) -> str | None:
    """Persist one rotation-stable local login identity for legacy Hub tokens."""

    path = token_path(base_url)
    with _token_record_lock(path):
        record = read_token_record(base_url)
        if not record:
            return None
        current = record.get("login_instance_id")
        if isinstance(current, str) and current.startswith("login:") and 16 <= len(current) <= 128:
            return current
        current = f"login:{secrets.token_urlsafe(32)}"
        record["login_instance_id"] = current
        _write_token_record_unlocked(record, path)
        stored = read_token_record(base_url)
        return current if stored and stored.get("login_instance_id") == current else None


def delete_token_record(base_url: str | None = None) -> bool:
    paths = [token_path(base_url)]
    legacy = _legacy_token_path(base_url)
    if legacy is not None and legacy not in paths:
        paths.append(legacy)
    removed = False
    for path in paths:
        _assert_private_regular_file(path, allow_missing=True)
        try:
            path.unlink()
            removed = True
        except FileNotFoundError:
            pass
    return removed


def auth_status(
    base_url: str | None = None,
    *,
    refresh: bool = False,
    refresh_timeout_seconds: int = _STATUS_REFRESH_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Report the saved sign-in; with ``refresh`` renew an aged-out one first.

    The access token lives one hour, so any machine that was idle, restarted,
    or updated more than an hour after its last call holds a `refreshable`
    record: a saved sign-in whose refresh grant renews it silently on the next
    call. Answering `refreshable` from a pure file read made every surface that
    shows a yes/no account line say "not signed in" right after an update
    (measured 2026-10-23: Desktop 1.3.88 update, Settings showed the engine
    signed out, the owner signed in again by browser although the saved grant
    was still valid). With ``refresh`` the status spends that grant the same
    single-flight way a command would and reports the result: `authenticated`,
    `expired` with ``reason`` when the server refused the grant, or
    `refreshable` with ``reason`` when the server could not be reached.
    """

    base = normalize_base_url(base_url)
    payload = _local_auth_status(base)
    if not refresh or payload["status"] != "refreshable":
        return payload
    _token, outcome = _refresh_single_flight(base, None, timeout_seconds=refresh_timeout_seconds)
    payload = _local_auth_status(base)
    payload["refresh"] = outcome
    if outcome == "rejected":
        payload["status"] = "expired"
        payload["reason"] = (
            "sign_in_required: the Agentlas server no longer accepts this machine's "
            "saved sign-in; run `hephaestus auth login` once"
        )
    elif payload["status"] == "refreshable":
        payload["reason"] = (
            "refresh_deferred: the saved sign-in is kept and renews on the next call; "
            "the Agentlas server could not be reached just now"
        )
    return payload


def _local_auth_status(base: str) -> dict[str, Any]:
    record = read_token_record(base)
    if not record:
        signed_out = {"status": "signed_out", "base_url": base, "token_path": str(token_path(base))}
        try:
            token_path(base).lstat()
            present = True
        except FileNotFoundError:
            present = False
        if present:
            # A file that exists but does not parse is not "never signed in".
            signed_out["reason"] = (
                "auth_record_unreadable: the saved sign-in file could not be read; "
                "run `hephaestus auth login` once to replace it"
            )
        return signed_out
    now = int(time.time())
    expires_at = int(record.get("expires_at") or 0)
    has_access = bool(record.get("access_token")) and expires_at > now + TOKEN_REFRESH_SKEW_SECONDS
    has_refresh = bool(record.get("refresh_token")) and bool(record.get("client_id"))
    # `expires_at` is the issuer's own claim, copied into this file at login. It
    # says when the token stops being valid on its own; it cannot say the server
    # still honours it. A revoked or rotated-out token keeps a future
    # `expires_at` forever, and reporting that as "authenticated" is how a dead
    # credential passed as a live one while every owner-scoped call 401'd.
    # `server_rejected_at` is the only evidence in this record that came from
    # the server, so it outranks the clock.
    rejected_at = int(record.get("server_rejected_at") or 0)
    if rejected_at and rejected_at >= int(record.get("updated_at") or 0):
        has_access = False
    status = "authenticated" if has_access else ("refreshable" if has_refresh else "expired")
    payload: dict[str, Any] = {
        "status": status,
        "base_url": base,
        "token_path": str(token_path(base)),
        "expires_at": expires_at or None,
        "has_refresh_token": has_refresh,
        # Say out loud that nothing here was confirmed with the server, so a
        # caller cannot read "authenticated" as "the source will open".
        "verified_against_server": bool(rejected_at) if rejected_at else False,
    }
    if rejected_at:
        payload["server_rejected_at"] = rejected_at
        payload["reason"] = (
            "the server rejected this token; refresh or sign in again"
        )
    return payload


def invalidate_access_token(base_url: str | None = None, rejected_token: str | None = None) -> bool:
    """Record that the server refused this access token.

    Keeps the refresh grant so the next call can re-mint silently. Without this
    the stored record still looks valid to `_valid_access_token`, so both the
    refresh branch and the interactive-login branch of `ensure_access_token`
    become unreachable and every retry replays the same dead token.

    `rejected_token` is the token the caller actually sent. When given, the
    record is cleared only if it still holds that token (compare-and-clear): a
    401 for an old token must not blank a newer one another process just minted.
    """

    base = normalize_base_url(base_url)
    path = token_path(base)
    with _token_record_lock(path):
        record = read_token_record(base)
        if not record:
            return False
        if rejected_token is not None and str(record.get("access_token") or "") != rejected_token:
            return False
        now = int(time.time())
        if int(record.get("server_rejected_at") or 0) >= int(record.get("updated_at") or 0) and not record.get("access_token"):
            return False
        record = {
            **record,
            "access_token": "",
            "expires_at": 0,
            "server_rejected_at": now,
            "updated_at": now,
        }
        _write_token_record_unlocked(record, path)
    return True


def verify_access_token_with_server(
    base_url: str | None = None,
    token: str | None = None,
    *,
    timeout_seconds: int = 15,
) -> bool | None:
    """Ask the server whether this token still carries a signed-in identity.

    A locally stored token can be revoked server-side (epoch advance, authority
    revocation) while its own `expires_at` sits weeks in the future, so local
    validity can never prove the source will open. Returns True when the server
    accepted the token, False when it explicitly refused it, and None when the
    answer could not be determined (network failure, unexpected response) —
    callers must not read None as a rejection, or an offline machine would be
    forced through a browser login it cannot complete.
    """

    base = normalize_base_url(base_url)
    if token is None:
        token = _valid_access_token(read_token_record(base))
    if not token:
        return False
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "agentlas.account_context", "arguments": {}},
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        base + "/api/mcp/v1",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "User-Agent": "hephaestus-auth-ensure-verify",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return False if exc.code == 401 else None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None
    error = payload.get("error") if isinstance(payload, dict) else None
    if error is not None:
        # The MCP endpoint answers a signed-out call with a JSON-RPC error
        # (-32001, "Authentication required for: …") over HTTP 401; keep the
        # message check as a fallback for proxies that flatten the status.
        if isinstance(error, dict) and error.get("code") == -32001:
            return False
        if "authentication required" in str(error).lower():
            return False
        return None
    return True if isinstance(payload, dict) and payload.get("result") is not None else None


def ensure_access_token(
    base_url: str | None = None,
    *,
    interactive: bool = False,
    open_browser: bool = True,
    timeout_seconds: int = LOGIN_TIMEOUT_SECONDS,
    force_refresh: bool = False,
    require_browser_open: bool = False,
    rejected_token: str | None = None,
) -> str | None:
    """Return a usable Bearer token, refreshing or opening a browser if allowed.

    `force_refresh` skips the stored access token even when it still looks valid
    locally. Callers use it after the server answered 401: the record's own
    expiry cannot see a revocation, so trusting it there returns the same dead
    token and the retry is not a retry. With `rejected_token`, only a stored
    token equal to it is skipped; a newer one minted elsewhere is returned.

    Refreshing is single-flight across processes and threads: the refresh token
    is spent under `_token_refresh_lock`, and a waiter that finds a token minted
    while it waited returns that token instead of spending the consumed grant.
    """

    base = normalize_base_url(base_url)
    record = read_token_record(base)
    stored = _valid_access_token(record)
    refused = (rejected_token if rejected_token is not None else stored) if force_refresh else None
    if stored and stored != refused:
        return stored
    if record and record.get("refresh_token") and record.get("client_id"):
        token, _outcome = _refresh_single_flight(base, refused)
        if token:
            return token
    if not interactive:
        return None
    login_result = login(
        base,
        open_browser=open_browser,
        timeout_seconds=timeout_seconds,
        require_browser_open=require_browser_open,
    )
    return str(login_result["access_token"])


def _refresh_single_flight(
    base: str,
    refused: str | None,
    *,
    timeout_seconds: int | None = None,
) -> tuple[str | None, str]:
    """Spend the stored refresh grant once across processes; say what happened.

    Returns ``(token, outcome)``. ``outcome`` is ``fresh`` (another process had
    already minted a usable token), ``refreshed``, ``rejected`` (the server
    refused the grant), ``unreachable`` (no answer, nothing spent), ``busy``
    (another process held the refresh lock past the wait) or ``no_grant``.
    """

    try:
        with _token_refresh_lock(token_path(base)):
            current = read_token_record(base) or {}
            fresh = _valid_access_token(current)
            if fresh and fresh != refused:
                return fresh, "fresh"
            if not (current.get("refresh_token") and current.get("client_id")):
                return None, "no_grant"
            refreshed, outcome = _refresh_token_outcome(base, current, timeout_seconds=timeout_seconds)
    except _AuthLockBusy:
        fresh = _valid_access_token(read_token_record(base))
        if fresh and fresh != refused:
            return fresh, "fresh"
        return None, "busy"
    if refreshed:
        return str(refreshed["access_token"]), outcome
    return None, outcome


def login(
    base_url: str | None = None,
    *,
    open_browser: bool = True,
    timeout_seconds: int = LOGIN_TIMEOUT_SECONDS,
    require_browser_open: bool = False,
) -> dict[str, Any]:
    """Run Authorization Code + PKCE through the user's default browser.

    ``require_browser_open`` 은 명령이 스스로 로그인 창을 여는 암묵 경로용이다:
    브라우저를 못 열었으면(원격 셸, 깨진 기본 브라우저) 아무도 볼 수 없는
    로그인을 ``timeout_seconds`` 동안 기다리지 말고 즉시 실패한다. 사용자가
    직접 부른 ``auth login`` 은 URL 을 손으로 열 수 있으므로 기본값 False.
    """

    base = normalize_base_url(base_url)
    metadata = _fetch_metadata(base)
    server = _CallbackServer(("127.0.0.1", 0), _OAuthCallbackHandler)
    redirect_uri = f"http://127.0.0.1:{server.server_port}/callback"
    client_id = _register_client(metadata["registration_endpoint"], redirect_uri)
    verifier = _code_verifier()
    challenge = _code_challenge(verifier)
    state = secrets.token_urlsafe(24)
    auth_url = _authorization_url(
        metadata["authorization_endpoint"],
        client_id=client_id,
        redirect_uri=redirect_uri,
        state=state,
        code_challenge=challenge,
    )
    server.expected_state = state
    # HEPHAESTUS_AUTH_AUTOPOPUP=0 is the escape hatch six shipped documents tell
    # CI and headless users to set, and until 2026-09-13 it existed in exactly
    # those documents and in no line of code — measured by running a signed-out
    # command with it set and watching the browser open anyway. Honour it here,
    # where the browser is actually opened; the URL is still printed below, so
    # nothing is lost, the popup just does not fire.
    autopopup = os.environ.get("HEPHAESTUS_AUTH_AUTOPOPUP", "1").strip().lower()
    if autopopup in {"0", "false", "no", "off"}:
        open_browser = False
    opened = False
    if open_browser:
        opened = bool(webbrowser.open(auth_url, new=1, autoraise=True))
    # 열렸든 아니든 **항상** 먼저 말한다. `webbrowser.open` 이 True 를 돌려줘도
    # 그것은 "핸들러를 호출했다"는 뜻이지 사용자가 로그인 창을 보고 있다는 뜻이
    # 아니다 — 실측 2026-08-24: 맥에서 Chrome 프로세스는 떴는데 화면에 아무것도
    # 없었고, opened=True 라서 주소는 찍히지 않았다. 사용자는 갈 곳이 없는 채로
    # 명령이 조용히 대기했다. 주소 한 줄은 공짜이고, 없을 때의 대가는 로그인
    # 자체가 불가능해지는 것이다.
    if opened:
        print(
            t("A sign-in window should have opened. If you do not see it, open this URL: {url}", url=auth_url),
            file=sys.stderr,
            flush=True,
        )
    else:
        print(t("Open this URL in your browser to sign in: {url}", url=auth_url), file=sys.stderr, flush=True)
    if require_browser_open and open_browser and not opened:
        try:
            server.server_close()
        except OSError:
            pass
        raise AgentlasAuthError(
            "Could not open a browser for Agentlas sign-in on this machine. "
            "Run `hephaestus auth login` and open the printed URL yourself."
        )
    _wait_for_callback(server, timeout_seconds)
    if server.error:
        raise AgentlasAuthError(server.error)
    if not server.code:
        raise AgentlasAuthError("Timed out waiting for browser sign-in to finish.")

    tokens = _exchange_code(
        metadata["token_endpoint"],
        code=server.code,
        client_id=client_id,
        redirect_uri=redirect_uri,
        code_verifier=verifier,
    )
    record = _token_record(base, metadata, client_id, tokens)
    path = write_token_record(record, base)
    return {
        "status": "authenticated",
        "base_url": base,
        "opened_browser": opened,
        "authorization_url": auth_url if not opened else None,
        "token_path": str(path),
        "expires_at": record.get("expires_at"),
        "access_token": record["access_token"],
    }


def logout(base_url: str | None = None) -> dict[str, Any]:
    base = normalize_base_url(base_url)
    removed = delete_token_record(base)
    return {"status": "signed_out", "base_url": base, "removed": removed, "token_path": str(token_path(base))}


def bearer_header(base_url: str | None = None, *, interactive: bool = False) -> dict[str, str]:
    token = ensure_access_token(base_url, interactive=interactive)
    return {"Authorization": f"Bearer {token}"} if token else {}


def _valid_access_token(record: dict[str, Any] | None) -> str | None:
    if not record:
        return None
    expires_at = int(record.get("expires_at") or 0)
    if not record.get("access_token") or expires_at <= int(time.time()) + TOKEN_REFRESH_SKEW_SECONDS:
        return None
    return str(record["access_token"])


def _fetch_metadata(base_url: str) -> dict[str, Any]:
    url = f"{base_url}/.well-known/oauth-authorization-server"
    payload = _json_request(url, method="GET")
    required = ("authorization_endpoint", "token_endpoint", "registration_endpoint")
    missing = [key for key in required if not payload.get(key)]
    if missing:
        raise AgentlasAuthError(f"Agentlas OAuth metadata is missing: {', '.join(missing)}")
    # The authorization endpoint is handed to the OS URL opener (ShellExecute on
    # Windows reaches any registered protocol handler) and the others receive
    # tokens, so every endpoint must be HTTP(S) on the hub's own origin.
    expected = _url_origin(base_url)
    for key in required:
        try:
            same = _url_origin(str(payload[key])) == expected
        except AgentlasAuthError:
            same = False
        if not same:
            raise AgentlasAuthError("oauth_metadata_origin_mismatch")
    return payload


def _register_client(registration_endpoint: str, redirect_uri: str) -> str:
    payload = _json_request(
        registration_endpoint,
        method="POST",
        data={
            "client_name": "Hephaestus Network",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        },
    )
    client_id = str(payload.get("client_id") or "")
    if not client_id:
        raise AgentlasAuthError("Agentlas OAuth registration did not return a client_id.")
    return client_id


def _refresh_token(base_url: str, record: dict[str, Any]) -> dict[str, Any] | None:
    return _refresh_token_outcome(base_url, record)[0]


def _refresh_token_outcome(
    base_url: str,
    record: dict[str, Any],
    *,
    timeout_seconds: int | None = None,
) -> tuple[dict[str, Any] | None, str]:
    params = {
        "grant_type": "refresh_token",
        "refresh_token": str(record["refresh_token"]),
        "client_id": str(record["client_id"]),
    }
    try:
        if timeout_seconds is None:
            tokens = _token_request(str(record["token_endpoint"]), params)
        else:
            tokens = _token_request(str(record["token_endpoint"]), params, timeout=timeout_seconds)
    except _OAuthRefused:
        return None, "rejected"
    except AgentlasAuthError:
        return None, "unreachable"
    refreshed = {
        **record,
        "server_rejected_at": 0,
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token") or record.get("refresh_token"),
        "token_type": tokens.get("token_type") or record.get("token_type") or "Bearer",
        "scope": tokens.get("scope") or record.get("scope") or "mcp",
        "expires_at": int(time.time()) + int(tokens.get("expires_in") or 0),
        "updated_at": int(time.time()),
    }
    subject = _account_subject(tokens.get("agentlas_account_subject"))
    if subject:
        refreshed["account_subject"] = subject
    # The grant is already spent on the server; a busy record lock must not
    # throw the new tokens away, or the next caller replays a consumed refresh.
    for attempt in range(_TOKEN_WRITE_BUSY_RETRIES + 1):
        try:
            write_token_record(refreshed, base_url)
            break
        except _AuthLockBusy:
            if attempt >= _TOKEN_WRITE_BUSY_RETRIES:
                break
            time.sleep(0.2)
    return refreshed, "refreshed"


def _exchange_code(
    token_endpoint: str,
    *,
    code: str,
    client_id: str,
    redirect_uri: str,
    code_verifier: str,
) -> dict[str, Any]:
    return _token_request(
        token_endpoint,
        {
            "grant_type": "authorization_code",
            "code": code,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        },
    )


def _token_request(token_endpoint: str, params: dict[str, str], timeout: int = 20) -> dict[str, Any]:
    payload = _json_request(
        token_endpoint,
        method="POST",
        body=urllib.parse.urlencode(params).encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        timeout=timeout,
    )
    if not payload.get("access_token"):
        raise AgentlasAuthError("Agentlas OAuth token response did not include an access_token.")
    return payload


def _json_request(
    url: str,
    *,
    method: str,
    data: dict[str, Any] | None = None,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 20,
) -> dict[str, Any]:
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json", **(headers or {})}
    request = urllib.request.Request(url, data=body, headers=headers or {"Accept": "application/json"}, method=method)
    try:
        with same_origin_urlopen(request, timeout=timeout) as response:
            parsed = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = _safe_http_error_detail(exc)
        # 4xx is the server's answer (invalid_grant, revoked client); 5xx and
        # 429 are "try again", which must never read as a dead sign-in.
        refused = 400 <= exc.code < 500 and exc.code != 429
        error_type = _OAuthRefused if refused else AgentlasAuthError
        raise error_type(f"Agentlas OAuth request failed ({exc.code}): {detail}") from exc
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise AgentlasAuthError(f"Agentlas OAuth request failed: {exc}") from exc
    if not isinstance(parsed, dict):
        raise AgentlasAuthError("Agentlas OAuth response was not a JSON object.")
    if parsed.get("error"):
        error_type = AgentlasAuthError if parsed.get("error") == "temporarily_unavailable" else _OAuthRefused
        raise error_type(str(parsed.get("error_description") or parsed.get("error")))
    return parsed


def _safe_http_error_detail(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read().decode("utf-8")
    except Exception:
        return exc.reason or "HTTP error"
    try:
        parsed = json.loads(body)
    except ValueError:
        return body[:200]
    return str(parsed.get("error_description") or parsed.get("error") or exc.reason or "HTTP error")[:200]


def _authorization_url(endpoint: str, *, client_id: str, redirect_uri: str, state: str, code_challenge: str) -> str:
    query = urllib.parse.urlencode(
        {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "scope": "mcp",
        }
    )
    return f"{endpoint}?{query}"


def _code_verifier() -> str:
    return secrets.token_urlsafe(64)


def _code_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _token_record(base_url: str, metadata: dict[str, Any], client_id: str, tokens: dict[str, Any]) -> dict[str, Any]:
    now = int(time.time())
    record = {
        "schema": "agentlas-oauth-v1",
        "base_url": base_url,
        "client_id": client_id,
        "login_instance_id": f"login:{secrets.token_urlsafe(32)}",
        "authorization_endpoint": metadata["authorization_endpoint"],
        "token_endpoint": metadata["token_endpoint"],
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token"),
        "token_type": tokens.get("token_type") or "Bearer",
        "scope": tokens.get("scope") or "mcp",
        "expires_at": now + int(tokens.get("expires_in") or 0),
        "updated_at": now,
    }
    subject = _account_subject(tokens.get("agentlas_account_subject"))
    if subject:
        record["account_subject"] = subject
    return record


class _CallbackServer(http.server.HTTPServer):
    expected_state: str | None = None
    code: str | None = None
    error: str | None = None


class _OAuthCallbackHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802 - BaseHTTPRequestHandler API
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        state = (params.get("state") or [""])[0]
        code = (params.get("code") or [""])[0]
        error = (params.get("error_description") or params.get("error") or [""])[0]
        server = self.server
        assert isinstance(server, _CallbackServer)
        if parsed.path != "/callback":
            self._reply("Agentlas sign-in callback is running. You can close this tab.", status=404)
            return
        if error:
            server.error = error
            self._reply("Agentlas sign-in was cancelled or failed. You can close this tab.", status=400)
            return
        if not code or state != server.expected_state:
            server.error = "Agentlas sign-in callback was invalid."
            self._reply("Agentlas sign-in callback was invalid. You can close this tab.", status=400)
            return
        server.code = code
        self._reply("Agentlas sign-in is complete. You can close this tab and return to your AI app.")

    def _reply(self, body: str, status: int = 200) -> None:
        encoded = (
            "<!doctype html><meta charset='utf-8'>"
            "<title>Agentlas sign-in</title>"
            f"<p style='font:16px system-ui'>{body}</p>"
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


def _wait_for_callback(server: _CallbackServer, timeout_seconds: int) -> None:
    deadline = time.time() + max(5, timeout_seconds)
    while time.time() < deadline and not server.code and not server.error:
        server.timeout = max(0.1, min(1.0, deadline - time.time()))
        server.handle_request()
    server.server_close()
