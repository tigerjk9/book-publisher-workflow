#!/usr/bin/env python3
"""Validate the portable state and required layout of a book project."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path


ALLOWED_STATUS = {"not_started", "in_progress", "blocked", "complete"}
STAGES = ("brief", "research", "plan", "draft", "qa", "release")
REQUIRED_TEXT = (
    "title",
    "language",
    "audience",
    "purpose",
    "writing_style",
    "publishing_route",
)
# Exact placeholder texts shipped by init_project.py, references/project-schema.md,
# and assets/templates/brief.md. Matching whole sentences (instead of generic
# phrases such as "describe the") avoids flagging real prose.
FIELD_PLACEHOLDERS = {
    "working title",
    "define the primary reader",
    "define the promised reader change",
    "define voice and conventions",
    "who this book serves",
    "what changes for the reader",
    "describe the voice and conventions",
}
BRIEF_PLACEHOLDERS = (
    "replace with the working title",
    "describe the primary reader, their current situation, and what they already know",
    "state the practical or intellectual change the reader should experience",
    "list what the book covers and what it intentionally leaves out",
    "describe tone, point of view, terminology, examples, and formatting rules",
)
# Where requested optional outputs are expected inside dist/ (see references/publishing.md).
PRESENTATION_SUFFIXES = {".pptx", ".key", ".odp"}
PRESENTATION_DIRS = {"presentation", "slides", "deck"}
WEBSITE_DIRS = {"website", "site", "web"}
JSON_TYPES = {list: "an array", str: "a string", int: "a number", float: "a number",
              bool: "a boolean", type(None): "null"}


def read_text(path: Path, label: str, errors: list[str]) -> str | None:
    """Read UTF-8 text (BOM allowed); record a readable error instead of raising."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        errors.append(f"missing {label}")
    except IsADirectoryError:
        errors.append(f"{label} must be a file, not a directory")
    except UnicodeDecodeError as exc:
        errors.append(f"{label} is not valid UTF-8 text: {exc.reason} at byte {exc.start}")
    except OSError as exc:
        errors.append(f"cannot read {label}: {exc.strerror or exc}")
    return None


def load_state(root: Path) -> tuple[dict | None, list[str]]:
    if not root.exists():
        return None, [f"project directory does not exist: {root}"]
    if not root.is_dir():
        return None, [f"project path is not a directory: {root}"]
    errors: list[str] = []
    raw = read_text(root / "book-project.json", "book-project.json", errors)
    if raw is None:
        return None, errors
    try:
        state = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, [f"invalid book-project.json: {exc}"]
    if not isinstance(state, dict):
        kind = JSON_TYPES.get(type(state), type(state).__name__)
        return None, [f"book-project.json must contain a JSON object, not {kind}"]
    return state, []


def validate(root: Path) -> list[str]:
    state, errors = load_state(root)
    if state is None:
        return errors

    if state.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    for field in REQUIRED_TEXT:
        value = state.get(field)
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{field} must be a non-empty string")
    outputs = state.get("outputs")
    if not isinstance(outputs, dict):
        errors.append("outputs must be an object")
    else:
        for name in ("manuscript", "presentation", "website"):
            if not isinstance(outputs.get(name), bool):
                errors.append(f"outputs.{name} must be true or false")
    status = state.get("status")
    if status not in ALLOWED_STATUS:
        errors.append(f"status must be one of {sorted(ALLOWED_STATUS)}")
    stages = state.get("stages")
    if not isinstance(stages, dict):
        errors.append("stages must be an object")
    else:
        for name in STAGES:
            if stages.get(name) not in ALLOWED_STATUS:
                errors.append(f"stages.{name} must be one of {sorted(ALLOWED_STATUS)}")
    evidence = state.get("evidence")
    if not isinstance(evidence, dict):
        errors.append("evidence must be an object")
        evidence = {}
    else:
        for stage in STAGES:
            entries = evidence_list(evidence.get(stage))
            if entries is None:
                errors.append(f"evidence.{stage} must be a relative file path or a list of them")
                continue
            for entry in entries:
                if not isinstance(entry, str) or not entry.strip():
                    errors.append(f"evidence.{stage} contains an invalid path")
                    continue
                relative_path = Path(entry)
                if relative_path.is_absolute() or ".." in relative_path.parts:
                    errors.append(f"evidence.{stage} must use a safe relative path: {entry}")
                    continue
                evidence_path = (root / relative_path).resolve()
                try:
                    evidence_path.relative_to(root)
                except ValueError:
                    errors.append(f"evidence.{stage} escapes the project root: {entry}")
                    continue
                if not evidence_path.is_file():
                    errors.append(f"evidence.{stage} file does not exist: {entry}")
    for relative in ("brief.md", "manuscript", "research", "plan", "qa", "assets", "dist"):
        if not (root / relative).exists():
            errors.append(f"missing {relative}")
    if (root / "brief.md").is_dir():
        errors.append("brief.md must be a file, not a directory")

    if isinstance(stages, dict):
        for stage in STAGES:
            if stages.get(stage) == "complete" and not evidence_list(evidence.get(stage)):
                errors.append(f"complete stage requires evidence.{stage}")

        if stages.get("draft") == "complete":
            manuscript_dir = root / "manuscript"
            if manuscript_dir.is_dir() and not any(
                path.is_file() for path in manuscript_dir.rglob("*.md")
            ):
                errors.append("complete draft requires at least one manuscript Markdown file")
        if stages.get("qa") == "complete":
            qa_dir = root / "qa"
            reports = (
                path for path in qa_dir.rglob("*")
                if path.is_file() and path.suffix.lower() == ".md"
                and path.name.lower() != "open-issues.md"
            ) if qa_dir.is_dir() else ()
            if not any(reports):
                errors.append("complete qa requires a QA report other than open-issues.md")
        if stages.get("release") == "complete":
            dist_dir = root / "dist"
            if dist_dir.is_dir() and not any(path.is_file() for path in dist_dir.rglob("*")):
                errors.append("complete release requires at least one file in dist")

    if status == "complete" and isinstance(stages, dict):
        incomplete = [name for name in STAGES if stages.get(name) != "complete"]
        if incomplete:
            errors.append(f"complete project has incomplete stages: {', '.join(incomplete)}")
    return errors


