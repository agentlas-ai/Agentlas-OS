#!/usr/bin/env bash
set -uo pipefail

export PYTHONDONTWRITEBYTECODE=1

# The installer is itself an install: it must not race a background auto-update
# that replaces the runtime directory underneath it. Every `hephaestus` or
# `python -m agentlas_cloud` call this script makes would otherwise arm
# maybe_auto_update(), whose detached worker rewrites bin/ on its own schedule —
# measured: fresh installs ended with the just-written Windows .cmd wrappers
# deleted while the install still reported success.
export HEPHAESTUS_AUTO_UPDATE=0
export HEPHAESTUS_UPDATE_CHECK=0

agentlas_installer_python_cache_prefix() {
  local home_real prefix
  [[ -n "${HOME:-}" && "$HOME" == /* && -d "$HOME" ]] || return 1
  home_real="$(cd -P "$HOME" 2>/dev/null && pwd)" || return 1
  case "$(uname -s 2>/dev/null || true)" in
    Darwin) prefix="$home_real/Library/Caches/Agentlas/python" ;;
    *) prefix="$home_real/.cache/agentlas/python" ;;
  esac
  [[ "$prefix" == /* && "$prefix" != *$'\n'* && "$prefix" != *$'\r'* ]] || return 1
  case "$prefix" in
    *.app/Contents/Resources|*.app/Contents/Resources/*|*/resources|*/resources/*)
      return 1
      ;;
  esac
  printf '%s\n' "$prefix"
}

PYTHONPYCACHEPREFIX="$(agentlas_installer_python_cache_prefix)" || {
  printf '%s\n' "Agentlas OS installer could not establish a safe external Python cache directory." >&2
  exit 78
}
export PYTHONPYCACHEPREFIX

release_ref="${HEPHAESTUS_REF:-os-v1.2.101}"
version="${release_ref#os-}"
repo_was_explicit="${HEPHAESTUS_REPO:-}"
github_url_was_explicit="${HEPHAESTUS_GITHUB_URL:-}"
repo="${HEPHAESTUS_REPO:-agentlas-ai/Agentlas-OS}"
github_url="${HEPHAESTUS_GITHUB_URL:-https://github.com/$repo}"
requested_source_dir="${HEPHAESTUS_SOURCE_DIR:-}"
source_dir="$requested_source_dir"

# The host-adapter bundle set is declared once, in
# contracts/runtime-registry.json → hostAdapters. This script used to restate it
# by hand and drifted: amp/warp/amazonq stayed here after they were dropped from
# the registry and the adapter tree. Read the contract instead — the updater
# (agentlas_cloud/update.py) and the release-asset allowlist read the same block,
# and engine discovery in the shipped commands reads the bundle by that path.
HOST_ADAPTER_BUNDLE_DIR="host_adapters"
host_adapter_dirs=()

# Fail closed. A bundle built from a guessed set is exactly the failure this
# replaces — a runtime home that looks installed while engine discovery falls
# through to "run the installer first".
load_host_adapter_contract() {
  local registry="$source_dir/contracts/runtime-registry.json"
  local py=""
  [[ -f "$registry" ]] || { warn "host-adapter contract missing: $registry"; return 1; }
  # Hook manifests are consumed directly by host parsers. Validate their
  # top-level schema before staging the runtime so an invalid optional field
  # cannot reach ~/.codex/plugins/cache and make every hook fail to load.
  if [[ -x "$source_dir/scripts/verify-windows-wiring.sh" ]]; then
    bash "$source_dir/scripts/verify-windows-wiring.sh" >/dev/null 2>&1 || {
      warn "hook/platform wiring validation failed; refusing the runtime install"
      return 1
    }
  fi
  py="$(resolve_python_cmd || true)"
  [[ -n "$py" ]] || { warn "python3 is required to read $registry"; return 1; }
  local rendered=""
  rendered="$(run_resolved_python "$py" - "$registry" <<'PY'
import json, re, sys
block = json.load(open(sys.argv[1], encoding="utf-8")).get("hostAdapters") or {}
bundle = block.get("bundleDir") or ""
dirs = block.get("dirs") or []
safe = re.compile(r"^\.?[a-z0-9][a-z0-9._-]*$")
if not safe.match(bundle) or not dirs:
    raise SystemExit("hostAdapters block is missing or malformed")
for name in dirs:
    if not isinstance(name, str) or not safe.match(name) or name in (".", ".."):
        raise SystemExit(f"refusing unsafe host-adapter directory name: {name!r}")
print(bundle)
print("\n".join(dirs))
PY
  )" || { warn "could not read the host-adapter contract from $registry"; return 1; }
  HOST_ADAPTER_BUNDLE_DIR="$(printf '%s\n' "$rendered" | sed -n '1p')"
  host_adapter_dirs=()
  local line
  while IFS= read -r line; do
    [[ -n "$line" ]] && host_adapter_dirs+=("$line")
  done <<< "$(printf '%s\n' "$rendered" | sed -n '2,$p')"
  [[ -n "$HOST_ADAPTER_BUNDLE_DIR" && ${#host_adapter_dirs[@]} -gt 0 ]] || {
    warn "the host-adapter contract in $registry declared no directories"
    return 1
  }
}

tmp_source_dir=""
prepared_source_key=""
runtime_stage_dir=""
installed_runtime_generation=""

cleanup() {
  if [[ -n "$tmp_source_dir" ]]; then
    rm -rf "$tmp_source_dir"
  fi
  if [[ -n "$runtime_stage_dir" && -d "$runtime_stage_dir" ]]; then
    rm -rf "$runtime_stage_dir"
  fi
}
trap cleanup EXIT

log() {
  printf '%s\n' "$*"
}

warn() {
  printf 'WARN: %s\n' "$*" >&2
}

have() {
  command -v "$1" >/dev/null 2>&1
}

resolve_install_source_identity() {
  [[ "$release_ref" =~ ^os-v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { warn "standalone_channel_tag_invalid"; return 1; }
  [[ -z "$requested_source_dir" ]] || { warn "standalone_local_source_unverified"; return 1; }
  local canonical_repo="${repo%.git}" url_repo="" canonical_url=""
  canonical_repo="$(printf '%s' "$canonical_repo" | tr '[:upper:]' '[:lower:]')"
  canonical_url="$(printf '%s' "$github_url" | tr '[:upper:]' '[:lower:]')"
  canonical_url="${canonical_url%/}"
  if [[ "$canonical_url" != https://github.com/* ]]; then
    warn "install_source_url_unsupported"
    return 1
  fi
  url_repo="${canonical_url#https://github.com/}"
  url_repo="${url_repo%.git}"
  local repo_pattern='^[a-z0-9][a-z0-9-]*/[a-z0-9][a-z0-9._-]*$'
  if [[ ! "$canonical_repo" =~ $repo_pattern || ! "$url_repo" =~ $repo_pattern ]]; then
    warn "install_source_repository_invalid"
    return 1
  fi
  if [[ -n "$github_url_was_explicit" && -z "$repo_was_explicit" ]]; then
    canonical_repo="$url_repo"
  elif [[ "$canonical_repo" != "$url_repo" ]]; then
    warn "install_source_identity_conflict"
    return 1
  fi
  repo="$canonical_repo"
  github_url="https://github.com/$canonical_repo"
}

resolve_python_cmd() {
  agentlas_load_platform_helpers || return 1
  agentlas_resolve_python_cmd
}

# The canonical resolver returns either one executable path or the Windows
# launcher vector `py -3`. Never quote that vector as one executable and never
# rely on general word splitting for paths supplied through HEPHAESTUS_PYTHON.
run_resolved_python() {
  local py="$1"
  shift
  if [[ "$py" == "py -3" ]]; then
    command py -3 "$@"
  else
    "$py" "$@"
  fi
}

try() {
  log "+ $*"
  "$@"
}

copy_tree_without_python_cache() {
  local src="$1" dest="$2"
  [[ -d "$src" ]] || { warn "copy source directory missing: $src"; return 1; }
  have tar || { warn "tar is required for cache-free local-source copies."; return 1; }
  mkdir -p "$dest" || return 1
  (
    cd "$src" || exit 1
    tar --exclude='__pycache__' --exclude='*/__pycache__' \
      --exclude='*.pyc' --exclude='*.pyo' -cf - .
  ) | (
    cd "$dest" || exit 1
    tar -xf -
  ) || return 1
  find "$dest" -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete 2>/dev/null || return 1
  find "$dest" -depth -type d -name '__pycache__' -exec rm -rf {} + 2>/dev/null || return 1
}

atomic_replace_path() {
  local source_path="$1" destination_path="$2" py="$3"
  run_resolved_python "$py" - "$source_path" "$destination_path" <<'PY'
import os
import sys

os.replace(sys.argv[1], sys.argv[2])
PY
}

promote_runtime_home() {
  local runtime_root="$1" home_dir="$2" stage_dir="$3" expected_release="$4" py="$5"
  local plain="${home_dir##*/}"
  local current_link="$runtime_root/current"
  local generation="" current_tmp=""
  installed_runtime_generation=""

  if [[ "$(cat "$stage_dir/RELEASE" 2>/dev/null || true)" != "$expected_release" ]]; then
    warn "Staged runtime RELEASE does not match $expected_release; refusing promotion."
    return 1
  fi
  # A directory-copy installation cannot be atomically replaced by a symlink.
  # Preserve it rather than introduce a missing-current window during migration.
  if [[ -e "$current_link" && ! -L "$current_link" ]]; then
    warn "Runtime current is not a symlink; atomic upgrade is unavailable. The existing runtime was preserved."
    return 1
  fi
  # Never move or overwrite an installed generation, including a same-version
  # reinstall. SIGKILL before/after the single pointer replacement leaves the
  # old/new target intact. Unreferenced generations are safe recovery material.
  mkdir -p "$runtime_root/.generations" || return 1
  generation="$(mktemp -d "$runtime_root/.generations/${plain}.XXXXXX")" || return 1
  rmdir "$generation" || return 1
  mv "$stage_dir" "$generation" || return 1
  runtime_stage_dir=""
  # The installer does not hold .update.lock, so a concurrent prune must be able to
  # see this generation as brand new (it skips anything touched in the last 15 minutes).
  touch "$generation" 2>/dev/null || true
  if [[ "${6:-}" == record-adapters ]]; then
    # Normalize only our own newly minted path (for example a symlinked home).
    # Registry-provided paths must still be literal canonical strings.
    generation="$(run_resolved_python "$py" -c 'from pathlib import Path; import sys; print(Path(sys.argv[1]).resolve(strict=True))' "$generation")" || return 1
    generation_adapter_receipt record "$generation" || return 1
  fi
  current_tmp="$generation.current"
  if ! ln -s "$generation" "$current_tmp"; then
    warn "Could not prepare the new runtime pointer; the existing runtime was preserved."
    return 1
  fi
  if [[ "$(cat "$current_tmp/RELEASE" 2>/dev/null || true)" != "$expected_release" ]]; then
    warn "Prepared runtime pointer verification failed; the existing runtime was preserved."
    return 1
  fi
  if ! atomic_replace_path "$current_tmp" "$current_link" "$py"; then
    warn "Could not atomically replace the runtime pointer; the existing runtime was preserved."
    return 1
  fi
  installed_runtime_generation="$generation"
  return 0
}

# Platform helpers (agentlas_is_windows / agentlas_native_path /
# agentlas_path_sep / agentlas_mcp_launch) are canonical in
# bin/agentlas-python-cache-boundary. The installer SOURCES them from the
# downloaded release instead of re-implementing them: a second copy of "how do
# we spell a path on Windows" is exactly how every MCP registration below ended
# up hardcoding an extensionless bash runner that native Windows cannot spawn.
agentlas_load_platform_helpers() {
  if declare -F agentlas_is_windows >/dev/null 2>&1 \
    && declare -F agentlas_resolve_python_cmd >/dev/null 2>&1; then
    return 0
  fi
  ensure_downloaded_source || return 1
  # shellcheck source=/dev/null
  source "$source_dir/bin/agentlas-python-cache-boundary" || return 1
  # Both symbols must land, not just agentlas_is_windows: a stale or
  # version-skewed source_dir can source cleanly while omitting a newer
  # function such as agentlas_resolve_python_cmd, which then fails as
  # "command not found" at the call site instead of here, and every caller
  # that gates on this guard (resolve_python_cmd, the Windows shim writer,
  # ...) silently treats that as "python3 not found" or "not on Windows".
  declare -F agentlas_is_windows >/dev/null 2>&1 \
    && declare -F agentlas_resolve_python_cmd >/dev/null 2>&1
}

# PYTHONPATH for a runtime root, in the form the interpreter on THIS platform can
# read: native path, native separator. The colon-joined POSIX form this replaces
# produces one unusable entry on Windows, and the symptom is
# `ModuleNotFoundError: No module named 'agentlas_cloud'`.
installer_pythonpath() {
  local root="$1" native sep
  if agentlas_load_platform_helpers >/dev/null 2>&1; then
    native="$(agentlas_native_path "$root")"
    sep="$(agentlas_path_sep)"
  else
    native="$root"
    sep=":"
  fi
  if [[ -n "${PYTHONPATH:-}" ]]; then
    printf '%s%s%s\n' "$native" "$sep" "$PYTHONPATH"
  else
    printf '%s\n' "$native"
  fi
}

preflight_git() {
  if have git; then
    return 0
  fi
  if [[ "$(uname -s)" == "Darwin" ]] && have xcode-select; then
    warn "git is missing. Starting Apple Command Line Tools installer."
    xcode-select --install >/dev/null 2>&1 || true
  fi
  warn "git is required for Claude/Codex marketplace installs. Run git --version after Command Line Tools finishes, then rerun this installer."
  return 1
}

# Extraction must not source code from the archive to find its own verifier.
# This bootstrap uses only Python's standard library; runtime dependency checks
# still use the canonical platform helper after the source has been verified.
resolve_archive_python_cmd() {
  local candidate
  if [[ -n "${HEPHAESTUS_PYTHON:-}" ]]; then
    run_resolved_python "$HEPHAESTUS_PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1 || return 1
    printf '%s\n' "$HEPHAESTUS_PYTHON"
    return 0
  fi
  for candidate in python3 python "py -3"; do
    if run_resolved_python "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

prepare_release_source() {
  local destination="$1" py="$2"
  [[ "$repo" == "agentlas-ai/agentlas-os" ]] || { warn "standalone_repository_invalid"; return 1; }
  local asset="agentlas-os-runtime-$version.tar.gz"
  local archive_url="https://github.com/$repo/releases/download/$release_ref/$asset"
  run_resolved_python "$py" - "$destination" "$archive_url" "$version" "$release_ref" <<'PY_RELEASE'
import gzip, hashlib, json, os, re, signal, subprocess, sys, tarfile, time
from pathlib import Path, PurePosixPath

# Match the updater's compressed archive ceiling; bound work before extraction
# and never use tar's link/device/overwrite semantics.
MAX_ARCHIVE = 256 * 1024 * 1024
MAX_EXPANDED = 2 * 1024 * 1024 * 1024
MAX_MEMBERS = 50000
MAX_METADATA = 64 * 1024
CHUNK = 1024 * 1024
root = Path(sys.argv[1])
url = sys.argv[2]
engine_version = sys.argv[3]
release_ref = sys.argv[4]
expected_root = "Agentlas-OS-" + engine_version[1:]

def interrupted(signum, frame):
    raise InterruptedError("release_preparation_cancelled")
signal.signal(signal.SIGTERM, interrupted)

def download(address, target, limit, seconds):
    child = subprocess.Popen([
        "curl", "--proto", "=https", "--proto-redir", "=https", "--tlsv1.2",
        "-fsSL", "--connect-timeout", "15", "--max-time", str(seconds),
        "--speed-limit", "1024", "--speed-time", "30", "--max-filesize", str(limit),
        "--", address,
    ], stdout=subprocess.PIPE)
    try:
        count = 0
        with target.open("xb") as output:
            while True:
                block = child.stdout.read(CHUNK)
                if not block:
                    break
                count += len(block)
                if count > limit:
                    raise ValueError("release_download_size_exceeded")
                output.write(block)
        if child.wait() != 0:
            raise ValueError("release_download_failed")
    finally:
        child.stdout.close()
        if child.poll() is None:
            child.kill()
        child.wait()

class BoundedMetadata(tarfile.TarInfo):
    def _proc_sparse(self, archive):
        raise ValueError("release_member_type_rejected")
    def _proc_pax(self, archive):
        if self.size > MAX_METADATA:
            raise ValueError("release_metadata_size_exceeded")
        result = super()._proc_pax(archive)
        for fields in (archive.pax_headers, result.pax_headers):
            if len(fields) > 64 or sum(len(str(key)) + len(str(value)) for key, value in fields.items()) > MAX_METADATA:
                raise ValueError("release_metadata_size_exceeded")
        return result
    def _proc_gnulong(self, archive):
        if self.size > MAX_METADATA:
            raise ValueError("release_metadata_size_exceeded")
        return super()._proc_gnulong(archive)

class BoundedTarStream:
    def __init__(self, stream):
        self.stream, self.count = stream, 0
        self.deadline = time.monotonic() + 120
    def read(self, size):
        if time.monotonic() > self.deadline:
            raise ValueError("release_extraction_timeout")
        block = self.stream.read(min(size, CHUNK))
        self.count += len(block)
        if self.count > MAX_EXPANDED:
            raise ValueError("release_expanded_size_exceeded")
        return block

try:
    archive = root / "release.tar.gz"
    checksum = root / "release.sha256"
    download(url, archive, MAX_ARCHIVE, 300)
    download(url + ".sha256", checksum, 4096, 30)
    tokens = checksum.read_text(encoding="ascii").split()
    if not tokens or not re.fullmatch(r"[0-9a-fA-F]{64}", tokens[0]):
        raise ValueError("release_checksum_invalid")
    digest = hashlib.sha256()
    with archive.open("rb") as source:
        for block in iter(lambda: source.read(CHUNK), b""):
            digest.update(block)
    if digest.hexdigest() != tokens[0].lower():
        raise ValueError("release_checksum_mismatch")
    destination = root / "unpacked"
    destination.mkdir()
    seen, roots = set(), set()
    expanded = 0
    with gzip.open(archive, "rb") as compressed:
        with tarfile.open(fileobj=BoundedTarStream(compressed), mode="r|", tarinfo=BoundedMetadata) as tf:
            for member in tf:
                # Older Python versions cache TarInfo even in r| mode. Links
                # are forbidden, so no later member lookup needs this history.
                tf.members.clear()
                if len(seen) >= MAX_MEMBERS:
                    raise ValueError("release_member_count_exceeded")
                if member.sparse is not None or (not member.isdir() and not member.isreg()):
                    raise ValueError("release_member_type_rejected")
                name = member.name
                if not name or len(name.encode("utf-8")) > 4096 or "\x00" in name or "\\" in name:
                    raise ValueError("release_path_rejected")
                relative = PurePosixPath(name)
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError("release_path_rejected")
                parts = relative.parts
                if not parts or parts[0] != expected_root:
                    raise ValueError("release_root_rejected")
                # Also reject Windows drive/ADS/device aliases and normalized
                # path collisions on case-insensitive host filesystems.
                if any(":" in part or part.endswith((" ", ".")) or
                       re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?", part)
                       for part in parts):
                    raise ValueError("release_path_rejected")
                roots.add(parts[0])
                if len(roots) != 1:
                    raise ValueError("release_multiple_roots")
                key = hashlib.sha256(str(relative).casefold().encode("utf-8")).digest()
                if key in seen:
                    raise ValueError("release_duplicate_path")
                seen.add(key)
                if member.size < 0 or member.size > MAX_EXPANDED - expanded:
                    raise ValueError("release_expanded_size_exceeded")
                expanded += member.size
                target = destination.joinpath(*parts)
                if member.isdir():
                    if member.size:
                        raise ValueError("release_directory_data_rejected")
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if len(parts) == 1:
                    raise ValueError("release_root_not_directory")
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tf.extractfile(member)
                if source is None:
                    raise ValueError("release_member_unreadable")
                remaining = member.size
                with source, target.open("xb") as output:
                    while remaining:
                        block = source.read(min(remaining, CHUNK))
                        if not block:
                            raise ValueError("release_member_truncated")
                        output.write(block)
                        remaining -= len(block)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
    if len(roots) != 1:
        raise ValueError("release_root_missing")
    unpacked = destination / next(iter(roots))
    ref_info = root / "release-ref.json"
    download("https://api.github.com/repos/agentlas-ai/Agentlas-OS/git/ref/tags/" + release_ref, ref_info, MAX_METADATA, 30)
    ref = json.loads(ref_info.read_text(encoding="utf-8"))
    obj = ref.get("object") if isinstance(ref, dict) else None
    if not isinstance(ref, dict) or ref.get("ref") != "refs/tags/" + release_ref:
        raise ValueError("release_tag_ref_mismatch")
    if not isinstance(obj, dict) or obj.get("type") != "commit" or not re.fullmatch(r"[0-9a-f]{40}", str(obj.get("sha") or "")):
        raise ValueError("release_tag_commit_invalid")
    provenance = json.loads((unpacked / "release-provenance.json").read_text(encoding="utf-8"))
    manifest = json.loads((unpacked / "manifest.json").read_text(encoding="utf-8"))
    if provenance.get("commit") != obj["sha"]:
        raise ValueError("release_tag_commit_mismatch")
    if manifest.get("version") != engine_version[1:]:
        raise ValueError("release_manifest_version_mismatch")
    os.replace(unpacked, root / "source")
    (root / ".source-ready").write_text(digest.hexdigest(), encoding="ascii")
except (Exception, KeyboardInterrupt) as exc:
    # Finite local errors only: never echo archive-controlled paths or URLs.
    code = str(exc) if isinstance(exc, (ValueError, InterruptedError)) and re.fullmatch(r"release_[a-z_]+", str(exc)) else "release_preparation_failed"
    print("WARN: " + code, file=sys.stderr)
    raise SystemExit(1)
PY_RELEASE
}

ensure_downloaded_source() {
  resolve_install_source_identity || return 1
  if [[ -n "$requested_source_dir" ]]; then
    [[ -d "$requested_source_dir" ]] || return 1
    source_dir="$requested_source_dir"
    return 0
  fi
  if [[ -n "$tmp_source_dir" && "$prepared_source_key" == "$repo@$version" \
    && -f "$tmp_source_dir/.source-ready" && ! -L "$tmp_source_dir/.source-ready" \
    && "$(wc -c < "$tmp_source_dir/.source-ready" | tr -d '[:space:]')" == 64 \
    && "$(cat "$tmp_source_dir/.source-ready")" =~ ^[0-9a-f]{64}$ \
    && -d "$tmp_source_dir/source" && ! -L "$tmp_source_dir/source" ]]; then
    source_dir="$tmp_source_dir/source"
    return 0
  fi
  # A failed or interrupted preparation is never a reusable source snapshot.
  source_dir=""
  prepared_source_key=""
  [[ -z "$tmp_source_dir" ]] || rm -rf "$tmp_source_dir"
  tmp_source_dir=""
  have curl || { warn "curl is required for runtime install from a remote release."; return 1; }
  local py=""
  py="$(resolve_archive_python_cmd)" || { warn "Python 3.9+ is required to safely verify the runtime archive."; return 1; }
  tmp_source_dir="$(mktemp -d "${TMPDIR:-/tmp}/agentlas-os-source.XXXXXXXX")" || return 1
  if ! prepare_release_source "$tmp_source_dir" "$py"; then
    rm -rf "$tmp_source_dir"
    tmp_source_dir=""
    return 1
  fi
  source_dir="$tmp_source_dir/source"
  prepared_source_key="$repo@$version"
}

# Runtime-neutral install: every adapter (skills, commands, prompts, MCP)
# resolves ~/.agentlas/runtime/current/bin/hephaestus FIRST, so harnesses
# without a plugin cache (OpenCode, OpenClaw, Hermes, Cursor, Ollama-launched
# local models) still find the runner.
install_runtime_home() {
  ensure_downloaded_source || { warn "runtime home install skipped: no source."; return 1; }
  load_host_adapter_contract || { warn "runtime home install skipped: unusable host-adapter contract."; return 1; }
  local plain="${version#v}"
  if [[ ! "$plain" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]; then
    warn "Runtime ref cannot be used as a local version directory: $version"
    return 1
  fi
  local map_py="" runtime_root=""
  map_py="$(resolve_archive_python_cmd)" || { warn "Python required for namespace validation"; return 1; }
  runtime_root="$(run_resolved_python "$map_py" - <<'PY_NAMESPACE'
import os
from pathlib import Path
home = Path.home().resolve(); state = home / '.agentlas'; legacy = (state / 'runtime').resolve()
override = os.environ.get('HEPHAESTUS_RUNTIME_BASE')
if override and not Path(override).is_absolute(): raise SystemExit('standalone_runtime_base_not_absolute')
custom = Path(override) if override else None
if state.is_symlink() or (custom is not None and custom.is_symlink()): raise SystemExit('unsafe base')
if custom is not None and custom.resolve() == (state / 'os-runtime').resolve(): custom = None
if custom is not None and not custom.is_dir(): raise SystemExit('unsafe base')
parent = custom.resolve() if custom is not None else state
if custom is not None and (parent == legacy or parent.is_relative_to(legacy) or legacy.is_relative_to(parent)): raise SystemExit('shared base')
base = parent / 'os-runtime'
if base.is_symlink(): raise SystemExit('unsafe namespace')
if custom is not None:
    old_current = parent / 'current'
    if (old_current.exists() or old_current.is_symlink()) and old_current.resolve().is_relative_to(base.resolve()): raise SystemExit('shared custom current')
created = False
try:
    base.mkdir(parents=custom is None)
    created = True
except FileExistsError:
    pass
marker = base / '.agentlas-os-namespace-v1'
if created:
    with marker.open('x') as out: out.write('agentlas-os-namespace-v1\n')
if marker.is_symlink() or not marker.is_file() or marker.read_bytes() != b'agentlas-os-namespace-v1\n': raise SystemExit('namespace ownership unverified')
current = base / 'current'
if (current.exists() or current.is_symlink()) and (not current.is_symlink() or not current.resolve().is_relative_to(base.resolve())): raise SystemExit('unsafe namespace current')
print(base)
PY_NAMESPACE
  )" || { warn "standalone_namespace_unavailable"; return 1; }
  local home_dir="$runtime_root/$plain"
  local current_link="$runtime_root/current"
  runtime_stage_dir="$(mktemp -d "$runtime_root/.${plain}.staging.XXXXXX")" || return 1
  local stage_dir="$runtime_stage_dir"
  local model_source="$source_dir/assets/model2vec/potion-multilingual-128M-int8"
  local model_dest="$stage_dir/models/model2vec/potion-multilingual-128M-int8"
  local py=""
  py="$(resolve_python_cmd || true)"
  if [[ -z "$py" ]]; then
    warn "Python 3.9+ with jsonschema and referencing is required for the runtime contract validator."
    return 1
  fi
  if ! run_resolved_python "$py" -c 'from jsonschema import Draft202012Validator; from referencing import Registry' >/dev/null 2>&1; then
    warn "Python dependencies jsonschema and referencing are required for standards-complete package validation."
    return 1
  fi
  if [[ ! -d "$model_source" ]]; then
    warn "Bundled Model2Vec asset is missing: $model_source"
    return 1
  fi
  log "== Hephaestus runtime home =="
  # Build and verify away from the live version. The existing runtime remains
  # callable until every copy, model check, adapter and shim below succeeds.
  # system-agents/ carries the canonical curator-ruleset.json. one_workspace.py
  # resolves it as here.parent/system-agents/curator-ruleset.json, so without it
  # the stop-hook curator falls back to the embedded ruleset on every install and
  # stamps sha="embedded" into every decision receipt (2026-08-12 set 4). The
  # release archive ships the runtime ruleset and required builder protocols.
  local runtime_dir
  for runtime_dir in bin agentlas_cloud career_graph contracts ontology schemas templates system-agents runtime-support; do
    copy_tree_without_python_cache "$source_dir/$runtime_dir" "$stage_dir/$runtime_dir" || return 1
  done
  # PRD §3.6 — One 지시문이 "운영 절차는 <one>/skills/agentlas-operations/SKILL.md 에 있다"고
  # 가리키는데, 그 씨앗의 원본은 런타임 홈의 skills/ 다(one_workspace.py 가 here.parent/skills
  # 로 찾는다). 목록에 없어서 새 설치본에는 원본 자체가 없었고, 그래서 씨앗 복사가 조용히
  # 아무것도 하지 않았다 — One 은 없는 파일을 가리키는 지시를 받았다.
  if [[ -d "$source_dir/skills" ]]; then
    copy_tree_without_python_cache "$source_dir/skills" "$stage_dir/skills" || return 1
  fi
  # Hook packs must travel with the runner: `agentlas-one on` installs them, and
  # a user who never re-runs the installer would otherwise never receive them.
  local pack
  for pack in goose openclaw; do
    [[ -d "$source_dir/$pack" ]] || continue
    copy_tree_without_python_cache "$source_dir/$pack" "$stage_dir/$pack" || return 1
  done
  cp "$source_dir/package-contract.json" "$stage_dir/package-contract.json" || return 1
  # git-archive substitutes the exact tagged commit into this public marker.
  # A maintainer may also run this installer from a checkout, where the tracked
  # file still contains the literal export-subst placeholder; resolve HEAD in
  # that one case so Claude's ledger never inherits a stale release commit.
  local release_commit=""
  if [[ -f "$source_dir/release-provenance.json" ]]; then
    release_commit="$(sed -nE 's/.*"commit"[[:space:]]*:[[:space:]]*"([0-9a-f]{40})".*/\1/p' "$source_dir/release-provenance.json" | head -1)"
  fi
  if [[ ! "$release_commit" =~ ^[0-9a-f]{40}$ ]] && command -v git >/dev/null 2>&1; then
    release_commit="$(git -C "$source_dir" rev-parse --verify 'HEAD^{commit}' 2>/dev/null || true)"
  fi
  if [[ ! "$release_commit" =~ ^[0-9a-f]{40}$ ]]; then
    warn "Release provenance is missing or invalid; refusing to install an unpinned runtime."
    return 1
  fi
  printf '{\n  "schemaVersion": "agentlas.release-provenance.v1",\n  "commit": "%s"\n}\n' \
    "$release_commit" > "$stage_dir/release-provenance.json" || return 1
  mkdir -p "$(dirname "$model_dest")"
  copy_tree_without_python_cache "$model_source" "$model_dest" || return 1
  if ! PYTHONUTF8=1 PYTHONIOENCODING=utf-8 PYTHONPATH="$(installer_pythonpath "$stage_dir")" \
    run_resolved_python "$py" -m ontology.model_assets verify "$model_dest" >/dev/null; then
    warn "Bundled Model2Vec asset failed local checksum/provenance verification; refusing the runtime install."
    return 1
  fi
  chmod +x "$stage_dir/bin/hephaestus" \
    "$stage_dir/bin/ontology" \
    "$stage_dir/bin/career-graph" \
	    "$stage_dir/bin/agentlas-memory-hook" \
	    "$stage_dir/bin/agentlas-one" 2>/dev/null || true
  printf '%s\n' "$version" > "$stage_dir/RELEASE"
  # The host-adapter bundle. The updater builds this from HOST_ADAPTER_DIRS
  # (agentlas_cloud/update.py) and the commands that find the engine look for it:
  # `agentlas-build` probes
  # `runtime/current/host_adapters/{claude,codex}/plugins/agentlas-core-engine-meta-agent`
  # for an AGENTS.md + package-contract.json pair. This script never wrote it, so
  # a runtime installed HERE and one installed by the updater had different
  # layouts, and engine discovery fell through to "run the installer first" on a
  # machine that had just run the installer. Same set, same shape, both paths.
  local adapter_bundle="$stage_dir/$HOST_ADAPTER_BUNDLE_DIR"
  mkdir -p "$adapter_bundle"
  local adapter
  for adapter in "${host_adapter_dirs[@]}"; do
    [[ -d "$source_dir/$adapter" ]] || continue
    copy_tree_without_python_cache "$source_dir/$adapter" "$adapter_bundle/$adapter" || return 1
  done
  for adapter in manifest.json; do
    [[ -f "$source_dir/$adapter" ]] && cp "$source_dir/$adapter" "$adapter_bundle/$adapter"
  done
  printf '%s\n' "$version" > "$adapter_bundle/RELEASE"
  write_python3_shim "$stage_dir/bin" || true
  write_windows_command_shims "$stage_dir/bin" || true
  if [[ ! -e "$stage_dir/bin/Hephaestus" ]]; then
    ln -sfn hephaestus "$stage_dir/bin/Hephaestus" 2>/dev/null || true
  fi
  # Agentlas Terminal owns the `agentlas` shell command as an independent
  # product surface. Core must not shadow it with a Hephaestus alias.
  rm -f "$stage_dir/bin/agentlas" 2>/dev/null || true
  rm -f "$stage_dir/bin/Hephaestus-build" "$stage_dir/bin/Hephaestus-search" \
        "$stage_dir/bin/Hephaestus-call" "$stage_dir/bin/Hephaestus-storm" \
        "$stage_dir/bin/hephaestus-network" \
        "$stage_dir/bin/hephaestus-build" "$stage_dir/bin/hephaests-network" \
        "$stage_dir/bin/hephaestus-search" "$stage_dir/bin/hephaestus-call" \
        "$stage_dir/bin/hephaestus-storm" 2>/dev/null || true

  # EXPERIMENT: do not install global legacy shims or host adapters. The unique
  # launcher belongs to the isolated namespace; preserve any preexisting file.
  local os_bin="$HOME/.agentlas/os-bin" launcher="$HOME/.agentlas/os-bin/agentlas-os" shim_stage=""
  mkdir -p "$os_bin" || return 1
  [[ ! -L "$os_bin" ]] || { warn "standalone_shim_parent_unsafe"; return 1; }
  shim_stage="$(mktemp "$os_bin/.agentlas-os.XXXXXXXX")" || return 1
  if ! printf '%s\n' '#!/usr/bin/env bash' \
      'configured="${HEPHAESTUS_RUNTIME_BASE:-}"; if [[ -n "$configured" ]]; then [[ "$configured" == /* ]] || { echo standalone_runtime_base_not_absolute >&2; exit 2; }; [[ ! -L "$configured" ]] || exit 2; configured="$(cd -- "$configured" && pwd -P)" || exit 2; fi' \
      'default="$(cd -- "$HOME/.agentlas/os-runtime" 2>/dev/null && pwd -P)" || default=""' \
      'if [[ -n "$configured" && "$configured" != "$default" ]]; then' \
      '  parent="$configured"' \
      '  state="$HOME/.agentlas"; [[ ! -L "$state" ]] || exit 2' \
      '  state="$(cd -- "$state" && pwd -P)" || exit 2; legacy="$state/runtime"' \
      '  if [[ -d "$legacy" ]]; then legacy="$(cd -- "$legacy" && pwd -P)" || exit 2; fi' \
      '  case "$parent/" in "$legacy/"*) exit 2 ;; esac' \
      '  case "$legacy/" in "$parent/"*) exit 2 ;; esac' \
      '  base="$parent/os-runtime"' \
      'else base="$HOME/.agentlas/os-runtime"; fi' \
      '[[ -d "$HOME/.agentlas" && ! -L "$HOME/.agentlas" && -d "$base" && ! -L "$base" ]] || exit 2' \
      '[[ -f "$base/.agentlas-os-namespace-v1" && ! -L "$base/.agentlas-os-namespace-v1" ]] || exit 2' \
      'printf "agentlas-os-namespace-v1\\n" | cmp -s "$base/.agentlas-os-namespace-v1" - || exit 2' \
      'base="$(cd -- "$base" && pwd -P)" || exit 2' \
      '[[ -L "$base/current" ]] || exit 2; target="$(cd -- "$base/current" && pwd -P)" || exit 2' \
      '[[ "$target" != "$base" ]] || exit 2; case "$target/" in "$base/"*) ;; *) exit 2 ;; esac' \
      'export AGENTLAS_HOST_RUNTIME=standalone' \
      'exec "$target/bin/hephaestus" "$@"' > "$shim_stage"; then
    rm -f "$shim_stage"; warn "standalone_shim_create_failed"; return 1
  fi
  chmod 700 "$shim_stage" || { rm -f "$shim_stage"; return 1; }
  if [[ -e "$launcher" || -L "$launcher" ]]; then
    if [[ -L "$launcher" || ! -f "$launcher" || ! -x "$launcher" ]] || ! cmp -s "$launcher" "$shim_stage"; then
      rm -f "$shim_stage"; warn "standalone_shim_exists: preserved; manual review required"; return 1
    fi
  elif ! ln "$shim_stage" "$launcher"; then
    rm -f "$shim_stage"; warn "standalone_shim_create_failed"; return 1
  fi
  rm -f "$shim_stage" || return 1
  # Launcher is secured before moving the namespace pointer. A conflict or
  # write failure cannot change an already-working os-runtime/current.
  promote_runtime_home "$runtime_root" "$home_dir" "$stage_dir" "$version" "$py" record-adapters \
    || { warn "standalone_activation_failed: prior pointer preserved; launcher may remain"; return 1; }
  prune_runtime_homes "$py" "$runtime_root" || warn "Old os-runtime versions were left in place."
  log "Standalone runner prepared; host adapters and automatic updates require explicit integration."
}

write_python3_shim() {
  local bin_dir="$1"
  local py py_cache py_cache_quoted
  py="$(resolve_python_cmd || true)"
  rm -f "$bin_dir/python3" "$bin_dir/python3.cmd" 2>/dev/null || true
  [[ -n "$py" ]] || return 0
  py_cache="$(agentlas_installer_python_cache_prefix)" || return 1
  printf -v py_cache_quoted '%q' "$py_cache"
  mkdir -p "$bin_dir"
  if [[ "$py" == "py -3" ]]; then
    cat > "$bin_dir/python3" <<EOF
#!/usr/bin/env bash
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPYCACHEPREFIX=$py_cache_quoted
exec py -3 "\$@"
EOF
    cat > "$bin_dir/python3.cmd" <<'EOF'
@echo off
setlocal
set "PYTHONDONTWRITEBYTECODE=1"
if defined LOCALAPPDATA (set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\Agentlas\PythonCache") else (set "PYTHONPYCACHEPREFIX=%TEMP%\Agentlas-PythonCache")
py -3 %*
exit /b %ERRORLEVEL%
EOF
  else
    cat > "$bin_dir/python3" <<EOF
#!/usr/bin/env bash
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPYCACHEPREFIX=$py_cache_quoted
exec "$py" "\$@"
EOF
    # cmd.exe reads .cmd files in the OEM code page: a per-user Python under
    # C:\Users\<non-ASCII name> is written relative to %USERPROFILE%.
    local py_cmd py_cmd_codepage=""
    py_cmd="$py"
    if declare -F agentlas_cmd_path >/dev/null 2>&1 && agentlas_is_windows; then
      py_cmd="$(agentlas_cmd_path "$(agentlas_native_path "$py")")" || py_cmd="$py"
      agentlas_ascii_text "$py_cmd" || py_cmd_codepage=$'chcp 65001 >nul\n'
    fi
    cat > "$bin_dir/python3.cmd" <<EOF
@echo off
${py_cmd_codepage}setlocal
set "PYTHONDONTWRITEBYTECODE=1"
if defined LOCALAPPDATA (set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\Agentlas\PythonCache") else (set "PYTHONPYCACHEPREFIX=%TEMP%\Agentlas-PythonCache")
"$py_cmd" %*
exit /b %ERRORLEVEL%
EOF
  fi
  cat > "$bin_dir/hephaestus.cmd" <<'EOF'
@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
if defined LOCALAPPDATA (set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\Agentlas\PythonCache") else (set "PYTHONPYCACHEPREFIX=%TEMP%\Agentlas-PythonCache")
if defined PYTHONPATH goto agentlas_pythonpath_join
set "PYTHONPATH=%~dp0.."
goto agentlas_pythonpath_done
:agentlas_pythonpath_join
set "PYTHONPATH=%~dp0..;%PYTHONPATH%"
:agentlas_pythonpath_done
set "AGENTLAS_SAFE_RUNPY=import os,sys;sys.path[:]=[p for p in sys.path if os.path.isabs(p) and not (os.path.exists(p) and os.path.exists(os.curdir) and os.path.samefile(p,os.curdir))];import runpy;r=sys.argv[1];sys.path.insert(0,r);sys.argv=sys.argv[2:];runpy.run_module(sys.argv[0],run_name='__main__',alter_sys=True)"
if defined HEPHAESTUS_PYTHON goto use_env_python
if exist "%~dp0python3.cmd" goto use_python3_shim
where py >nul 2>nul
if not errorlevel 1 goto use_py_launcher
where python >nul 2>nul
if not errorlevel 1 goto use_path_python
echo hephaestus: Python 3.9+ not found. Install Python from python.org and rerun hephaestus doctor. 1>&2
exit /b 127

:use_env_python
"%HEPHAESTUS_PYTHON%" -c "%AGENTLAS_SAFE_RUNPY%" "%~dp0.." agentlas_cloud %*
exit /b %ERRORLEVEL%

:use_python3_shim
call "%~dp0python3.cmd" -c "%AGENTLAS_SAFE_RUNPY%" "%~dp0.." agentlas_cloud %*
exit /b %ERRORLEVEL%

:use_py_launcher
py -3 -c "%AGENTLAS_SAFE_RUNPY%" "%~dp0.." agentlas_cloud %*
exit /b %ERRORLEVEL%

:use_path_python
python -c "%AGENTLAS_SAFE_RUNPY%" "%~dp0.." agentlas_cloud %*
exit /b %ERRORLEVEL%
EOF
  cat > "$bin_dir/hephaestus-env.cmd" <<'EOF'
@echo off
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONDONTWRITEBYTECODE=1"
if defined LOCALAPPDATA (set "PYTHONPYCACHEPREFIX=%LOCALAPPDATA%\Agentlas\PythonCache") else (set "PYTHONPYCACHEPREFIX=%TEMP%\Agentlas-PythonCache")
if defined PYTHONPATH goto agentlas_pythonpath_join
set "PYTHONPATH=%~dp0.."
goto agentlas_pythonpath_done
:agentlas_pythonpath_join
set "PYTHONPATH=%~dp0..;%PYTHONPATH%"
:agentlas_pythonpath_done
EOF
  chmod +x "$bin_dir/python3"
}

# Every shell command in the runtime is a bash script, and cmd.exe cannot run a
# bash script or an extensionless file at all. On Windows each one therefore
# needs a .cmd sibling that hands the script to the bash that is running this
# installer — resolved to an absolute native path, because bash.exe is usually
# NOT on the PATH that cmd.exe and PowerShell see.
#
# hephaestus.cmd is deliberately excluded: it is the native Python entrypoint
# written by write_python3_shim and must not be routed through bash.
write_windows_command_shims() {
  local bin_dir="$1"
  agentlas_load_platform_helpers >/dev/null 2>&1 || return 0
  agentlas_is_windows || return 0

  local bash_path bash_native
  bash_path="$(command -v bash 2>/dev/null || true)"
  [[ -n "$bash_path" ]] || { warn "bash not found; skipped Windows command shims."; return 0; }
  bash_native="$(agentlas_native_path "$bash_path")" || return 0
  # Under MSYS, `command -v bash` answers with MSYS's own virtual mount path
  # (/usr/bin/bash), which is NOT a filesystem path cmd.exe can execute — and
  # without cygpath there is nothing to convert it with. A bare `bash` at least
  # resolves through the PATH cmd.exe has; baking in an unresolvable absolute
  # path guarantees failure.
  case "$bash_native" in
    [A-Za-z]:\\*|[A-Za-z]:/*) ;;
    *)
      warn "Could not express $bash_path as a Windows path; .cmd wrappers will resolve 'bash' from PATH."
      bash_native="bash"
      ;;
  esac
  # A per-user Git lives under %LOCALAPPDATA%\Programs\Git; see agentlas_cmd_path.
  local bash_codepage=""
  if declare -F agentlas_cmd_path >/dev/null 2>&1; then
    bash_native="$(agentlas_cmd_path "$bash_native")" || bash_native="bash"
    agentlas_ascii_text "$bash_native" || bash_codepage=$'chcp 65001 >nul\r\n'
  fi

  local name script written=0
  for script in "$bin_dir"/*; do
    [[ -f "$script" ]] || continue
    name="$(basename "$script")"
    case "$name" in
      # python3/hephaestus own native .cmd entrypoints written by
      # write_python3_shim; agentlas-python-cache-boundary is a sourced library,
      # and a command that only ever no-ops is worse than no command.
      *.cmd|python3|hephaestus|Hephaestus|agentlas-python-cache-boundary) continue ;;
    esac
    # Only wrap actual shell scripts; a data file must not become a command.
    head -1 "$script" 2>/dev/null | grep -q '^#!.*sh' || continue
    # %~dp0 (the wrapper's own directory), not the script's absolute path:
    # bin_dir is the staging directory, which is moved to its generation path
    # right after, so an absolute path would point at a directory that is gone.
    {
      printf '@echo off\r\n'
      printf '%s' "$bash_codepage"
      printf 'setlocal\r\n'
      printf '"%s" "%%~dp0%s" %%*\r\n' "$bash_native" "$name"
      printf 'exit /b %%ERRORLEVEL%%\r\n'
    } > "$bin_dir/$name.cmd" 2>/dev/null && written=$((written + 1))
  done
  [[ "$written" -gt 0 ]] && log "Wrote $written Windows .cmd wrappers in $bin_dir"
  return 0
}

# A receipt in a release tree is not authority. Each completed installer run
# separately records its generation in owner-only state outside that tree.
# Reuse requires identical adapters and source provenance. A managed transition
# separately verifies both generations and their official source authority.
generation_adapter_receipt() {
  local action="$1" generation="$2" candidate="${3:-}" host="${4:-}" py="" mode="remote" digest=""
  py="$(resolve_archive_python_cmd)" || return 1
  if [[ -n "$requested_source_dir" ]]; then
    mode="local"
  elif [[ "$action" == record ]]; then
    [[ "$prepared_source_key" == "$repo@$version" && -n "$tmp_source_dir" ]] || { warn "generation_source_receipt_unavailable"; return 1; }
    digest="$(cat "$tmp_source_dir/.source-ready" 2>/dev/null)" || return 1
  fi
  run_resolved_python "$py" - "$action" "$generation" "$candidate" "$host" "$HOST_ADAPTER_BUNDLE_DIR" "$repo" "$version" "$mode" "$digest" <<'PY_GENERATION'
import hashlib, json, os, re, stat, sys, time, uuid
from pathlib import Path

# Bounds apply to the entire tree, not individual files. No silent truncation.
MAX_ENTRIES, MAX_BYTES, MAX_PATH, CHUNK = 20000, 512 * 1024 * 1024, 4096, 1024 * 1024
DEADLINE = time.monotonic() + 120
observed_trees = []
observed_metadata = []

def check_time():
    if time.monotonic() > DEADLINE:
        raise ValueError("generation_tree_timeout")

def signature(s):
    return (s.st_dev, s.st_ino, s.st_mode, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_nlink)

def canonical(value):
    p = Path(value)
    if not p.is_absolute() or str(p.resolve(strict=True)) != value:
        raise ValueError("generation_path_invalid")
    return p

def owned_directory(p):
    s = p.lstat()
    if not stat.S_ISDIR(s.st_mode) or s.st_uid != os.getuid() or s.st_mode & 0o022:
        raise ValueError("generation_owner_unavailable")
    return signature(s)

def open_file(path, limit):
    # Metadata reads use the same no-follow, regular-file and identity fence.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1 or before.st_size > limit:
            raise ValueError("generation_metadata_invalid")
        data = b""
        while len(data) <= limit:
            check_time()
            part = os.read(fd, min(CHUNK, limit + 1 - len(data)))
            if not part:
                break
            data += part
        if len(data) > limit or signature(before) != signature(os.fstat(fd)) or signature(before) != signature(os.stat(path, follow_symlinks=False)):
            raise ValueError("generation_metadata_changed")
        observed_metadata.append((path, signature(before)))
        return data
    finally:
        os.close(fd)

def verify_metadata():
    for path, observed in observed_metadata:
        check_time()
        if observed != signature(os.stat(path, follow_symlinks=False)):
            raise ValueError("generation_metadata_changed")

def tree_digest(root):
    def scan(hash_files):
        entries, total, digests = {}, 0, []
        def walk(fd, prefix):
            nonlocal total
            check_time()
            before = os.fstat(fd)
            with os.scandir(fd) as iterator:
                names = []
                for row in iterator:
                    check_time()
                    if len(names) + len(entries) >= MAX_ENTRIES:
                        raise ValueError("generation_tree_entry_limit")
                    names.append(row.name)
            for name in sorted(names):
                check_time()
                relative = prefix + name
                if len(relative.encode('utf-8')) > MAX_PATH or len(entries) >= MAX_ENTRIES:
                    raise ValueError("generation_tree_entry_limit")
                observed = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if not stat.S_ISREG(observed.st_mode) and not stat.S_ISDIR(observed.st_mode):
                    raise ValueError("generation_tree_type_invalid")
                child = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | (os.O_DIRECTORY if stat.S_ISDIR(observed.st_mode) else 0), dir_fd=fd)
                try:
                    s = os.fstat(child)
                    if signature(s) != signature(observed):
                        raise ValueError("generation_tree_changed")
                    entries[relative] = signature(s)
                    checksum = None
                    if stat.S_ISDIR(s.st_mode):
                        walk(child, relative + '/')
                    else:
                        total += s.st_size
                        if s.st_nlink != 1 or total > MAX_BYTES:
                            raise ValueError("generation_tree_byte_limit")
                        if hash_files:
                            digest = hashlib.sha256()
                            count = 0
                            while True:
                                check_time()
                                block = os.read(child, CHUNK)
                                if not block:
                                    break
                                count += len(block)
                                if count > s.st_size:
                                    raise ValueError("generation_tree_changed")
                                digest.update(block)
                            if count != s.st_size:
                                raise ValueError("generation_tree_changed")
                            checksum = digest.hexdigest()
                    if signature(s) != signature(os.fstat(child)) or signature(s) != signature(os.stat(name, dir_fd=fd, follow_symlinks=False)):
                        raise ValueError("generation_tree_changed")
                    digests.append([relative, stat.S_IMODE(s.st_mode), 'directory' if stat.S_ISDIR(s.st_mode) else 'file', checksum])
                finally:
                    os.close(child)
            if signature(before) != signature(os.fstat(fd)):
                raise ValueError("generation_tree_changed")
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            anchor = signature(os.fstat(fd))
            walk(fd, '')
            if anchor != signature(os.stat(root, follow_symlinks=False)):
                raise ValueError("generation_tree_changed")
        finally:
            os.close(fd)
        return entries, digests, anchor
    first, digests, anchor = scan(True)
    second, _, second_anchor = scan(False)
    if first != second or anchor != second_anchor:
        raise ValueError("generation_tree_changed")
    def verify_observation():
        final, _, final_anchor = scan(False)
        if final != first or final_anchor != anchor:
            raise ValueError("generation_tree_changed")
    observed_trees.append(verify_observation)
    return hashlib.sha256(json.dumps([stat.S_IMODE(anchor[2]), sorted(digests)], ensure_ascii=True, separators=(',', ':')).encode()).hexdigest()

def production_binding(generation, bundle):
    release = open_file(generation / 'RELEASE', 256).decode('ascii').strip()
    provenance = json.loads(open_file(generation / 'release-provenance.json', 4096))
    if not isinstance(provenance, dict) or provenance.get('schemaVersion') != 'agentlas.release-provenance.v1' or not re.fullmatch('[0-9a-f]{40}', str(provenance.get('commit', ''))):
        raise ValueError("generation_provenance_invalid")
    return {'release': release, 'provenance': provenance, 'adapterDigest': tree_digest(canonical(str(generation / bundle)))}

def write_exclusive(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as out:
        out.write(data)
        out.flush()
        os.fsync(out.fileno())

try:
    action, fresh, actual, host, bundle, repo, ref, mode, archive = sys.argv[1:]
    # Native Windows ownership/ACL verification needs a separate implementation.
    if os.name != 'posix' or not hasattr(os, 'O_NOFOLLOW') or not hasattr(os, 'getuid'):
        if action == 'record':
            print('WARN: generation_reuse_ownership_unsupported', file=sys.stderr)
            raise SystemExit(0)
        raise ValueError("generation_owner_unavailable")
    generation = canonical(fresh)
    generations = canonical(str(generation.parent))
    if generations.name != '.generations' or '/' in bundle or bundle in ('', '.', '..'):
        raise ValueError("generation_path_invalid")
    runtime = canonical(str(generations.parent))
    anchors = [(p, owned_directory(p)[:2]) for p in (runtime, generations, generation)]
    index = runtime / '.generation-receipts'
    if action == 'record':
        index.mkdir(mode=0o700, exist_ok=True)
    owned_directory(index)
    index_anchor = signature(index.stat())[:2]
    if action == 'record':
        if mode not in ('local', 'remote') or (mode == 'remote' and not re.fullmatch('[0-9a-f]{64}', archive)):
            raise ValueError("generation_source_receipt_unavailable")
        binding = production_binding(generation, bundle)
        if binding['release'] != ref:
            raise ValueError("generation_provenance_invalid")
        receipt = {'schema': 'agentlas.installer-generation.v1', 'generation': str(generation), 'binding': binding,
                   'source': {'mode': mode, 'repo': repo, 'ref': ref, 'archiveSha256': archive if mode == 'remote' else None}}
        data = json.dumps(receipt, sort_keys=True, separators=(',', ':')).encode()
        # An archive cannot supply the independent authority entry. Never adopt
        # an existing receipt, even if it happens to contain matching fields.
        for verify in observed_trees:
            verify()
        verify_metadata()
        write_exclusive(generation / '.adapter-receipt.json', data)
        temporary = index / ('.pending-' + uuid.uuid4().hex)
        try:
            write_exclusive(temporary, data)
            os.link(temporary, index / (generation.name + '.json'))
        finally:
            temporary.unlink(missing_ok=True)
    elif action in ('compare', 'resolve'):
        old_root = canonical(actual)
        old = old_root.parent.parent if host == 'claude' else old_root.parent
        expected_root = old / bundle / 'claude' if host == 'claude' else old / bundle
        if old.parent != generations or old_root != expected_root:
            raise ValueError("generation_path_invalid")
        anchors.append((old, owned_directory(old)[:2]))
        def read_receipt(candidate):
            owned_directory(candidate)
            authority = index / (candidate.name + '.json')
            state = authority.lstat()
            if state.st_uid != os.getuid() or state.st_mode & 0o077:
                raise ValueError("generation_owner_unavailable")
            if action == 'resolve':
                copy = (candidate / '.adapter-receipt.json').lstat()
                if copy.st_uid != os.getuid() or copy.st_mode & 0o077 or index.stat().st_mode & 0o077:
                    raise ValueError("generation_owner_unavailable")
            data = open_file(authority, 16384)
            if data != open_file(candidate / '.adapter-receipt.json', 16384):
                raise ValueError("generation_receipt_changed")
            receipt = json.loads(data)
            if receipt.get('schema') != 'agentlas.installer-generation.v1' or receipt.get('generation') != str(candidate) or receipt.get('binding') != production_binding(candidate, bundle):
                raise ValueError("generation_receipt_changed")
            if data != open_file(authority, 16384) or data != open_file(candidate / '.adapter-receipt.json', 16384):
                raise ValueError("generation_receipt_changed")
            return receipt
        left, right = read_receipt(generation), read_receipt(old)
        identical = left['source'] == right['source'] and left['binding'] == right['binding']
        if not identical:
            if action == 'compare':
                raise ValueError("generation_source_conflict")
            def official_source(receipt):
                source = receipt.get('source')
                if not isinstance(source, dict) or set(source) != {'mode', 'repo', 'ref', 'archiveSha256'}:
                    return False
                return (source['repo'] == 'agentlas-ai/Agentlas-OS' and
                        source['ref'] == receipt['binding']['release'] and
                        ((source['mode'] == 'local' and source['archiveSha256'] is None) or
                         (source['mode'] == 'remote' and isinstance(source['archiveSha256'], str) and
                          re.fullmatch('[0-9a-f]{64}', source['archiveSha256']) is not None)))
            if repo != 'agentlas-ai/Agentlas-OS' or left['source']['ref'] != ref or not all(official_source(row) for row in (left, right)):
                raise ValueError("generation_source_conflict")
        for verify in observed_trees:
            verify()
        verify_metadata()
        if signature(index.stat())[:2] != index_anchor or any(owned_directory(p)[:2] != anchor for p, anchor in anchors):
            raise ValueError("generation_receipt_changed")
        print(old_root if action == 'compare' else 'reuse' if identical else 'transition')
    else:
        raise ValueError("generation_action_invalid")
except (Exception, KeyboardInterrupt) as exc:
    code = str(exc) if isinstance(exc, ValueError) and re.fullmatch('generation_[a-z_]+', str(exc)) else 'generation_receipt_unavailable'
    print('WARN: ' + code, file=sys.stderr)
    raise SystemExit(1)
PY_GENERATION
}

# PRD §4.22 — 런타임 홈은 버전별 디렉터리에 설치하고 링크만 바꾼다. 옛 버전을 정리하는
# 코드가 없어서 무한히 커졌다(실측 2026-08-23: 124개 버전 9.1GB, 버전당 162MB).
# 현재 것과 되돌리기용 최근 몇 개만 남긴다. 살아 있는 호스트 설정은 전부 `current` 를 보므로
# 옛 버전 디렉터리에는 사용자 상태가 없다(2026-08-23 실측 확인).
# 정리는 설치기와 업데이터 **양쪽**에 있어야 한다 — 한쪽에만 두면 다른 경로로 갱신한
# 머신은 계속 쌓인다.
ONE_RUNTIME_KEEP="${AGENTLAS_RUNTIME_KEEP:-2}"

# One rule for both update paths: the newly activated runtime's own
# agentlas_cloud.update._prune_runtime_homes. It also covers .generations/,
# which the old shell copy skipped as a hidden directory, so every reinstall
# left another 160 MB generation behind (10 on one Mac, 2026-10-16). It keeps
# current, anything a host config or a running process still names, and one
# rollback of a different release; see that docstring for the full rule.
# $2 is the resolved os-runtime base (custom HEPHAESTUS_RUNTIME_BASE included).
prune_runtime_homes() {
  local py="$1" runtime_root="$2"
  [[ -d "$runtime_root" && -L "$runtime_root/current" ]] || return 0
  [[ -f "$runtime_root/current/agentlas_cloud/update.py" ]] || return 1
  AGENTLAS_RUNTIME_KEEP="$ONE_RUNTIME_KEEP" PYTHONPATH="$(installer_pythonpath "$runtime_root/current")" \
    run_resolved_python "$py" - "$runtime_root" <<'PY_PRUNE'
import sys
from pathlib import Path

from agentlas_cloud.update import _prune_runtime_homes

_prune_runtime_homes(Path(sys.argv[1]))
PY_PRUNE
}

main() {
  resolve_install_source_identity || exit 1
  log "Hephaestus one-touch install/update"
  log "repo: $repo"
  log "ref:  $version"

  preflight_git || exit 1

  install_runtime_home || { warn "Runtime home install failed."; return 1; }
  local core_py
  core_py="$(resolve_python_cmd || true)"
  if [[ -z "$core_py" ]] || ! PYTHONPATH="$(installer_pythonpath "$installed_runtime_generation")" run_resolved_python "$core_py" -m agentlas_cloud.host_core; then
    warn "Standalone runtime installed. Host registration remains partial; use the reported Claude session command when available."
    return 1
  fi
}

if [[ "${AGENTLAS_INSTALLER_LIBRARY_ONLY:-0}" == "1" ]]; then
  return 0 2>/dev/null || exit 0
fi

# Allow `source` for contract tests without running the installer.
#
# `curl ... | bash` feeds the script on stdin, so BASH_SOURCE is an EMPTY array.
# With `set -u` (line 2) a bare ${BASH_SOURCE[0]} then aborts with
# "BASH_SOURCE[0]: unbound variable" before main ever runs — the documented
# install command died on this line (issue #16).
# Defaulting to "$0" keeps both paths correct:
#   piped/executed -> BASH_SOURCE unset or == $0 -> run main
#   sourced        -> BASH_SOURCE[0] is this file, $0 is the caller -> skip main
if [[ "${BASH_SOURCE[0]:-$0}" == "$0" ]]; then
  main "$@"
fi
