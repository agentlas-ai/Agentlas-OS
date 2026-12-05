"""Localized phrases for every runtime surface that a person reads.

The English sentence is the phrase id. A translation lives in
``agentlas_cloud/locales/<language>/<domain>.json``; one directory per language
and one file per command domain, so a new language is a new directory and a
partial language simply falls back to the English phrase. Nothing in a command
may hardcode a non-English sentence.

    from .i18n import t
    parser.add_argument("--strict", action="store_true", help=t("Fail on warnings"))

A phrase missing from the catalog is returned unchanged, so an untranslated
language never breaks a command. ``python -m agentlas_cloud.i18n audit`` lists
what each catalog still misses.
"""
from __future__ import annotations

import ast
import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

DEFAULT_LANGUAGE = "en"
LANGUAGE_ENV = "AGENTLAS_LANG"
_LANGUAGE_SUFFIXES = ("utf-8", "utf8", "iso8859-1", "iso-8859-1", "us-ascii", "ascii")
_language: str | None = None
_catalogs: dict[str, dict[str, Any]] = {}
_missing: set[str] = set()

# Russian, Ukrainian, Belarusian and Polish keep a "few" form between one and
# many, so the plural helper needs a real rule rather than n != 1.
_PLURAL_TWO_FORM = frozenset({"en", "de", "nl", "sv", "da", "no", "nb", "es", "it", "pt", "ko"})
_PLURAL_SLAVIC_FEW = frozenset({"ru", "uk", "be", "pl", "sr", "hr", "bs", "cs", "sk"})


def locales_root() -> Path:
    return Path(__file__).resolve().parent / "locales"


def available_languages() -> list[str]:
    root = locales_root()
    if not root.is_dir():
        return [DEFAULT_LANGUAGE]
    names = sorted(entry.name for entry in root.iterdir() if entry.is_dir() and not entry.name.startswith("."))
    return [DEFAULT_LANGUAGE, *(name for name in names if name != DEFAULT_LANGUAGE)]


def normalize_language(value: str | None) -> str | None:
    """Return a bare language code from a locale string, or None."""
    if not value:
        return None
    text = value.strip()
    if not text:
        return None
    text = re.split(r"[:.]", text, maxsplit=1)[0]
    lowered = text.lower()
    for suffix in _LANGUAGE_SUFFIXES:
        if lowered.endswith("." + suffix):
            lowered = lowered[: -(len(suffix) + 1)]
            break
    for suffix in _LANGUAGE_SUFFIXES:
        if lowered.endswith("_" + suffix):
            lowered = lowered[: -(len(suffix) + 1)]
            break
    lowered = lowered.replace("-", "_")
    parts = [part for part in lowered.split("_") if part]
    if not parts:
        return None
    if parts[0] in {"c", "posix"}:
        # The C locale asks for no translation at all, which is English here.
        return DEFAULT_LANGUAGE
    return re.sub(r"[^a-z0-9]", "", parts[0]) or None


def _env_language() -> str | None:
    for name in (LANGUAGE_ENV, "LC_ALL", "LC_MESSAGES", "LANG"):
        candidate = normalize_language(os.environ.get(name))
        if candidate:
            return candidate
    return None


def _resolve(explicit: str | None = None) -> str:
    candidate = normalize_language(explicit) or _env_language() or DEFAULT_LANGUAGE
    return candidate if candidate in available_languages() else DEFAULT_LANGUAGE


def set_language(language: str | None) -> str:
    global _language
    _language = _resolve(language)
    _catalogs.clear()
    return _language


def get_language() -> str:
    if _language is None:
        return set_language(None)
    return _language


def _domain_phrases(language: str, domain: str) -> dict[str, str]:
    path = locales_root() / language / f"{domain}.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    phrases = payload.get("phrases") if isinstance(payload, dict) else None
    if not isinstance(phrases, dict):
        return {}
    # An empty value is untranslated: it must not overwrite the same phrase
    # filled in by another domain file. A dict value carries one plural form per
    # grammatical number instead of one sentence.
    merged: dict[str, Any] = {}
    for key, value in phrases.items():
        if isinstance(value, str) and value.strip():
            merged[str(key)] = value
        elif isinstance(value, dict):
            forms = {name: text for name, text in value.items() if isinstance(text, str) and text.strip()}
            if forms:
                merged[str(key)] = forms
    return merged


def _catalog(language: str) -> dict[str, Any]:
    cached = _catalogs.get(language)
    if cached is not None:
        return cached
    merged: dict[str, Any] = {}
    root = locales_root() / language
    if root.is_dir():
        for path in sorted(root.glob("*.json")):
            merged.update(_domain_phrases(language, path.stem))
    _catalogs[language] = merged
    return merged


def _format(text: str, params: Mapping[str, Any]) -> str:
    if not params:
        return text
    try:
        return text.format_map(_SafeParams(params))
    except (KeyError, IndexError, ValueError):
        return text


class _SafeParams(dict):
    def __missing__(self, key: str) -> str:  # pragma: no cover - defensive
        return "{" + key + "}"


