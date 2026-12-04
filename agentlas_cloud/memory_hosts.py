"""One table for every host the Agentlas memory hook speaks to.

The hook's argparse choices, its empty-output set, and its output-format
choice in ``agentlas_cloud/memory_hook.py`` all derive from this table, so a
host cannot be selectable but unanswered.

``contracts/runtime-registry.json`` (read by ``runtime_registry.py``) stays
the canonical registry for onboarding data — instruction file, hook file and
shape, ACP spawn. It does not carry the memory hook's *process contract*
(what the hook prints back to which host), and the hook must stay fail-open
and cheap on every prompt, so this stays a plain in-code table instead of a
JSON load. Host ids here are the hook's own ``--host`` tokens ("claude", not
the registry row id "claude-code"); ``raw`` is the debug/passthrough host and
exists only here.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MemoryHookHost:
    id: str
    # What the hook process prints when it has nothing to inject. Hosts that
    # parse hook stdout as JSON need "{}"; the rest accept an empty string.
    empty_output: str
    # Which envelope carries a non-empty capsule back to the host:
    #   hook-specific-output  Claude/Codex settings-hook JSON
    #   inject-steps          Antigravity ephemeral-message JSON
    #   cache-file            written to the workspace cache; stdout stays empty
    #   plain                 capsule verbatim (OpenCode plugin, raw/debug)
    capsule_style: str


MEMORY_HOOK_HOSTS: tuple[MemoryHookHost, ...] = (
    MemoryHookHost("claude", "{}", "hook-specific-output"),
    MemoryHookHost("codex", "{}", "hook-specific-output"),
    MemoryHookHost("antigravity", "{}", "inject-steps"),
    MemoryHookHost("grok", "{}", "cache-file"),
    MemoryHookHost("opencode", "", "plain"),
    MemoryHookHost("raw", "", "plain"),
)

# argparse renders choices in this order.
HOST_CHOICES: tuple[str, ...] = tuple(spec.id for spec in MEMORY_HOOK_HOSTS)

_BY_ID: dict[str, MemoryHookHost] = {spec.id: spec for spec in MEMORY_HOOK_HOSTS}
_RAW = _BY_ID["raw"]


def host_spec(host: str) -> MemoryHookHost:
    """Spec for ``host``; unknown hosts get the fail-open raw contract."""

    return _BY_ID.get(host, _RAW)
