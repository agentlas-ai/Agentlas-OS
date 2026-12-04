"""Stormbreaker auto-runner for routed pipeline execution fabrics.

This module is the local product runner for `action: "pipeline"` route
decisions. The router still owns selection and policy labeling; the runner owns
packet materialization, optional external executor launch, packet ledgers, and
the final gate.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Mapping

from agentlas_cloud.interview import brief_packet_context

from .bootstrap import append_jsonl, atomic_write_json, networking_home, utc_now
from .execution_fabric import build_execution_fabric, evaluate_final_gate
from .goal_loop import GoalLoopConfig, run_goal_loop
from .hub_invocation import invoke_hub_agent
from .receipts import record_execution
from .router import route_request
from .run_journal import RunJournal
from .stormbreaker_harness import goal_ultracode_harness
from ..windows_console import no_console_window


RUNNER_VERSION = "stormbreaker.auto_runner.v3"
VERIFICATION_RECEIPT_SCHEMA = "stormbreaker.packet-verification-receipt.v2"
# Resume identities written before the research engine was removed carry two research fields. A run that gathered
# no research evidence recorded these values, so they stay fixed and an older journal's verified packets still resume.
_NO_RESEARCH_OPTIONS_SHA256 = "74f0f07bb2c60f12488e71171733b0b070f03db636429ef174805cd63da20996"


def run_stormbreaker_query(
    query: str,
    *,
    home: Path | str | None = None,
    project_dir: Path | str = ".",
    runtime: str | None = "terminal",
    use_hub: bool = True,
    hub_approved: bool = False,
    hub_only: bool = False,
    scope: str = "network",
    caller_id: str | None = None,
    session_inventory: list[Any] | None = None,
    model_allocation_policy: Mapping[str, Any] | None = None,
    executor_command: str | None = None,
    verifier_command: str | None = None,
    execute_card_commands: bool = False,
    max_workers: int | None = None,
    timeout_seconds: int = 900,
    work_brief: dict[str, Any] | None = None,
    max_replans: int = 2,
) -> dict[str, Any]:
    """Route a query, then run the returned Stormbreaker pipeline fabric."""
    from ..feature_preferences import storm_enabled

    if not storm_enabled(runtime=runtime):
        return {"status": "disabled", "error": "feature_disabled", "feature": "storm", "writeAttempted": False}
    decision = route_request(
        query,
        home=home,
        project_dir=project_dir,
        runtime=runtime,
        use_hub=use_hub,
        hub_approved=hub_approved,
        hub_only=hub_only,
        scope=scope,
        caller_id=caller_id,
        session_inventory=session_inventory,
        model_allocation_policy=model_allocation_policy,
        work_brief=work_brief,
    )
    decision = dict(decision)
    decision["_stormbreaker_user_query"] = query
    if work_brief is not None:
        # Hub temporary-TF promotion used to drop the interview output even
        # though local pipeline planning retained it. Keep the same compact,
        # bounded packet view for both paths.
        decision["work_brief"] = brief_packet_context(work_brief)
    prepared = prepare_hub_task_force_decision(
        decision,
        home=home,
        project_dir=project_dir,
        session_inventory=session_inventory,
        model_allocation_policy=model_allocation_policy,
    )
    if prepared["status"] == "blocked":
        return {
            "status": "blocked",
            "runner_version": RUNNER_VERSION,
            "reason": "hub_task_force_bundle_prepare_failed",
            "receipt_id": decision.get("receipt_id"),
            "hub_invocations": prepared["hub_invocations"],
            "failures": prepared["failures"],
            "execution_harness": goal_ultracode_harness(),
            "route_decision": _decision_summary(decision),
        }
    decision = prepared["decision"]
    result = run_stormbreaker_decision(
        decision,
        home=home,
        project_dir=project_dir,
        host_runtime=runtime,
        executor_command=executor_command,
        verifier_command=verifier_command,
        execute_card_commands=execute_card_commands,
        max_workers=max_workers,
        timeout_seconds=timeout_seconds,
        max_replans=max_replans,
    )
    result["execution_harness"] = goal_ultracode_harness()
    result["route_decision"] = _decision_summary(decision)
    return result


def prepare_hub_task_force_decision(
    decision: Mapping[str, Any],
    *,
    home: Path | str | None = None,
    project_dir: Path | str = ".",
    session_inventory: list[Any] | None = None,
    model_allocation_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Promote a Hub temporary-orchestrator plan into an executable fabric.

    Hub routing intentionally returns BYOM candidates; Stormbreaker owns the
    execution boundary.  This bridge fetches every selected runtime bundle,
    embeds its complete instruction entry in the matching work packet, and
    preserves stage artifact dependencies for the local host model.
    """

    current = dict(decision)
    execution = current.get("execution") if isinstance(current.get("execution"), Mapping) else {}
    recommended = execution.get("recommended_agents") if isinstance(execution, Mapping) else None
    if current.get("action") != "hub_candidates" or execution.get("formation") != "temporary_orchestrator" or not isinstance(recommended, list):
        return {
            "status": "not_applicable",
            "decision": current,
            "hub_invocations": [],
            "failures": [],
        }

    base = Path(home) if home else networking_home()
    project = Path(project_dir).expanduser().resolve()
    task_force = current.get("task_force") if isinstance(current.get("task_force"), Mapping) else {}
    task_stages = [item for item in (task_force.get("stages") or []) if isinstance(item, Mapping)]
    hub = current.get("hub") if isinstance(current.get("hub"), Mapping) else {}
    hub_results = [item for item in (hub.get("results") or []) if isinstance(item, Mapping)]
    entity_kind_by_slug = {
        str(item.get("slug") or "").strip(): str(item.get("entityKind") or item.get("entity_kind") or "").strip().lower()
        for item in hub_results
        if str(item.get("slug") or "").strip()
    }
    invocation_cache: dict[str, dict[str, Any]] = {}
    invocations: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    stages: list[dict[str, Any]] = []
    previous_artifact: str | None = None

    # A stage can own more than one explicitly selected specialist (for example,
    # three named agents all assigned to the single ``direct`` stage).  A
    # stage-keyed dict silently kept only the final recommendation.  Expand the
    # stage metadata into one assignment per recommendation instead, while still
    # retaining core-stage fallbacks that have no matching Hub specialist.
    recommendations = [item for item in recommended if isinstance(item, Mapping)]
    recommendation_indexes_by_stage: dict[str, list[int]] = {}
    for index, item in enumerate(recommendations):
        recommendation_indexes_by_stage.setdefault(str(item.get("stage") or ""), []).append(index)

    task_metadata_by_stage: dict[str, list[Mapping[str, Any]]] = {}
    for meta in task_stages:
        task_metadata_by_stage.setdefault(str(meta.get("stage") or ""), []).append(meta)

    planned_assignments: list[tuple[Mapping[str, Any], Mapping[str, Any] | None]] = []
    assigned_recommendations: set[int] = set()
    assigned_task_stages: set[str] = set()
    if task_stages:
        for meta in task_stages:
            stage_name = str(meta.get("stage") or "")
            if stage_name in assigned_task_stages:
                continue
            assigned_task_stages.add(stage_name)
            stage_metadata = task_metadata_by_stage[stage_name]
            matching_indexes = recommendation_indexes_by_stage.get(stage_name, [])
            if not matching_indexes:
                planned_assignments.extend((stage_meta, None) for stage_meta in stage_metadata)
                continue

            # Recommendations define the executable cardinality for a covered
            # stage. Pair N metadata entries with N recommendations when both
            # are expanded, or clone the sole metadata entry when one stage
            # descriptor owns M specialists. Extra duplicate metadata must not
            # turn into phantom core fallback packets.
            for position, index in enumerate(matching_indexes):
                assigned_recommendations.add(index)
                metadata_index = min(position, len(stage_metadata) - 1)
                planned_assignments.append((stage_metadata[metadata_index], recommendations[index]))
        # Do not drop a recommendation merely because an older/stale task-force
        # descriptor omitted its stage.  It was explicitly selected and must
        # either produce a packet or a failure record.
        for index, recommendation in enumerate(recommendations):
            if index in assigned_recommendations:
                continue
            stage_name = str(recommendation.get("stage") or "stage")
            planned_assignments.append(
                (
                    {
                        "stage": stage_name,
                        "artifact": _default_stage_artifact(stage_name),
                    },
                    recommendation,
                )
            )
    else:
        planned_assignments = [
            (
                {
                    "stage": item.get("stage"),
                    "artifact": _default_stage_artifact(str(item.get("stage") or "stage")),
                },
                item,
            )
            for item in recommendations
        ]

    for order, (meta, recommendation) in enumerate(planned_assignments, start=1):
        stage_name = str(meta.get("stage") or f"stage-{order}")
        artifact = str(meta.get("artifact") or _default_stage_artifact(stage_name))
        if recommendation is None:
            stages.append(
                {
                    "order": order,
                    "stage": stage_name,
                    "card": f"agentlas:stormbreaker-{stage_name}",
                    "canonical_command": None,
                    "consumes": [previous_artifact] if previous_artifact else [],
                    "produces": [artifact],
                    "hub_invocation": {
                        "slug": None,
                        "status": "core_stage_fallback",
                        "reason": "no_callable_intent_fit_hub_candidate",
                    },
                }
            )
            previous_artifact = artifact
            continue

        slug = str(recommendation.get("agent") or "").strip()
        if not slug:
            failures.append({"order": order, "stage": stage_name, "status": "missing_agent_slug"})
            continue
        invocation = invocation_cache.get(slug)
        if invocation is None:
            try:
                invocation = invoke_hub_agent(
                    str(current.get("_stormbreaker_user_query") or current.get("query") or ""),
                    slug=slug,
                    hub_decision=current,
                    project_dir=project,
                    home=base,
                    expected_entity_kind=(
                        str(recommendation.get("entityKind") or recommendation.get("entity_kind") or "").strip().lower()
                        or entity_kind_by_slug.get(slug)
                        or None
                    ),
                )
            except Exception as exc:
                invocation = {
                    "status": "error",
                    "slug": slug,
                    "detail": f"{type(exc).__name__}: {exc}",
                }
            invocation_cache[slug] = invocation
            invocations.append(invocation)
        if invocation.get("status") != "prepared":
            failures.append(
                {
                    "order": order,
                    "stage": stage_name,
                    "agent": slug,
                    "status": invocation.get("status"),
                    "detail": invocation.get("detail") or invocation.get("message"),
                }
            )
            continue

        output = invocation.get("output") if isinstance(invocation.get("output"), Mapping) else {}
        stage = {
            "order": order,
            "stage": stage_name,
            "card": f"hub:{slug}",
            "canonical_command": None,
            "consumes": [previous_artifact] if previous_artifact else [],
            "produces": [artifact],
            "hub_runtime_bundle": output.get("runtime_bundle") or {},
            "hub_grounding": output.get("grounding") or {},
            "hub_invocation": {
                "execution_id": invocation.get("execution_id"),
                "slug": slug,
                "package_hash": output.get("package_hash") or invocation.get("package_hash"),
                "lease": invocation.get("lease"),
            },
        }
        stages.append(stage)
        previous_artifact = artifact

    if failures or len(stages) != len(planned_assignments):
        return {
            "status": "blocked",
            "decision": current,
            "hub_invocations": invocations,
            "failures": failures or [{"status": "incomplete_hub_task_force"}],
        }

    pipeline_id = uuid.uuid4().hex[:12]
    handoff_dir = f".agentlas/pipeline/{pipeline_id}/"
    fabric = build_execution_fabric(
        stages,
        pipeline_id=pipeline_id,
        handoff_dir=handoff_dir,
        session_inventory=session_inventory,
        model_allocation_policy=model_allocation_policy,
    )
    current.update(
        {
            "action": "pipeline",
            "source_action": "hub_candidates",
            "pipeline_id": pipeline_id,
            "handoff_dir": handoff_dir,
            "stages": stages,
            "execution_fabric": fabric,
            "match_reason": "hub_task_force_runtime_bundles",
            "allowed_by": list(dict.fromkeys([*(current.get("allowed_by") or []), "hub_runtime_bundles", "stormbreaker_execution_bridge"])),
            "hub_invocations": invocations,
        }
    )
    return {
        "status": "prepared",
        "decision": current,
        "hub_invocations": invocations,
        "failures": [],
    }