def t(phrase: str, /, **params: Any) -> str:
    """Translate one English phrase into the active language."""
    if not isinstance(phrase, str) or not phrase:
        return phrase
    language = get_language()
    translated = _catalog(language).get(phrase)
    if isinstance(translated, dict):
        translated = translated.get("many") or translated.get("other") or translated.get("one")
    if translated is None:
        if language != DEFAULT_LANGUAGE:
            _missing.add(phrase)
        translated = phrase
    return _format(translated, params)


def plural(count: int, phrase: str, /, **params: Any) -> str:
    """Translate ``phrase`` with the plural form this language uses for ``count``.

    The catalog entry is one string, or an object with ``one``, ``few`` and
    ``many`` forms. A language with no entry keeps the English sentence, and
    ``{count}`` is always filled.
    """
    language = get_language()
    entry = _catalog(language).get(phrase)
    amount = abs(int(count))
    if isinstance(entry, dict):
        if amount % 10 == 1 and amount % 100 != 11:
            key = "one"
        elif language in _PLURAL_SLAVIC_FEW and 2 <= amount % 10 <= 4 and not 12 <= amount % 100 <= 14:
            key = "few"
        elif language in _PLURAL_TWO_FORM and amount != 1:
            key = "many"
        else:
            key = "many" if amount != 1 else "one"
        text = entry.get(key) or entry.get("many") or entry.get("one") or phrase
    else:
        text = entry or phrase
    return _format(text.replace("{count}", str(count)), {**params, "count": count})


def missing_phrases() -> set[str]:
    return set(_missing)


def reset_missing_phrases() -> None:
    _missing.clear()


def consume_language_argument(argv: Iterable[str]) -> tuple[list[str], str | None]:
    """Strip ``--lang <code>`` (or ``--lang=<code>``) before argparse runs.

    Every command inherits the choice, including nested subparsers, without
    adding the option to each one.
    """
    remaining: list[str] = []
    language: str | None = None
    items = list(argv)
    index = 0
    while index < len(items):
        item = items[index]
        if item == "--lang":
            if index + 1 < len(items):
                language = items[index + 1]
                index += 2
                continue
            index += 1
            continue
        if item.startswith("--lang="):
            language = item.split("=", 1)[1]
            index += 1
            continue
        remaining.append(item)
        index += 1
    return remaining, language


def language_help() -> str:
    return t("Interface language for this command ({languages})", languages=", ".join(available_languages()))


def add_language_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--lang", dest="lang", default=None, help=language_help())


ARGPARSE_PHRASES = (
    "show this help message and exit",
    "show program's version number and exit",
    "positional arguments",
    "options",
    "usage: ",
    "the following arguments are required: %s",
    "unrecognized arguments: %s",
    "expected one argument",
    "expected at most one argument",
    "expected one or more arguments",
    "invalid choice: %(value)r (choose from %(choices)s)",
    "ambiguous option: %(option)s could match %(matches)s",
    "ignored explicit argument %r",
)


def install_argparse_phrases() -> None:
    """Let argparse's own vocabulary follow the chosen language.

    argparse resolves its fixed strings through a module-level gettext handle,
    so replacing that one name covers usage headers, the built-in help line and
    argument errors without wrapping every parser by hand.
    """
    import argparse

    def _phrase(text: str, *args: Any, **kwargs: Any) -> str:
        translated = t(text)
        return translated

    argparse._ = _phrase  # type: ignore[attr-defined]


def prepare_argv(argv: Iterable[str] | None) -> list[str]:
    """Activate ``--lang`` from a command line and return the rest of it.

    Called before argparse is built, so help, descriptions and every message a
    command prints afterwards are already in the requested language.
    """
    items, language = consume_language_argument(sys.argv[1:] if argv is None else list(argv))
    set_language(language)
    install_argparse_phrases()
    return items


PACKAGE_DIRS = ("agentlas_cloud", "ontology", "career_graph")


def phrases_from_source(root: Path | None = None) -> dict[str, set[str]]:
    """Collect ``t("...")`` phrases per module domain from the shipped source."""
    root = root or Path(__file__).resolve().parents[1]
    collected: dict[str, set[str]] = {}
    paths = [path for name in PACKAGE_DIRS for path in sorted((root / name).rglob("*.py"))]
    for path in paths:
        if "_vendor" in path.parts or "locales" in path.parts:
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        tables: dict[str, set[str]] = {}

        def strings_of(node: ast.AST) -> set[str]:
            if isinstance(node, ast.Tuple):
                return {item.value for item in node.elts if isinstance(item, ast.Constant) and isinstance(item.value, str)}
            if isinstance(node, ast.Name):
                return tables.get(node.id, set())
            if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
                return strings_of(node.left) | strings_of(node.right)
            return set()

        declared: set[str] = set()
        for node in tree.body:
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if not isinstance(target, ast.Name):
                continue
            resolved = strings_of(node.value)
            if resolved:
                tables[target.id] = resolved
            if target.id == "__i18n_phrases__":
                declared |= resolved
        if declared:
            collected.setdefault(path.stem, set()).update(declared)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Name) or node.func.id not in {"t", "plural"}:
                continue
            # plural(count, phrase) carries the phrase in its second argument.
            index = 1 if node.func.id == "plural" else 0
            if len(node.args) <= index:
                continue
            first = node.args[index]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                collected.setdefault(path.stem, set()).add(first.value)
    return collected


