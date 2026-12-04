# Agentlas 도구 색인 (자동 생성 — 손으로 편집 금지)

생성원: `agentlas_cloud/mcp_stdio.py` TOOLS (35개). 재생성: `python3 scripts/generate-ops-skill-index.py`.

| 도구 | 요지 |
|---|---|
| `agentlas.read_agent_file` | Read a UTF-8 file inside a local agent package, honoring its agentlas.json allowRead/denyRead. |
| `agentlas_resolve_plugins` | Before saying no integration exists, match a short redacted capability need against installed plugins and the Hub catalog. |
| `agentlas_tool_search` | Find the tool for one concrete action (`need`: one plain sentence). |
| `model.resolve_allocation` | Resolve one invocation stage to an orchestrator or worker model under the operator's role policy. |
| `hephaestus_search` | Find owner Cloud and public Hub agents for a request without invoking any. |
| `hephaestus_call` | Prepare explicitly named agents: fetches their BYOM runtime bundles and writes receipts; your model runs them. |
| `agentlas_authenticate` | Sign this machine into Agentlas: opens the browser once, then reuses the saved sign-in for every host. |
| `workforce.preflight_work_order` | Compile a compact staffing draft into a privacy-checked agentlas.workforce-work-order.v1 pinned behind a one-hour workOrderRef (Core fills I |
| `workforce.search_candidates` | Search candidates for a preflighted WorkOrder. |
| `workforce.expand_candidates` | Full cards for shortlist entries: send selectionSessionId and slotId/candidateOrdinal pairs. |
| `workforce.validate_selection` | Validate the roster the calling LLM chose. |
| `workforce.prepare_execution` | Fetch BYOM runtime bundles for an accepted roster, pinned to agentReleaseId, packageHash and contentDigest (fails closed on drift, never sub |
| `workforce.validate_execution_receipt` | Read-only check of a host-produced execution receipt against the prepared plan and a local tool-inventory snapshot. |
| `workforce.bind_goal` | Bind a prepared exact roster to one durable host goal (survives turns and restarts; repeat calls append newly prepared releases). |
| `workforce.goal_context` | Read this project's durable Workforce roster. |
| `workforce.goal_runtime` | Load the cached prepared plans for an active goal. |
| `workforce.record_goal_turn` | Record this turn's roster choice (reuse, local-only, recruit, standby or blocked). |
| `workforce.complete_goal` | Release a durable roster binding only after explicit goal completion or cancellation by the host or user. |
| `context.refresh` | Explicitly build one complete content-addressed project Context Map snapshot. |
| `context.locate` | Locate exact project symbols, definitions, and reverse references in the local dependency map. |
| `context.refs` | Return every bounded local backlink for one exact symbol. |
| `context.slice` | Build the minimal dependency-selected Context Slice for a resolved task. |
| `context.impact` | Trace changed files or symbols through reverse references and module dependencies. |
| `context.verify` | Completion gate: fail closed while any impacted file is neither changed, reviewed, nor explicitly waived. |
| `hephaestus.unpublish_agent` | Take one of your own published agents down (needs sign-in). |
| `agentlas.record_agent_memory` | Record a compact package turn summary for automatic memory consolidation. |
| `agentlas.decide_agent_learning` | Process an existing package memory or playbook candidate. |
| `agentlas.memory_curation_request` | Resume a server-owned automatic memory job using the host's configured no-tools background adapter. |
| `agentlas.memory_session_open` | Bind package turn summaries and continuation to an authenticated logical host session. |
| `agentlas.memory_session_recap` | Read the source-bound package checkpoint and memory context using the owner session capability. |
| `memory.search` | Search this machine's Agentlas memory by meaning and keywords. |
| `memory.timeline` | List what happened on this machine in a time range, oldest first, from Agentlas memory and turn summaries. |
| `memory.get` | Show one Agentlas memory or turn summary with its origin turn, replacements and similar memories. |
| `memory.crosscheck` | Find Agentlas memories related to statements from your own runtime memory, with dates, so you can judge agreement or conflict. |
| `memory.record` | Write to memory yourself, without being asked, when something will still matter in a later conversation: what the person tells you about the |