def _default_stage_artifact(stage: str) -> str:
    return {
        "plan": "prd",
        "build": "codebase_change",
        "verify": "qa_report",
    }.get(stage, f"{stage}_artifact")


def run_stormbreaker_decision(
    decision: Mapping[str, Any],
    *,
    home: Path | str | None = None,
    project_dir: Path | str = ".",
    executor_command: str | None = None,
    verifier_command: str | None = None,
    execute_card_commands: bool = False,
    max_workers: int | None = None,
    timeout_seconds: int = 900,
    max_replans: int = 2,
    host_runtime: str | None = None,
    _network_pipeline: bool = False,
) -> dict[str, Any]:
    """Run a previously routed pipeline; the Network route uses the shared runner."""
    from ..feature_preferences import storm_enabled

    if not _network_pipeline and not storm_enabled(runtime=host_runtime):
        return {"status": "disabled", "error": "feature_disabled", "feature": "storm", "writeAttempted": False}
    if decision.get("action") != "pipeline":
        return {
            "status": "not_executed",
            "runner_version": RUNNER_VERSION,
            "reason": "Stormbreaker auto-runner only executes action=pipeline decisions",
            "route_action": decision.get("action"),
            "receipt_id": decision.get("receipt_id"),
            "execution_harness": goal_ultracode_harness(),
        }

    fabric = decision.get("execution_fabric")
    if not isinstance(fabric, Mapping):
        return {
            "status": "error",
            "runner_version": RUNNER_VERSION,
            "reason": "pipeline decision is missing execution_fabric",
            "receipt_id": decision.get("receipt_id"),
            "execution_harness": goal_ultracode_harness(),
        }

    project = Path(project_dir).expanduser().resolve()
    project.mkdir(parents=True, exist_ok=True)
    base = Path(home) if home else networking_home()
    pipeline_id = str(fabric.get("pipeline_id") or decision.get("pipeline_id") or uuid.uuid4().hex[:12])
    handoff_dir = str(decision.get("handoff_dir") or f".agentlas/pipeline/{pipeline_id}/")
    journal = _resolve_project_path(project, str(fabric.get("resume_policy", {}).get("journal") or f"{handoff_dir}stormbreaker-execution-ledger.jsonl"))
    journal.parent.mkdir(parents=True, exist_ok=True)

    mode = _execution_mode(executor_command, execute_card_commands)
    packet_by_id = {str(packet.get("packet_id")): dict(packet) for packet in fabric.get("packets") or [] if packet.get("packet_id")}
    packet_statuses: dict[str, str] = {}
    packet_results: list[dict[str, Any]] = []
    started_sessions: list[dict[str, Any]] = []
    max_parallel = _max_workers(max_workers, fabric)
    user_query = str(decision.get("_stormbreaker_user_query") or decision.get("query") or "").strip()
    # Briefing interview output rides along into every packet: constraints,
    # acceptance criteria and exit conditions become per-packet execution
    # context instead of dying with the original chat turn.
    work_brief = decision.get("work_brief") if isinstance(decision.get("work_brief"), dict) else None
    # A decision file or stale adapter may carry an old/modified harness. Core
    # never executes that copy: every run is reconciled to this release's
    # canonical protocol and digest.
    execution_harness = goal_ultracode_harness()

    restored_results = _restore_passing_packet_results(
        RunJournal(journal),
        packet_by_id=packet_by_id,
        pipeline_id=pipeline_id,
        project=project,
        mode=mode,
        executor_command=executor_command,
        verifier_command=verifier_command,
        user_query=user_query,
        work_brief=work_brief,
        execution_harness=execution_harness,
    )
    for packet_id, restored in restored_results.items():
        packet_statuses[packet_id] = "passing"
        packet_results.append(restored)

    _append_journal(
        journal,
        {
            "event": "runner_started",
            "runner_version": RUNNER_VERSION,
            "pipeline_id": pipeline_id,
            "route_receipt_id": decision.get("receipt_id"),
            "execution_mode": mode,
            "max_workers": max_parallel,
            "execution_harness": {
                "harness_id": execution_harness.get("harness_id"),
                "mode": execution_harness.get("mode"),
                "prompt_sha256": execution_harness.get("prompt_sha256"),
            },
        },
    )

    def _execute_pending_groups() -> None:
        """Run every parallel group once, skipping packets already verified as
        passing. On a re-attempt this redoes only non-passing work — it never
        re-runs verified packets and never manufactures a success it did not earn."""
        for group in fabric.get("parallel_groups") or []:
            group_id = str(group.get("group_id") or "group")
            group_packet_ids = [str(packet_id) for packet_id in group.get("packet_ids") or []]
            pending_ids = [packet_id for packet_id in group_packet_ids if packet_statuses.get(packet_id) != "passing"]
            if not pending_ids:
                continue
            dependency_ready_statuses = {"passing", "materialized"} if mode == "materialize" else {"passing"}
            blocked_deps = [
                packet_id
                for packet_id in group.get("depends_on") or []
                if packet_statuses.get(str(packet_id)) not in dependency_ready_statuses
            ]
            if blocked_deps:
                for packet_id in pending_ids:
                    packet = packet_by_id.get(packet_id)
                    if not packet:
                        continue
                    result = _blocked_packet_result(
                        packet,
                        project=project,
                        journal=journal,
                        home=base,
                        parent_receipt_id=str(decision.get("receipt_id") or ""),
                        detail=f"dependency_not_passing: {', '.join(blocked_deps)}",
                        pipeline_id=pipeline_id,
                        group_id=group_id,
                    )
                    packet_statuses[packet_id] = result["status"]
                    packet_results.append(result)
                continue

            ready_packets = [packet_by_id[packet_id] for packet_id in pending_ids if packet_id in packet_by_id]
            if not ready_packets:
                continue

            workers = min(max_parallel, len(ready_packets))
            with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="stormbreaker-packet") as executor:
                futures = {
                    executor.submit(
                        _run_packet,
                        packet,
                        project=project,
                        home=base,
                        journal=journal,
                        parent_receipt_id=str(decision.get("receipt_id") or ""),
                        pipeline_id=pipeline_id,
                        group_id=group_id,
                        executor_command=executor_command,
                        verifier_command=verifier_command,
                        execute_card_commands=execute_card_commands,
                        timeout_seconds=timeout_seconds,
                        user_query=user_query,
                        work_brief=work_brief,
                        execution_harness=execution_harness,
                    ): packet
                    for packet in ready_packets
                }
                for future in as_completed(futures):
                    packet = futures[future]
                    packet_id = str(packet["packet_id"])
                    try:
                        result = future.result()
                    except Exception as exc:  # pragma: no cover - defensive finalizer
                        result = _blocked_packet_result(
                            packet,
                            project=project,
                            journal=journal,
                            home=base,
                            parent_receipt_id=str(decision.get("receipt_id") or ""),
                            detail=f"runner_exception: {exc}",
                            pipeline_id=pipeline_id,
                            group_id=group_id,
                        )
                    packet_statuses[packet_id] = result["status"]
                    packet_results.append(result)
                    if not result.get("resumed"):
                        started_sessions.append(
                            {
                                "packet_id": packet_id,
                                "session_id": result.get("session_id"),
                                "status": result["status"],
                                "mode": result.get("execution_mode"),
                            }
                        )

    # Fabric-level drive-to-completion loop: a single blocked gate is not the end.
    # Re-run non-passing packets up to ``max_replans`` extra attempts, but stop the
    # moment an attempt fails to shrink the non-passing set — re-running identical
    # failures is the doom loop we refuse, and we never report success unearned.
    max_attempts = 1 + max(0, int(max_replans))
    attempt = 0
    previous_non_passing: set[str] | None = None
    while True:
        attempt += 1
        _execute_pending_groups()
        final_gate = evaluate_final_gate(dict(fabric), packet_statuses)
        if final_gate.get("can_report_success"):
            break
        if final_gate.get("unverified"):
            # Exit-zero work without a verifier is a completed handoff, not a
            # transient failure. Re-running the same executor cannot manufacture
            # the missing acceptance proof, so stop without wasting attempts.
            break
        if mode == "materialize":
            # Materialization hands the complete packet contract to the host;
            # it is deliberately not retried and never promoted to success.
            break
        non_passing = {str(pid) for pid in (final_gate.get("blocked") or [])} | {
            str(pid) for pid in (final_gate.get("missing_or_incomplete") or [])
        }
        no_progress = previous_non_passing is not None and non_passing == previous_non_passing
        if attempt >= max_attempts or no_progress or not non_passing:
            break
        previous_non_passing = set(non_passing)
        for packet_id in non_passing:
            packet_statuses.pop(packet_id, None)
        _append_journal(
            journal,
            {
                "event": "runner_replan",
                "pipeline_id": pipeline_id,
                "attempt": attempt,
                "retry_packets": sorted(non_passing),
                "reason": "final_gate_blocked",
            },
        )

    if final_gate["can_report_success"]:
        status = "completed"
    elif mode == "materialize" and packet_statuses and all(value == "materialized" for value in packet_statuses.values()):
        status = "materialized"
    elif final_gate.get("unverified"):
        status = "unverified"
    else:
        status = "blocked"
    _append_journal(
        journal,
        {
            "event": "runner_finished",
            "pipeline_id": pipeline_id,
            "status": status,
            "attempts": attempt,
            "final_gate": final_gate,
        },
    )

    # Last write wins: a re-run packet supersedes its earlier blocked/failed record.
    deduped_packets: dict[str, dict[str, Any]] = {}
    for item in packet_results:
        deduped_packets[str(item.get("packet_id"))] = item

    result = {
        "status": status,
        "runner_version": RUNNER_VERSION,
        "execution_mode": mode,
        "claim_level": _claim_level(mode, status=status),
        "pipeline_id": pipeline_id,
        "route_receipt_id": decision.get("receipt_id"),
        "handoff_dir": handoff_dir,
        "journal": _relative_to_project(project, journal),
        "max_workers": max_parallel,
        "sessions_started": started_sessions,
        "packet_statuses": packet_statuses,
        "attempts": attempt,
        "packets": sorted(deduped_packets.values(), key=lambda item: (item.get("stage_order") or 0, item.get("packet_id") or "")),
        "final_gate": final_gate,
        "execution_harness": execution_harness,
    }
    hub_invocations = decision.get("hub_invocations")
    if isinstance(hub_invocations, list):
        result["hub_invocations"] = [
            {
                "status": item.get("status"),
                "slug": item.get("slug"),
                "execution_id": item.get("execution_id"),
                "package_hash": ((item.get("output") or {}).get("package_hash") if isinstance(item.get("output"), Mapping) else None),
            }
            for item in hub_invocations
            if isinstance(item, Mapping)
        ]
    return result


