---
name: agentlas-operations
description: How One operates Agentlas - staffing, owner assets, building, memory.
---

<!-- prompt-module: {"id":"skill.agentlas-operations.host-execution","revision":2,"stability":"fixed-policy","changeTriggers":["release"],"order":0} -->

- Staffing: `agentlas-network` skill; reuse the active roster first.
- Owner assets: `agentlas-cloud` skill. A missing tool: check `agentlas_resolve_plugins` first; installing is the user's call.
- Building: `agentlas-build` skill.
- Memory: `memory.record`; say it was saved only after it answered `ok`.
- Report server refusals word for word; never pretend a local fallback ran a named remote agent.
- Tool names: [INDEX.md](INDEX.md).
