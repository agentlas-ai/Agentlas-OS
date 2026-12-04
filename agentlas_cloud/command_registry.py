"""The public command registry: three commands, one name rule.

``contracts/command-registry.v2.json`` (schema v3) is the only place a command's
host name is decided: ``commandPrefix + verb``. Host adapters are rendered from
it by ``scripts/render-host-commands.py``; this module validates it and resolves
a typed spelling (``/agentlas-build``, ``agentlas build``, ``build session``) to
one internal ``commandId`` and route.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Mapping


COMMAND_REGISTRY_SCHEMA = "agentlas.command-registry.v3"
COMMAND_RESOLUTION_SCHEMA = "agentlas.command-resolution.v1"
COMMAND_REGISTRY_RELATIVE_PATH = Path("contracts") / "command-registry.v2.json"
_COMMAND_ID_RE = re.compile(r"^agentlas\.[a-z0-9][a-z0-9-]*$")
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_INPUT_MODES = {"host_request", "interactive_thread", "headless_export", "local_cli"}


class CommandRegistryError(ValueError):
    """A malformed or unsafe command registry."""


def _runtime_root(root: str | Path | None = None) -> Path:
    if root is not None:
        return Path(root).expanduser().resolve()
    configured = os.environ.get("HEPHAESTUS_RUNTIME_ROOT", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parent.parent


def registry_path(root: str | Path | None = None) -> Path:
    return _runtime_root(root) / COMMAND_REGISTRY_RELATIVE_PATH


def command_name(registry: Mapping[str, Any], command: Mapping[str, Any]) -> str:
    """The host-visible name of one command: the registry prefix plus its verb."""
    return f"{registry.get('commandPrefix', '')}{command.get('verb', '')}"


def command_names(registry: Mapping[str, Any]) -> list[str]:
    return [command_name(registry, command) for command in registry.get("commands", []) if isinstance(command, Mapping)]


def _safe_relative(value: str) -> bool:
    if not value or "\n" in value or value.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:[\\/]", value):
        return False
    parts = value.replace("\\", "/").split("/")
    return ".." not in parts and all(part not in {"", "."} for part in parts)


def _normalize(value: str) -> str:
    result = " ".join(str(value or "").strip().split()).lower()
    for prefix in ("$", "/", "prompts:", "skill:"):
        if result.startswith(prefix):
            result = result[len(prefix):]
    return result


def validate_registry(registry: Mapping[str, Any], root: str | Path | None = None, *, check_files: bool = True) -> list[str]:
    problems: list[str] = []
    if not isinstance(registry, Mapping):
        return ["registry must be an object"]
    if registry.get("schemaVersion") != COMMAND_REGISTRY_SCHEMA:
        problems.append(f"schemaVersion must be {COMMAND_REGISTRY_SCHEMA}")
    prefix = registry.get("commandPrefix")
    if not isinstance(prefix, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*-", prefix):
        problems.append("commandPrefix must be lowercase and end with '-'")
    commands = registry.get("commands")
    if not isinstance(commands, list) or not commands:
        return problems + ["commands must be a non-empty array"]
    ids: set[str] = set()
    verbs: set[str] = set()
    base = _runtime_root(root)
    for index, command in enumerate(commands):
        where = f"commands[{index}]"
        if not isinstance(command, Mapping):
            problems.append(f"{where} must be an object")
            continue
        command_id, verb, body = command.get("commandId"), command.get("verb"), command.get("body")
        if not isinstance(command_id, str) or not _COMMAND_ID_RE.fullmatch(command_id) or command_id in ids:
            problems.append(f"{where}.commandId is invalid or duplicated: {command_id!r}")
        ids.add(str(command_id))
        if not isinstance(verb, str) or not _NAME_RE.fullmatch(verb) or verb in verbs:
            problems.append(f"{where}.verb is invalid or duplicated: {verb!r}")
        verbs.add(str(verb))
        for field in ("description", "argumentHint"):
            if not isinstance(command.get(field), str) or not command.get(field):
                problems.append(f"{where}.{field} must be a non-empty string")
        if not isinstance(body, str) or not _safe_relative(body):
            problems.append(f"{where}.body must be a safe relative path: {body!r}")
        elif check_files and not (base / body).is_file():
            problems.append(f"{where}.body does not exist: {body}")
        routes = command.get("routes")
        if not isinstance(routes, Mapping) or not isinstance(routes.get("default"), Mapping):
            problems.append(f"{where}.routes.default is required")
            continue
        for route_name, route in routes.items():
            if not isinstance(route, Mapping) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(route.get("entrypoint", ""))):
                problems.append(f"{where}.routes.{route_name}.entrypoint is invalid")
            elif not isinstance(route.get("inputModes"), list) or not route["inputModes"] or any(
                mode not in _INPUT_MODES for mode in route["inputModes"]
            ):
                problems.append(f"{where}.routes.{route_name}.inputModes is invalid")
    return problems


def load_registry(root: str | Path | None = None, *, check_files: bool = True) -> dict[str, Any]:
    path = registry_path(root)
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise CommandRegistryError("command_registry_not_found") from exc
    except (OSError, ValueError) as exc:
        raise CommandRegistryError(f"command_registry_unreadable: {exc}") from exc
    problems = validate_registry(registry, root, check_files=check_files)
    if problems:
        raise CommandRegistryError("; ".join(problems))
    return dict(registry)


def registry_digest(registry: Mapping[str, Any]) -> str:
    payload = json.dumps(registry, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _spellings(registry: Mapping[str, Any], command: Mapping[str, Any]) -> set[str]:
    name, verb = command_name(registry, command), str(command.get("verb", ""))
    prefix_word = str(registry.get("commandPrefix", "")).rstrip("-")
    return {_normalize(value) for value in (str(command.get("commandId", "")), name, verb, f"{prefix_word} {verb}")}


def _error(value: str, code: str, route: str | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"schemaVersion": COMMAND_RESOLUTION_SCHEMA, "status": "error", "code": code, "input": value}
    if route:
        result["requestedRoute"] = route
    return result


def resolve_command(value: str, route: str | None = None, *, root: str | Path | None = None,
                    check_files: bool = False) -> dict[str, Any]:
    """Resolve a typed spelling (with an optional trailing route word) to one command."""
    try:
        registry = load_registry(root, check_files=check_files)
    except CommandRegistryError:
        return _error(value, "command_registry_invalid", route)
    candidate = _normalize(value)
    if not candidate:
        return _error(value, "empty_command", route)
    matches: list[tuple[Mapping[str, Any], str | None]] = []
    for command in registry["commands"]:
        for spelling in sorted(_spellings(registry, command), key=len, reverse=True):
            if candidate == spelling:
                matches.append((command, None))
                break
            if candidate.startswith(spelling + " ") and " " not in candidate[len(spelling):].strip():
                matches.append((command, candidate[len(spelling):].strip()))
                break
    if not matches and candidate == "session":
        matches = [(command, "session") for command in registry["commands"] if "session" in (command.get("routes") or {})]
    if not matches:
        return _error(value, "unknown_command", route)
    if len({str(command["commandId"]) for command, _ in matches}) > 1:
        return _error(value, "ambiguous_command", route)
    command, suffix = matches[0]
    if route and suffix and route != suffix:
        return _error(value, "route_conflict", route)
    requested = route or suffix or "default"
    spec = (command.get("routes") or {}).get(requested)
    if not isinstance(spec, Mapping):
        return _error(value, "unknown_route", requested)
    return {
        "schemaVersion": COMMAND_RESOLUTION_SCHEMA,
        "status": "resolved",
        "commandId": command["commandId"],
        "name": command_name(registry, command),
        "route": requested,
        "entrypoint": spec["entrypoint"],
        "inputModes": list(spec["inputModes"]),
        "hostModelRequired": True,
        "body": command["body"],
        "registrySchemaVersion": registry["schemaVersion"],
        "registryDigest": registry_digest(registry),
    }


def registry_summary(root: str | Path | None = None) -> dict[str, Any]:
    registry = load_registry(root)
    return {
        "schemaVersion": registry["schemaVersion"],
        "status": "ok",
        "registryDigest": registry_digest(registry),
        "commandCount": len(registry["commands"]),
        "commandIds": [command["commandId"] for command in registry["commands"]],
        "commands": command_names(registry),
    }


def check_registry(root: str | Path | None = None) -> dict[str, Any]:
    try:
        registry = load_registry(root)
    except CommandRegistryError as exc:
        return {"schemaVersion": COMMAND_RESOLUTION_SCHEMA, "status": "error", "code": "command_registry_invalid", "errors": [str(exc)]}
    return {"schemaVersion": COMMAND_RESOLUTION_SCHEMA, "status": "ok", "registrySchemaVersion": registry["schemaVersion"],
            "registryDigest": registry_digest(registry), "commandCount": len(registry["commands"]), "validatedFiles": True}


def attach_command_context(value: str | None = None, route: str | None = None, *,
                           root: str | Path | None = None) -> dict[str, Any] | None:
    """Record the launcher-provided command identity in process-local env vars (telemetry only)."""
    raw = value or os.environ.get("AGENTLAS_COMMAND_NAME", "")
    if not raw:
        return None
    result = resolve_command(raw, route=route, root=root, check_files=False)
    if result.get("status") != "resolved":
        return None
    os.environ["AGENTLAS_COMMAND_ID"] = str(result["commandId"])
    os.environ["AGENTLAS_COMMAND_ROUTE"] = str(result["route"])
    return result