def _run_packet(
    packet: dict[str, Any],
    *,
    project: Path,
    home: Path,
    journal: Path,
    parent_receipt_id: str,
    pipeline_id: str,
    group_id: str,
    executor_command: str | None,
    verifier_command: str | None,
    execute_card_commands: bool,
    timeout_seconds: int,
    user_query: str = "",
    work_brief: dict[str, Any] | None = None,
    execution_harness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Claim, restore, or execute one packet without duplicating side effects."""

    packet_id = str(packet["packet_id"])
    run_journal = RunJournal(journal)
    with run_journal.packet_claim(packet_id, timeout_seconds=timeout_seconds) as claimed:
        if not claimed:
            return _inflight_packet_result(
                packet,
                project=project,
                pipeline_id=pipeline_id,
                group_id=group_id,
            )
        restored = _restore_passing_packet_result(
            run_journal.latest_packet_results(pipeline_id).get(packet_id),
            packet=packet,
            pipeline_id=pipeline_id,
            project=project,
            mode=_execution_mode(executor_command, execute_card_commands),
            executor_command=executor_command,
            verifier_command=verifier_command,
            user_query=user_query,
            work_brief=work_brief,
            execution_harness=execution_harness or goal_ultracode_harness(),
        )
        if restored is not None:
            return restored
        return _run_packet_claimed(
            packet,
            project=project,
            home=home,
            journal=journal,
            parent_receipt_id=parent_receipt_id,
            pipeline_id=pipeline_id,
            group_id=group_id,
            executor_command=executor_command,
            verifier_command=verifier_command,
            execute_card_commands=execute_card_commands,
            timeout_seconds=timeout_seconds,
            user_query=user_query,
            work_brief=work_brief,
            execution_harness=execution_harness,
        )


def _packet_session_id(packet: Mapping[str, Any]) -> str | None:
    session = packet.get("session_hint") or {}
    if session.get("selection_status") in {"no_available_session", "invalid_session_inventory"} or (
        session.get("selection_status") == "policy_unresolved" and not session.get("session_id")
    ):
        return None
    return str(session.get("session_id") or "host:primary")


def _run_packet_claimed(
    packet: dict[str, Any],
    *,
    project: Path,
    home: Path,
    journal: Path,
    parent_receipt_id: str,
    pipeline_id: str,
    group_id: str,
    executor_command: str | None,
    verifier_command: str | None,
    execute_card_commands: bool,
    timeout_seconds: int,
    user_query: str = "",
    work_brief: dict[str, Any] | None = None,
    execution_harness: dict[str, Any] | None = None,
) -> dict[str, Any]:
    packet_id = str(packet["packet_id"])
    write_scope = _resolve_project_path(project, str(packet.get("write_scope") or f".agentlas/pipeline/{pipeline_id}/{packet_id}/"))
    write_scope.mkdir(parents=True, exist_ok=True)
    packet_file = write_scope / "packet.json"
    stdout_file = write_scope / "stdout.log"
    stderr_file = write_scope / "stderr.log"
    verifier_stdout_file = write_scope / "verifier-stdout.log"
    verifier_stderr_file = write_scope / "verifier-stderr.log"
    result_file = write_scope / "packet-result.json"
    verification_receipt_file = write_scope / "verification-receipt.json"
    try:
        verification_receipt_file.unlink()
    except FileNotFoundError:
        pass
    session = packet.get("session_hint") or {}
    session_id = _packet_session_id(packet)
    mode = _execution_mode(executor_command, execute_card_commands)
    resume_identity = _packet_resume_identity(
        packet,
        mode=mode,
        executor_command=executor_command,
        verifier_command=verifier_command,
        user_query=user_query,
        work_brief=work_brief,
        execution_harness=execution_harness or goal_ultracode_harness(),
    )
    started_at = utc_now()
    execution_receipt_id = uuid.uuid4().hex[:16]
    selection_status = session.get("selection_status")
    blocked_selection = selection_status in {"no_available_session", "invalid_session_inventory", "policy_unresolved"}

    packet_contract = {
        "runner_version": RUNNER_VERSION,
        "packet": packet,
        "pipeline_id": pipeline_id,
        "parallel_group": group_id,
        "session_hint": session,
        "write_scope": str(write_scope),
        "data_policy": packet.get("data_policy") or [],
        "execution_harness": execution_harness or goal_ultracode_harness(),
        "verification_receipt": {
            "schema_version": VERIFICATION_RECEIPT_SCHEMA,
            "path": str(verification_receipt_file),
            "writer": "separate_verifier_command",
            "required_fields": {
                "packet_id": packet_id,
                "status": "passed",
                "execution_receipt_id": execution_receipt_id,
                "verification_nonce": "runner-issued after executor exit",
                "verifier.id": "non-empty stable verifier identity",
                "verifier.command_sha256": "runner-validated verifier command digest",
                "verifier.status": "passed",
                "verifier.evidence": "non-empty artifact path + sha256 list",
            },
        },
    }
    try:
        from agentlas_cloud.context_map import context_slice

        packet_task = "\n".join(
            value
            for value in (
                user_query,
                str(packet.get("objective") or ""),
                str(packet.get("description") or ""),
                str(packet.get("canonical_command") or ""),
            )
            if value
        )
        packet_contract["context_slice"] = context_slice(
            project,
            packet_task,
            targets=[str(packet.get("write_scope") or "")],
            refresh=False,
        )
        packet_contract["context_slice_boundary"] = {
            "network_transfer": "denied",
            "scope": "local_executor_only",
        }
    except Exception:
        packet_contract["context_slice_status"] = "unavailable"
    if user_query:
        # This file is a private local executor contract, not a Hub receipt.
        # An external executor cannot perform the packet if the actual goal is
        # available only as a truncated substring inside grounding commands.
        packet_contract["execution_goal"] = {
            "request": user_query,
            "source": "local_user_query",
            "scope": "local_executor_only",
        }
    if work_brief is not None:
        packet_contract["work_brief"] = work_brief
    atomic_write_json(packet_file, packet_contract)
    _append_journal(
        journal,
        {
            "event": "packet_started",
            "pipeline_id": pipeline_id,
            "packet_id": packet_id,
            "stage": packet.get("stage"),
            "session_id": session_id,
            "parallel_group": group_id,
            "write_scope": _relative_to_project(project, write_scope),
            "execution_mode": mode,
        },
    )

    packet_for_execution = dict(packet)
    loop_spec = packet.get("loop") if isinstance(packet.get("loop"), dict) else None
    if blocked_selection:
        if mode == "materialize":
            stdout_file.write_text("packet contract materialized; no external executor configured\n", encoding="utf-8")
            stderr_file.write_text("", encoding="utf-8")
            completed = {"ok": True, "materialized": True, "detail": "packet_contract_materialized", "returncode": 0}
        else:
            completed = {"ok": False, "detail": selection_status, "returncode": None}
    elif loop_spec and str(loop_spec.get("goal_command") or "").strip():
        # The packet declared a goal loop: re-run it until the goal verifies,
        # guarded against stalls/runaway/transient failures (goal_loop).
        completed = _run_packet_goal_loop(
            packet_for_execution,
            project=project,
            write_scope=write_scope,
            packet_file=packet_file,
            stdout_file=stdout_file,
            stderr_file=stderr_file,
            verification_receipt_file=verification_receipt_file,
            executor_command=executor_command,
            verifier_command=verifier_command,
            execute_card_commands=execute_card_commands,
            timeout_seconds=timeout_seconds,
            execution_harness=execution_harness,
            execution_receipt_id=execution_receipt_id,
            verifier_stdout_file=verifier_stdout_file,
            verifier_stderr_file=verifier_stderr_file,
        )
    else:
        completed = _execute_packet_command(
            packet_for_execution,
            project=project,
            write_scope=write_scope,
            packet_file=packet_file,
            stdout_file=stdout_file,
            stderr_file=stderr_file,
            verification_receipt_file=verification_receipt_file,
            executor_command=executor_command,
            verifier_command=verifier_command,
            execute_card_commands=execute_card_commands,
            timeout_seconds=timeout_seconds,
            execution_harness=execution_harness,
            execution_receipt_id=execution_receipt_id,
            verifier_stdout_file=verifier_stdout_file,
            verifier_stderr_file=verifier_stderr_file,
        )
    if completed.get("materialized"):
        status = "materialized"
    elif completed.get("verified"):
        status = "passing"
    elif completed.get("ok"):
        status = "executed_unverified"
    else:
        status = "blocked"
    detail = str(completed["detail"])
    result = {
        "runner_version": RUNNER_VERSION,
        "execution_receipt_id": execution_receipt_id,
        "packet_id": packet_id,
        "pipeline_id": pipeline_id,
        "stage": packet.get("stage"),
        "stage_order": packet.get("stage_order"),
        "card": packet.get("card"),
        "session_id": session_id,
        "parallel_group": group_id,
        "execution_mode": mode,
        "status": status,
        "detail": detail,
        "started_at": started_at,
        "finished_at": utc_now(),
        "write_scope": _relative_to_project(project, write_scope),
        "packet_file": _relative_to_project(project, packet_file),
        "result_file": _relative_to_project(project, result_file),
        "stdout_file": _relative_to_project(project, stdout_file),
        "stderr_file": _relative_to_project(project, stderr_file),
        "verifier_stdout_file": _relative_to_project(project, verifier_stdout_file),
        "verifier_stderr_file": _relative_to_project(project, verifier_stderr_file),
        "returncode": completed.get("returncode"),
        "resume_identity": resume_identity,
    }
    if completed.get("verification_receipt") is not None:
        result["verification_receipt"] = completed["verification_receipt"]
        result["verification_receipt_sha256"] = _file_sha256(verification_receipt_file)
    if completed.get("goal_loop") is not None:
        result["goal_loop"] = completed["goal_loop"]
    atomic_write_json(result_file, result)
    record_execution(
        execution_receipt_id,
        str(packet.get("card") or "unknown"),
        status,
        home=home,
        detail=detail,
        pipeline_id=pipeline_id,
        packet_id=packet_id,
        stage_order=_int_or_none(packet.get("stage_order")),
        session_id=session_id,
        parallel_group=group_id,
        parent_receipt_id=parent_receipt_id or None,
    )
    _append_journal(journal, {"event": "packet_finished", **result})
    return result


def _execute_packet_command(
    packet: Mapping[str, Any],
    *,
    project: Path,
    write_scope: Path,
    packet_file: Path,
    stdout_file: Path,
    stderr_file: Path,
    executor_command: str | None,
    verifier_command: str | None,
    execute_card_commands: bool,
    timeout_seconds: int,
    verification_receipt_file: Path,
    execution_receipt_id: str,
    verifier_stdout_file: Path,
    verifier_stderr_file: Path,
    execution_harness: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if executor_command:
        completed = _run_subprocess(
            executor_command,
            packet,
            project=project,
            write_scope=write_scope,
            packet_file=packet_file,
            stdout_file=stdout_file,
            stderr_file=stderr_file,
            timeout_seconds=timeout_seconds,
            execution_harness=execution_harness,
        )
        return _verify_completed_execution(
            completed,
            executor_command=executor_command,
            verifier_command=verifier_command,
            packet=packet,
            project=project,
            write_scope=write_scope,
            packet_file=packet_file,
            verification_receipt_file=verification_receipt_file,
            verifier_stdout_file=verifier_stdout_file,
            verifier_stderr_file=verifier_stderr_file,
            execution_receipt_id=execution_receipt_id,
            timeout_seconds=timeout_seconds,
            execution_harness=execution_harness,
        )

    if execute_card_commands:
        command = str(packet.get("canonical_command") or "").strip()
        if not command:
            stdout_file.write_text("", encoding="utf-8")
            stderr_file.write_text("card has no canonical_command\n", encoding="utf-8")
            return {"ok": False, "detail": "missing canonical_command", "returncode": None}
        if command.startswith("/"):
            stdout_file.write_text("", encoding="utf-8")
            stderr_file.write_text(
                f"{command} is a runtime slash command, not a shell command. Use --executor-command to bridge this runtime.\n",
                encoding="utf-8",
            )
            return {"ok": False, "detail": "slash_command_requires_runtime_adapter", "returncode": None}
        completed = _run_subprocess(
            command,
            packet,
            project=project,
            write_scope=write_scope,
            packet_file=packet_file,
            stdout_file=stdout_file,
            stderr_file=stderr_file,
            timeout_seconds=timeout_seconds,
            execution_harness=execution_harness,
        )
        return _verify_completed_execution(
            completed,
            executor_command=command,
            verifier_command=verifier_command,
            packet=packet,
            project=project,
            write_scope=write_scope,
            packet_file=packet_file,
            verification_receipt_file=verification_receipt_file,
            verifier_stdout_file=verifier_stdout_file,
            verifier_stderr_file=verifier_stderr_file,
            execution_receipt_id=execution_receipt_id,
            timeout_seconds=timeout_seconds,
            execution_harness=execution_harness,
        )

    stdout_file.write_text("packet contract materialized; no external executor configured\n", encoding="utf-8")
    stderr_file.write_text("", encoding="utf-8")
    return {
        "ok": True,
        "materialized": True,
        "detail": "packet_contract_materialized",
        "returncode": 0,
    }


def _run_packet_goal_loop(
    packet: Mapping[str, Any],
    *,
    project: Path,
    write_scope: Path,
    packet_file: Path,
    stdout_file: Path,
    stderr_file: Path,
    executor_command: str | None,
    verifier_command: str | None = None,
    execute_card_commands: bool,
    timeout_seconds: int,
    verification_receipt_file: Path | None = None,
    execution_receipt_id: str | None = None,
    verifier_stdout_file: Path | None = None,
    verifier_stderr_file: Path | None = None,
    execution_harness: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Run a packet as a goal-seeking loop (`goal_loop.run_goal_loop`).

    Activated when the packet declares ``loop: {goal_command, ...}``. Each
    iteration runs the packet's normal command once, then the goal condition
    (``goal_command``, run in the project dir) decides whether the loop can stop
    (exit 0). Its stdout doubles as the progress signal, so a task that keeps
    advancing is sustained while a flatlined one trips stall detection. The goal
    condition is not independent verification: only a distinct verifier with a
    valid artifact receipt may set ``verified``. A failing iteration is a
    transient failure (retried with backoff), not fatal — the loop is hardened
    against breaking, runaway, and false-success.
    """

    if verification_receipt_file is None:
        verification_receipt_file = write_scope / "verification-receipt.json"
    if execution_receipt_id is None:
        execution_receipt_id = uuid.uuid4().hex[:16]
    if verifier_stdout_file is None:
        verifier_stdout_file = write_scope / "verifier-stdout.log"
    if verifier_stderr_file is None:
        verifier_stderr_file = write_scope / "verifier-stderr.log"

    spec = packet.get("loop") if isinstance(packet.get("loop"), dict) else {}
    goal_command = str(spec.get("goal_command") or "").strip()
    journal = RunJournal(write_scope / "goal-loop-journal.jsonl")
    config = GoalLoopConfig(
        max_iterations=_positive_int(spec.get("max_iterations"), 10),
        stall_window=_positive_int(spec.get("stall_window"), 3),
        max_consecutive_failures=_positive_int(spec.get("max_consecutive_failures"), 3),
        backoff_base=float(spec.get("backoff_base") or 0.0),
    )

    last_completed: dict[str, Any] = {}

    def iterate(state: Any, iteration: int) -> tuple[Any, str]:
        nonlocal last_completed
        completed = _execute_packet_command(
            packet,
            project=project,
            write_scope=write_scope,
            packet_file=packet_file,
            stdout_file=stdout_file,
            stderr_file=stderr_file,
            verification_receipt_file=verification_receipt_file,
            executor_command=executor_command,
            verifier_command=verifier_command,
            execute_card_commands=execute_card_commands,
            timeout_seconds=timeout_seconds,
            execution_harness=execution_harness,
            execution_receipt_id=execution_receipt_id,
            verifier_stdout_file=verifier_stdout_file,
            verifier_stderr_file=verifier_stderr_file,
        )
        if not completed.get("ok"):
            raise RuntimeError(str(completed.get("detail") or "iteration_failed"))
        last_completed = completed
        check = _run_goal_check(goal_command, project=project, timeout_seconds=timeout_seconds)
        progress = f"goal_rc={check.get('returncode')}:{_short_digest(check.get('stdout') or '')}"
        return {"completed": completed, "check": check}, progress

    def goal(state: Any) -> tuple[bool, str | None]:
        check = (state or {}).get("check") or {}
        if check.get("returncode") == 0:
            return True, f"goal verifier `{goal_command}` passed (exit 0)"
        return False, None

    outcome = run_goal_loop(iterate=iterate, goal=goal, journal=journal, config=config)
    detail = f"goal_loop:{outcome.outcome}:{outcome.iterations}it"
    if outcome.detail:
        detail = f"{detail}:{outcome.detail}"
    independently_verified = bool(outcome.reached_goal and last_completed.get("verified"))
    if outcome.reached_goal and not independently_verified:
        detail = f"{detail}:independent_packet_verification_missing"
    return {
        "ok": outcome.reached_goal,
        "verified": independently_verified,
        "detail": detail,
        "returncode": 0 if outcome.reached_goal else 1,
        "goal_loop": outcome.as_dict(),
        "verification_receipt": (
            last_completed.get("verification_receipt") if independently_verified else None
        ),
    }


def _run_goal_check(command: str, *, project: Path, timeout_seconds: int) -> dict[str, Any]:
    """Run a packet's goal verifier in the project dir; exit 0 means goal met."""

    scratch = Path(tempfile.mkdtemp(prefix="stormbreaker-goal-"))
    try:
        returncode = _run_bounded_shell(
            command,
            cwd=project,
            env=os.environ.copy(),
            timeout=timeout_seconds,
            stdout_file=scratch / "stdout.log",
            stderr_file=scratch / "stderr.log",
            label="goal check",
        )
        if returncode is None:
            return {"returncode": None, "stdout": ""}
        stdout = (scratch / "stdout.log").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"returncode": None, "stdout": ""}
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return {"returncode": returncode, "stdout": stdout}


