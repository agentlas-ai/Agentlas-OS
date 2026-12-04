#!/usr/bin/env bash
# Windows/Linux wiring contract.
#
# Everything this gate checks was true and shipping for months while a native
# Windows install looked successful: the local Core MCP server could not start on
# ANY host (every registration hardcoded an extensionless bash runner, and
# Windows spawns stdio servers without a shell), PYTHONPATH was joined with ':'
# so `agentlas_cloud` was unimportable, the plugin hooks embedded a backslash
# path that Git Bash ate as escape sequences, and `agentlas-one` was never put on
# PATH at all. Nothing failed loudly — the surfaces were simply absent, and the
# host silently fell back to the remote Hub with no menu projection.
#
# These are STATIC assertions about the wiring. The behavioural half runs on a
# real windows-latest runner in CI (.github/workflows/cross-platform-wiring.yml).
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"

failures=0
fail() {
  echo "verify-windows-wiring: $*" >&2
  failures=$((failures + 1))
}

installer="scripts/install-all-runtimes.sh"
boundary="bin/agentlas-python-cache-boundary"

# 1. The platform question is answered in exactly one place.
for helper in agentlas_is_windows agentlas_path_sep agentlas_native_path agentlas_mcp_launch; do
  grep -q "^${helper}()" "$boundary" || fail "$boundary is missing $helper()"
done
grep -q "agentlas_load_platform_helpers" "$installer" \
  || fail "$installer does not load the canonical platform helpers"
# A second copy of the platform rule is how the original bug survived.
grep -q "^agentlas_is_windows()" "$installer" \
  && fail "$installer re-implements agentlas_is_windows; source the canonical helper instead"

# 2. Launcher PYTHONPATH and interpreter selection — asserted on BEHAVIOUR.
#
#    An earlier version of this gate grepped for the buggy `${PYTHONPATH:+:...}`
#    literal and for the string `bin/python3`. Both were decorative: the regex
#    used `\+`, which is the BRE one-or-more quantifier rather than a literal
#    plus, so it matched nothing ever; and a mere mention of `bin/python3`
#    anywhere in a file says nothing about the order it is tried in. Ask the
#    scripts what they DO instead.
python3 - <<'PY' || failures=$((failures + 1))
import re
import sys
from pathlib import Path

LAUNCHERS = [
    "bin/hephaestus",
    "bin/ontology",
    "bin/career-graph",
    "bin/agentlas-memory-hook",
    "bin/agentlas-one",
]
problems = []
for name in LAUNCHERS:
    path = Path(name)
    if not path.is_file():
        problems.append(f"missing launcher: {name}")
        continue
    raw = path.read_text(encoding="utf-8")
    # Judge CODE, not prose. These files explain the very bug being checked for,
    # so a comment mentioning `python3` would otherwise read as a violation.
    text = "\n".join(
        "" if line.lstrip().startswith("#") else re.sub(r"\s#.*$", "", line)
        for line in raw.splitlines()
    )

    # A colon-joined PYTHONPATH is one unusable entry on Windows. Match the shape
    # semantically: any PYTHONPATH assignment that appends with a literal ':'.
    for match in re.finditer(r'PYTHONPATH="[^"\n]*"', text):
        value = match.group(0)
        if ":$PYTHONPATH" in value or ":${PYTHONPATH" in value:
            problems.append(f"{name}: colon-joined PYTHONPATH: {value}")

    # The runtime's own verified shim must be tried BEFORE bare python3/python.
    shim = text.find("$root/bin/python3")
    if shim < 0:
        shim = text.find("_one_root/bin/python3")
    if shim < 0:
        problems.append(f"{name}: never tries the runtime python3 shim")
        continue
    bare = re.search(r'(?<![/\w])python3(?![.\w])', text)
    if bare and bare.start() < shim:
        line = text[:bare.start()].count("\n") + 1
        problems.append(
            f"{name}:{line}: bare `python3` is tried before the runtime shim at "
            f"line {text[:shim].count(chr(10)) + 1}"
        )

for problem in problems:
    print(f"verify-windows-wiring: {problem}", file=sys.stderr)
raise SystemExit(1 if problems else 0)
PY

for launcher in bin/hephaestus bin/ontology bin/career-graph bin/agentlas-memory-hook; do
  grep -q "agentlas_native_path" "$launcher" \
    || fail "$launcher does not convert the runtime root for a native interpreter"
done

# 4. Windows command shims exist for every shell command, not just hephaestus.
grep -q "^write_windows_command_shims()" "$installer"   || fail "$installer is missing write_windows_command_shims"
grep -q "write_windows_command_shims" "$installer"   || fail "write_windows_command_shims is never called for the runtime bin"