def evidence_list(entries: object) -> list | None:
    """Evidence may be one path or a list of paths; anything else is invalid (None)."""
    if isinstance(entries, str):
        return [entries] if entries.strip() else []
    if isinstance(entries, list):
        return entries
    return None


def dist_files(root: Path) -> list[Path]:
    dist = root / "dist"
    if not dist.is_dir():
        return []
    return [path.relative_to(dist) for path in dist.rglob("*") if path.is_file()]


def warnings_for(root: Path) -> list[str]:
    """Non-fatal findings, e.g. stage-name typos that would otherwise be ignored."""
    state, _ = load_state(root)
    warnings: list[str] = []
    if state is None:
        return warnings
    for section in ("stages", "evidence"):
        value = state.get(section)
        if isinstance(value, dict):
            for key in sorted(set(value) - set(STAGES)):
                warnings.append(
                    f"unknown {section} key ignored: {key!r} (expected one of {', '.join(STAGES)})"
                )
    # Requested optional outputs should exist once the release is claimed complete.
    stages = state.get("stages")
    outputs = state.get("outputs")
    released = state.get("status") == "complete" or (
        isinstance(stages, dict) and stages.get("release") == "complete"
    )
    if released and isinstance(outputs, dict):
        files = dist_files(root)
        dirs = lambda path: {part.lower() for part in path.parts[:-1]}
        if outputs.get("presentation") is True and not any(
            path.suffix.lower() in PRESENTATION_SUFFIXES or dirs(path) & PRESENTATION_DIRS
            for path in files
        ):
            warnings.append(
                "outputs.presentation is true but dist/ has no deck "
                "(expected dist/presentation/ or a .pptx, .key or .odp file)"
            )
        if outputs.get("website") is True and not any(
            dirs(path) & WEBSITE_DIRS
            or (path.name.lower() == "index.html" and not dirs(path) & PRESENTATION_DIRS)
            for path in files
        ):
            warnings.append(
                "outputs.website is true but dist/ has no site build "
                "(expected dist/website/ or an index.html)"
            )
    return warnings


def progress(root: Path) -> list[str]:
    """One line per stage state plus the stage to resume, for a project that passed validation."""
    state, _ = load_state(root)
    if state is None or not isinstance(state.get("stages"), dict):
        return []
    stages = state["stages"]
    # Keep the separators ASCII: "·" crashed print() on cp932/ascii consoles right after PASS.
    lines = ["Stages: " + ", ".join(f"{name} {stages.get(name)}" for name in STAGES)]
    pending = [name for name in STAGES if stages.get(name) != "complete"]
    if not pending:
        lines.append("Next: all stages complete")
    else:
        name = pending[0]
        detail = "; see qa/open-issues.md" if stages.get(name) == "blocked" else ""
        lines.append(f"Next: {name} ({stages.get(name)}{detail})")
    return lines


def normalize(text: str) -> str:
    return " ".join(text.strip().lower().split()).rstrip(".")


def bare(text: str) -> str:
    """Placeholder text with edits that do not replace it, e.g. "Working title (draft 2)"."""
    return normalize(re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", text))


def placeholder_errors(root: Path) -> list[str]:
    state, errors = load_state(root)
    if state is None:
        return errors
    for field in REQUIRED_TEXT:
        value = state.get(field)
        if isinstance(value, str) and (
            normalize(value) in FIELD_PLACEHOLDERS or bare(value) in FIELD_PLACEHOLDERS
        ):
            errors.append(f"{field} still contains a placeholder: {value.strip()!r}")
    brief = read_text(root / "brief.md", "brief.md", errors)
    if brief is not None:
        for number, line in enumerate(brief.splitlines(), start=1):
            if line.lstrip().startswith("#"):
                continue  # template headings such as "## Working title" are kept on purpose
            lowered = normalize(line)
            if any(marker in lowered for marker in BRIEF_PLACEHOLDERS):
                errors.append(
                    f"brief.md line {number} still contains a placeholder: {line.strip()!r}"
                )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_dir", type=Path)
    parser.add_argument("--strict", action="store_true", help="fail when placeholder values remain")
    args = parser.parse_args()
    root = args.project_dir.resolve()
    errors = validate(root)
    if args.strict and not errors:
        errors = placeholder_errors(root)
    for warning in warnings_for(root):
        print(f"WARNING: {warning}", file=sys.stderr)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"PASS: valid book project at {root}")
    for line in progress(root):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