def _short_digest(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()[:12]


def _stormbreaker_worker_process_options(platform_name: str | None = None) -> dict[str, int]:
    """Keep packet executors out of the host's Windows console signal group."""

    target = os.name if platform_name is None else platform_name
    return no_console_window(target)


# Per evidence file. Executor output streams to disk, never into memory; past
# this size only the head and tail are kept (a stream-json agent can emit
# hundreds of MB over one 900 s packet).
STORMBREAKER_OUTPUT_CAP_BYTES = 16 * 1024 * 1024
_STORMBREAKER_KILL_GRACE_SECONDS = 5.0


def _process_group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _terminate_process_tree(process: subprocess.Popen, grace_seconds: float = _STORMBREAKER_KILL_GRACE_SECONDS) -> None:
    """End a packet shell and everything it started. Bounded; never raises."""

    if os.name == "nt":
        # taskkill /T walks the parent/child tree, so no process group is
        # needed (workers deliberately get none, see the options above).
        try:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=grace_seconds * 2,
                check=False,
                **_stormbreaker_worker_process_options(),
            )
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired:
            pass
        return
    pgid = process.pid  # start_new_session: the shell leads its own group
    try:
        os.killpg(pgid, signal.SIGTERM)
    except OSError:
        pass
    deadline = time.monotonic() + grace_seconds
    while time.monotonic() < deadline:
        process.poll()  # reap the shell so a zombie leader does not keep the group alive
        if not _process_group_alive(pgid):
            break
        time.sleep(0.1)
    else:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except OSError:
            pass
    try:
        process.wait(timeout=grace_seconds)
    except subprocess.TimeoutExpired:
        pass


