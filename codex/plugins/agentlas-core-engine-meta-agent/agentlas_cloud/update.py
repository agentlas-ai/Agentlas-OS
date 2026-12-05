"""Runtime update checks for the Hephaestus CLI.

The explicit ``hephaestus hep-update`` command installs the newest stable ``os-v*``
release into ``~/.agentlas/os-runtime/<version>`` and atomically points ``current`` at it. Normal
command paths start a detached, fail-silent auto-update worker at most once per
metadata-check window so the user's command does not wait on network or install work.
"""

from __future__ import annotations

import ast
import base64
import errno
from functools import cmp_to_key
import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import stat as _stat_mod
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Mapping
from .windows_console import no_console_window
from .i18n import plural, t

_O_BINARY = getattr(os, "O_BINARY", 0)  # Windows: os.open() fds are text mode without it

DEFAULT_TTL_SECONDS = 24 * 60 * 60
METADATA_TTL_SECONDS = 15 * 60
UPDATE_RETRY_SECONDS = (60, 5 * 60, 15 * 60)
LOCK_STALE_SECONDS = 60 * 60
HEALTHCHECK_TIMEOUT_SECONDS = 15
MAX_RUNTIME_ARCHIVE_BYTES = 256 * 1024 * 1024
RUNTIME_DIRS = ("bin", "agentlas_cloud", "career_graph", "contracts", "ontology", "templates")
# Copied when present. Consumers degrade instead of raising when one is missing,
# so the installer copies the same set (one_workspace reads system-agents/ and
# skills/, bin/agentlas-one reads goose/ and openclaw/).
RUNTIME_OPTIONAL_DIRS = ("schemas", "system-agents", "goose", "openclaw", "skills", "runtime-support")
RUNTIME_FILES = ("package-contract.json", "release-provenance.json")
HOST_ADAPTER_BUNDLE_DIR = "host_adapters"
HOST_ADAPTER_CONTRACT_PATH = Path("contracts") / "runtime-registry.json"
RELEASE_PROVENANCE_FILE = "release-provenance.json"
_HOST_ADAPTER_NAME_RE = re.compile(r"^\.?[a-z0-9][a-z0-9._-]*$")
_COMMIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def _host_adapter_dirs(source: Path) -> tuple[str, ...]:
    """The host-adapter bundle set declared by the release being installed.

    Reads contracts/runtime-registry.json out of ``source``. Names go straight
    into a path join, so a malformed or unsafe entry fails the install.
    """
    try:
        dirs = json.loads((source / HOST_ADAPTER_CONTRACT_PATH).read_text(encoding="utf-8"))["hostAdapters"]["dirs"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError("host_adapter_contract_invalid") from exc
    if (not isinstance(dirs, list) or not dirs
            or any(not isinstance(name, str) or name in (".", "..") or not _HOST_ADAPTER_NAME_RE.match(name) for name in dirs)):
        raise ValueError("host_adapter_contract_invalid")
    return tuple(dirs)


MODEL2VEC_ASSET_NAME = "potion-multilingual-128M-int8"
LEGACY_MODEL2VEC_ASSET_NAME = "potion-base-8M-int8"
MODEL2VEC_ASSET_NAMES = (MODEL2VEC_ASSET_NAME, LEGACY_MODEL2VEC_ASSET_NAME)
RUNTIME_MODEL2VEC_PATH = Path("models") / "model2vec" / MODEL2VEC_ASSET_NAME
PYTHON_CACHE_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo")
AUTO_UPDATE_MARKER = "auto-update.json"


def current_release(root: Path | None = None) -> str | None:
    runtime_root = root or Path(__file__).resolve().parent.parent
    marker = runtime_root / "RELEASE"
    if not marker.exists():
        return None
    value = marker.read_text(encoding="utf-8").strip()
    return value or None


class UpdateUnavailableError(RuntimeError):
    """A user-invoked update could not complete for an environmental reason.

    ``maybe_auto_update``/``maybe_print_update_notice`` may swallow an offline
    GitHub because nobody asked them to run. The explicit ``hep-update`` command
    is the opposite case: the user asked, so the failure must come back as a
    sentence they can act on plus a machine-readable payload — never as a
    traceback. Carrying the payload on the exception keeps the CLI free of a
    second copy of the wording.
    """

    def __init__(self, payload: dict[str, Any], message: str) -> None:
        super().__init__(message)
        self.payload = payload
        self.message = message


def _canonical_update_marker(
    previous: dict[str, Any],
    result: dict[str, Any],
    runtime_root: Path,
) -> dict[str, Any]:
    """Build a marker from re-read state instead of retaining stale fields."""

    checked_epoch = int(result.get("last_checked_epoch") or time.time())
    canonical: dict[str, Any] = {
        "markerSchemaVersion": "agentlas.auto-update.v2",
        "status": result.get("status"),
        "last_checked_epoch": checked_epoch,
    }
    for field in ("last_started_epoch", "last_maintenance_epoch"):
        if isinstance(previous.get(field), (int, float)):
            canonical[field] = previous[field]
    for key in (
        "reason",
        "html_url",
        "install_command",
        "archive_digest",
        "digest_verified",
        "archive_asset",
        "adapter_sync",
        "memory_hook_sync",
        "global_router_sync",
        "activation",
    ):
        if key in result:
            canonical[key] = result[key]

    current_link = _runtime_base() / "current"
    observed_root = current_link if _path_present(current_link) else runtime_root
    observed_release = current_release(observed_root)
    if observed_release:
        try:
            resolved_root = observed_root.resolve()
        except OSError:
            resolved_root = observed_root
        canonical.update(
            {
                "current": observed_release,
                "targetVersion": observed_release,
                "runtime_root": str(resolved_root),
                "current_link": str(current_link),
            }
        )
        model_root = result.get("model_root") or resolved_root / RUNTIME_MODEL2VEC_PATH
        canonical["model_root"] = str(model_root)
        receipt = result if (result.get("status") == "updated" and result.get("appliedReceiptVersion") == "agentlas.runtime-applied.v1") else previous
        if (receipt.get("appliedReceiptVersion") == "agentlas.runtime-applied.v1"
                and receipt.get("last_applied_tag") == observed_release
                and isinstance(receipt.get("last_applied_epoch"), (int, float))):
            canonical["appliedReceiptVersion"] = receipt["appliedReceiptVersion"]
            canonical["last_applied_tag"] = observed_release
            canonical["last_applied_epoch"] = receipt["last_applied_epoch"]
        if result.get("status") == "updated" and result.get("updated_to") == observed_release:
            canonical["updated_to"] = observed_release
    else:
        canonical["current"] = result.get("current")
        if result.get("latest"):
            canonical["latest"] = result["latest"]

    reconciliation = result.get("reconciliation") if isinstance(result.get("reconciliation"), dict) else {}
    host_sync = result.get("host_plugin_sync") or reconciliation.get("hostPluginSync")
    cache_sync = result.get("plugin_cache_sync") or reconciliation.get("pluginCacheSync")
    if isinstance(host_sync, dict):
        canonical["host_plugin_sync"] = host_sync
    if isinstance(cache_sync, dict):
        canonical["plugin_cache_sync"] = cache_sync
    pending_hosts = result.get("pendingHosts")
    if pending_hosts is None and isinstance(host_sync, dict):
        pending_hosts = host_sync.get("pendingHosts")
    canonical["pendingHosts"] = sorted(set(pending_hosts or []))
    canonical["reloadRequired"] = bool(
        result.get("reloadRequired")
        or (isinstance(host_sync, dict) and host_sync.get("reloadRequired"))
    )
    if "latest" in result:
        canonical["latest"] = result["latest"]
    # Only a successful standalone lookup produces a notice receipt.  The
    # receipt and its timestamp are replaced together with the atomic marker.
    channel_tag = result.get("channelTag")
    if (result.get("status") in {"current", "updated"}
            and isinstance(channel_tag, str)
            and _channel_engine_tag(channel_tag) is not None
            and result.get("latest") == _channel_engine_tag(channel_tag)):
        canonical["noticeSchema"] = "agentlas.standalone-notice.v1"
        canonical["noticeTag"] = channel_tag
    return canonical


def _persist_update_marker(previous: dict[str, Any], result: dict[str, Any], runtime_root: Path) -> None:
    _write_json(
        _runtime_base() / AUTO_UPDATE_MARKER,
        _canonical_update_marker(previous, result, runtime_root),
    )


def _standalone_json(url: str) -> tuple[Any, str]:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": "agentlas-os-standalone"})
    with urllib.request.urlopen(request, timeout=2) as response:
        if response.geturl() != url:
            raise ValueError("standalone_metadata_origin_mismatch")
        link = response.headers.get("Link", "")
        raw = response.read(2 * 1024 * 1024 + 1)
    if len(raw) > 2 * 1024 * 1024:
        raise ValueError("standalone_metadata_too_large")
    return json.loads(raw.decode("utf-8")), link


def _channel_engine_tag(tag: str) -> str | None:
    if not re.fullmatch(r"(?:os-)?v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag):
        return None
    return tag[3:] if tag.startswith("os-") else tag


def _standalone_tag_metadata(tag: str, release: dict[str, Any]) -> dict[str, Any]:
    if _channel_engine_tag(tag) is None:
        raise ValueError("standalone_channel_tag_invalid")
    if release.get("tag_name") != tag or release.get("draft") is not False or release.get("prerelease") is not False:
        raise ValueError("standalone_release_mismatch")
    lines = [line for line in str(release.get("body") or "").splitlines() if line.startswith("agentlas-os-channel:")]
    if lines != ["agentlas-os-channel: stable"]:
        raise ValueError("standalone_channel_marker_invalid")
    asset = _verified_runtime_archive_asset(release)
    if asset["url"] != "https://github.com/agentlas-ai/Agentlas-OS/releases/download/" + tag + "/" + asset["name"]:
        raise ValueError("standalone_asset_origin_mismatch")
    url = "https://api.github.com/repos/agentlas-ai/Agentlas-OS/git/ref/tags/" + tag
    ref, _ = _standalone_json(url)
    obj = ref.get("object") if isinstance(ref, dict) else None
    if not isinstance(ref, dict) or ref.get("ref") != "refs/tags/" + tag:
        raise ValueError("standalone_tag_ref_mismatch")
    if not isinstance(obj, dict) or obj.get("type") != "commit":
        raise ValueError("standalone_tag_not_lightweight_commit")
    commit = str(obj.get("sha") or "").lower()
    if not _COMMIT_SHA_RE.fullmatch(commit):
        raise ValueError("standalone_tag_commit_invalid")
    return {**release, "standalone_source_commit": commit}


def _standalone_next_page(link: str, page: int) -> bool:
    """Validate pagination; only its page number is used, never its URL."""
    if not link:
        return False
    relations: set[str] = set()
    for entry in link.split(","):
        match = re.fullmatch(r'\s*<([^<>]+)>\s*;\s*rel="(next|prev|first|last)"\s*', entry)
        if match is None or match.group(2) in relations:
            raise ValueError("standalone_channel_pagination_invalid")
        relation = match.group(2)
        relations.add(relation)
        target = urllib.parse.urlsplit(match.group(1))
        # GitHub emits the repository's numeric canonical URL in Link headers.
        # This immutable repository ID was verified for agentlas-ai/Agentlas-OS.
        if (target.scheme != "https" or target.netloc != "api.github.com"
                or target.path not in {"/repos/agentlas-ai/Agentlas-OS/releases", "/repositories/1258962324/releases"}
                or target.fragment):
            raise ValueError("standalone_channel_pagination_origin_mismatch")
        query = urllib.parse.parse_qs(target.query, keep_blank_values=True)
        values = query.get("page", [])
        if (set(query) != {"per_page", "page"} or query.get("per_page") != ["100"]
                or len(values) != 1 or not re.fullmatch(r"[1-9][0-9]*", values[0])):
            raise ValueError("standalone_channel_pagination_invalid")
        number = int(values[0])
        if relation == "next" and number != page + 1:
            raise ValueError("standalone_channel_pagination_cycle")
    return "next" in relations


def fetch_standalone_latest() -> dict[str, Any]:
    base_url = "https://api.github.com/repos/agentlas-ai/Agentlas-OS/releases?per_page=100"
    releases: list[dict[str, Any]] = []
    page_fingerprints: set[str] = set()
    for page in range(1, 21):
        url = base_url if page == 1 else f"{base_url}&page={page}"
        rows, link = _standalone_json(url)
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError("standalone_channel_invalid")
        fingerprint = hashlib.sha256(json.dumps(rows, sort_keys=True).encode("utf-8")).hexdigest()
        if fingerprint in page_fingerprints:
            raise ValueError("standalone_channel_pagination_cycle")
        page_fingerprints.add(fingerprint)
        releases.extend(rows)
        if not _standalone_next_page(link, page):
            break
    else:
        raise ValueError("standalone_channel_incomplete")
    candidates: dict[tuple[int, int, int], dict[str, Any]] = {}
    for item in releases:
        if not isinstance(item, dict) or item.get("draft") is not False or item.get("prerelease") is not False:
            continue
        tag = str(item.get("tag_name") or "")
        match = re.fullmatch(r"(os-)v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag)
        if not match:
            continue  # a legacy-channel tag (v1.2.x) is never chosen as the newest release
        lines = [line for line in str(item.get("body") or "").splitlines() if line.startswith("agentlas-os-channel:")]
        if not lines or lines == ["agentlas-os-channel: preview"]:
            continue  # preview or unclassified release; never automatically use it
        if lines != ["agentlas-os-channel: stable"]:
            raise ValueError("standalone_channel_marker_invalid")
        key = tuple(int(v) for v in match.groups()[1:])
        if key in candidates:
            raise ValueError("standalone_channel_duplicate")
        candidates[key] = item
    if not candidates:
        raise ValueError("standalone_channel_empty")
    chosen = candidates[max(candidates)]
    return _standalone_tag_metadata(chosen["tag_name"], chosen)


def _desktop_host_requested() -> bool:
    return str(os.environ.get("AGENTLAS_HOST_RUNTIME") or "").strip().lower() in {"desktop", "agentlas-desktop", "agentlas_desktop", "runtime:desktop"}


def _allowed_update_root(runtime_root: Path, base: Path) -> bool:
    try:
        resolved = runtime_root.resolve()
        if resolved.is_relative_to(base.resolve()):
            return True
        # A Desktop-bundled engine may seed the isolated generation. The host
        # remains responsible for authenticating the bundled engine itself.
        return (_desktop_host_requested()
                and resolved == Path(__file__).resolve().parent.parent
                and _is_comparable_release(current_release(resolved)))
    except (OSError, ValueError, TypeError):
        return False


def run_update(check_only: bool = False, root: Path | None = None) -> dict[str, Any]:
    if root is None:
        try:
            active = _active_runtime_for_cached_updater()
            if active is not None:
                return _run_update_in_active_runtime(active, check_only)
        except ValueError as exc:
            return {"status": "blocked", "error": str(exc), "writeAttempted": False}
    try:
        base = _runtime_base()
    except ValueError as exc:
        return {"status": "blocked", "error": str(exc), "writeAttempted": False}
    runtime_root = root or base / "current"
    if not _allowed_update_root(runtime_root, base):
        return {"status": "blocked", "error": "standalone_runtime_outside_base", "writeAttempted": False}
    current = current_release(runtime_root)
    selected = base / "current"
    if _path_present(selected):
        try:
            if not selected.resolve().is_relative_to(base.resolve()):
                return {"status": "blocked", "error": "standalone_current_outside_base", "writeAttempted": False}
            selected_release = current_release(selected)
            if not _is_comparable_release(selected_release):
                return {"status": "blocked", "error": "standalone_current_unverified", "writeAttempted": False}
            if not _is_comparable_release(current) or _release_status(current, selected_release) == "update_available":
                current = selected_release
        except (OSError, ValueError):
            return {"status": "blocked", "error": "standalone_current_unverified", "writeAttempted": False}
    write_attempted = False
    try:
        release = fetch_standalone_latest()
        engine_tag = _channel_engine_tag(release["tag_name"])
        if engine_tag is None:
            raise ValueError("standalone_channel_tag_invalid")
        state = _release_status(current, engine_tag)
        result = {"status": state, "current": current, "latest": engine_tag, "channelTag": release["tag_name"], "writeAttempted": False}
        if check_only or state != "update_available":
            if not check_only:
                maybe_refresh_host_plugins()
            return result
        write_attempted = True
        installed = install_latest_runtime(release)
        incomplete = (installed.get("activation") or {}).get("status") == "blocked"
        return {**result, **installed, "status": "blocked" if incomplete else "updated",
                **({"reason": "post_activation_incomplete"} if incomplete else {}), "writeAttempted": True}
    except (OSError, ValueError, RuntimeError, tarfile.TarError, urllib.error.URLError) as exc:
        unreachable = isinstance(exc, urllib.error.URLError) and not isinstance(exc, urllib.error.HTTPError)
        message = ("Could not reach api.github.com; check the network and retry. " if unreachable else "") + \
            "Standalone update unavailable; the existing runtime was preserved."
        raise UpdateUnavailableError({"status": "check_failed", "error": "standalone_update_unavailable", "current": current, "detail": str(exc)[:300], "writeAttempted": write_attempted}, message) from exc


def maybe_auto_update(root: Path | None = None, *, background: bool = True) -> None:
    """Start a fail-silent runtime auto-update check.

    This function intentionally returns ``None`` for every outcome. It never
    raises, never prints, and by default never performs network or install work
    in the caller process.
    """

    try:
        if _auto_update_disabled():
            return
        runtime_root = root or Path(__file__).resolve().parent.parent
        base = _runtime_base()
        if not _allowed_update_root(runtime_root, base):
            return
        current = current_release(runtime_root)
        if current is not None and not _is_comparable_release(current):
            return
        # ★업데이트할 런타임이 없으면 아무것도 만들지 않는다.
        #
        #   설치본이 없는 호스트(플러그인만 쓰는 경우, 격리 실행)에서도 이 검사가
        #   `~/.agentlas/runtime/` 에 마커를 써서 디렉터리를 만들어 냈다. 업데이트할
        #   대상이 없는데 그 대상의 집을 짓는 셈이고, "격리 실행은 런타임 홈을 만들지
        #   않는다"는 계약이 그 자리에서 깨진다(tests/test_memory_hook.py 의
        #   isolated-home 단언이 이것을 잡고 있었다).
        #
        #   검사 자체가 무의미하지도 않다 — 런타임이 없으면 올릴 것도 없다.
        if not base.is_dir():
            if not _desktop_host_requested() or runtime_root.resolve() != Path(__file__).resolve().parent.parent:
                return
            _prepare_update_base(base)
        lock_path = base / ".update.lock"
        recovered_stale_lock = False
        if _path_present(lock_path):
            if not _remove_stale_lock(lock_path):
                return
            recovered_stale_lock = True
        # Serialize admission only; installation retains its separate lock.
        check_lock = base / ".update-check.lock"
        try:
            check_token = _acquire_lock(check_lock)
        except RuntimeError:
            return
        try:
            marker_path = base / AUTO_UPDATE_MARKER
            marker = _read_json(marker_path)
            failures = marker.get("failure_count", 0)
            retry_delay = METADATA_TTL_SECONDS
            if isinstance(failures, int) and failures > 0:
                retry_delay = UPDATE_RETRY_SECONDS[min(failures - 1, len(UPDATE_RETRY_SECONDS) - 1)]
            if not recovered_stale_lock and _marker_recent(marker.get("last_started_epoch"), retry_delay):
                return
            _write_json(marker_path, {**marker, "last_started_epoch": int(time.time()),
                                      "current": current, "runtime_root": str(runtime_root)})
            if background:
                try:
                    _spawn_auto_update_worker(runtime_root)
                except Exception:
                    _record_auto_update_failure("spawn_failed", base=base)
            else:
                try:
                    if Path(__file__).resolve().parent.parent != runtime_root.resolve():
                        _run_external_auto_update_worker(runtime_root, base)
                    else:
                        _run_auto_update_guarded(runtime_root)
                except Exception:
                    _record_auto_update_failure("worker_failed", base=base)
        finally:
            _release_lock(check_lock, check_token)
    except Exception:
        return


def maybe_print_update_notice(root: Path | None = None) -> None:
    if _auto_update_disabled():
        return
    runtime_root = root or Path(__file__).resolve().parent.parent
    try:
        base = _runtime_base()
        # Keep the pre-existing notice scope: a bundled Desktop engine is not
        # itself the active standalone installation. Never follow current out
        # of the standalone base or compare an inactive generation when an
        # active one exists.
        if not runtime_root.resolve().is_relative_to(base.resolve()):
            return
        active = base / "current"
        if _path_present(active):
            if not active.resolve().is_relative_to(base.resolve()):
                return
            runtime_root = active
        current = current_release(runtime_root)
        marker = _read_json(base / AUTO_UPDATE_MARKER)
        tag = marker.get("noticeTag")
        if (marker.get("markerSchemaVersion") != "agentlas.auto-update.v2"
                or marker.get("noticeSchema") != "agentlas.standalone-notice.v1"
                or marker.get("status") not in {"current", "updated"}
                or not isinstance(tag, str)
                or _channel_engine_tag(tag) is None
                or marker.get("latest") != _channel_engine_tag(tag)
                or not _marker_recent(marker.get("last_checked_epoch"), METADATA_TTL_SECONDS)):
            return
        engine_tag = _channel_engine_tag(tag)
    except Exception:
        return
    if current and _release_status(current, engine_tag) == "update_available":
        print(t("Standalone update available: {tag} (current {current}). Run: hephaestus hep-update", tag=engine_tag, current=current), file=sys.stderr)


def _post_activation_state(target: Path, release_tag: str, model_path: Path) -> dict[str, Any]:
    """Re-read the state that an update claims to have activated."""

    expected = _runtime_version_dir_name(release_tag)
    current_path = _runtime_base() / "current"
    try:
        current_target = current_path.resolve()
    except OSError:
        current_target = current_path
    same_generation = _canonical_path(current_target) == _canonical_path(target)
    if not same_generation and current_path.is_dir() and not _is_link(current_path):
        # Symlink/junction creation can fail even on POSIX. In that case
        # _point_current_at copies the generation; prove contents match before
        # acknowledging activation rather than treating every copy as broken.
        same_generation = _managed_content_matches(current_path, target)
    runtime_current = (
        current_release(current_path) == release_tag
        and current_release(target) == release_tag
        and same_generation
    )
    model_current = model_path.is_dir()
    blockers: list[dict[str, Any]] = []
    if not runtime_current:
        blockers.append({"component": "runtime", "reason": "current_link_or_release_mismatch"})
    if not model_current:
        blockers.append({"component": "model", "reason": "installed_model_missing"})
    return {
        "schemaVersion": "agentlas.post-activation.v1",
        "status": "blocked" if blockers else "pass",
        "release": f"v{expected}",
        "runtimeCurrent": runtime_current,
        "currentLink": str(current_path),
        "currentTarget": str(current_target),
        "modelCurrent": model_current,
        "modelPath": str(model_path),
        "reloadRequired": False,
        "pendingHosts": [],
        "blockers": blockers,
    }


def refresh_host_plugins(runtime_root: Path) -> dict[str, Any]:
    """Have ``runtime_root``'s own code repoint this owner's prepared host plugins at it.

    Runs the target runtime in a child process so the plugin files are written by the
    release they describe, not by the updater that installed it. Never raises.
    """

    env = {**os.environ, "PYTHONPATH": str(runtime_root), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        completed = subprocess.run(
            [sys.executable, "-B", "-m", "agentlas_cloud.host_core", "refresh"],
            cwd=str(runtime_root), env=env, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=120, check=False, **no_console_window(),
        )
        payload = json.loads(completed.stdout or "null")
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {"status": "failed", "reason": "refresh_unavailable"}
    return payload if isinstance(payload, dict) else {"status": "failed", "reason": "refresh_unavailable"}


def maybe_refresh_host_plugins() -> None:
    """Once this runtime is the active one, move the owner's prepared host plugins onto it.

    An update is installed by the previous release's updater, which cannot run this release's
    code; the first command of the new runtime finishes the move. Fail-silent and a no-op when
    nothing is stale.
    """

    try:
        root = Path(__file__).resolve().parent.parent
        if (_runtime_base() / "current").resolve() != root:
            return
        markets = Path.home() / ".agentlas" / "os-host-plugins"
        if not markets.is_dir():
            return
        from . import host_core
        if any(host_core._catalog_generation(market)[1] != str(root) for market in markets.glob("*/*") if market.is_dir()):
            host_core.refresh(root, Path.home().resolve())
    except Exception:
        return


def install_latest_runtime(release: dict[str, Any]) -> dict[str, Any]:
    channel_tag = str(release.get("tag_name") or "").strip()
    tag = _channel_engine_tag(channel_tag)
    if tag is None or not channel_tag.startswith("os-"):
        raise ValueError("standalone_channel_tag_invalid")
    source_commit = str(release.get("standalone_source_commit") or "").strip().lower()
    if not _COMMIT_SHA_RE.fullmatch(source_commit):
        raise ValueError("standalone_tag_commit_missing")
    archive_asset = _verified_runtime_archive_asset(release)
    expected_url = "https://github.com/agentlas-ai/Agentlas-OS/releases/download/" + channel_tag + "/" + archive_asset["name"]
    if archive_asset["url"] != expected_url:
        raise ValueError("standalone_asset_origin_mismatch")
    tarball_url = archive_asset["url"]
    expected_sha256 = archive_asset["sha256"]
    expected_size = archive_asset["size"]

    base = _runtime_base()
    target = base / _runtime_version_dir_name(tag)
    if target.exists() or target.is_symlink():
        raise ValueError("standalone_target_already_exists")
    lock = base / ".update.lock"
    archive_sha256 = ""
    staged_target: Path | None = None
    installed_model_path: Path | None = None
    _prepare_update_base(base)
    lock_token = _acquire_lock(lock)
    try:
        with tempfile.TemporaryDirectory(prefix="hephaestus-update-") as tmp:
            tmp_path = Path(tmp)
            archive = tmp_path / "source.tar.gz"
            _download(tarball_url, archive)
            actual_size = archive.stat().st_size
            if actual_size != expected_size:
                raise ValueError(
                    "release archive size mismatch: "
                    f"expected {expected_size} bytes, got {actual_size} bytes"
                )
            archive_sha256 = _sha256_file(archive)
            if archive_sha256 != expected_sha256:
                raise ValueError(
                    "release archive digest mismatch: "
                    f"expected sha256:{expected_sha256}, got sha256:{archive_sha256}"
                )
            with tarfile.open(archive, "r:gz") as tf:
                _safe_extract(tf, tmp_path)
            source_dirs = [item for item in tmp_path.iterdir() if item.is_dir()]
            if len(source_dirs) != 1:
                raise ValueError("downloaded release must contain exactly one source directory")
            source = source_dirs[0]
            if source.name != "Agentlas-OS-" + tag[1:]:
                raise ValueError("standalone_archive_root_mismatch")
            if _source_release_tag(source) != tag:
                raise ValueError("standalone_engine_version_mismatch")
            try:
                manifest_version = str(json.loads((source / "manifest.json").read_text(encoding="utf-8"))["version"])
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise ValueError("standalone_manifest_invalid") from exc
            if manifest_version != tag[1:]:
                raise ValueError("standalone_manifest_version_mismatch")
            provenance_commit = _release_provenance_commit(source)
            if not provenance_commit:
                raise ValueError("standalone_provenance_missing")
            if provenance_commit != source_commit:
                raise ValueError("standalone_provenance_tag_mismatch")
            source_model = _validate_runtime_layout(source, release_source=True)

            staged_target = _unique_sibling(target, "staged")
            staged_target.mkdir(parents=True)
            for name in RUNTIME_DIRS:
                src = source / name
                shutil.copytree(src, staged_target / name, ignore=PYTHON_CACHE_IGNORE)
            for name in RUNTIME_OPTIONAL_DIRS:
                src = source / name
                if src.is_dir():
                    shutil.copytree(src, staged_target / name, ignore=PYTHON_CACHE_IGNORE)
            for name in RUNTIME_FILES:
                src = source / name
                if src.is_file():
                    shutil.copy2(src, staged_target / name)
            adapter_bundle = staged_target / HOST_ADAPTER_BUNDLE_DIR
            adapter_bundle.mkdir()
            for name in _host_adapter_dirs(source):
                src = source / name
                if src.is_dir():
                    shutil.copytree(src, adapter_bundle / name, ignore=PYTHON_CACHE_IGNORE)
            src = source / "manifest.json"
            if src.is_file():
                shutil.copy2(src, adapter_bundle / "manifest.json")
            (adapter_bundle / "RELEASE").write_text(f"{tag}\n", encoding="utf-8")
            _validate_host_adapter_bundle(adapter_bundle, tag)
            runtime_model = staged_target / "models" / "model2vec" / source_model.name
            runtime_model.parent.mkdir(parents=True)
            shutil.copytree(source_model, runtime_model, ignore=PYTHON_CACHE_IGNORE)
            installed_model_path = target / "models" / "model2vec" / source_model.name
            (staged_target / "RELEASE").write_text(f"{tag}\n", encoding="utf-8")
            write_python_shims(staged_target / "bin", sys.executable)
            # The archive carries bash scripts only; Windows needs a .cmd for
            # each one or the commands disappear from cmd.exe on every update.
            write_windows_command_shims(staged_target / "bin")
            _healthcheck_runtime(staged_target)
            _activate_runtime(staged_target, target)
            applied_epoch = int(time.time())
            staged_target = None
    finally:
        if staged_target is not None and _path_present(staged_target):
            _remove_path(staged_target)
        _release_lock(lock, lock_token)

    # 활성화가 끝나고 잠금을 놓은 뒤에만 옛 세대를 거둔다. 정리는 어떤 이유로든
    # 업데이트 결과를 바꾸지 못한다(항목별 OSError 는 안에서 삼키고, 나머지도 여기서 막는다).
    try:
        _prune_runtime_homes(base)
    except Exception:
        pass
    host_plugins = refresh_host_plugins(target)

    model_path = installed_model_path or target / RUNTIME_MODEL2VEC_PATH
    activation = _post_activation_state(target, tag, model_path)
    return {
        "runtime_root": str(target),
        "current_link": str(base / "current"),
        "updated_to": tag,
        "last_applied_tag": tag,
        "last_applied_epoch": applied_epoch,
        "appliedReceiptVersion": "agentlas.runtime-applied.v1",
        "archive_digest": f"sha256:{archive_sha256}",
        "digest_verified": True,
        "archive_asset": archive_asset["name"],
        "model_root": str(model_path),
        "model_verified": bool(activation["modelCurrent"]),
        "host_plugin_refresh": host_plugins,
        "activation": activation,
        "reloadRequired": False,
        "pendingHosts": [],
    }


def _managed_content_matches(left: Path, right: Path) -> bool:
    """Only replace an installed adapter if it still matches its old bundle."""
    try:
        if left.is_symlink() or right.is_symlink():
            return False
        if left.is_file() and right.is_file():
            return left.read_bytes() == right.read_bytes()
        if not left.is_dir() or not right.is_dir():
            return False
        left_paths = {p.relative_to(left) for p in left.rglob("*") if "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"}}
        right_paths = {p.relative_to(right) for p in right.rglob("*") if "__pycache__" not in p.parts and p.suffix not in {".pyc", ".pyo"}}
        if left_paths != right_paths:
            return False
        for relative in left_paths:
            a, b = left / relative, right / relative
            if a.is_symlink() or b.is_symlink() or a.is_dir() != b.is_dir():
                return False
            if a.is_file() and (not b.is_file() or a.read_bytes() != b.read_bytes()):
                return False
        return True
    except OSError:
        return False


def _selected_python_resources(executable: Path) -> Path | None:
    parts = executable.parts
    for index, part in enumerate(parts):
        if (
            part.endswith(".app")
            and index + 2 < len(parts)
            and parts[index + 1] == "Contents"
            and parts[index + 2] == "Resources"
        ):
            return Path(*parts[: index + 3])
    for index, part in enumerate(parts):
        if part.lower() == "resources":
            return Path(*parts[: index + 1])
    return None


def _validated_python_executable(executable: str) -> tuple[str, Path | None]:
    if any(character in executable for character in ("\r", "\n", "\x00")):
        raise ValueError("Python executable path is not representable safely")

    # Package-contract tests and POSIX release builders intentionally generate
    # Windows launchers without executing the referenced interpreter. Permit
    # only a canonical drive-rooted .exe path in that non-native case. Native
    # hosts still require the executable to resolve to a real regular file.
    windows_path = PureWindowsPath(executable)
    if os.name != "nt" and windows_path.is_absolute():
        if not re.fullmatch(r"[A-Za-z]:", windows_path.drive):
            raise ValueError("Non-native Windows Python executable must be drive-rooted")
        if windows_path.suffix.lower() != ".exe":
            raise ValueError("Non-native Windows Python executable must name an .exe")
        if any(character in executable for character in ('"', "%")):
            raise ValueError("Windows Python executable path is not representable safely")
        reserved = {
            "CON",
            "PRN",
            "AUX",
            "NUL",
            *(f"COM{index}" for index in range(1, 10)),
            *(f"LPT{index}" for index in range(1, 10)),
        }
        for part in windows_path.parts[1:]:
            if (
                not part
                or part in (".", "..")
                or part.endswith((" ", "."))
                or any(ord(character) < 32 or character in '<>:"|?*' for character in part)
                or part.split(".", 1)[0].upper() in reserved
            ):
                raise ValueError("Non-native Windows Python executable path is invalid")
        return executable, None

    if os.name == "nt" and any(character in executable for character in ('"', "%")):
        raise ValueError("Windows Python executable path is not representable safely")
    selected = Path(executable).expanduser().resolve(strict=True)
    if not selected.is_file():
        raise ValueError("Python executable is not a regular file")
    return str(selected), selected


def _safe_python_cache_prefix(executable: str, home: Path | None = None) -> Path:
    _, selected = _validated_python_executable(executable)
    user_home = (home or Path.home()).expanduser()
    if not user_home.is_absolute():
        raise ValueError("Python cache home must be absolute")
    resolved_home = user_home.resolve(strict=True)
    if not resolved_home.is_dir():
        raise ValueError("Python cache home is not a directory")
    if os.name == "nt":
        prefix = resolved_home / "AppData" / "Local" / "Agentlas" / "PythonCache"
    elif sys.platform == "darwin":
        prefix = resolved_home / "Library" / "Caches" / "Agentlas" / "python"
    else:
        prefix = resolved_home / ".cache" / "agentlas" / "python"
    resolved_prefix = prefix.resolve(strict=False)
    resources = _selected_python_resources(selected) if selected is not None else None
    if resources is not None and (
        resolved_prefix == resources or resources in resolved_prefix.parents
    ):
        raise ValueError("Python cache directory resolves inside selected runtime resources")
    text = str(resolved_prefix)
    if any(character in text for character in ("\r", "\n", "\x00")):
        raise ValueError("Python cache directory is not representable safely")
    if os.name == "nt" and any(character in text for character in ('"', "%")):
        raise ValueError("Python cache directory is not representable safely on Windows")
    return resolved_prefix


def _is_shipped_interpreter(executable: str) -> bool:
    """Whether this interpreter travels with Agentlas rather than with the user.

    Only these may ignore user site-packages — see the comment in
    ``write_python_shims``.
    """
    try:
        resolved = str(Path(executable).resolve(strict=False))
    except (OSError, ValueError):
        return False
    markers = (
        f"{os.sep}python-runtime{os.sep}",
        f"{os.sep}.agentlas{os.sep}runtime{os.sep}",
        f"{os.sep}Agentlas.app{os.sep}",
    )
    return any(marker in resolved for marker in markers)


_CMD_PATH_BASES = ("USERPROFILE", "LOCALAPPDATA", "APPDATA")


def windows_cmd_path(absolute: str, env: Mapping[str, str] | None = None) -> tuple[str, bool]:
    """(text to write inside a .cmd file, whether the file must switch cmd.exe to UTF-8).

    cmd.exe reads a batch file in the console's OEM code page (949 on Korean Windows), not
    UTF-8. An absolute path written as UTF-8 for a user named 홍길동 reads back as mojibake and
    the shim fails with "The system cannot find the path specified" every time. A path under
    %USERPROFILE% / %LOCALAPPDATA% / %APPDATA% is written relative to that variable (ASCII;
    cmd.exe expands it to the real Unicode path at run time). Anything else that is still not
    ASCII is written as-is and the caller puts `chcp 65001 >nul` first. Same rule as Agentlas
    Desktop's windowsCmdPath (electron/runtime/install-cli.ts). ASCII paths are unchanged.
    """
    def ascii(value: str) -> bool:
        return all(" " <= character <= "~" for character in value)

    if ascii(absolute):
        return absolute.replace("%", "%%"), False
    variables = os.environ if env is None else env
    for name in _CMD_PATH_BASES:
        base = str(variables.get(name) or "").rstrip("\\/")
        if not base:
            continue
        head, rest = absolute[: len(base)], absolute[len(base):]
        if head.lower() != base.lower() or rest[:1] not in ("\\", "/"):
            continue
        relative = rest.lstrip("\\/")
        if relative and ascii(relative) and ".." not in relative.replace("/", "\\").split("\\"):
            return f"%{name}%\\" + relative.replace("/", "\\").replace("%", "%%"), False
    return absolute.replace("%", "%%"), True


def _cmd_utf8_prologue(needs_utf8: bool) -> str:
    return "chcp 65001 >nul\r\n" if needs_utf8 else ""


def write_python_shims(bin_dir: Path, executable: str) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    shell_shim = bin_dir / "python3"
    cmd_shim = bin_dir / "python3.cmd"
    cmd_runner = bin_dir / "hephaestus.cmd"
    env_cmd = bin_dir / "hephaestus-env.cmd"
    executable_text, _ = _validated_python_executable(executable)
    cache_prefix = _safe_python_cache_prefix(executable)
    shell_executable = shlex.quote(executable_text)
    shell_cache_prefix = shlex.quote(str(cache_prefix))
    cmd_executable, executable_utf8 = windows_cmd_path(executable_text)
    cache_utf8 = False
    if os.name == "nt":
        cmd_cache_path, cache_utf8 = windows_cmd_path(str(cache_prefix))
        cmd_cache = f'set "PYTHONPYCACHEPREFIX={cmd_cache_path}"\r\n'
    else:
        cmd_cache = (
            'if defined LOCALAPPDATA (set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\\Agentlas\\PythonCache") '
            'else (set "PYTHONPYCACHEPREFIX=%TEMP%\\Agentlas-PythonCache")\r\n'
        )
    # The bash shim keeps LF and stays on write_text; only .cmd files need the
    # CRLF-preserving writer.
    # A shipped interpreter brings its own libraries and must not read the
    # user's. Measured 2026-08-17: the bundled 3.12 runtime loaded
    # ~/.local/lib/python3.12/site-packages ahead of its own, found an x86_64
    # `rpds` left there by some earlier install, and `import jsonschema` died on
    # an architecture mismatch — so every package build reported "schema
    # validation unavailable" blockers no user could act on.
    #
    # This applies ONLY to an interpreter we ship. A system Python resolved from
    # PATH belongs to the user, and its jsonschema most likely lives in exactly
    # the directory this would hide.
    isolate_user_site = "PYTHONNOUSERSITE=1" if _is_shipped_interpreter(executable_text) else ""
    shell_shim.write_text(
        '#!/usr/bin/env bash\n'
        'export PYTHONDONTWRITEBYTECODE=1\n'
        f"export PYTHONPYCACHEPREFIX={shell_cache_prefix}\n"
        + (f"export {isolate_user_site}\n" if isolate_user_site else "")
        + f'exec {shell_executable} "$@"\n',
        encoding="utf-8",
    )
    shell_shim.chmod(0o755)
    _write_cmd_text(
        cmd_shim,
        '@echo off\r\n'
        f"{_cmd_utf8_prologue(executable_utf8 or cache_utf8)}"
        'setlocal\r\n'
        'set "PYTHONDONTWRITEBYTECODE=1"\r\n'
        f"{cmd_cache}"
        f'"{cmd_executable}" %*\r\n'
        'exit /b %ERRORLEVEL%\r\n',
    )
    _write_cmd_runner(cmd_runner, cache_prefix)
    _write_cmd_text(
        env_cmd,
        '@echo off\r\n'
        f"{_cmd_utf8_prologue(cache_utf8)}"
        'set "PYTHONUTF8=1"\r\n'
        'set "PYTHONIOENCODING=utf-8"\r\n'
        'set "PYTHONDONTWRITEBYTECODE=1"\r\n'
        f"{cmd_cache}"
        'if defined PYTHONPATH goto agentlas_pythonpath_join\r\n'
        'set "PYTHONPATH=%~dp0.."\r\n'
        'goto agentlas_pythonpath_done\r\n'
        ':agentlas_pythonpath_join\r\n'
        'set "PYTHONPATH=%~dp0..;%PYTHONPATH%"\r\n'
        ':agentlas_pythonpath_done\r\n',
    )


def _write_cmd_text(path: Path, text: str) -> None:
    """Write a .cmd file with its CRLF line endings intact.

    Path.write_text() opens with newline=None, which re-translates every "\n" to
    os.linesep — on Windows that turns the "\r\n" these files require into
    "\r\r\n". Its `newline=` parameter only exists from Python 3.10 and the
    launchers accept 3.9, so open() is used explicitly instead of passing it.
    """

    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)


def write_windows_command_shims(bin_dir: Path) -> list[str]:
    """Give every bash command in the runtime a `.cmd` sibling on Windows.

    This exists in BOTH install paths on purpose. scripts/install-all-runtimes.sh
    writes these wrappers, and then this module — the updater — replaces the whole
    runtime directory from the release archive. Measured: an auto-update triggered
    during a fresh install removed all 17 wrappers the installer had just written,
    because only python3/hephaestus shims were rewritten here. On Windows that
    silently takes every command back out of cmd.exe and PowerShell.

    cmd.exe cannot execute a shebang script, so each wrapper hands the script to
    bash by absolute path (bash.exe is usually not on the PATH cmd.exe sees).
    Returns the wrapper names written; empty off Windows or when bash is absent.
    """
    if os.name != "nt":
        return []
    bash = shutil.which("bash") or shutil.which("bash.exe")
    if not bash:
        return []
    # A path cmd.exe cannot execute is worse than a bare name: MSYS answers with
    # its own virtual mount path (/usr/bin/bash), which resolves nowhere outside
    # MSYS. Fall back to letting cmd.exe resolve `bash` from PATH.
    if not re.match(r"^[A-Za-z]:[\\/]", bash):
        bash = "bash"
    # A per-user Git install lives under %LOCALAPPDATA%\Programs\Git — a Korean user name would
    # put a non-ASCII absolute path into every wrapper (see windows_cmd_path).
    bash, bash_utf8 = windows_cmd_path(bash)
    # python3/hephaestus own native .cmd entrypoints from write_python_shims, and
    # agentlas-python-cache-boundary is a sourced library, not a command.
    skip = {"python3", "hephaestus", "Hephaestus", "agentlas-python-cache-boundary"}
    written: list[str] = []
    for script in sorted(bin_dir.iterdir()):
        if not script.is_file() or script.suffix == ".cmd" or script.name in skip:
            continue
        try:
            first_line = script.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
        except OSError:
            continue
        if not first_line.startswith("#!") or "sh" not in first_line:
            continue
        target = bin_dir / f"{script.name}.cmd"
        # %~dp0, not the absolute script path: bin_dir is the staged directory,
        # which _activate_runtime renames right after, so an absolute path here
        # points every wrapper at a directory that no longer exists.
        _write_cmd_text(
        target,
            "@echo off\r\n"
            f"{_cmd_utf8_prologue(bash_utf8)}"
            "setlocal\r\n"
            f'"{bash}" "%~dp0{script.name}" %*\r\n'
            "exit /b %ERRORLEVEL%\r\n",
        )
        written.append(target.name)
    return written


def _write_cmd_runner(path: Path, cache_prefix: Path | None = None) -> None:
    from .safe_launch import BOOTSTRAP
    cache_utf8 = False
    if cache_prefix is not None and os.name == "nt":
        cmd_cache_path, cache_utf8 = windows_cmd_path(str(cache_prefix))
        cmd_cache = f'set "PYTHONPYCACHEPREFIX={cmd_cache_path}"\r\n'
    else:
        cmd_cache = (
            'if defined LOCALAPPDATA (set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\\Agentlas\\PythonCache") '
            'else (set "PYTHONPYCACHEPREFIX=%TEMP%\\Agentlas-PythonCache")\r\n'
        )
    _write_cmd_text(
        path,
        '@echo off\r\n'
        f"{_cmd_utf8_prologue(cache_utf8)}"
        'setlocal\r\n'
        'set "PYTHONUTF8=1"\r\n'
        'set "PYTHONIOENCODING=utf-8"\r\n'
        'set "PYTHONDONTWRITEBYTECODE=1"\r\n'
        f"{cmd_cache}"
        'if defined PYTHONPATH goto agentlas_pythonpath_join\r\n'
        'set "PYTHONPATH=%~dp0.."\r\n'
        'goto agentlas_pythonpath_done\r\n'
        ':agentlas_pythonpath_join\r\n'
        'set "PYTHONPATH=%~dp0..;%PYTHONPATH%"\r\n'
        ':agentlas_pythonpath_done\r\n'
        f'set "AGENTLAS_SAFE_RUNPY={BOOTSTRAP}"\r\n'
        'if defined HEPHAESTUS_PYTHON goto use_env_python\r\n'
        'if exist "%~dp0python3.cmd" goto use_python3_shim\r\n'
        'where py >nul 2>nul\r\n'
        'if not errorlevel 1 goto use_py_launcher\r\n'
        'where python >nul 2>nul\r\n'
        'if not errorlevel 1 goto use_path_python\r\n'
        'echo hephaestus: Python 3.9+ not found. Install Python from python.org and rerun hephaestus doctor. 1>&2\r\n'
        'exit /b 127\r\n'
        '\r\n'
        ':use_env_python\r\n'
        '"%HEPHAESTUS_PYTHON%" -c "%AGENTLAS_SAFE_RUNPY%" "%~dp0.." agentlas_cloud %*\r\n'
        'exit /b %ERRORLEVEL%\r\n'
        '\r\n'
        ':use_python3_shim\r\n'
        'call "%~dp0python3.cmd" -c "%AGENTLAS_SAFE_RUNPY%" "%~dp0.." agentlas_cloud %*\r\n'
        'exit /b %ERRORLEVEL%\r\n'
        '\r\n'
        ':use_py_launcher\r\n'
        'py -3 -c "%AGENTLAS_SAFE_RUNPY%" "%~dp0.." agentlas_cloud %*\r\n'
        'exit /b %ERRORLEVEL%\r\n'
        '\r\n'
        ':use_path_python\r\n'
        'python -c "%AGENTLAS_SAFE_RUNPY%" "%~dp0.." agentlas_cloud %*\r\n'
        'exit /b %ERRORLEVEL%\r\n',
    )


_SEMVER_RE = re.compile(
    r"^[vV]?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)


def _parse_semver(value: Any) -> tuple[str, str, str, tuple[str, ...]] | None:
    if not isinstance(value, str):
        return None
    match = _SEMVER_RE.fullmatch(value.strip())
    if not match:
        return None
    prerelease = tuple(match.group(4).split(".")) if match.group(4) else ()
    if any(item.isascii() and item.isdigit() and len(item) > 1 and item.startswith("0") for item in prerelease):
        return None
    return match.group(1), match.group(2), match.group(3), prerelease


def _compare_numeric_identifier(left: str, right: str) -> int:
    if len(left) != len(right):
        return -1 if len(left) < len(right) else 1
    if left == right:
        return 0
    return -1 if left < right else 1


def _compare_semver(left: Any, right: Any) -> int | None:
    """Return SemVer 2.0.0 precedence; build metadata does not affect it."""

    parsed_left = _parse_semver(left)
    parsed_right = _parse_semver(right)
    if parsed_left is None or parsed_right is None:
        return None
    for left_core, right_core in zip(parsed_left[:3], parsed_right[:3]):
        compared = _compare_numeric_identifier(left_core, right_core)
        if compared:
            return compared
    left_pre = parsed_left[3]
    right_pre = parsed_right[3]
    if not left_pre and not right_pre:
        return 0
    if not left_pre:
        return 1
    if not right_pre:
        return -1
    for index in range(max(len(left_pre), len(right_pre))):
        if index >= len(left_pre):
            return -1
        if index >= len(right_pre):
            return 1
        left_item = left_pre[index]
        right_item = right_pre[index]
        if left_item == right_item:
            continue
        left_numeric = left_item.isascii() and left_item.isdigit()
        right_numeric = right_item.isascii() and right_item.isdigit()
        if left_numeric and right_numeric:
            return _compare_numeric_identifier(left_item, right_item)
        if left_numeric != right_numeric:
            return -1 if left_numeric else 1
        return -1 if left_item < right_item else 1
    return 0


def _release_status(current: str | None, latest: Any) -> str:
    if not latest:
        return "unknown"
    if not current:
        return "missing_release_marker"
    comparison = _compare_semver(str(latest), current)
    if comparison is None:
        return "unknown"
    if comparison > 0:
        return "update_available"
    return "current"


def _is_comparable_release(value: str | None) -> bool:
    return _parse_semver(value) is not None




def _runtime_base() -> Path:
    home = Path.home().resolve()
    state = home / ".agentlas"
    override = os.environ.get("HEPHAESTUS_RUNTIME_BASE")
    if override and not Path(override).is_absolute():
        raise ValueError("standalone_runtime_base_not_absolute")
    custom = Path(override) if override else None
    if state.is_symlink() or (custom is not None and custom.is_symlink()):
        raise ValueError("standalone_runtime_base_unsafe")
    if custom is not None and custom.resolve() == (state / "os-runtime").resolve():
        custom = None
    parent = custom.resolve() if custom is not None else state
    base = parent / "os-runtime"
    if base.is_symlink():
        raise ValueError("standalone_runtime_base_unsafe")
    if base.exists():
        marker = base / ".agentlas-os-namespace-v1"
        if marker.is_symlink() or not marker.is_file() or marker.read_bytes() != b"agentlas-os-namespace-v1\n":
            raise ValueError("standalone_namespace_ownership_unverified")
        current = base / "current"
        if current.exists() or current.is_symlink():
            if (not current.is_dir() or not _is_generation_dir(current.resolve(), base.resolve())
                    or not _is_comparable_release(current_release(current))):
                raise ValueError("standalone_namespace_current_unsafe")
    return base




def _active_runtime_for_cached_updater() -> Path | None:
    """A host plugin's cached CLI must update its installed runtime, not itself."""
    module = Path(__file__).resolve()
    home = Path.home().resolve()
    for _, _, cache in _plugin_cache_roots(home):
        try:
            relative = module.relative_to(cache.resolve())
        except ValueError:
            continue
        if len(relative.parts) == 3 and relative.parts[1:] == ("agentlas_cloud", "update.py"):
            break
    else:
        return None
    base = _runtime_base()
    current = base / "current"
    if _path_present(current):
        if not _allowed_update_root(current, base) or not _is_comparable_release(current_release(current)):
            raise ValueError("standalone_current_unverified")
        return current.resolve()
    return None


def _run_update_in_active_runtime(runtime_root: Path, check_only: bool) -> dict[str, Any]:
    base = _runtime_base()
    env = os.environ.copy()
    code = (
        "import json,sys\n"
        "sys.path.insert(0,sys.argv[1])\n"
        "from agentlas_cloud.update import run_update,UpdateUnavailableError\n"
        "try:\n result=run_update(check_only=sys.argv[2]=='1')\n"
        "except UpdateUnavailableError as exc:\n print(json.dumps({'errorPayload':exc.payload})); raise SystemExit(3)\n"
        "print(json.dumps({'result':result},ensure_ascii=False))\n"
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-c", code, str(runtime_root), "1" if check_only else "0"],
            cwd=str(base), env=env, stdin=subprocess.DEVNULL, capture_output=True,
            text=True, timeout=1800, check=False, **no_console_window(),
        )
        payload = json.loads(completed.stdout)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise UpdateUnavailableError({"status": "check_failed", "error": "runtime_worker_failed", "writeAttempted": not check_only},
                                     "Runtime update result unavailable; inspect runtime status.") from exc
    if completed.returncode == 3 and isinstance(payload, dict) and isinstance(payload.get("errorPayload"), dict):
        raise UpdateUnavailableError(payload["errorPayload"], "Runtime update unavailable; inspect runtime status.")
    if completed.returncode != 0 or not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
        raise UpdateUnavailableError({"status": "check_failed", "error": "runtime_worker_failed", "writeAttempted": not check_only},
                                     "Runtime update unavailable; inspect runtime status before retrying.")
    return payload["result"]


def _prepare_update_base(base: Path) -> None:
    override = os.environ.get("HEPHAESTUS_RUNTIME_BASE")
    default_base = Path.home().resolve() / ".agentlas" / "os-runtime"
    use_default = not override or Path(override).expanduser().resolve() == default_base.resolve()
    if not use_default:
        parent = Path(override).expanduser()
        if not parent.is_dir() or parent.is_symlink():
            raise ValueError("standalone_custom_base_unavailable")
    created = False
    try:
        base.mkdir(parents=use_default)
        created = True
    except FileExistsError:
        pass
    marker = base / ".agentlas-os-namespace-v1"
    if created:
        with marker.open("x", encoding="utf-8") as handle:
            handle.write("agentlas-os-namespace-v1\n")
    if (marker.is_symlink() or not marker.is_file()
            or marker.read_bytes() != b"agentlas-os-namespace-v1\n"
            or _runtime_base() != base):
        raise ValueError("standalone_namespace_ownership_unverified")




def _auto_update_disabled() -> bool:
    from .feature_preferences import feature_enabled
    return not feature_enabled("auto-update")


def _marker_recent(epoch: Any, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> bool:
    return isinstance(epoch, (int, float)) and 0 <= time.time() - float(epoch) < ttl_seconds


def _run_auto_update_once(root: Path | None = None) -> dict[str, Any]:
    if _auto_update_disabled():
        return {"status": "skipped", "reason": "feature_disabled", "writeAttempted": False}
    try:
        return run_update(check_only=False, root=root)
    except UpdateUnavailableError as exc:
        return exc.payload


def _record_auto_update_failure(code: str, *, base: Path | None = None) -> None:
    # Never persist exception text: it can contain URLs, paths or credentials.
    base = base or _runtime_base()
    marker_path = base / AUTO_UPDATE_MARKER
    marker = _read_json(marker_path)
    marker.pop("updated_to", None)
    try:
        marker["current"] = current_release(base / "current")
    except (OSError, ValueError):
        marker["current"] = None
    previous = marker.get("failure_count", 0)
    count = min(previous + 1, len(UPDATE_RETRY_SECONDS)) if isinstance(previous, int) and previous >= 0 else 1
    _write_json(marker_path, {**marker, "status": "failed", "errorCode": code,
                              "failure_count": count, "last_failed_epoch": int(time.time())})


def _run_auto_update_guarded(runtime_root: Path) -> None:
    try:
        # The preference may have changed while this detached worker started.
        if _auto_update_disabled():
            return
        result = _run_auto_update_once(runtime_root)
        previous = _read_json(_runtime_base() / AUTO_UPDATE_MARKER)
        _persist_update_marker(previous, result, runtime_root)
        if result.get("status") in {"check_failed", "blocked", "failed"}:
            _record_auto_update_failure("update_failed")
    except (urllib.error.URLError, TimeoutError):
        _record_auto_update_failure("network_unavailable")
    except Exception:
        _record_auto_update_failure("update_failed")


def _auto_update_worker_settings(runtime_root: Path) -> tuple[dict[str, str], Path]:
    env = os.environ.copy()
    env["HEPHAESTUS_AUTO_UPDATE_WORKER"] = "1"
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = str(runtime_root) + (os.pathsep + existing_pythonpath if existing_pythonpath else "")
    worker_cwd = _runtime_base()
    return env, worker_cwd


def _spawn_auto_update_worker(runtime_root: Path) -> None:
    env, worker_cwd = _auto_update_worker_settings(runtime_root)
    # The worker is what replaces `current`, so its cwd must not be inside a
    # generation: Windows refuses to rename a directory that is any process's
    # cwd (current is a plain copy there without symlink privilege), and the
    # worker would block its own activation. PYTHONPATH still finds the code.
    try:
        worker_cwd.mkdir(parents=True, exist_ok=True)
    except OSError:
        worker_cwd = Path.home()
    with open(os.devnull, "rb") as stdin, open(os.devnull, "wb") as stdout, open(os.devnull, "wb") as stderr:
        subprocess.Popen(
            [sys.executable, "-m", "agentlas_cloud.update", "--auto-update-worker", str(runtime_root)],
            cwd=str(worker_cwd),
            env=env,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            close_fds=True,
            start_new_session=True,
            **no_console_window(),
        )


def _run_external_auto_update_worker(runtime_root: Path, base: Path) -> None:
    """Run a foreign-cache request with the active runtime's own updater."""
    env, worker_cwd = _auto_update_worker_settings(runtime_root)
    if worker_cwd != base:
        raise ValueError("runtime_worker_namespace_mismatch")
    completed = subprocess.run(
        [sys.executable, "-m", "agentlas_cloud.update", "--auto-update-worker", str(runtime_root)],
        cwd=str(worker_cwd), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=1800,
        check=False, **no_console_window(),
    )
    if completed.returncode:
        raise RuntimeError("runtime_worker_failed")


def _plugin_cache_roots(home: Path) -> list[tuple[str, Path, Path]]:
    """Return the host plugin-cache roots owned by the Agentlas updater.

    The source-relative path is kept beside the destination so one update pass
    can refresh Claude and Codex from their matching plugin payload without
    guessing which host a cache directory belongs to.
    """

    codex_home = Path(os.environ.get("CODEX_HOME") or home / ".codex")
    return [
        (
            "claude",
            Path("claude") / "plugins" / "agentlas-core-engine-meta-agent",
            home / ".claude" / "plugins" / "cache" / "agentlas-core-engine" / "hephaestus",
        ),
        (
            "codex",
            Path("codex") / "plugins" / "agentlas-core-engine-meta-agent",
            codex_home / "plugins" / "cache" / "agentlas-core-engine" / "hephaestus",
        ),
    ]


def _canonical_path(path: Path) -> Path:
    try:
        return path.expanduser().resolve()
    except OSError:
        return Path(os.path.abspath(os.path.expanduser(str(path))))


def _source_release_tag(source: Path) -> str | None:
    marker = source / "RELEASE"
    if marker.is_file():
        value = marker.read_text(encoding="utf-8").strip()
        if value:
            return value
    manifest = source / "manifest.json"
    try:
        version = json.loads(manifest.read_text(encoding="utf-8")).get("version")
    except (FileNotFoundError, ValueError, OSError, AttributeError):
        return None
    if not version:
        return None
    value = str(version).strip()
    return value if value.startswith("v") else f"v{value}"


def _release_provenance_commit(source: Path) -> str | None:
    """Return the commit substituted by ``git archive`` for this runtime."""

    try:
        payload = json.loads(
            (source / RELEASE_PROVENANCE_FILE).read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return None
    commit = str(payload.get("commit") or "").strip().lower() if isinstance(payload, dict) else ""
    return commit if _COMMIT_SHA_RE.fullmatch(commit) else None


def _runtime_version_dir_name(tag: str) -> str:
    version = tag.lstrip("vV")
    alphanumeric = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    allowed = f"{alphanumeric}._+-"
    if (
        not version
        or version in {".", ".."}
        or version[0] not in alphanumeric
        or any(ch not in allowed for ch in version)
        or Path(version).name != version
    ):
        raise ValueError(f"unsafe release tag: {tag}")
    return version


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalize_sha256(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text.startswith("sha256:"):
        text = text.removeprefix("sha256:")
    if len(text) != 64 or any(ch not in "0123456789abcdef" for ch in text):
        raise ValueError("release archive digest must be a SHA-256 value")
    return text


def _verified_runtime_archive_asset(release: dict[str, Any]) -> dict[str, Any]:
    """Select the tag-specific GitHub release asset and require its API digest.

    GitHub-generated ``tarball_url`` archives are mutable delivery responses and
    carry no publisher-visible digest in the releases API. Runtime updates must
    therefore use the explicitly uploaded ``hephaestus-runtime-vX.Y.Z.tar.gz``
    asset whose exact size and SHA-256 are part of the release metadata. Missing
    metadata fails closed before any network request.
    """

    tag = str(release.get("tag_name") or "").strip()
    if not tag:
        raise ValueError("release tag_name is required")
    engine_tag = _channel_engine_tag(tag)
    if engine_tag is None:
        raise ValueError("standalone_channel_tag_invalid")
    expected_name = (f"agentlas-os-runtime-{engine_tag}.tar.gz" if tag.startswith("os-")
                     else f"hephaestus-runtime-{engine_tag}.tar.gz")
    assets = release.get("assets")
    if not isinstance(assets, list):
        raise ValueError(f"release is missing verified runtime asset: {expected_name}")
    for asset in assets:
        if not isinstance(asset, dict) or str(asset.get("name") or "") != expected_name:
            continue
        url = str(asset.get("browser_download_url") or "").strip()
        if not url.startswith("https://github.com/"):
            raise ValueError("release runtime asset must use a GitHub HTTPS download URL")
        digest = asset.get("digest")
        if not digest:
            raise ValueError(f"release runtime asset is missing SHA-256 metadata: {expected_name}")
        size = asset.get("size")
        if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
            raise ValueError(f"release runtime asset has invalid size metadata: {expected_name}")
        if size > MAX_RUNTIME_ARCHIVE_BYTES:
            raise ValueError(
                f"release runtime asset exceeds {MAX_RUNTIME_ARCHIVE_BYTES} bytes: {expected_name}"
            )
        return {
            "name": expected_name,
            "url": url,
            "sha256": _normalize_sha256(digest),
            "size": size,
        }
    raise ValueError(f"release is missing verified runtime asset: {expected_name}")


def _model_path(runtime_root: Path, *, release_source: bool) -> Path | None:
    base = runtime_root / ("assets" if release_source else "models") / "model2vec"
    for name in MODEL2VEC_ASSET_NAMES:
        candidate = base / name
        if candidate.is_dir():
            return candidate
    return None


def _validate_host_adapter_bundle(bundle_root: Path, release_tag: str) -> None:
    expected = release_tag.lstrip("vV")
    manifests = (
        bundle_root
        / "codex"
        / "plugins"
        / "agentlas-core-engine-meta-agent"
        / ".codex-plugin"
        / "plugin.json",
        bundle_root
        / "claude"
        / "plugins"
        / "agentlas-core-engine-meta-agent"
        / ".claude-plugin"
        / "plugin.json",
    )
    missing: list[str] = []
    mismatched: list[str] = []
    for manifest in manifests:
        if not manifest.is_file():
            missing.append(str(manifest.relative_to(bundle_root)))
            continue
        try:
            payload = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValueError(f"host adapter manifest is invalid: {manifest}") from exc
        actual = str(payload.get("version") or "").strip().lstrip("vV")
        if actual != expected:
            mismatched.append(f"{manifest.relative_to(bundle_root)}={actual or 'missing'}")
    if missing or mismatched:
        details = ", ".join([*(f"missing:{item}" for item in missing), *(f"version:{item}" for item in mismatched)])
        raise ValueError(f"host adapter bundle does not match {release_tag}: {details}")


def _validate_runtime_layout(runtime_root: Path, *, release_source: bool = False) -> Path:
    missing: list[str] = []
    for name in RUNTIME_DIRS:
        if not (runtime_root / name).is_dir():
            missing.append(f"{name}/")
    for relative in (
        Path("bin") / "hephaestus",
        Path("agentlas_cloud") / "__init__.py",
        Path("agentlas_cloud") / "__main__.py",
        Path("agentlas_cloud") / "cli.py",
        Path("agentlas_cloud") / "update.py",
        Path("career_graph") / "__init__.py",
        Path("career_graph") / "runtime.py",
        Path("ontology") / "__init__.py",
        Path("ontology") / "model_assets.py",
        Path("templates") / "agentlas.json.tpl",
        Path("contracts") / "builder-interview-research-gate.md",
    ):
        if not (runtime_root / relative).is_file():
            missing.append(str(relative))
    if not release_source:
        adapter_bundle = runtime_root / HOST_ADAPTER_BUNDLE_DIR
        if adapter_bundle.is_dir():
            release = current_release(runtime_root)
            if release:
                _validate_host_adapter_bundle(adapter_bundle, release)
    for relative in (
        Path("agentlas_cloud") / "feature_preferences.py",
        Path("package-contract.json"),
        Path("schemas") / "package-contract.schema.json",
        Path("schemas") / "workforce-work-order.schema.json",
        Path("schemas") / "workforce-selection.schema.json",
    ):
        if not (runtime_root / relative).is_file():
            missing.append(str(relative))
    if _release_provenance_commit(runtime_root) is None:
        raise ValueError(
            "release runtime provenance is missing or invalid: "
            f"{RELEASE_PROVENANCE_FILE} must contain the exact 40-hex release commit"
        )
    model_path = _model_path(runtime_root, release_source=release_source)
    if model_path is None:
        layout = "assets" if release_source else "models"
        missing.append(f"{layout}/model2vec/<verified-asset>/")
    if missing:
        raise ValueError(f"release runtime layout is incomplete: {', '.join(missing)}")

    from ontology.model_assets import ModelAssetError, verify_model_asset

    try:
        verify_model_asset(model_path)
    except (ModelAssetError, OSError, ValueError) as exc:
        layout = "release" if release_source else "installed runtime"
        raise ValueError(f"{layout} Model2Vec asset failed verification: {model_path}") from exc
    return model_path


def _healthcheck_runtime(runtime_root: Path) -> None:
    """Import the runnable surfaces from exactly the candidate runtime."""

    model_path = _validate_runtime_layout(runtime_root)
    try:
        resolved_root = runtime_root.resolve(strict=True)
    except OSError as exc:
        raise RuntimeError(f"runtime healthcheck could not resolve {runtime_root}") from exc

    env = os.environ.copy()
    env.pop("PYTHONHOME", None)
    env["PYTHONPATH"] = str(resolved_root)
    env["PYTHONNOUSERSITE"] = "1"
    env["HEPHAESTUS_HEALTHCHECK_ROOT"] = str(resolved_root)
    env["HEPHAESTUS_HEALTHCHECK_MODEL"] = str(model_path.resolve(strict=True))
    check = (
        "import os\n"
        "from pathlib import Path\n"
        "import agentlas_cloud\n"
        "import agentlas_cloud.cli\n"
        "import agentlas_cloud.update\n"
        "import career_graph\n"
        "import ontology\n"
        "from ontology.model_assets import verify_model_asset\n"
        "root = Path(os.environ['HEPHAESTUS_HEALTHCHECK_ROOT']).resolve()\n"
        "modules = (agentlas_cloud, agentlas_cloud.cli, agentlas_cloud.update, career_graph, ontology)\n"
        "bad = [m.__name__ for m in modules if root not in Path(m.__file__).resolve().parents]\n"
        "verify_model_asset(Path(os.environ['HEPHAESTUS_HEALTHCHECK_MODEL']))\n"
        "raise SystemExit(8 if bad else 0)\n"
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-c", check],
            cwd=str(resolved_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=HEALTHCHECK_TIMEOUT_SECONDS,
            check=False,
            **no_console_window(),
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"runtime healthcheck timed out after {HEALTHCHECK_TIMEOUT_SECONDS}s") from exc
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()[-500:]
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(f"runtime healthcheck failed with exit code {completed.returncode}{suffix}")


def _download(url: str, path: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "hephaestus-runtime-updater"})
    with urllib.request.urlopen(request, timeout=30) as response, path.open("wb") as out:
        shutil.copyfileobj(response, out)


def _safe_extract(tf: tarfile.TarFile, destination: Path) -> None:
    """Extract regular files/directories without trusting tar link semantics."""

    dest = destination.resolve()
    planned: list[tuple[tarfile.TarInfo, Path]] = []
    seen: set[Path] = set()
    for member in tf.getmembers():
        if member.issym() or member.islnk():
            raise ValueError(f"archive links are not allowed: {member.name}")
        if not member.isdir() and not member.isfile():
            raise ValueError(f"unsupported archive member type: {member.name}")
        if not member.name or "\x00" in member.name or "\\" in member.name:
            raise ValueError(f"unsafe path in release archive: {member.name}")
        archive_path = PurePosixPath(member.name)
        if archive_path.is_absolute() or any(part == ".." for part in archive_path.parts):
            raise ValueError(f"unsafe path in release archive: {member.name}")
        parts = [part for part in archive_path.parts if part not in {"", "."}]
        if not parts and not member.isdir():
            raise ValueError(f"unsafe path in release archive: {member.name}")
        target = dest.joinpath(*parts).resolve()
        try:
            inside_destination = Path(os.path.commonpath((str(dest), str(target)))) == dest
        except ValueError:
            inside_destination = False
        if not inside_destination:
            raise ValueError(f"unsafe path in release archive: {member.name}")
        if target in seen:
            raise ValueError(f"duplicate path in release archive: {member.name}")
        seen.add(target)
        planned.append((member, target))

    for member, target in planned:
        if member.isdir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        source = tf.extractfile(member)
        if source is None:
            raise ValueError(f"could not read archive member: {member.name}")
        try:
            with source, target.open("xb") as output:
                shutil.copyfileobj(source, output)
        except FileExistsError as exc:
            raise ValueError(f"archive member would overwrite an existing path: {member.name}") from exc
        target.chmod(0o755 if member.mode & 0o111 else 0o644)


_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003


def _is_junction(path: Path) -> bool:
    """A Windows directory junction (always False elsewhere).

    Path.is_symlink() is False for a junction and shutil.rmtree() refuses one, so every
    place that handles `runtime/current` as a link must also ask this.
    """
    if os.name != "nt":
        return False
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        return bool(isjunction(path))
    try:
        metadata = os.lstat(path)
    except (OSError, ValueError):
        return False
    return getattr(metadata, "st_reparse_tag", 0) == _IO_REPARSE_TAG_MOUNT_POINT


def _is_generation_dir(selected: Path, base: Path) -> bool:
    """A runtime generation is a direct child of the base, or of its `.generations` folder.

    The shell installer promotes every runtime into `<base>/.generations/<version>.<random>`
    and points `current` there; the updaters create `<base>/<version>`. Both are owned layouts.
    """
    parent = selected.parent
    return parent == base or (parent.name == ".generations" and parent.parent == base)


def _is_link(path: Path) -> bool:
    return path.is_symlink() or _is_junction(path)


def _create_junction(target: Path, link: Path) -> None:
    import _winapi  # noqa: PLC0415 - Windows only

    _winapi.CreateJunction(os.path.abspath(str(target)), os.path.abspath(str(link)))


def _path_present(path: Path) -> bool:
    return path.exists() or path.is_symlink() or _is_junction(path)


def _remove_path(path: Path) -> None:
    if not _path_present(path):
        return
    if _is_junction(path):
        # Removes the junction itself; the generation it points at is untouched.
        os.rmdir(path)
    elif path.is_symlink() or not path.is_dir():
        path.unlink()
    else:
        shutil.rmtree(path)


def _unique_sibling(path: Path, label: str) -> Path:
    return path.with_name(f".{path.name}.{label}.{os.getpid()}.{time.time_ns()}")


def _replace_runtime_target(staged: Path, target: Path) -> Path | None:
    backup: Path | None = None
    if _path_present(target):
        backup = _unique_sibling(target, "backup")
        target.rename(backup)
    try:
        staged.rename(target)
    except Exception:
        if backup is not None and _path_present(backup) and not _path_present(target):
            backup.rename(target)
        raise
    return backup


def _restore_runtime_target(target: Path, backup: Path | None) -> None:
    if backup is not None and not _path_present(backup):
        raise RuntimeError(f"runtime rollback backup is missing: {backup}")
    _remove_path(target)
    if backup is not None:
        backup.rename(target)


def _activate_runtime(staged: Path, target: Path) -> None:
    target_backup = _replace_runtime_target(staged, target)
    current_state: dict[str, str] | None = None
    try:
        current_state = _point_current_at(target)
        _healthcheck_runtime(target.parent / "current")
    except Exception as exc:
        rollback_errors: list[str] = []
        if current_state is not None:
            try:
                _restore_current(target.parent, current_state)
            except Exception as rollback_exc:
                rollback_errors.append(f"current: {rollback_exc}")
        try:
            _restore_runtime_target(target, target_backup)
        except Exception as rollback_exc:
            rollback_errors.append(f"target: {rollback_exc}")
        if rollback_errors:
            raise RuntimeError(f"runtime activation failed and rollback was incomplete: {'; '.join(rollback_errors)}") from exc
        raise

    _discard_current_state(current_state)
    if target_backup is not None and _path_present(target_backup):
        try:
            _remove_path(target_backup)
        except OSError:
            pass
    # 옛 세대는 여기서 지우지 않는다 — install_latest_runtime 이 잠금을 놓은 뒤
    # _prune_runtime_homes 로 거둔다(호스트 설정·실행 중 프로세스가 쓰는 세대는 그쪽이 지킨다).


def _runtime_homes_kept() -> int:
    raw = os.environ.get("AGENTLAS_RUNTIME_KEEP", "").strip()
    return int(raw) if raw.isdigit() and int(raw) >= 1 else 2


# 런타임 경로를 `current` 를 거치지 않고 직접 적을 수 있는 호스트 설정 파일.
# 여기에 적힌 세대는 아직 살아 있다(예: Claude 마켓플레이스 원본 경로).
RUNTIME_REFERENCE_FILES = (
    ".claude.json",
    ".claude/settings.json",
    ".claude/plugins/known_marketplaces.json",
    ".codex/config.toml",
    ".gemini/settings.json",
    ".gemini/antigravity/mcp_config.json",
    ".cursor/mcp.json",
    ".config/opencode/opencode.json",
)


def _runtime_reference_text() -> str:
    home = Path.home()
    chunks = []
    for name in RUNTIME_REFERENCE_FILES:
        try:
            with open(home / name, encoding="utf-8", errors="replace") as handle:
                chunks.append(handle.read(4 * 1024 * 1024))
        except OSError:
            continue
    return "\n".join(chunks)


_holder_skip_reason = ""


def _runtime_holder_text() -> str | None:
    """실행 중인 프로세스의 명령줄·작업 폴더·열린 파일 경로. 알 수 없으면 None.

    파이썬 서버는 모듈을 읽고 파일을 닫으므로 열린 파일만으로는 부족하다 — 명령줄과
    환경 인자에 세대 경로가 남는다(실측 2026-10-16: 옛 세대 1.2.59 를 명령줄 10개가 가리킴).
    """
    global _holder_skip_reason
    _holder_skip_reason = ""
    if os.name == "nt":
        return None
    texts = []
    try:
        texts.append(subprocess.run(["ps", "-axww", "-o", "command="], capture_output=True, text=True,
                                    errors="replace", timeout=20, check=True, **no_console_window()).stdout)
    except subprocess.CalledProcessError as exc:
        _holder_skip_reason = f"ps exit {exc.returncode}"
        return None
    except (OSError, subprocess.SubprocessError):
        _holder_skip_reason = "ps failed"
        return None
    # lsof 가 없거나 비정상 종료하면 열린 파일·작업 폴더를 알 수 없다 — ps 의 명령줄만으로는
    # 작업 폴더로만 세대를 쓰는 프로세스를 못 본다(재현: 그런 세대가 지워짐). 모르면 None.
    lsof = shutil.which("lsof")
    if not lsof:
        _holder_skip_reason = "lsof missing"
        return None
    try:
        done = subprocess.run([lsof, "-w", "-u", str(os.getuid()), "-Fn"], capture_output=True,
                              text=True, errors="replace", timeout=60, **no_console_window())
    except (OSError, subprocess.SubprocessError):
        _holder_skip_reason = "lsof failed"
        return None
    if done.returncode != 0:
        _holder_skip_reason = f"lsof exit {done.returncode}"
        return None
    texts.append(done.stdout)
    return "\n".join(texts)


def _mentions(text: str, path: Path) -> bool:
    # 호스트 설정은 경로를 이스케이프해 적는다 — JSON·TOML 기본 문자열은 `C:\\Users\\…`(비ASCII는
    # \uXXXX 일 수도 있다), 일부는 `C:/Users/…`. Windows 에서는 이것만이 세대를 지키므로(holders 가
    # 늘 None) 원형만 찾으면 아직 쓰는 세대를 지운다. Windows 경로는 대소문자를 가리지 않는다.
    # 상위 폴더가 심볼릭 링크일 때(macOS /var → /private/var 등) ps·lsof 는 실경로를 적을 수 있다.
    forms: set[str] = set()
    for raw in {str(path), os.path.realpath(path)}:
        forms |= {raw, raw.replace("\\", "/"), json.dumps(raw)[1:-1], json.dumps(raw, ensure_ascii=False)[1:-1]}
    needle = "|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True))
    flags = re.MULTILINE | (re.IGNORECASE if os.name == "nt" else 0)
    return re.search(f"(?:{needle})" + r"(?=[/\\\s\"',;:)]|$)", text, flags) is not None


def _runtime_release(entry: Path) -> str:
    try:
        release = (entry / "RELEASE").read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        release = ""
    name = entry.name.rsplit(".", 1)[0] if entry.parent.name == ".generations" else entry.name
    return release.lstrip("v") or name


# 방금 만들어졌거나 만들어지는 중인 세대를 건드리지 않는 시간. 셸 설치기는 .update.lock 을
# 잡지 않으므로(같은 버전 재설치는 .generations 에 새 세대를 놓고 current 를 나중에 바꾼다)
# 정리가 그 사이에 끼어들면 새 세대를 지우고 current 가 사라진 폴더를 가리킨다.
_PRUNE_RECENT_SECONDS = 15 * 60
# 한 번에 지우는 세대 수 상한. 세대가 많이 쌓인 머신의 첫 실행이 업데이트를 오래 붙잡지 않게
# 하고, 나머지는 다음 갱신에서 거둔다.
_PRUNE_MAX_PER_RUN = 5
_PRUNE_TRASH_RE = re.compile(r"^\..+\.prune\.\d+\.\d+$")


def _release_key(release: str) -> tuple[int, ...]:
    """`v1.2.85`·`1.2.85-rc1` → (1, 2, 85). 읽을 수 없으면 ()(가장 낮음)."""
    head = re.split(r"[-+]", release.lstrip("v"), maxsplit=1)[0]
    return tuple(int(part) for part in re.findall(r"\d+", head))


def _entry_is_recent(entry: Path, now: float) -> bool:
    """세대가 최근 15분 안에 만들어졌거나 바뀌었는가. 시각을 읽지 못하면 최근으로 본다."""
    stamps = []
    try:
        stamps.append(entry.lstat().st_mtime)
        try:  # 설치기가 포인터를 바꾸기 직전에 만드는 `<세대>.current` 링크
            stamps.append(entry.with_name(entry.name + ".current").lstat().st_mtime)
        except FileNotFoundError:
            pass
    except OSError:
        return True
    return any(abs(now - stamp) < _PRUNE_RECENT_SECONDS for stamp in stamps)


def _discard_generation(entry: Path) -> None:
    """이름을 점으로 시작하는 형제로 먼저 바꾼 뒤 지운다.

    지우는 도중 끊겨도 반쯤 지워진 폴더가 RELEASE 를 가진 채 유효한 세대로 보이지 않는다.
    Windows 는 열린 파일이 있으면 이름을 바꿀 수 없다 — 바뀌면 아무도 쓰지 않는 것이다.
    """
    moved = _unique_sibling(entry, "prune")
    os.rename(entry, moved)
    _remove_path(moved)


def _drop_orphan_generation_receipts(runtime_root: Path) -> None:
    """설치기가 세대마다 남긴 기록(.generation-receipts/<세대>.json) 중 세대가 이미 없는 것을 지운다.

    이전 릴리스의 업데이터는 세대를 지우면서 이 기록을 남겼다. 세대가 있는 기록은 건드리지 않는다."""
    receipts = runtime_root / ".generation-receipts"
    if not receipts.is_dir() or receipts.is_symlink():
        return
    for item in receipts.glob("*.json"):
        try:
            if item.is_file() and not item.is_symlink() and not _path_present(runtime_root / ".generations" / item.stem):
                item.unlink()
        except OSError:
            continue


def _prune_runtime_homes(runtime_root: Path) -> None:
    """옛 런타임 홈 버전을 거둔다 (PRD §4.22).

    버전별 디렉터리에 설치하고 링크만 바꾸는데 정리 코드가 없어 무한히 커졌다
    (실측 2026-08-23: 124개 9.1GB). 설치기가 `.generations/<버전>.<임의>` 에 설치하게 바뀐 뒤로는
    이 함수가 숨김 폴더를 건너뛰어 세대가 다시 쌓였다(실측 2026-10-16: 10세대 1.6GB).
    남기는 것: `current` 가 가리키는 것, 호스트 설정이 경로로 직접 적은 것, 실행 중인 프로세스가
    쓰는 것, 그리고 현재와 다른 릴리스 중 최신 `AGENTLAS_RUNTIME_KEEP - 1`(기본 1)개(되돌리기용).
    같은 릴리스를 다시 설치해 생긴 세대는 되돌리기 가치가 없어 남기지 않는다.
    사용 여부를 확인할 수 없는 POSIX 머신에서는 지우지 않는다.
    설치기(scripts/install-all-runtimes.sh prune_runtime_homes)는 이 함수를 그대로 부른다 —
    한쪽에만 두면 다른 경로로 갱신한 머신은 계속 쌓인다.
    """
    try:
        if (runtime_root / ".update.lock").exists():
            return  # 다른 업데이트가 설치 중이다 — 다음 갱신에서 거둔다.
        _drop_orphan_generation_receipts(runtime_root)
        current = runtime_root / "current"
        active = Path(os.path.realpath(current)) if _is_link(current) else None
        generations = runtime_root / ".generations"

        def real_dirs(parent: Path) -> list[Path]:
            return [entry for entry in parent.iterdir() if entry.is_dir() and not entry.is_symlink()]

        top = real_dirs(runtime_root)
        gens = real_dirs(generations) if generations.is_dir() and not generations.is_symlink() else []
        # 지우다 끊긴 찌꺼기(`.이름.prune.PID.NS`). 유효한 세대가 아니므로 슬롯 없이 지운다.
        trash = [entry for entry in top + gens if _PRUNE_TRASH_RE.match(entry.name)]
        candidates = [entry for entry in top + gens if not entry.name.startswith(".") and entry.name != "current"]
        candidates = [entry for entry in candidates if active is None or Path(os.path.realpath(entry)) != active]
        mtimes = {entry: entry.stat().st_mtime for entry in candidates}
    except OSError:
        return
    if not candidates and not trash:
        return
    references = _runtime_reference_text()
    holders = _runtime_holder_text()
    if os.name != "nt" and holders is None:
        # 실행 중인 프로세스를 확인할 수 없다(ps·lsof 없음/실패) — 이번에는 아무것도 지우지 않는다.
        print(t("agentlas: runtime prune skipped: {reason}", reason=_holder_skip_reason or t("process list unavailable")), file=sys.stderr)
        return
    current_release = _runtime_release(active) if active is not None else ""
    current_key = _release_key(current_release) if active is not None else None
    # 되돌리기 후보는 디렉터리 mtime 이 아니라 릴리스 번호 순이다(파일 하나 만진 옛 세대가 이기면 안 된다).
    candidates.sort(key=lambda entry: (_release_key(_runtime_release(entry)), mtimes[entry]), reverse=True)
    kept_releases = {current_release} if active is not None else set()
    rollbacks = max(0, _runtime_homes_kept() - 1)  # current 를 포함해 AGENTLAS_RUNTIME_KEEP 개
    # 수동 롤백으로 current 가 최고 릴리스가 아닐 때, 방금 되돌아온 원본(current 보다 높은 것 중 최고)은 남긴다.
    keep_newer = active is not None
    removed = 0

    def safe_to_delete(entry: Path, check_recent: bool) -> bool:
        # current 가 링크인지 여부는 처음 읽었을 때와 같아야 한다(다르면 누가 바꾸는 중이다).
        # 삭제 직전에 다시 읽는다: 그 사이 current 가 이 세대로 바뀌었거나(셸 설치기는 잠금이 없다)
        # 방금 만들어진 세대일 수 있다.
        if (active is None) == _is_link(current):
            return False
        if active is not None and Path(os.path.realpath(entry)) == Path(os.path.realpath(current)):
            return False
        return not (check_recent and _entry_is_recent(entry, time.time()))

    for entry in [*trash, *candidates]:
        is_trash = entry in trash
        if removed >= _PRUNE_MAX_PER_RUN:
            continue
        if _mentions(references, entry) or (holders is not None and _mentions(holders, entry)):
            continue
        if not is_trash:
            release = _runtime_release(entry)
            # RELEASE 가 없는 세대는 설치가 끝나지 않은 것이다 — 되돌릴 수 없으니 슬롯을 차지하지 못한다.
            complete = (entry / "RELEASE").is_file()
            key = _release_key(release)
            if complete and keep_newer and current_key is not None and key > current_key and release not in kept_releases:
                keep_newer = False  # 후보는 릴리스 번호 내림차순이라 첫 번째가 가장 높다
                kept_releases.add(release)
                continue
            below_current = current_key is None or key < current_key
            if complete and below_current and rollbacks > 0 and release not in kept_releases:
                kept_releases.add(release)
                rollbacks -= 1
                continue
        if not safe_to_delete(entry, check_recent=not is_trash):
            continue
        try:
            _discard_generation(entry)
        except OSError:
            # 지우지 못한 것은 다음 갱신에서 다시 시도한다 — 실패가 업데이트를 막지 않는다.
            continue
        removed += 1
        sibling = entry.with_name(entry.name + ".current")
        if sibling.is_symlink() and not sibling.exists():
            try:
                sibling.unlink()  # 지운 세대를 가리키던 설치기의 포인터 링크
            except OSError:
                pass
    if removed:
        _drop_orphan_generation_receipts(runtime_root)
        print(plural(removed, "agentlas: pruned {count} old runtime generation(s) from {root}", root=runtime_root), file=sys.stderr)


def _point_current_at(target: Path) -> dict[str, str]:
    current = target.parent / "current"
    replacement = _unique_sibling(current, "next")
    try:
        replacement.symlink_to(target, target_is_directory=True)
    except OSError:
        _remove_path(replacement)
        linked = False
        if os.name == "nt":
            # Ordinary Windows (no Developer Mode, not elevated) refuses symlinks with
            # WinError 1314. A copy made `current` a second tree: Desktop's realpath pin then
            # pinned the copy, the next update replaced it wholesale, and an engine server
            # already running from it imported new-version files lazily into old-version
            # modules. A junction needs no privilege and resolves to the generation itself
            # (the same choice as Desktop's config-home-mirror).
            try:
                _create_junction(target, replacement)
                linked = True
            except (ImportError, AttributeError, OSError):
                _remove_path(replacement)
        if not linked:
            shutil.copytree(target, replacement, ignore=PYTHON_CACHE_IGNORE)

    try:
        if current.is_symlink():
            previous_target = os.readlink(current)
            try:
                os.replace(replacement, current)
                return {"kind": "symlink", "target": previous_target}
            except OSError:
                backup = _unique_sibling(current, "backup")
                current.rename(backup)
                try:
                    replacement.rename(current)
                except Exception:
                    backup.rename(current)
                    raise
                return {"kind": "backup", "path": str(backup)}

        if _path_present(current):
            backup = _unique_sibling(current, "backup")
            current.rename(backup)
            try:
                replacement.rename(current)
            except Exception:
                backup.rename(current)
                raise
            return {"kind": "backup", "path": str(backup)}

        replacement.rename(current)
        return {"kind": "missing"}
    finally:
        if _path_present(replacement):
            _remove_path(replacement)


def _restore_current(runtime_base: Path, state: dict[str, str]) -> None:
    current = runtime_base / "current"
    kind = state.get("kind")
    if kind == "missing":
        _remove_path(current)
        return
    if kind == "backup":
        backup = Path(state["path"])
        _remove_path(current)
        backup.rename(current)
        return
    if kind == "symlink":
        replacement = _unique_sibling(current, "rollback")
        try:
            replacement.symlink_to(state["target"], target_is_directory=True)
            try:
                os.replace(replacement, current)
            except OSError:
                _remove_path(current)
                replacement.rename(current)
        finally:
            if _path_present(replacement):
                _remove_path(replacement)
        return
    raise ValueError(f"unknown current state: {kind}")


def _discard_current_state(state: dict[str, str]) -> None:
    if state.get("kind") != "backup":
        return
    backup = Path(state["path"])
    if _path_present(backup):
        try:
            _remove_path(backup)
        except OSError:
            pass


def _read_lock_metadata(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError:
        return {}
    try:
        payload = json.loads(raw)
    except ValueError:
        try:
            return {"pid": int(raw)}
        except (TypeError, ValueError):
            return {}
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, int):
        return {"pid": payload}
    return {}


def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # os.kill(pid, 0) is not a probe on Windows (it sends CTRL_C_EVENT and raises
        # WinError 87 for a live pid, which read as "alive" here, so a crashed update kept
        # the lock for LOCK_STALE_SECONDS). Ask the kernel; unknown stays "running".
        from .process_liveness import pid_alive

        return pid_alive(pid) is not False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def _lock_is_stale(path: Path, stale_seconds: int = LOCK_STALE_SECONDS) -> bool:
    if path.is_symlink():
        return True
    try:
        stat_result = os.lstat(path)
    except FileNotFoundError:
        return True
    metadata = _read_lock_metadata(path)
    created = metadata.get("created_epoch")
    try:
        created_epoch = float(created)
    except (TypeError, ValueError):
        created_epoch = float(stat_result.st_mtime)
    if max(0.0, time.time() - created_epoch) >= stale_seconds:
        return True
    try:
        pid = int(metadata.get("pid"))
    except (TypeError, ValueError):
        return False
    return not _pid_is_running(pid)


def _stat_fingerprint(value: os.stat_result) -> tuple[int, int, int, int]:
    return (value.st_dev, value.st_ino, value.st_mtime_ns, value.st_size)


def _remove_stale_lock(path: Path) -> bool:
    """Remove a stale lock if it did not change while being inspected."""

    try:
        before = os.lstat(path)
    except FileNotFoundError:
        return True
    if not _lock_is_stale(path):
        return False
    try:
        after = os.lstat(path)
    except FileNotFoundError:
        return True
    if _stat_fingerprint(before) != _stat_fingerprint(after):
        return False
    try:
        path.unlink()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _acquire_lock(path: Path) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(16)
    for _ in range(3):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | _O_BINARY, 0o600)
        except FileExistsError as exc:
            if _remove_stale_lock(path):
                continue
            raise RuntimeError(f"update already running: {path}") from exc
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            json.dump({"pid": os.getpid(), "created_epoch": int(time.time()), "token": token}, fh, sort_keys=True)
            fh.write("\n")
        return token
    raise RuntimeError(f"could not acquire update lock: {path}")


def _release_lock(path: Path, token: str) -> None:
    if path.is_symlink():
        return
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        return
    if _read_lock_metadata(path).get("token") != token:
        return
    try:
        after = os.lstat(path)
    except FileNotFoundError:
        return
    if _stat_fingerprint(before) != _stat_fingerprint(after):
        return
    try:
        path.unlink()
    except OSError:
        return


def _read_json(path: Path) -> dict[str, Any]:
    try:
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except (FileNotFoundError, ValueError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def _main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) == 2 and args[0] == "--standalone-install":
        tag = args[1]
        if not re.fullmatch(r"os-v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", tag):
            print(json.dumps({"status": "blocked", "error": "standalone_channel_tag_invalid"}))
            return 2
        try:
            url = "https://api.github.com/repos/agentlas-ai/Agentlas-OS/releases/tags/" + tag
            release, _ = _standalone_json(url)
            if not isinstance(release, dict):
                raise ValueError("standalone_release_mismatch")
            release = _standalone_tag_metadata(tag, release)
            print(json.dumps(install_latest_runtime(release), ensure_ascii=False))
            return 0
        except (OSError, ValueError, RuntimeError, tarfile.TarError) as exc:
            print(json.dumps({"status": "blocked", "error": str(exc)[:300]}, ensure_ascii=False))
            return 2
    if len(args) == 2 and args[0] == "--auto-update-worker":
        try:
            _run_auto_update_guarded(Path(args[1]))
        except Exception:
            # A read-only home must not break the caller either.
            return 0
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(_main())