# 5. Hook commands must not embed the raw plugin root as a path, and must stay
#    POSIX. Asserted on the DECODED command strings: reasoning about backslashes
#    through JSON escaping plus shell quoting is how this class of bug hides.
python3 - <<'PY' || failures=$((failures + 1))
import json
import sys
from pathlib import Path

problems = []
for path in (Path("hooks/claude/hooks.json"), Path("hooks/codex/hooks.json")):
    if not path.is_file():
        problems.append(f"missing {path}")
        continue
    payload = json.loads(path.read_text(encoding="utf-8"))
    unknown = sorted(set(payload) - {"description", "hooks"})
    if unknown:
        problems.append(f"{path}: unsupported top-level hook field(s): {', '.join(unknown)}")
    if not isinstance(payload.get("description"), str) or not payload["description"].strip():
        problems.append(f"{path}: description must be a non-empty string")
    if not isinstance(payload.get("hooks"), dict):
        problems.append(f"{path}: hooks must be an object")
    for event, groups in (payload.get("hooks") or {}).items():
        for group in groups:
            for hook in group.get("hooks", []):
                command = str(hook.get("command", ""))
                if "PLUGIN_ROOT" not in command:
                    continue
                where = f"{path}:{event}"
                # On Windows the host expands the plugin root to C:\... and Git
                # Bash reads \U, \p, \s as escape sequences
                # (anthropics/claude-code#21878).
                for raw in ("${CLAUDE_PLUGIN_ROOT}/", "${CODEX_PLUGIN_ROOT:-${CLAUDE_PLUGIN_ROOT:-}}/"):
                    if raw in command:
                        problems.append(f"{where}: uses the plugin root directly as a path ({raw}...)")
                if "tr '\\\\' '/'" not in command:
                    problems.append(f"{where}: does not normalize backslashes with tr")
                # ${var//x/y} is a bashism; /bin/sh is dash on Debian and Ubuntu,
                # and the docs say hook commands go to `sh -c` there.
                if "//\\\\//" in command:
                    problems.append(f"{where}: uses bash ${{var//x/y}}; dash cannot parse it")

for problem in problems:
    print(f"verify-windows-wiring: {problem}", file=sys.stderr)
raise SystemExit(1 if problems else 0)
PY

# 5b. Both install paths must produce the SAME runtime layout. The updater built
#     host_adapters/ and this script did not, so the commands that locate the
#     engine (.claude/commands/hep-build.md, agentlas.md probe
#     runtime/current/host_adapters/{claude,codex}/plugins/...) reported "run the
#     installer first" on a machine that had just run the installer.
python3 - <<'PY' || failures=$((failures + 1))
import re
import sys
from pathlib import Path

import json

problems = []
installer = Path("scripts/install-all-runtimes.sh").read_text(encoding="utf-8")
contract = (json.loads(Path("contracts/runtime-registry.json").read_text(encoding="utf-8"))
            .get("hostAdapters") or {})
bundle_dir = contract.get("bundleDir") or ""
declared = set(contract.get("dirs") or [])

if not declared:
    problems.append("contracts/runtime-registry.json declares no hostAdapters.dirs")
if bundle_dir and f'HOST_ADAPTER_BUNDLE_DIR="{bundle_dir}"' not in installer:
    problems.append("scripts/install-all-runtimes.sh does not declare HOST_ADAPTER_BUNDLE_DIR")
if "host_adapter_dirs=(" not in installer:
    problems.append("scripts/install-all-runtimes.sh does not build the host-adapter bundle")
# The installer reads the contract now. A repopulated literal means someone
# restated the set by hand again, which is how amp/warp/amazonq survived here
# after they were deleted from the registry and the adapter tree.
restated = re.search(r"host_adapter_dirs=\((?P<body>[^)]*)\)", installer)
if restated is not None and restated.group("body").strip():
    problems.append("scripts/install-all-runtimes.sh restates the host-adapter set "
                    "instead of reading contracts/runtime-registry.json")
if "contracts/runtime-registry.json" not in installer:
    problems.append("scripts/install-all-runtimes.sh does not read the host-adapter contract")

for problem in problems:
    print(f"verify-windows-wiring: {problem}", file=sys.stderr)
raise SystemExit(1 if problems else 0)
PY

if [[ "$failures" -gt 0 ]]; then
  echo "verify-windows-wiring: $failures failure(s)." >&2
  exit 1
fi
echo "Windows/Linux wiring contract verification passed."
