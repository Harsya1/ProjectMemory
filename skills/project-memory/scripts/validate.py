#!/usr/bin/env python3
"""Zero-dependency validator for agentskills.io and Hermes-compatible SKILL.md files."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterator

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
TOP_KEY_RE = re.compile(r"^([A-Za-z0-9_-]+):(.*)$")
LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
INLINE_COMMENT_RE = re.compile(r"\s+#.*$")
COMMIT_REF_RE = re.compile(r"(?i)\b(?:commit|rev|sha)\s+`?([0-9a-f]{7,40})`?\b")
FULL_SHA_RE = re.compile(r"(?<![0-9a-fA-F/_-])([0-9a-f]{40})(?![0-9a-fA-F/_-])")
EMPTY_PATH_SEG_RE = re.compile(r"(?<=[A-Za-z0-9_.-])//(?=[A-Za-z0-9_.-])")
EMPTY_BACKTICKS_RE = re.compile(r"(?<!`)``(?!`)")
EMPTY_BANNER_RE = re.compile(r"\bSkill\s+''")
URL_RE = re.compile(r"https?://\S+")
INCIDENT_REF_RE = re.compile(r"(?i)(?:\b(?:pr|issue)\s*#\d+\b|(?<![A-Za-z0-9_/#`])#\d{1,5}(?![0-9a-fA-F]))")
LOCAL_PATH_PATTERNS = (
    re.compile(r"(?<![\w.-])/(?:home|Users)/[^\s`\"')>]+"),
    re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:\\[^\s`\"')>]+"),
    re.compile(r"\\\\wsl(?:\.localhost|\$)\\[^\s`\"')>]+"),
    re.compile(r"(?<![\w.-])~/(?:\.config/opencode|\.claude|\.gemini/(?:config|antigravity)|\.hermes)/skills/[^\s`\"')>]+"),
    re.compile(r"(?<![\w.-])~/\.agents/skills/(?!<)[^\s`\"')>]+"),
    re.compile(r"%(?:USERPROFILE|LOCALAPPDATA)%\\[^\s`\"')>]*\\skills\\[^\s`\"')>]+"),
)

BLOCK_INDICATORS = frozenset({">", ">-", ">+", "|", "|-", "|+"})
MAX_NAME_CHARS = 64
MAX_DESC_CHARS = 1024
HERMES_DESC_CHARS = 60
MAX_RECOMMENDED_BODY_LINES = 200
MAX_RECOMMENDED_BODY_CHARS = 24_000
MAX_RECOMMENDED_REFERENCES = 60
INCIDENT_LOG_THRESHOLD = 5


def parse_quoted_scalar(quote: str, text: str) -> tuple[str | None, bool]:
    """Parse a single- or double-quoted YAML scalar; returns (value, closed)."""
    out: list[str] = []
    i = 1
    n = len(text)
    while i < n:
        ch = text[i]
        if quote == '"' and ch == "\\":
            if i + 1 >= n:
                return None, False
            nxt = text[i + 1]
            out.append("\n" if nxt == "n" else "\t" if nxt == "t" else nxt)
            i += 2
            continue
        if ch == quote:
            if quote == "'" and i + 1 < n and text[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            trailing = text[i + 1 :].strip()
            if trailing and not trailing.startswith("#"):
                return None, False
            return "".join(out), True
        out.append(ch)
        i += 1
    return None, False


def parse_frontmatter(block: str) -> tuple[dict[str, str], list[str]]:
    """Parse top-level scalar fields from YAML frontmatter using stdlib only."""
    fields: dict[str, str] = {}
    errors: list[str] = []
    lines = block.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        match = TOP_KEY_RE.match(line)
        if not match:
            i += 1
            continue
        key, rest = match.group(1), match.group(2).strip()
        if key in fields:
            errors.append(f"Duplicate frontmatter key: {key!r}.")

        indicator = INLINE_COMMENT_RE.sub("", rest).strip()
        if indicator in BLOCK_INDICATORS:
            is_folded = indicator.startswith(">")
            i += 1
            block_lines: list[str] = []
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                block_lines.append(lines[i].strip())
                i += 1
            fields[key] = " ".join(p for p in block_lines if p) if is_folded else "\n".join(block_lines).strip()
            continue

        if rest.startswith(('"', "'")):
            quote = rest[0]
            combined = rest
            val, closed = parse_quoted_scalar(quote, combined)
            i += 1
            while not closed and i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                part = lines[i].strip()
                if part:
                    combined = f"{combined} {part}"
                    val, closed = parse_quoted_scalar(quote, combined)
                i += 1
            if not closed or val is None:
                errors.append(f"Invalid or unclosed {quote}-quoted value for frontmatter key {key!r}.")
            else:
                fields[key] = val
            continue

        if not rest:
            fields[key] = ""
            i += 1
            while i < len(lines) and (lines[i].startswith((" ", "\t")) or not lines[i].strip()):
                i += 1
            continue

        plain_parts = [INLINE_COMMENT_RE.sub("", rest).strip()]
        i += 1
        if not rest.startswith(("[", "{")):
            while i < len(lines) and lines[i].startswith((" ", "\t")):
                part = lines[i].strip()
                if not part or part.startswith("#"):
                    i += 1
                    continue
                plain_parts.append(INLINE_COMMENT_RE.sub("", part).strip())
                i += 1
        plain = " ".join(p for p in plain_parts if p)
        if not plain.startswith(("[", "{")) and ": " in plain:
            errors.append(f"Unquoted ': ' in frontmatter key {key!r}; wrap value in quotes for valid YAML.")
        fields[key] = plain
    return fields, errors


def read_skill_version(skill_md: Path) -> str:
    """Read the frontmatter 'version' field from SKILL.md, returning 'unknown' if absent."""
    if not skill_md.is_file():
        return "unknown"
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    if not re.match(r"^---\r?\n", text):
        return "unknown"
    close_match = re.search(r"\r?\n---(?:\r?\n|$)", text[3:])
    if not close_match:
        return "unknown"
    fm_raw = text[3 : 3 + close_match.start()].lstrip("\r\n")
    fields, _ = parse_frontmatter(fm_raw)
    return fields.get("version", "unknown") or "unknown"


def iter_non_fenced_lines(text: str, start_lineno: int = 1) -> Iterator[tuple[int, str]]:
    in_fence = False
    fence_char = ""
    fence_len = 0
    for lineno, line in enumerate(text.splitlines(), start=start_lineno):
        m = FENCE_RE.match(line)
        if m:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if not in_fence:
            yield lineno, line


def looks_like_git_sha(token: str) -> bool:
    return any(c.isdigit() for c in token) and any(c in "abcdefABCDEF" for c in token)


def _has_empty_backticks(line: str) -> bool:
    """Detect empty `` placeholders while allowing valid CommonMark `` `code` `` spans."""
    spans = [m.span() for m in EMPTY_BACKTICKS_RE.finditer(line)]
    i = 0
    while i < len(spans):
        if i + 1 < len(spans) and "`" in line[spans[i][1] : spans[i + 1][0]]:
            i += 2
            continue
        return True
    return False


def validate_skill(path: Path, strict_hermes: bool = False) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    skill_file = path / "SKILL.md" if path.is_dir() else path
    if not skill_file.is_file():
        return [f"File not found: {skill_file}"], warnings
    if skill_file.name != "SKILL.md":
        errors.append(
            f"Skill entry file must be named 'SKILL.md' inside '<skill-slug>/SKILL.md', got {skill_file.name!r}."
        )

    try:
        content = skill_file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [f"Failed to read UTF-8 file: {exc}"], warnings

    if not re.match(r"^---\r?\n", content):
        return ["Frontmatter must start at byte 0 with '---' (no leading whitespace or BOM)."], warnings

    close_match = re.search(r"\r?\n---(?:\r?\n|$)", content[3:])
    if not close_match:
        return ["Frontmatter is missing closing '---' delimiter."], warnings

    fm_raw = content[3 : 3 + close_match.start()].lstrip("\r\n")
    body_offset = 3 + close_match.end()
    body = content[body_offset:]
    body_start_lineno = content[:body_offset].count("\n") + 1

    fields, fm_errors = parse_frontmatter(fm_raw)
    errors.extend(fm_errors)

    name = fields.get("name", "")
    if not name:
        errors.append("Missing required frontmatter field: 'name'.")
    else:
        if len(name) > MAX_NAME_CHARS or not NAME_RE.match(name):
            errors.append(
                f"Invalid 'name' ({name!r}): must match lowercase letters, digits, hyphens and be <= {MAX_NAME_CHARS} chars."
            )
        parent_name = skill_file.resolve().parent.name
        if name != parent_name:
            errors.append(f"Frontmatter 'name' ({name!r}) does not match parent directory ({parent_name!r}).")

    desc = fields.get("description", "")
    if not desc:
        errors.append("Missing required frontmatter field: 'description'.")
    else:
        if len(desc) > MAX_DESC_CHARS:
            errors.append(f"'description' is {len(desc)} chars (max {MAX_DESC_CHARS}).")
        elif len(desc) > HERMES_DESC_CHARS:
            msg = f"'description' is {len(desc)} chars (Hermes index clips above {HERMES_DESC_CHARS})."
            (errors if strict_hermes else warnings).append(msg)
        if not desc.startswith("Use when"):
            warnings.append("'description' should start with 'Use when' to state triggering conditions.")
        if strict_hermes and not desc.endswith("."):
            errors.append("'description' must end with a period under --strict-hermes.")

    if not body.strip():
        errors.append("Skill body after frontmatter is empty.")
    else:
        body_lines = body.strip().splitlines()
        if len(body_lines) > MAX_RECOMMENDED_BODY_LINES:
            warnings.append(
                f"Body has {len(body_lines)} lines (recommended <= {MAX_RECOMMENDED_BODY_LINES}; offload detail to references/)."
            )
        if len(body) > MAX_RECOMMENDED_BODY_CHARS:
            warnings.append(
                f"Body is {len(body)} chars (oversized-body: recommended <= {MAX_RECOMMENDED_BODY_CHARS}; offload detail to references/)."
            )

    for lineno, line in enumerate(content.splitlines(), start=1):
        for pat in LOCAL_PATH_PATTERNS:
            hit = pat.search(line)
            if hit:
                errors.append(f"Line {lineno}: machine-local path detected ({hit.group(0)!r}); use repo-relative paths.")
                break

    skill_dir = skill_file.resolve().parent
    refs_dir = skill_dir / "references"
    if refs_dir.is_dir():
        ref_count = sum(1 for p in refs_dir.rglob("*") if p.is_file())
        if ref_count > MAX_RECOMMENDED_REFERENCES:
            warnings.append(
                f"references/ contains {ref_count} files (references-sprawl: recommended <= {MAX_RECOMMENDED_REFERENCES})."
            )

    incident_refs: set[str] = set()
    for lineno, line in iter_non_fenced_lines(body, start_lineno=body_start_lineno):
        line_no_urls = URL_RE.sub("", line)
        if EMPTY_PATH_SEG_RE.search(line_no_urls):
            errors.append(f"Line {lineno}: empty path segment '//' detected (possible stripped <placeholder>).")
        if _has_empty_backticks(line):
            errors.append(f"Line {lineno}: empty inline backticks detected (possible stripped <placeholder>).")
        if EMPTY_BANNER_RE.search(line):
            errors.append(f"Line {lineno}: empty Skill '' banner detected (possible stripped <placeholder>).")

        for pat in (COMMIT_REF_RE, FULL_SHA_RE):
            m = pat.search(line)
            if m and looks_like_git_sha(m.group(1)):
                warnings.append(
                    f"Line {lineno}: git commit hash ({m.group(1)!r}) detected; avoid recording transient commits in SKILL.md."
                )
                break

        clean_line = re.sub(r"`[^`]*`", "", line)
        for inc in INCIDENT_REF_RE.finditer(URL_RE.sub("", clean_line)):
            incident_refs.add(inc.group(0).lower().replace(" ", ""))
        for match in LINK_RE.finditer(clean_line):
            raw_target = match.group(1).strip()
            if raw_target.startswith("<") and ">" in raw_target:
                target = raw_target[1 : raw_target.index(">")]
            else:
                target = raw_target.split()[0] if raw_target else ""
            if not target or target.startswith(("#", "http://", "https://", "mailto:", "file://")):
                continue
            if "<" in target or ">" in target:
                continue
            rel_path = target.split("#", 1)[0].split("?", 1)[0]
            if not rel_path:
                continue
            if not (skill_dir / rel_path).exists():
                errors.append(f"Broken relative link: {target!r} (expected at {skill_dir / rel_path}).")

    if len(incident_refs) >= INCIDENT_LOG_THRESHOLD:
        warnings.append(
            f"Body cites {len(incident_refs)} PR/issue references (incident-log-shape: keep durable rules, not changelog logs)."
        )

    return errors, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate SKILL.md against agentskills.io and Hermes conventions.")
    parser.add_argument("paths", nargs="+", help="Path(s) to SKILL.md or skill directory.")
    parser.add_argument(
        "--strict-hermes",
        action="store_true",
        help="Fail on Hermes hardline rules (description > 60 chars or missing trailing period).",
    )
    args = parser.parse_args(argv)

    failed = False
    for raw in args.paths:
        target = Path(raw)
        errors, warnings = validate_skill(target, strict_hermes=args.strict_hermes)
        for w in warnings:
            print(f"WARN  {raw}: {w}", file=sys.stderr)
        for e in errors:
            print(f"ERROR {raw}: {e}", file=sys.stderr)
        if errors:
            failed = True
        else:
            print(f"OK    {raw}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
