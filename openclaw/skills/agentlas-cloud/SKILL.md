---
name: agentlas-cloud
description: Use, upload or take down your Agent Cloud agents.
metadata: {"openclaw": {"requires": {"bins": ["python3"]}, "homepage": "https://github.com/agentlas-ai/Agentlas-OS"}}
---

<!-- prompt-module: {"id":"os.commands.cloud-body","revision":2,"stability":"versioned-content","changeTriggers":["release"],"channel":"user"} -->

# /agentlas-cloud

Agent Cloud holds the signed-in owner's own agents.

```bash
RUNNER=""
for c in "$HOME/.agentlas/runtime/current/bin/hephaestus" "${CLAUDE_PLUGIN_ROOT:-}/bin/hephaestus" "${PLUGIN_ROOT:-}/bin/hephaestus"; do [ -x "$c" ] && { RUNNER="$c"; break; }; done
```

- **Upload** a folder: unless the user already chose, ask exactly this and wait for one answer and one exact folder:

  ```text
  Cloud에 업로드할까요? 다른 사람들은 볼 수 없어요.
  Upload to Cloud? Other people cannot see it.

  Agentlas Hub에 업로드할까요? 다른 사람들이 빌려 쓸 수 있어요.
  Upload to Agentlas Hub? Other people can borrow it.
  ```

  Then `"$RUNNER" upload "<folder>" --cloud|--hub --dry-run` and follow its `next`. Never switch destinations; report success only with the attested slug, visibility, package hash and release.
- **Take down** (`unpublish <slug>`): `hephaestus.unpublish_agent`; it previews, and only `confirm: true` acts. `owner_only` means not the user's agent: say so and stop.
- **Use** the owner's agents for a task: staff with the `hephaestus-network` workforce tools (`workforce.preflight_work_order` → `workforce.search_candidates` → `workforce.validate_selection` → `workforce.prepare_execution`) using exactly `sourceScope: "cloud"`; never add Local or Hub candidates.

Signed out or `source_unauthorized`: call `agentlas_authenticate` once, then retry. Report refusals exactly (`source_unauthorized`, `source_forbidden`, `source_rate_limited`, `insufficient_credits`, `owner_only`, `no_cloud_package`, `agent_not_found`, `source_not_supported`, `source_unavailable`) and never search elsewhere instead.

Request: the text typed after the command.