BASH_MESSAGE_RE = re.compile(r'\bmsg (?:\"((?:[^\"\\\\]|\\\\.)*)\"|\'((?:[^\'\\\\]|\\\\.)*)\')')
BASH_TEXT_RE = re.compile(r"agentlas_cloud\.i18n text ([A-Za-z0-9_.-]+)")
# Python snippets embedded in a shell launcher cannot be parsed by ast, so their
# translated literals are read the same textual way as the shell messages.
BASH_PY_PHRASE_RE = re.compile(r"\bt\((?P<quote>[\"'])(?P<text>(?:[^\\]|\\.)*?)(?P=quote)\)")


def launcher_phrases_from_source(root: Path | None = None) -> dict[str, set[str]]:
    """Collect ``msg '...'`` phrases and ``i18n text <id>`` blocks from bin/."""
    root = root or Path(__file__).resolve().parents[1]
    messages: set[str] = set()
    blocks: set[str] = set()
    bin_dir = root / "bin"
    if bin_dir.is_dir():
        for path in sorted(bin_dir.iterdir()):
            if not path.is_file() or path.name.endswith((".cmd", ".ps1")):
                continue
            try:
                body = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if path.name.startswith("."):
                continue
            for match in BASH_MESSAGE_RE.finditer(body):
                messages.add(match.group(1) if match.group(1) is not None else match.group(2))
            blocks.update(match.group(1) for match in BASH_TEXT_RE.finditer(body))
            messages.update(match.group("text") for match in BASH_PY_PHRASE_RE.finditer(body))
    return {"messages": messages, "texts": blocks}


def audit(root: Path | None = None) -> dict[str, Any]:
    """Report catalog coverage and phrases that no longer exist in the source."""
    source = phrases_from_source(root)
    launcher = launcher_phrases_from_source(root)
    source["launcher"] = launcher["messages"]
    known = {phrase for phrases in source.values() for phrase in phrases}
    known.update(ARGPARSE_PHRASES)
    report: dict[str, Any] = {
        "argparse_phrases": list(ARGPARSE_PHRASES),
        "languages": {},
        "source_phrases": len(known),
        "domains": sorted(source),
        "text_blocks": sorted(launcher["texts"]),
    }
    for language in available_languages():
        if language == DEFAULT_LANGUAGE:
            continue
        catalog = _catalog(language)
        missing = sorted(known - set(catalog))
        stale = sorted(set(catalog) - known)
        blocks = _text_blocks(language)
        missing_texts = sorted(block for block in launcher["texts"] if block not in blocks)
        report["languages"][language] = {
            "translated": len(set(catalog) & known),
            "missing": missing,
            "stale": stale,
            "missing_texts": missing_texts,
            "complete": not missing and not missing_texts,
        }
    return report


def _text_blocks(language: str) -> dict[str, str]:
    """Merged ``texts`` blocks (help screens, prompts) for one language."""
    blocks: dict[str, str] = {}
    root = locales_root() / language
    if not root.is_dir():
        return blocks
    for path in sorted(root.glob("*.json")):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        texts = payload.get("texts") if isinstance(payload, dict) else None
        if isinstance(texts, dict):
            blocks.update({str(key): value for key, value in texts.items() if isinstance(value, str) and value.strip()})
    return blocks


def text(text_id: str) -> str | None:
    """One translated block, falling back to English and then to nothing."""
    language = get_language()
    for candidate in (language, DEFAULT_LANGUAGE):
        block = _text_blocks(candidate).get(text_id)
        if block is not None:
            return block
    return None


def _print_text(text_id: str) -> int:
    """Print one launcher text block (used by bin/hephaestus help screens)."""
    payload = text(text_id)
    if payload is None:
        return 1
    sys.stdout.write(payload.rstrip("\n") + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    items = list(sys.argv[1:] if argv is None else argv)
    items, language = consume_language_argument(items)
    set_language(language)
    command = items[0] if items else "audit"
    if command == "audit":
        report = audit()
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        complete = all(entry.get("complete") for entry in report["languages"].values())
        return 0 if complete or len(items) == 0 else 1
    if command in {"print", "text"} and len(items) > 1:
        return _print_text(items[1])
    if command == "languages":
        sys.stdout.write("\n".join(available_languages()) + "\n")
        return 0
    if command == "phrase" and len(items) > 1:
        sys.stdout.write(t(items[1]) + "\n")
        return 0
    sys.stderr.write("usage: python -m agentlas_cloud.i18n [audit|print <text-id>|languages|phrase <text>]\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
