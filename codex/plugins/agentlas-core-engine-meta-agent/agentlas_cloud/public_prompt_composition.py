"""Registered descriptions for public MCP parameter schemas."""
from .prompt_order import compose_prompt

DESCRIPTIONS = {'prepare-projection': 'Pass false: roster rows carry identifiers and digests, and each directiveBundle/executionGraph is sent once per contentDigest in bundleContents (prepare.v2). Omitted or true returns the legacy self-contained rows that machine verifiers expect.', 'shortlist': 'Default true: summary cards per candidate; call workforce.expand_candidates for full cards and decide from those. The session keeps the full menu. Ignored when fullDossier is true; false only for a legacy menu.v2 caller.'}

MODULES = {key: {"id": "os.mcp." + key + "-description", "revision": 3, "stability": "versioned-content", "changeTriggers": ["release", "output-schema"], "channel": "output-schema"} for key in DESCRIPTIONS}

def tool_schema_description(key: str) -> str:
    return compose_prompt([{**MODULES[key], "text": DESCRIPTIONS[key]}])