def _cap_output_file(path: Path, cap_bytes: int) -> None:
    """Cut an oversized evidence file down to its head and tail. Never raises."""

    partial = path.with_name(path.name + ".partial")
    try:
        size = path.stat().st_size
        if size <= cap_bytes:
            return
        keep = max(0, cap_bytes - 128)
        head_len = keep // 2
        tail_len = keep - head_len
        with open(path, "rb") as handle:
            head = handle.read(head_len)
            handle.seek(size - tail_len)
            tail = handle.read(tail_len)
        marker = f"\n[stormbreaker: {size - head_len - tail_len} bytes omitted]\n".encode("utf-8")
        partial.write_bytes(head + marker + tail)
        os.replace(partial, path)
    except OSError:
        try:
            partial.unlink()
        except OSError:
            pass


def _run_bounded_shell(
    command: str,
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout: int,
    stdout_file: Path,
    stderr_file: Path,
    label: str = "command",
    cap_bytes: int | None = None,
) -> int | None:
    """Run a packet shell command; return its exit code, or None on timeout.

    subprocess.run(shell=True, timeout=...) killed only /bin/sh, so the real
    agent kept writing into the write scope while the replan started another,
    and its TimeoutExpired carried bytes that crashed the str writer. Here the
    shell leads its own process group (POSIX) or tree (Windows): a timeout ends
    all of it, and nothing it started outlives the packet. Output streams
    straight into the evidence files and is capped to head and tail.
    Raises OSError when the shell cannot start.
    """

    cap = STORMBREAKER_OUTPUT_CAP_BYTES if cap_bytes is None else cap_bytes
    options: dict[str, Any] = dict(_stormbreaker_worker_process_options())
    if os.name != "nt":
        options["start_new_session"] = True
    with open(stdout_file, "wb") as stdout, open(stderr_file, "wb") as stderr:
        process = subprocess.Popen(
            command,
            shell=True,
            cwd=str(cwd),
            env=dict(env),
            stdout=stdout,
            stderr=stderr,
            **options,
        )
        try:
            returncode: int | None = process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _terminate_process_tree(process)
            returncode = None
        except BaseException:
            _terminate_process_tree(process)
            raise
        else:
            if os.name != "nt" and _process_group_alive(process.pid):
                _terminate_process_tree(process)
    _cap_output_file(stdout_file, cap)
    _cap_output_file(stderr_file, cap)
    if returncode is None:
        with open(stderr_file, "a", encoding="utf-8") as handle:
            handle.write(f"\n{label} timed out after {timeout}s\n")
    return returncode


