---
name: agentlas-network
description: Find, call or staff agents from this machine, your Cloud and the Hub.
metadata: {"openclaw": {"requires": {"bins": ["python3"]}, "homepage": "https://github.com/agentlas-ai/Agentlas-OS"}}
---

<!-- prompt-module: {"id":"os.commands.network-body","revision":7,"stability":"versioned-content","changeTriggers":["release"],"channel":"user"} -->

# /agentlas-network

You orchestrate; the `hephaestus-network` MCP server validates and pins.

- **Find, don't run**: `hephaestus_search` with the request and `limit: 10`; show Cloud results first, then Hub (rank, name, slug, why), plus `receipt_id`. Invoke nothing.
- **Named agents**: `hephaestus_call` with exactly those slugs and the context. A `prepared` result is a bundle your model runs: follow `output.entry_excerpt` and `output.grounding.directive`. Never substitute or role-play another agent.
- **Staff a job** (default; `sourceScope` `"network"`, or exactly `"local"`, `"cloud"` or `"hub"` when the user names one source):
  1. `workforce.goal_context` for the project; reuse an active roster and `goalId`.
  2. `workforce.preflight_work_order`: English `taskBrief`, one `roles` entry per responsibility, `edges` by 1-based role ordinal. Private files and secrets stay here.
  3. `workforce.search_candidates` with `{workOrderRef, sourceScope}`.
  4. Choose yourself, then `workforce.validate_selection` with `{decision: {selectionSessionId, decisionAuthor: "<your model id>", assignments: [{candidateOrdinal, reasonCodes}]}}`; reason codes come from `reason:best-content-fit`, `reason:best-contract-fit`, `reason:host-semantic-judgment` or the candidate's evidence. Revise on rejection.
  5. `workforce.prepare_execution` with `{selection: {selectionSessionId}, federatedSelectionDigest, projectDir, fullDossier: false}`.
  6. Run the workers as distinct delegated calls with explicit handoffs. Report `executed` only with real run evidence; a prepared roster is not execution.

Signed out or `source_unauthorized`: call `agentlas_authenticate` once, then retry. Report refusal codes and each source's `failureCode` exactly; never widen the source or swap an agent without a new selection.

Request: the text typed after the command.