def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 1 else default


def _run_subprocess(
    command: str,
    packet: Mapping[str, Any],
    *,
    project: Path,
    write_scope: Path,
    packet_file: Path,
    stdout_file: Path,
    stderr_file: Path,
    timeout_seconds: int,
    execution_harness: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    env = os.environ.copy()
    harness = execution_harness or goal_ultracode_harness()
    env.update(
        {
            "STORMBREAKER_PACKET_ID": str(packet.get("packet_id") or ""),
            "STORMBREAKER_STAGE": str(packet.get("stage") or ""),
            "STORMBREAKER_STAGE_ORDER": str(packet.get("stage_order") or ""),
            "STORMBREAKER_CARD_ID": str(packet.get("card") or ""),
            "STORMBREAKER_CANONICAL_COMMAND": str(packet.get("canonical_command") or ""),
            "STORMBREAKER_WRITE_SCOPE": str(write_scope),
            "STORMBREAKER_PACKET_FILE": str(packet_file),
            "STORMBREAKER_PROJECT_DIR": str(project),
            "STORMBREAKER_HARNESS_ID": str(harness.get("harness_id") or ""),
            "STORMBREAKER_HARNESS_MODE": str(harness.get("mode") or ""),
            "STORMBREAKER_HARNESS_PROMPT_SHA256": str(harness.get("prompt_sha256") or ""),
            "STORMBREAKER_HARNESS_SYSTEM_PROMPT": str(harness.get("system_prompt") or ""),
        }
    )
    try:
        returncode = _run_bounded_shell(
            command,
            cwd=project,
            env=env,
            timeout=timeout_seconds,
            stdout_file=stdout_file,
            stderr_file=stderr_file,
        )
    except OSError as exc:
        stdout_file.write_text("", encoding="utf-8")
        stderr_file.write_text(str(exc), encoding="utf-8")
        return {"ok": False, "detail": f"executor_os_error:{exc}", "returncode": None}
    if returncode is None:
        return {"ok": False, "detail": f"executor_timeout:{timeout_seconds}s", "returncode": None}

    if returncode == 0:
        return {
            "ok": True,
            "verified": False,
            "detail": "executor_completed_verification_required",
            "returncode": returncode,
        }
    return {"ok": False, "detail": f"executor_failed:{returncode}", "returncode": returncode}


def _verify_completed_execution(
    completed: Mapping[str, Any],
    *,
    executor_command: str,
    verifier_command: str | None,
    packet: Mapping[str, Any],
    project: Path,
    write_scope: Path,
    packet_file: Path,
    verification_receipt_file: Path,
    verifier_stdout_file: Path,
    verifier_stderr_file: Path,
    execution_receipt_id: str,
    timeout_seconds: int,
    execution_harness: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Run a separately attributable verifier after a successful executor."""

    if not completed.get("ok"):
        return dict(completed)
    if not verifier_command:
        return {
            **dict(completed),
            "verified": False,
            "detail": "executor_completed_unverified:verifier_command_missing",
        }
    if verifier_command.strip() == executor_command.strip():
        return {
            **dict(completed),
            "verified": False,
            "detail": "executor_completed_unverified:verifier_not_separately_attributable",
        }

    # Anything the executor placed at the documented path is untrusted. Delete
    # it before minting the nonce that is disclosed only to the verifier process.
    try:
        verification_receipt_file.unlink()
    except FileNotFoundError:
        pass
    verification_nonce = uuid.uuid4().hex
    executor_digest = hashlib.sha256(executor_command.encode("utf-8")).hexdigest()
    verifier_digest = hashlib.sha256(verifier_command.encode("utf-8")).hexdigest()
    env = os.environ.copy()
    harness = execution_harness or goal_ultracode_harness()
    env.update(
        {
            "STORMBREAKER_PACKET_ID": str(packet.get("packet_id") or ""),
            "STORMBREAKER_WRITE_SCOPE": str(write_scope),
            "STORMBREAKER_PACKET_FILE": str(packet_file),
            "STORMBREAKER_PROJECT_DIR": str(project),
            "STORMBREAKER_EXECUTION_RECEIPT_ID": execution_receipt_id,
            "STORMBREAKER_EXECUTOR_COMMAND_SHA256": executor_digest,
            "STORMBREAKER_VERIFICATION_NONCE": verification_nonce,
            "STORMBREAKER_VERIFIER_COMMAND_SHA256": verifier_digest,
            "STORMBREAKER_VERIFICATION_RECEIPT_FILE": str(verification_receipt_file),
            "STORMBREAKER_HARNESS_ID": str(harness.get("harness_id") or ""),
            "STORMBREAKER_HARNESS_PROMPT_SHA256": str(harness.get("prompt_sha256") or ""),
        }
    )
    try:
        verifier_returncode = _run_bounded_shell(
            verifier_command,
            cwd=project,
            env=env,
            timeout=timeout_seconds,
            stdout_file=verifier_stdout_file,
            stderr_file=verifier_stderr_file,
            label="verifier",
        )
    except OSError as exc:
        verifier_stdout_file.write_text("", encoding="utf-8")
        verifier_stderr_file.write_text(str(exc), encoding="utf-8")
        return {**dict(completed), "verified": False, "detail": f"verifier_os_error:{exc}"}
    if verifier_returncode is None:
        return {**dict(completed), "verified": False, "detail": f"verifier_timeout:{timeout_seconds}s"}

    if verifier_returncode != 0:
        return {
            **dict(completed),
            "verified": False,
            "detail": f"verifier_failed:{verifier_returncode}",
        }
    receipt, receipt_error = _read_passing_verification_receipt(
        verification_receipt_file,
        packet_id=str(packet.get("packet_id") or ""),
        execution_receipt_id=execution_receipt_id,
        verification_nonce=verification_nonce,
        verifier_command_sha256=verifier_digest,
        project=project,
        write_scope=write_scope,
    )
    if receipt is None:
        return {
            **dict(completed),
            "verified": False,
            "detail": f"executor_completed_unverified:{receipt_error}",
        }
    return {
        **dict(completed),
        "verified": True,
        "detail": "executor_completed_and_independent_verification_passed",
        "verification_receipt": receipt,
    }


def _read_passing_verification_receipt(
    path: Path,
    *,
    packet_id: str,
    execution_receipt_id: str,
    verification_nonce: str,
    verifier_command_sha256: str,
    project: Path,
    write_scope: Path,
) -> tuple[dict[str, Any] | None, str]:
    """Validate verifier attribution and every declared artifact digest."""

    if not path.is_file():
        return None, "verification_receipt_missing"
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None, "verification_receipt_unreadable"
    if not isinstance(receipt, dict):
        return None, "verification_receipt_not_object"
    if receipt.get("schema_version") != VERIFICATION_RECEIPT_SCHEMA:
        return None, "verification_receipt_schema_mismatch"
    if str(receipt.get("packet_id") or "") != packet_id:
        return None, "verification_receipt_packet_mismatch"
    if str(receipt.get("execution_receipt_id") or "") != execution_receipt_id:
        return None, "verification_receipt_execution_mismatch"
    if str(receipt.get("verification_nonce") or "") != verification_nonce:
        return None, "verification_receipt_nonce_mismatch"
    if receipt.get("status") != "passed":
        return None, "verification_receipt_not_passed"
    verifier = receipt.get("verifier")
    if not isinstance(verifier, Mapping) or verifier.get("status") != "passed":
        return None, "verification_receipt_verifier_not_passed"
    if not str(verifier.get("id") or "").strip():
        return None, "verification_receipt_verifier_identity_missing"
    if str(verifier.get("command_sha256") or "") != verifier_command_sha256:
        return None, "verification_receipt_verifier_command_mismatch"
    evidence = verifier.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        return None, "verification_receipt_evidence_missing"
    for item in evidence:
        if not isinstance(item, Mapping) or item.get("kind") != "artifact":
            return None, "verification_receipt_evidence_invalid"
        raw_path = str(item.get("path") or "").strip()
        expected_digest = str(item.get("sha256") or "").strip().lower()
        if not raw_path or len(expected_digest) != 64 or any(ch not in "0123456789abcdef" for ch in expected_digest):
            return None, "verification_receipt_evidence_invalid"
        try:
            evidence_path = _resolve_project_path(project, raw_path)
        except ValueError:
            return None, "verification_receipt_evidence_escaped_project"
        try:
            evidence_path.relative_to(write_scope)
        except ValueError:
            return None, "verification_receipt_evidence_outside_write_scope"
        if not evidence_path.is_file():
            return None, "verification_receipt_evidence_missing_file"
        digest = hashlib.sha256()
        try:
            with evidence_path.open("rb") as handle:
                for block in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(block)
        except OSError:
            return None, "verification_receipt_evidence_unreadable"
        if digest.hexdigest() != expected_digest:
            return None, "verification_receipt_evidence_digest_mismatch"
    return receipt, "verification_receipt_passed"


def _packet_resume_identity(
    packet: Mapping[str, Any],
    *,
    mode: str,
    executor_command: str | None,
    verifier_command: str | None,
    user_query: str,
    work_brief: Mapping[str, Any] | None,
    execution_harness: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind a resumable result to every input that can change packet work."""

    return {
        "schema_version": "stormbreaker.packet-resume-identity.v1",
        "packet_sha256": _canonical_sha256(packet),
        "execution_mode": mode,
        "executor_command_sha256": _text_sha256(executor_command),
        "verifier_command_sha256": _text_sha256(verifier_command),
        "research_evidence": False,
        "research_options_sha256": _NO_RESEARCH_OPTIONS_SHA256,
        "user_query_sha256": _text_sha256(user_query),
        "work_brief_sha256": _canonical_sha256(work_brief or {}),
        "harness_id": str(execution_harness.get("harness_id") or ""),
        "harness_prompt_sha256": str(execution_harness.get("prompt_sha256") or ""),
    }


def _restore_passing_packet_results(
    run_journal: RunJournal,
    *,
    packet_by_id: Mapping[str, dict[str, Any]],
    pipeline_id: str,
    project: Path,
    mode: str,
    executor_command: str | None,
    verifier_command: str | None,
    user_query: str,
    work_brief: Mapping[str, Any] | None,
    execution_harness: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    latest = run_journal.latest_packet_results(pipeline_id)
    restored: dict[str, dict[str, Any]] = {}
    for packet_id, packet in packet_by_id.items():
        result = _restore_passing_packet_result(
            latest.get(packet_id),
            packet=packet,
            pipeline_id=pipeline_id,
            project=project,
            mode=mode,
            executor_command=executor_command,
            verifier_command=verifier_command,
            user_query=user_query,
            work_brief=work_brief,
            execution_harness=execution_harness,
        )
        if result is not None:
            restored[packet_id] = result
    return restored


def _restore_passing_packet_result(
    journal_result: Mapping[str, Any] | None,
    *,
    packet: Mapping[str, Any],
    pipeline_id: str,
    project: Path,
    mode: str,
    executor_command: str | None,
    verifier_command: str | None,
    user_query: str,
    work_brief: Mapping[str, Any] | None,
    execution_harness: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Restore only a current, journaled, independently verified packet."""

    packet_id = str(packet.get("packet_id") or "")
    if not isinstance(journal_result, Mapping):
        return None
    if journal_result.get("status") != "passing":
        return None
    if str(journal_result.get("pipeline_id") or "") != pipeline_id:
        return None
    if str(journal_result.get("packet_id") or "") != packet_id:
        return None

    expected_identity = _packet_resume_identity(
        packet,
        mode=mode,
        executor_command=executor_command,
        verifier_command=verifier_command,
        user_query=user_query,
        work_brief=work_brief,
        execution_harness=execution_harness,
    )
    if journal_result.get("resume_identity") != expected_identity:
        return None

    write_scope = _resolve_project_path(
        project,
        str(packet.get("write_scope") or f".agentlas/pipeline/{pipeline_id}/{packet_id}/"),
    )
    result_file = write_scope / "packet-result.json"
    packet_file = write_scope / "packet.json"
    receipt_file = write_scope / "verification-receipt.json"
    try:
        result = json.loads(result_file.read_text(encoding="utf-8"))
        packet_contract = json.loads(packet_file.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return None
    if not isinstance(result, dict) or not isinstance(packet_contract, dict):
        return None
    if packet_contract.get("packet") != dict(packet):
        return None
    if result.get("status") != "passing" or result.get("resume_identity") != expected_identity:
        return None
    execution_receipt_id = str(result.get("execution_receipt_id") or "")
    if not execution_receipt_id or execution_receipt_id != str(journal_result.get("execution_receipt_id") or ""):
        return None
    receipt_digest = _file_sha256(receipt_file)
    if not receipt_digest:
        return None
    if receipt_digest != str(result.get("verification_receipt_sha256") or ""):
        return None
    if receipt_digest != str(journal_result.get("verification_receipt_sha256") or ""):
        return None
    stored_receipt = result.get("verification_receipt")
    if not isinstance(stored_receipt, Mapping):
        return None
    verification_nonce = str(stored_receipt.get("verification_nonce") or "")
    verifier_digest = _text_sha256(verifier_command)
    receipt, _ = _read_passing_verification_receipt(
        receipt_file,
        packet_id=packet_id,
        execution_receipt_id=execution_receipt_id,
        verification_nonce=verification_nonce,
        verifier_command_sha256=verifier_digest,
        project=project,
        write_scope=write_scope,
    )
    if receipt is None or receipt != dict(stored_receipt):
        return None
    return {**result, "resumed": True, "resume_source": "journal_and_verified_artifacts"}


def _inflight_packet_result(
    packet: Mapping[str, Any],
    *,
    project: Path,
    pipeline_id: str,
    group_id: str,
) -> dict[str, Any]:
    packet_id = str(packet.get("packet_id") or "")
    write_scope = _resolve_project_path(
        project,
        str(packet.get("write_scope") or f".agentlas/pipeline/{pipeline_id}/{packet_id}/"),
    )
    return {
        "runner_version": RUNNER_VERSION,
        "packet_id": packet_id,
        "pipeline_id": pipeline_id,
        "stage": packet.get("stage"),
        "stage_order": packet.get("stage_order"),
        "card": packet.get("card"),
        "session_id": _packet_session_id(packet),
        "parallel_group": group_id,
        "execution_mode": "resume_wait",
        "status": "blocked",
        "detail": "packet_claim_timeout:another_runner_still_owns_packet",
        "write_scope": _relative_to_project(project, write_scope),
        "resumed": True,
    }


def _canonical_sha256(value: Any) -> str:
    encoded = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _text_sha256(value: str | None) -> str:
    return hashlib.sha256((value or "").encode("utf-8")).hexdigest()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
    except OSError:
        return ""
    return digest.hexdigest()


def _blocked_packet_result(
    packet: Mapping[str, Any],
    *,
    project: Path,
    journal: Path,
    home: Path,
    parent_receipt_id: str,
    detail: str,
    pipeline_id: str,
    group_id: str,
) -> dict[str, Any]:
    packet_id = str(packet["packet_id"])
    write_scope = _resolve_project_path(project, str(packet.get("write_scope") or f".agentlas/pipeline/{pipeline_id}/{packet_id}/"))
    write_scope.mkdir(parents=True, exist_ok=True)
    execution_receipt_id = uuid.uuid4().hex[:16]
    result = {
        "runner_version": RUNNER_VERSION,
        "execution_receipt_id": execution_receipt_id,
        "packet_id": packet_id,
        "pipeline_id": pipeline_id,
        "stage": packet.get("stage"),
        "stage_order": packet.get("stage_order"),
        "card": packet.get("card"),
        "session_id": _packet_session_id(packet),
        "parallel_group": group_id,
        "execution_mode": "dependency_gate",
        "status": "blocked",
        "detail": detail,
        "started_at": utc_now(),
        "finished_at": utc_now(),
        "write_scope": _relative_to_project(project, write_scope),
        "packet_file": _relative_to_project(project, write_scope / "packet.json"),
        "result_file": _relative_to_project(project, write_scope / "packet-result.json"),
    }
    atomic_write_json(write_scope / "packet.json", {"runner_version": RUNNER_VERSION, "packet": packet, "blocked_by": detail})
    atomic_write_json(write_scope / "packet-result.json", result)
    record_execution(
        execution_receipt_id,
        str(packet.get("card") or "unknown"),
        "blocked",
        home=home,
        detail=detail,
        pipeline_id=pipeline_id,
        packet_id=packet_id,
        stage_order=_int_or_none(packet.get("stage_order")),
        session_id=result["session_id"],
        parallel_group=group_id,
        parent_receipt_id=parent_receipt_id or None,
    )
    _append_journal(journal, {"event": "packet_finished", **result})
    return result


def _append_journal(path: Path, payload: dict[str, Any]) -> None:
    append_jsonl(path, {"ts": utc_now(), **payload})


def _resolve_project_path(project: Path, raw_path: str) -> Path:
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = project / path
    resolved = path.resolve()
    try:
        resolved.relative_to(project)
    except ValueError as exc:
        raise ValueError(f"Stormbreaker write path escapes project: {raw_path}") from exc
    return resolved


def _relative_to_project(project: Path, path: Path) -> str:
    try:
        return str(path.resolve().relative_to(project))
    except ValueError:
        return str(path)


def _execution_mode(executor_command: str | None, execute_card_commands: bool) -> str:
    if executor_command:
        return "executor_command"
    if execute_card_commands:
        return "card_command"
    return "materialize"


def _claim_level(mode: str, *, status: str) -> str:
    if status == "blocked":
        return "blocked"
    if status == "unverified":
        return "executed_unverified"
    if status == "materialized":
        return "handoff_artifacts_materialized"
    if mode == "card_command":
        return "card_command_verified"
    return "external_executor_verified"


def _max_workers(configured: int | None, fabric: Mapping[str, Any]) -> int:
    if configured is not None:
        return max(1, int(configured))
    sessions = fabric.get("sessions") or []
    total = 0
    for session in sessions:
        if not isinstance(session, Mapping):
            continue
        try:
            total += int(session.get("max_parallel") or 1)
        except (TypeError, ValueError):
            total += 1
    return max(1, total or 1)


def _decision_summary(decision: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "action": decision.get("action"),
        "receipt_id": decision.get("receipt_id"),
        "match_reason": decision.get("match_reason"),
        "allowed_by": decision.get("allowed_by") or [],
        "blocked_by_axiom": decision.get("blocked_by_axiom") or [],
    }


def _int_or_none(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None
