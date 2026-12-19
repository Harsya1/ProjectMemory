#!/usr/bin/env python3
"""Zero-dependency helper CLI for /project-memory status, wire, doctor, and update."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SKILL_DIR = SCRIPT_DIR.parent
SKILL_NAME = "project-memory"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from _drift import (  # noqa: E402
    DEFAULT_DRIFT_THRESHOLD,
    DEFAULT_HOOK_TIMEOUT,
    _atomic_write_text,
    compute_drift,
    has_drift_baseline,
    mark_drift_reviewed,
    run_hook,
    wire_antigravity_hook,
    wire_claude_hook,
)
from _links import (  # noqa: E402
    create_dir_link,
    detect_filesystem_type,
    dir_matches_source,
    file_matches_source,
    hermes_home_dir,
    is_dangling_link,
    is_git_symlink_stub,
    is_link_or_junction,
    is_managed_opencode_command,
    is_non_portable_fs,
    legacy_windows_hermes_home,
    link_matches_target,
    opencode_config_dir,
    portable_copy_reason,
    read_link_target,
    remove_link_safely,
    sync_dir_copy,
)
from validate import parse_frontmatter, read_skill_version, validate_skill  # noqa: E402

try:
    from fast import check_index as fast_check_index  # noqa: E402
    from fast import generate_index as fast_generate_index  # noqa: E402
except ImportError:
    fast_check_index = None
    fast_generate_index = None

OPENCODE_CMD_SRC = SKILL_DIR / "assets" / "opencode-command.md"

AGENTS_MD_SNIPPET = (
    "## Project Memory\n\n"
    "- **Skill lookup (index-first):** If `.agents/INDEX.md` exists, read it first to pick "
    "the relevant skill instead of scanning or loading every `SKILL.md` in full.\n"
    "- **Definition of Done:** Before reporting a task complete after modifying 2+ source "
    "files or resolving a non-trivial workflow, integration, or repeated debugging trap: run "
    "`/project-memory save` (or `/project-memory audit`) and show the `project-memory:` "
    "status banner and diff for review.\n"
)


def is_meta_repo(repo: Path) -> bool:
    """True when repo is the project-memory distribution repo itself."""
    return (repo / "skills" / SKILL_NAME / "SKILL.md").is_file()


def _norm_path_key(path: Path) -> str:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    return os.path.normcase(str(resolved))


def discover_skills(repo: Path) -> tuple[list[Path], list[Path]]:
    skills_dir = repo / ".agents" / "skills"
    if not skills_dir.is_dir():
        return [], []
    skills: list[Path] = []
    for entry in sorted(skills_dir.iterdir()):
        if not entry.is_dir():
            continue
        try:
            names = os.listdir(entry)
        except OSError:
            continue
        if "SKILL.md" in names and (entry / "SKILL.md").is_file():
            skills.append(entry / "SKILL.md")
    flat_md = sorted(p for p in skills_dir.glob("*.md") if p.is_file())
    return skills, flat_md


def discover_wrong_case_skills(repo: Path) -> list[Path]:
    """Detect skill.md / Skill.md casing mismatches invisible on case-sensitive Linux ext4."""
    skills_dir = repo / ".agents" / "skills"
    if not skills_dir.is_dir():
        return []
    mismatches: list[Path] = []
    for entry in sorted(skills_dir.iterdir()):
        if not entry.is_dir():
            continue
        try:
            names = os.listdir(entry)
        except OSError:
            continue
        if "SKILL.md" in names:
            continue
        for fname in sorted(names):
            if fname.lower() == "skill.md" and (entry / fname).is_file():
                mismatches.append(entry / fname)
    return mismatches


def is_managed_skill_copy(dest: Path, slug: str) -> bool:
    if is_link_or_junction(dest) or not dest.is_dir():
        return False
    skill_md = dest / "SKILL.md"
    if not skill_md.is_file():
        return False
    text = skill_md.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return False
    parts = text.split("---", 2)
    if len(parts) < 3:
        return False
    fields, _ = parse_frontmatter(parts[1])
    return fields.get("name") == slug


def claude_link_state(repo: Path, slug: str, skill_dir: Path) -> str:
    dest = repo / ".claude" / "skills" / slug
    rel_posix = f"../../.agents/skills/{slug}"
    if is_link_or_junction(dest):
        if is_dangling_link(dest):
            return f"conflict (dangling link to {read_link_target(dest)})"
        if link_matches_target(dest, skill_dir):
            reason = portable_copy_reason(dest, skill_dir)
            if reason:
                return f"non-portable link on {reason} (run wire --copy)"
            return "linked"
        return f"conflict (points to {read_link_target(dest)})"
    if is_git_symlink_stub(dest, rel_posix):
        return "conflict (git symlink stub — run wire --copy or enable git core.symlinks)"
    if dest.is_dir():
        if dir_matches_source(dest, skill_dir):
            return "synced (copy)"
        if is_managed_skill_copy(dest, slug):
            return "stale (copy differs from .agents/skills)"
        return "conflict (not a link)"
    if dest.exists():
        return "conflict (not a link)"
    return "missing"


def opencode_skill_shadows(repo: Path, slug: str, skill_dir: Path) -> bool:
    """Return True if .opencode/skills/<slug> exists as a separate entry that shadows .agents/skills/<slug>."""
    oc_entry = repo / ".opencode" / "skills" / slug
    if not is_link_or_junction(oc_entry) and not oc_entry.exists():
        return False
    if is_link_or_junction(oc_entry) and link_matches_target(oc_entry, skill_dir):
        return False
    return True


def opencode_repo_cmd_state(repo: Path) -> str:
    dest = repo / ".opencode" / "commands" / f"{SKILL_NAME}.md"
    if is_link_or_junction(dest):
        if is_dangling_link(dest):
            return f"conflict (dangling link to {read_link_target(dest)})"
        if OPENCODE_CMD_SRC.is_file() and link_matches_target(dest, OPENCODE_CMD_SRC):
            return "linked"
        return f"conflict (points to {read_link_target(dest)})"
    if dest.is_file():
        if OPENCODE_CMD_SRC.is_file() and file_matches_source(dest, OPENCODE_CMD_SRC):
            return "installed"
        if is_managed_opencode_command(dest):
            return "stale (run wire --opencode to refresh)"
        return "customized"
    if dest.exists():
        return "conflict (not a file)"
    return "missing"


def gitignore_status(repo: Path) -> str:
    try:
        inside = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return "unknown (git not found)"
    if inside.returncode != 0:
        stderr_lower = (inside.stderr or "").lower()
        if "dubious ownership" in stderr_lower:
            return f"unknown (git dubious ownership — run: git config --global --add safe.directory {repo})"
        return "not-a-git-repo"
    chk = subprocess.run(
        ["git", "-C", str(repo), "check-ignore", "-q", ".agents/skills"],
        capture_output=True,
        text=True,
        check=False,
    )
    if chk.returncode == 0:
        if is_meta_repo(repo):
            return "ignored (.agents/skills is gitignored; expected for meta-repo distribution)"
        return "ignored (.agents/skills is gitignored; un-ignore to share skills and enable pm.py drift --ci)"
    if chk.returncode == 1:
        return "trackable"
    return "unknown"


def find_git_root_dir(start: Path) -> Path | None:
    """Nearest ancestor containing .git (dir or file), excluding user home (matches Hermes)."""
    try:
        cur = start.resolve()
        home = Path.home().resolve()
    except OSError:
        return None
    for _ in range(64):
        if (cur / ".git").exists():
            return None if _norm_path_key(cur) == _norm_path_key(home) else cur
        if cur.parent == cur:
            return None
        cur = cur.parent
    return None


def agents_md_has_trigger(repo: Path) -> bool:
    agents_md = repo / "AGENTS.md"
    if not agents_md.is_file():
        return False
    return SKILL_NAME in agents_md.read_text(encoding="utf-8", errors="replace")


def claude_md_has_trigger(repo: Path) -> bool:
    claude_md = repo / "CLAUDE.md"
    if not claude_md.is_file():
        return False
    text = claude_md.read_text(encoding="utf-8", errors="replace")
    return "@AGENTS.md" in text or SKILL_NAME in text


def _parse_yaml_path_scalar(raw: str) -> str:
    """Decode a YAML path scalar, preserving Windows backslashes in double-quoted strings."""
    s = raw.strip()
    if not s:
        return ""
    if s[0] == '"':
        out: list[str] = []
        i = 1
        while i < len(s):
            ch = s[i]
            if ch == "\\" and i + 1 < len(s):
                nxt = s[i + 1]
                out.append("\n" if nxt == "n" else "\t" if nxt == "t" else nxt)
                i += 2
                continue
            if ch == '"':
                return "".join(out).strip()
            out.append(ch)
            i += 1
        return "".join(out).strip()
    if s[0] == "'":
        out_sq: list[str] = []
        i = 1
        while i < len(s):
            if s[i] == "'":
                if i + 1 < len(s) and s[i + 1] == "'":
                    out_sq.append("'")
                    i += 2
                    continue
                return "".join(out_sq).strip()
            out_sq.append(s[i])
            i += 1
        return "".join(out_sq).strip()
    return re.sub(r"\s+#.*$", "", s).strip()


def _split_inline_yaml_list(inner: str) -> list[str]:
    items: list[str] = []
    cur: list[str] = []
    quote: str | None = None
    i = 0
    while i < len(inner):
        ch = inner[i]
        if quote == '"' and ch == "\\" and i + 1 < len(inner):
            cur.append(ch)
            cur.append(inner[i + 1])
            i += 2
            continue
        if quote:
            cur.append(ch)
            if ch == quote:
                if quote == "'" and i + 1 < len(inner) and inner[i + 1] == "'":
                    cur.append("'")
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if ch in ('"', "'"):
            quote = ch
            cur.append(ch)
        elif ch == ",":
            items.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    if cur:
        items.append("".join(cur))
    return items


def parse_hermes_trusted_dirs(config_text: str) -> list[Path]:
    """Extract skills.trusted_project_dirs entries from Hermes config.yaml using stdlib only."""
    paths: list[Path] = []
    lines = config_text.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"^(\s*)trusted_project_dirs\s*:(.*)$", lines[i])
        if not m:
            i += 1
            continue
        base_indent = len(m.group(1))
        rest = re.sub(r"\s+#.*$", "", m.group(2)).strip()
        if rest.startswith("[") and rest.endswith("]"):
            inner = rest[1:-1].strip()
            if inner:
                for raw in _split_inline_yaml_list(inner):
                    cleaned = _parse_yaml_path_scalar(raw)
                    if cleaned:
                        paths.append(Path(os.path.expanduser(os.path.expandvars(cleaned))).resolve())
            i += 1
            continue
        i += 1
        while i < len(lines):
            raw_line = lines[i]
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                i += 1
                continue
            indent = len(raw_line) - len(raw_line.lstrip(" "))
            if indent <= base_indent and not stripped.startswith("-"):
                break
            if indent < base_indent:
                break
            item_m = re.match(r"^\s*-\s*(.+)$", raw_line)
            if item_m:
                val = _parse_yaml_path_scalar(item_m.group(1))
                if val:
                    paths.append(Path(os.path.expanduser(os.path.expandvars(val))).resolve())
            else:
                break
            i += 1
    return paths


def parse_hermes_write_approval(config_text: str) -> bool:
    """Return True if skills.write_approval is truthy in Hermes config.yaml."""
    in_skills = False
    for raw_line in config_text.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        if indent == 0:
            in_skills = bool(re.match(r"^skills\s*:", stripped))
            continue
        if in_skills:
            m = re.match(r"^write_approval\s*:\s*(.+)$", stripped)
            if m:
                val = re.sub(r"\s+#.*$", "", m.group(1)).strip().strip("\"'").lower()
                return val in ("true", "yes", "1")
    return False


def hermes_trust_status(repo: Path) -> str:
    home = Path.home()
    hermes_dir = hermes_home_dir(home)
    hermes_bin = shutil.which("hermes")
    if hermes_bin is None and not hermes_dir.is_dir():
        return "n/a (hermes not installed)"
    config_file = hermes_dir / "config.yaml"
    if not config_file.is_file():
        return f"unknown (config.yaml not found at {config_file}; run: hermes skills trust {repo})"
    try:
        trusted = parse_hermes_trusted_dirs(config_file.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return f"unknown (config.yaml unreadable; run: hermes skills trust {repo})"
    trusted_keys = {_norm_path_key(p) for p in trusted}
    candidates = [_norm_path_key(repo)]
    git_root = find_git_root_dir(repo)
    if git_root is not None:
        candidates.append(_norm_path_key(git_root))
    if any(c in trusted_keys for c in candidates):
        return "trusted"
    trust_target = git_root if git_root is not None else repo
    return f"missing (run on this OS: hermes skills trust {trust_target})"


def git_run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def detect_skill_git_root(skill_dir: Path) -> Path | None:
    try:
        res = git_run(skill_dir, "rev-parse", "--show-toplevel")
    except FileNotFoundError:
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    return Path(res.stdout.strip()).resolve()


def cmd_status(repo: Path) -> int:
    skills, flat_md = discover_skills(repo)
    wrong_case = discover_wrong_case_skills(repo)
    failed = False
    ht = hermes_trust_status(repo)
    fs_type = detect_filesystem_type(repo)

    print(f"Repo: {repo}")
    if fs_type:
        fs_note = " (cross-OS/non-portable for symlinks; copy mode recommended)" if is_non_portable_fs(fs_type) else ""
        print(f"Filesystem: {fs_type}{fs_note}")
    print(f"Git visibility: {gitignore_status(repo)}")
    print(f"AGENTS.md trigger: {'present' if agents_md_has_trigger(repo) else 'missing'}")
    if (repo / "CLAUDE.md").is_file():
        print(f"CLAUDE.md trigger: {'present' if claude_md_has_trigger(repo) else 'missing (@AGENTS.md)'}")
    oc_cmd_state = opencode_repo_cmd_state(repo)
    if oc_cmd_state != "missing":
        print(f"OpenCode command: {oc_cmd_state} (.opencode/commands/{SKILL_NAME}.md)")
        if oc_cmd_state.startswith(("stale", "conflict")):
            print(f"WARN  [opencode] .opencode/commands/{SKILL_NAME}.md: {oc_cmd_state}", file=sys.stderr)
    print(f"Hermes trust: {ht}")
    if not ht.startswith("n/a") and find_git_root_dir(repo) is None:
        print("NOTE  [hermes] no .git found — Hermes only auto-discovers project skills inside a git repo.")

    if not skills and not (repo / ".agents" / "INDEX.md").is_file():
        print("Skills index: n/a (no skills)")
    elif fast_check_index is None:
        print("Skills index: unknown (fast.py unavailable — reinstall project-memory)")
        print("WARN  [index] fast.py unavailable — reinstall project-memory", file=sys.stderr)
    else:
        try:
            idx_info = fast_check_index(repo)
        except Exception as exc:
            print(f"Skills index: error ({exc!r})")
            print(f"WARN  [index] check failed ({exc!r})", file=sys.stderr)
        else:
            st = idx_info["status"]
            if st == "ok":
                print(
                    f"Skills index: ok (.agents/INDEX.md, {idx_info['skills_count']} skills, "
                    f"{idx_info['index_bytes']} bytes)"
                )
            elif st == "missing":
                print("Skills index: missing (run fast.py index or /project-memory wire)")
                print("WARN  [index] .agents/INDEX.md missing (run fast.py index)", file=sys.stderr)
            elif st == "empty":
                print("Skills index: n/a (no skills)")
            else:
                print(f"Skills index: stale ({len(idx_info['problems'])} issue(s); run fast.py index)")
                for prob in idx_info["problems"]:
                    print(f"WARN  [index] {prob}", file=sys.stderr)

    for stray in flat_md:
        failed = True
        print(
            f"ERROR stray flat file: {stray.relative_to(repo)} (move to <skill-slug>/SKILL.md)",
            file=sys.stderr,
        )
    for bad_case in wrong_case:
        failed = True
        print(
            f"ERROR wrong-case skill file: {bad_case.relative_to(repo)} (rename to exact 'SKILL.md' for Linux/ext4)",
            file=sys.stderr,
        )

    if not skills:
        print("Skills: none found in .agents/skills/ — run /project-memory init")
        return 1 if failed else 0

    print(f"Skills ({len(skills)}):")
    for skill_file in skills:
        skill_dir = skill_file.parent
        slug = skill_dir.name
        line_count = len(skill_file.read_text(encoding="utf-8", errors="replace").splitlines())
        errors, warnings = validate_skill(skill_file, strict_hermes=True)
        claude_state = claude_link_state(repo, slug, skill_dir)
        state = "ERROR" if errors else ("WARN" if warnings else "OK")
        print(f"  - {slug}: {state} ({line_count} lines, claude-link: {claude_state})")
        if opencode_skill_shadows(repo, slug, skill_dir):
            print(
                f"      WARN  [opencode] .opencode/skills/{slug} shadows .agents/skills/{slug} "
                "(OpenCode loads .opencode/skills/ first)",
                file=sys.stderr,
            )
        for w in warnings:
            print(f"      WARN  {w}", file=sys.stderr)
        for e in errors:
            print(f"      ERROR {e}", file=sys.stderr)
        if errors:
            failed = True

    return 1 if failed else 0


def cmd_wire(
    repo: Path,
    dry_run: bool,
    skip_claude: bool,
    skip_agents_md: bool,
    trust_hermes: bool,
    copy_mode: bool = False,
    hooks: str | None = None,
    skip_index: bool = False,
    opencode_cmd: bool = False,
) -> int:
    skills, _ = discover_skills(repo)
    status = 0

    if not skip_claude:
        if not skills:
            print("SKIP  [claude] no skills found in .agents/skills/")
        for skill_file in skills:
            skill_dir = skill_file.parent
            slug = skill_dir.name
            dest = repo / ".claude" / "skills" / slug
            rel_target = os.path.join("..", "..", ".agents", "skills", slug)
            state = claude_link_state(repo, slug, skill_dir)
            if state == "linked" and not copy_mode:
                print(f"OK    [claude] already linked: .claude/skills/{slug}")
            elif state == "linked" and copy_mode:
                if dry_run:
                    print(f"[dry-run] convert link to portable copy: .claude/skills/{slug} <- .agents/skills/{slug}")
                else:
                    remove_link_safely(dest)
                    sync_dir_copy(dest, skill_dir)
                    print(f"COPIED (portable copy) [claude] .claude/skills/{slug} <- .agents/skills/{slug}")
            elif state == "synced (copy)":
                print(f"OK    [claude] already synced (copy): .claude/skills/{slug}")
            elif state.startswith("stale (copy"):
                if dry_run:
                    print(f"[dry-run] sync stale copy .claude/skills/{slug} <- .agents/skills/{slug}")
                else:
                    sync_dir_copy(dest, skill_dir)
                    print(f"SYNCED [claude] .claude/skills/{slug} <- .agents/skills/{slug} (copy)")
            elif state.startswith("non-portable link"):
                if dry_run:
                    print(f"[dry-run] replace non-portable link with copy: .claude/skills/{slug} <- .agents/skills/{slug}")
                else:
                    remove_link_safely(dest)
                    sync_dir_copy(dest, skill_dir)
                    print(f"COPIED (portable replacement) [claude] .claude/skills/{slug} <- .agents/skills/{slug}")
            elif state.startswith("conflict (git symlink stub") and copy_mode:
                if dry_run:
                    print(f"[dry-run] replace git symlink stub with copy: .claude/skills/{slug} <- .agents/skills/{slug}")
                else:
                    dest.unlink()
                    sync_dir_copy(dest, skill_dir)
                    print(f"COPIED (replaced git stub) [claude] .claude/skills/{slug} <- .agents/skills/{slug}")
            elif state.startswith("conflict"):
                print(f"ERROR [claude] .claude/skills/{slug}: {state} (refusing to overwrite)", file=sys.stderr)
                status = 1
            elif dry_run:
                reason = "portable copy" if copy_mode else portable_copy_reason(dest, skill_dir)
                if reason:
                    print(f"[dry-run] copy ({reason}) .agents/skills/{slug} -> .claude/skills/{slug}")
                else:
                    print(f"[dry-run] link .claude/skills/{slug} -> {rel_target}")
            else:
                reason = None if copy_mode else portable_copy_reason(dest, skill_dir)
                try:
                    mode = create_dir_link(dest, skill_dir, link_target_str=rel_target, force_copy=copy_mode)
                except OSError as exc:
                    print(f"ERROR [claude] .claude/skills/{slug}: {exc}", file=sys.stderr)
                    status = 1
                else:
                    if mode == "copy":
                        label = "COPIED (portable copy)" if copy_mode else f"COPIED ({reason or 'portable'} fallback)"
                    else:
                        label = f"LINKED ({mode})"
                    print(f"{label} [claude] .claude/skills/{slug} -> {rel_target}")

    if not skip_agents_md:
        agents_md = repo / "AGENTS.md"
        if agents_md_has_trigger(repo):
            print("OK    [AGENTS.md] project-memory trigger already present")
        elif dry_run:
            action = "append" if agents_md.is_file() else "create"
            print(f"[dry-run] {action} AGENTS.md with '## Project Memory' trigger")
        else:
            if agents_md.is_file():
                existing = agents_md.read_text(encoding="utf-8")
                sep = "" if existing.endswith("\n\n") else ("\n" if existing.endswith("\n") else "\n\n")
                agents_md.write_text(existing + sep + AGENTS_MD_SNIPPET, encoding="utf-8")
                print("UPDATED [AGENTS.md] appended '## Project Memory' trigger")
            else:
                agents_md.write_text(AGENTS_MD_SNIPPET, encoding="utf-8")
                print("CREATED [AGENTS.md] with '## Project Memory' trigger")

        claude_md = repo / "CLAUDE.md"
        if claude_md.is_file():
            if claude_md_has_trigger(repo):
                print("OK    [CLAUDE.md] already references AGENTS.md / project-memory")
            elif dry_run:
                print("[dry-run] append '@AGENTS.md' passthrough to CLAUDE.md")
            else:
                existing_claude = claude_md.read_text(encoding="utf-8")
                sep_c = "" if existing_claude.endswith("\n\n") else ("\n" if existing_claude.endswith("\n") else "\n\n")
                claude_md.write_text(existing_claude + sep_c + "@AGENTS.md\n", encoding="utf-8")
                print("UPDATED [CLAUDE.md] appended '@AGENTS.md' passthrough")

    if not skip_index:
        if not skills:
            print("SKIP  [index] no skills found in .agents/skills/")
        elif fast_generate_index is None:
            print("WARN  [index] fast.py unavailable — reinstall project-memory", file=sys.stderr)
        else:
            try:
                idx_res = fast_generate_index(repo, dry_run=dry_run)
            except Exception as exc:
                print(
                    f"WARN  [index] failed to refresh .agents/INDEX.md ({exc!r})",
                    file=sys.stderr,
                )
            else:
                st = idx_res["status"]
                if st == "unchanged":
                    print(
                        f"OK    [index] .agents/INDEX.md up to date ({idx_res['skills_count']} skills, "
                        f"{idx_res['bytes']} bytes)"
                    )
                elif st == "dry-run":
                    print(
                        f"[dry-run] write .agents/INDEX.md ({idx_res['skills_count']} skills, "
                        f"{idx_res['bytes']} bytes)"
                    )
                elif st == "written":
                    print(
                        f"INDEX [index] wrote .agents/INDEX.md ({idx_res['skills_count']} skills, "
                        f"{idx_res['bytes']} bytes)"
                    )
                for w in idx_res.get("warnings", []):
                    print(f"WARN  [index] {w}", file=sys.stderr)

    if opencode_cmd:
        oc_dest = repo / ".opencode" / "commands" / f"{SKILL_NAME}.md"
        if not OPENCODE_CMD_SRC.is_file():
            print(f"ERROR [opencode] asset not found: {OPENCODE_CMD_SRC}", file=sys.stderr)
            status = 1
        else:
            oc_state = opencode_repo_cmd_state(repo)
            if oc_state == "installed":
                print(f"OK    [opencode] .opencode/commands/{SKILL_NAME}.md already up to date")
            elif oc_state == "linked":
                if copy_mode:
                    if dry_run:
                        print(f"[dry-run] convert link to copy .opencode/commands/{SKILL_NAME}.md")
                    else:
                        oc_dest.unlink()
                        _atomic_write_text(oc_dest, OPENCODE_CMD_SRC.read_text(encoding="utf-8"))
                        print(f"COPIED [opencode] .opencode/commands/{SKILL_NAME}.md (replaced link)")
                else:
                    print(f"OK    [opencode] already linked: .opencode/commands/{SKILL_NAME}.md")
            elif oc_state.startswith("stale"):
                if dry_run:
                    print(f"[dry-run] update .opencode/commands/{SKILL_NAME}.md")
                else:
                    _atomic_write_text(oc_dest, OPENCODE_CMD_SRC.read_text(encoding="utf-8"))
                    print(f"UPDATED [opencode] .opencode/commands/{SKILL_NAME}.md")
            elif oc_state == "customized" or oc_state.startswith("conflict"):
                print(
                    f"ERROR [opencode] .opencode/commands/{SKILL_NAME}.md: {oc_state} (refusing to overwrite)",
                    file=sys.stderr,
                )
                status = 1
            elif dry_run:
                print(f"[dry-run] write .opencode/commands/{SKILL_NAME}.md")
            else:
                _atomic_write_text(oc_dest, OPENCODE_CMD_SRC.read_text(encoding="utf-8"))
                print(f"WIRED [opencode] wrote .opencode/commands/{SKILL_NAME}.md")

    ht = hermes_trust_status(repo)
    if ht == "trusted":
        if trust_hermes:
            print("OK    [hermes] project already trusted")
    elif ht.startswith("n/a"):
        if trust_hermes:
            print("ERROR [hermes] hermes CLI not installed", file=sys.stderr)
            status = 1
    elif trust_hermes:
        if dry_run:
            print(f"[dry-run] hermes skills trust {repo}")
        elif shutil.which("hermes") is None:
            print("ERROR [hermes] hermes CLI not found in PATH", file=sys.stderr)
            status = 1
        else:
            res = subprocess.run(["hermes", "skills", "trust", str(repo)], capture_output=True, text=True, check=False)
            if res.returncode == 0:
                print(f"TRUSTED [hermes] {repo}")
            else:
                msg = (res.stderr or res.stdout).strip() or f"exit {res.returncode}"
                print(f"ERROR [hermes] hermes skills trust failed: {msg}", file=sys.stderr)
                status = 1
    else:
        print(f"NOTE  [hermes] project not trusted yet — run: hermes skills trust {repo} (or re-run wire with --trust-hermes)")

    if hooks is not None:
        if hooks == "auto":
            hook_targets = ["antigravity"] if skip_claude else ["antigravity", "claude"]
        else:
            hook_targets = [h.strip().lower() for h in hooks.split(",") if h.strip()]
        valid_hooks = {"antigravity", "claude"}
        for target_h in hook_targets:
            if target_h not in valid_hooks:
                print(
                    f"ERROR [hooks] unknown target {target_h!r} (expected: antigravity, claude)",
                    file=sys.stderr,
                )
                status = 1
                continue
            wire_fn = wire_antigravity_hook if target_h == "antigravity" else wire_claude_hook
            h_state, h_msg = wire_fn(repo, Path(__file__), dry_run=dry_run)
            if h_state == "ok":
                print(f"OK    [hooks:{target_h}] {h_msg}")
            elif h_state == "dry-run":
                print(f"[dry-run] [hooks:{target_h}] {h_msg}")
            elif h_state == "error":
                print(f"ERROR [hooks:{target_h}] {h_msg}", file=sys.stderr)
                status = 1
            else:
                print(f"WIRED [hooks:{target_h}] {h_msg}")
        if not dry_run and not has_drift_baseline(repo):
            try:
                base = mark_drift_reviewed(repo)
            except (RuntimeError, OSError):
                pass
            else:
                print(
                    f"BASELINE [drift] recorded current working tree ({base['dirty_count']} dirty source file(s)) "
                    "so pre-existing files do not trigger false drift"
                )
        if not ht.startswith("n/a"):
            print(
                f'NOTE  [hermes] for scheduled repo audits, run: hermes cron add --workdir {repo} '
                '--schedule "0 18 * * 1-5" --message "Run /project-memory audit"'
            )

    gi = gitignore_status(repo)
    if gi.startswith("ignored"):
        if is_meta_repo(repo):
            print("NOTE  .agents/skills is gitignored (expected for meta-repo distribution).")
        else:
            print(
                "NOTE  .agents/skills is gitignored; un-ignore .agents/skills/ in .gitignore "
                "to share skills across machines and enable pm.py drift --ci."
            )

    return status


def cmd_drift(
    repo: Path,
    *,
    threshold: int,
    mark: bool,
    ci_mode: bool,
    fail_on_drift: bool,
    as_json: bool,
) -> int:
    if mark:
        try:
            res = mark_drift_reviewed(repo)
        except (RuntimeError, OSError) as exc:
            print(f"ERROR [drift] {exc}", file=sys.stderr)
            return 1
        if as_json:
            print(json.dumps(res, indent=2))
        else:
            short_head = res["head"][:7] if res["head"] else "unborn"
            print(
                f"MARKED [drift] {repo} (head: {short_head}, dirty source files: {res['dirty_count']})"
            )
        return 0

    info = compute_drift(repo, threshold=threshold, ci_mode=ci_mode)
    if as_json:
        print(json.dumps(info, indent=2))
    else:
        print(f"Repo: {repo}")
        print(f"Mode: {info.get('mode', 'ci' if ci_mode else 'live')}")
        print(f"Status: {str(info.get('status', 'unknown')).upper()} — {info.get('message', '')}")
        changed = info.get("changed_since_mark")
        dirty_files = info.get("dirty_source_files") or []
        shown_files = changed if (info.get("has_baseline") and changed is not None) else dirty_files
        if shown_files:
            label = "Changed source files since last mark" if info.get("has_baseline") else "Dirty source files"
            print(f"{label} ({len(shown_files)}):")
            for path in shown_files[:10]:
                print(f"  - {path}")
            if len(shown_files) > 10:
                print(f"  ... (+{len(shown_files) - 10} more)")
        commits = info.get("source_commits") or []
        if commits:
            print(f"Source commits since last audit ({len(commits)}):")
            for line in commits[:10]:
                print(f"  - {line}")
            if len(commits) > 10:
                print(f"  ... (+{len(commits) - 10} more)")
    if fail_on_drift and info.get("needs_review"):
        return 1
    return 0


def cmd_hook(repo_arg: str | None, *, harness: str, threshold: int, timeout: float) -> int:
    try:
        stdin_text = sys.stdin.read() if not sys.stdin.isatty() else ""
        repo_override = Path(repo_arg).resolve() if repo_arg else None
        result = run_hook(
            stdin_text,
            repo_override=repo_override,
            harness=harness,
            threshold=threshold,
            timeout=timeout,
        )
        print(json.dumps(result))
    except BaseException:
        print("{}")
    return 0


def cmd_doctor(repo: Path | None) -> int:
    fails = 0
    warns = 0

    def report(level: str, msg: str) -> None:
        nonlocal fails, warns
        if level == "FAIL":
            fails += 1
        elif level == "WARN":
            warns += 1
        print(f"[{level:4s}] {msg}")

    skill_md = SKILL_DIR / "SKILL.md"
    version = read_skill_version(skill_md)

    print("=== Runtime & Meta-Skill ===")
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 10):
        report("PASS", f"Python {py_ver}")
    else:
        report("FAIL", f"Python {py_ver} (< 3.10 unsupported)")

    if shutil.which("git"):
        report("PASS", "git available in PATH")
    else:
        report("WARN", "git not found in PATH (update & gitignore checks limited)")

    errs, ws = validate_skill(skill_md, strict_hermes=True)
    if errs:
        report("FAIL", f"Bundled SKILL.md invalid ({len(errs)} error(s)): {errs[0]}")
    elif ws:
        report("WARN", f"Bundled SKILL.md v{version} valid with {len(ws)} warning(s): {ws[0]}")
    else:
        report("PASS", f"Bundled SKILL.md v{version} passes --strict-hermes")

    git_root = detect_skill_git_root(SKILL_DIR)
    if git_root is not None:
        branch = git_run(git_root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "detached"
        dirty = bool(git_run(git_root, "status", "--porcelain").stdout.strip())
        if dirty:
            report("WARN", f"Meta-skill git checkout on '{branch}' has uncommitted changes")
        else:
            report("PASS", f"Meta-skill git checkout clean on '{branch}'")
    else:
        report("INFO", "Meta-skill installed as standalone copy (non-git)")

    print("\n=== Global Harness Links ===")
    home = Path.home()
    hermes_dir = hermes_home_dir(home)
    oc_dir = opencode_config_dir(home)
    harness_paths = [
        ("antigravity", home / ".gemini" / "config" / "skills" / SKILL_NAME),
        ("claude", home / ".claude" / "skills" / SKILL_NAME),
        ("hermes", hermes_dir / "skills" / SKILL_NAME),
        ("opencode", oc_dir / "skills" / SKILL_NAME),
        ("agents", home / ".agents" / "skills" / SKILL_NAME),
    ]
    installed_any = False
    for label, dest in harness_paths:
        if is_dangling_link(dest):
            installed_any = True
            report("FAIL", f"[{label}] dangling link: {dest} -> {read_link_target(dest)}")
        elif is_link_or_junction(dest):
            installed_any = True
            if link_matches_target(dest, SKILL_DIR):
                if label == "antigravity":
                    report(
                        "WARN",
                        f"[antigravity] symlinked install ({dest} -> {read_link_target(dest)}) may hit "
                        "cross-repo read_file/sandbox boundaries; reinstall with: "
                        "python3 install.py --target antigravity --copy",
                    )
                else:
                    report("PASS", f"[{label}] linked: {dest}")
            else:
                report("WARN", f"[{label}] links elsewhere: {dest} -> {read_link_target(dest)}")
        elif dest.is_dir():
            installed_any = True
            copied_ver = read_skill_version(dest / "SKILL.md")
            if copied_ver == version and dir_matches_source(dest, SKILL_DIR):
                report("PASS", f"[{label}] standalone copy (v{copied_ver}): {dest}")
            elif copied_ver == version:
                report("WARN", f"[{label}] standalone copy differs from bundled source (v{copied_ver}): {dest}")
            else:
                report("WARN", f"[{label}] stale copy (v{copied_ver} vs bundled v{version}): {dest}")
    if not installed_any:
        report("WARN", "No global harness installations found (run install.py or npx skills add)")

    legacy_hermes = legacy_windows_hermes_home(home)
    if legacy_hermes is not None:
        legacy_skill = legacy_hermes / "skills" / SKILL_NAME
        if is_link_or_junction(legacy_skill) or legacy_skill.exists():
            report(
                "WARN",
                f"[hermes] legacy Windows install at {legacy_skill}; native Windows Hermes reads {hermes_dir / 'skills' / SKILL_NAME}",
            )

    hermes_dest = hermes_dir / "skills" / SKILL_NAME
    if is_link_or_junction(hermes_dest) or hermes_dest.is_dir():
        hermes_cfg = hermes_dir / "config.yaml"
        if hermes_cfg.is_file() and parse_hermes_write_approval(
            hermes_cfg.read_text(encoding="utf-8", errors="replace")
        ):
            report("PASS", "Hermes skills.write_approval is enabled")
        else:
            report(
                "WARN",
                f"Hermes skills.write_approval is not enabled (set skills.write_approval: true in {hermes_cfg} to guard global skills)",
            )

    oc_cmd = oc_dir / "commands" / f"{SKILL_NAME}.md"
    oc_present = (
        bool(os.environ.get("OPENCODE_CONFIG_DIR", "").strip())
        or oc_dir.is_dir()
        or oc_cmd.is_symlink()
        or oc_cmd.exists()
        or shutil.which("opencode") is not None
    )
    if oc_present and OPENCODE_CMD_SRC.is_file():
        if is_dangling_link(oc_cmd):
            report("FAIL", f"[opencode] dangling slash command link: {oc_cmd} -> {read_link_target(oc_cmd)}")
        elif file_matches_source(oc_cmd, OPENCODE_CMD_SRC):
            report("PASS", f"[opencode] slash command installed: {oc_cmd}")
        elif oc_cmd.is_file():
            report(
                "WARN",
                f"[opencode] slash command differs from bundled asset (stale or customized): {oc_cmd}",
            )
        else:
            report(
                "WARN",
                f"[opencode] slash command missing at {oc_cmd} (run: python3 install.py --target opencode)",
            )

    if repo is not None:
        print(f"\n=== Target Repository ({repo}) ===")
        fs_type = detect_filesystem_type(repo)
        if fs_type:
            if is_non_portable_fs(fs_type):
                report("INFO", f"Filesystem: {fs_type} (cross-OS/non-portable for symlinks; copy mode auto-enabled)")
            else:
                report("INFO", f"Filesystem: {fs_type}")
        skills, flat_md = discover_skills(repo)
        wrong_case = discover_wrong_case_skills(repo)
        for stray in flat_md:
            report("FAIL", f"Stray flat file: {stray.relative_to(repo)} (must use <skill-slug>/SKILL.md)")
        for bad_case in wrong_case:
            report(
                "FAIL",
                f"Wrong-case skill file: {bad_case.relative_to(repo)} (rename to exact 'SKILL.md' for Linux/ext4 portability)",
            )
        if not skills:
            report("INFO", "No skills in .agents/skills/ (run /project-memory init)")
        for sf in skills:
            slug = sf.parent.name
            s_errs, s_ws = validate_skill(sf, strict_hermes=True)
            if s_errs:
                report("FAIL", f"Skill '{slug}': {s_errs[0]}")
            elif s_ws:
                report("WARN", f"Skill '{slug}': {s_ws[0]}")
            else:
                report("PASS", f"Skill '{slug}' passes --strict-hermes")

            c_state = claude_link_state(repo, slug, sf.parent)
            if c_state == "linked":
                report("PASS", f"Claude link '.claude/skills/{slug}' healthy")
            elif c_state == "synced (copy)":
                report("PASS", f"Claude mirror '.claude/skills/{slug}' synced (copy)")
            elif c_state.startswith("stale (copy"):
                report("WARN", f"Claude mirror '.claude/skills/{slug}': {c_state} (run /project-memory wire)")
            elif c_state.startswith("non-portable link"):
                report("WARN", f"Claude link '.claude/skills/{slug}': {c_state}")
            elif c_state.startswith("conflict"):
                report("FAIL", f"Claude link '.claude/skills/{slug}': {c_state}")
            elif (repo / ".claude").is_dir():
                report("WARN", f"Claude link '.claude/skills/{slug}' missing (run /project-memory wire)")

            if opencode_skill_shadows(repo, slug, sf.parent):
                report(
                    "WARN",
                    f"OpenCode shadow '.opencode/skills/{slug}' overrides '.agents/skills/{slug}' "
                    "(OpenCode loads .opencode/skills/ first)",
                )

        if skills or (repo / ".agents" / "INDEX.md").is_file():
            if fast_check_index is None:
                report("WARN", "Skills index check skipped: fast.py unavailable (reinstall project-memory)")
            else:
                try:
                    idx_info = fast_check_index(repo)
                except Exception as exc:
                    report("WARN", f"Skills index check failed ({exc!r})")
                else:
                    st = idx_info["status"]
                    if st == "ok":
                        report(
                            "PASS",
                            f"Skills index (.agents/INDEX.md) consistent ({idx_info['skills_count']} skill(s), "
                            f"{idx_info['index_bytes']} bytes)",
                        )
                    elif st == "missing":
                        report(
                            "WARN",
                            "Skills index missing at .agents/INDEX.md (run fast.py index or /project-memory wire)",
                        )
                    elif st != "empty":
                        detail = idx_info["problems"][0] if idx_info["problems"] else "out of date"
                        report("WARN", f"Skills index (.agents/INDEX.md) stale: {detail} (run fast.py index)")

        if agents_md_has_trigger(repo):
            report("PASS", "AGENTS.md contains project-memory trigger")
        else:
            report("WARN", "AGENTS.md missing project-memory trigger (run /project-memory wire)")

        oc_repo_state = opencode_repo_cmd_state(repo)
        if oc_repo_state in ("installed", "linked"):
            report("PASS", f"Repo OpenCode command '.opencode/commands/{SKILL_NAME}.md' up to date")
        elif oc_repo_state.startswith("stale"):
            report(
                "WARN",
                f"Repo OpenCode command '.opencode/commands/{SKILL_NAME}.md' is stale (run /project-memory wire --opencode)",
            )
        elif oc_repo_state == "customized":
            report("INFO", f"Repo OpenCode command '.opencode/commands/{SKILL_NAME}.md' is customized")
        elif oc_repo_state.startswith("conflict"):
            report("FAIL", f"Repo OpenCode command '.opencode/commands/{SKILL_NAME}.md': {oc_repo_state}")

        ht = hermes_trust_status(repo)
        if ht == "trusted":
            report("PASS", "Hermes project trust enabled")
        elif ht.startswith("n/a"):
            report("INFO", f"Hermes trust: {ht}")
        else:
            report("WARN", f"Hermes trust: {ht}")
        if not ht.startswith("n/a") and find_git_root_dir(repo) is None:
            report("WARN", "No .git directory found (Hermes only auto-discovers project skills inside a git repo)")

        report("INFO", f"Git visibility: {gitignore_status(repo)}")

    verdict = "UNHEALTHY" if fails else "HEALTHY"
    print(f"\nVerdict: {verdict} ({fails} error(s), {warns} warning(s)) — {SKILL_NAME} v{version}")
    return 1 if fails else 0


def cmd_update(check_only: bool, branch_override: str | None) -> int:
    skill_md = SKILL_DIR / "SKILL.md"
    old_ver = read_skill_version(skill_md)
    git_root = detect_skill_git_root(SKILL_DIR)

    if git_root is None:
        print(f"Installed {SKILL_NAME} v{old_ver} (standalone non-git copy at {SKILL_DIR}).")
        print("Upgrade using the method you installed with:")
        print("  - npx skills:   npx skills add Harsya1/ProjectMemory")
        print("  - Hermes CLI:   hermes skills update")
        print("  - Git clone:    git -C <repo> pull --ff-only && python3 <repo>/install.py  (add --copy only if all targets use copy mode)")
        return 0

    branch = git_run(git_root, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or "HEAD"
    fetch = git_run(git_root, "fetch", "--quiet")
    if fetch.returncode != 0:
        detail = (fetch.stderr or fetch.stdout).strip() or f"exit {fetch.returncode}"
        print(f"ERROR: git fetch failed: {detail}", file=sys.stderr)
        return 1

    if branch_override:
        upstream = f"origin/{branch_override}"
        verify_ref = git_run(git_root, "rev-parse", "--verify", upstream)
        if verify_ref.returncode != 0:
            print(f"ERROR: remote branch '{upstream}' not found.", file=sys.stderr)
            return 1
    else:
        up = git_run(git_root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
        if up.returncode != 0 or not up.stdout.strip():
            print("ERROR: current branch has no upstream tracking ref (pass --branch v1).", file=sys.stderr)
            return 1
        upstream = up.stdout.strip()

    behind = int(git_run(git_root, "rev-list", "--count", f"HEAD..{upstream}").stdout.strip() or "0")
    ahead = int(git_run(git_root, "rev-list", "--count", f"{upstream}..HEAD").stdout.strip() or "0")
    dirty = bool(git_run(git_root, "status", "--porcelain").stdout.strip())

    if check_only:
        if behind == 0:
            extra = f", {ahead} ahead" if ahead else ""
            dirty_note = ", uncommitted changes present" if dirty else ""
            print(f"Up to date: {SKILL_NAME} v{old_ver} (branch '{branch}', upstream '{upstream}'{extra}{dirty_note}).")
        else:
            print(
                f"Update available: {behind} commit(s) behind '{upstream}' (installed {SKILL_NAME} v{old_ver} on '{branch}')."
            )
            print("Run without --check to apply fast-forward update.")
        return 0

    if dirty:
        print("ERROR: working tree has uncommitted changes — commit or stash before updating.", file=sys.stderr)
        return 1

    if behind == 0:
        print(f"Already up to date: {SKILL_NAME} v{old_ver} (branch '{branch}').")
        return 0

    merge = git_run(git_root, "merge", "--ff-only", upstream)
    if merge.returncode != 0:
        detail = (merge.stderr or merge.stdout).strip() or f"exit {merge.returncode}"
        print(f"ERROR: fast-forward update failed: {detail}", file=sys.stderr)
        return 1

    new_ver = read_skill_version(skill_md)
    errs, _ = validate_skill(skill_md, strict_hermes=True)
    if errs:
        print(f"ERROR: updated SKILL.md failed validation: {errs[0]}", file=sys.stderr)
        return 1

    ver_transition = f"v{old_ver} -> v{new_ver}" if new_ver != old_ver else f"v{new_ver}"
    print(f"Updated {SKILL_NAME}: {ver_transition} ({behind} commit(s) applied from '{upstream}').")
    if fast_check_index is not None and (git_root / ".agents" / "INDEX.md").is_file():
        try:
            idx_info = fast_check_index(git_root)
        except Exception:
            idx_info = None
        if idx_info and idx_info.get("status") not in ("ok", "empty"):
            print(
                "WARN: .agents/INDEX.md is stale after update (run fast.py index to refresh).",
                file=sys.stderr,
            )
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError, ValueError):
            pass
    parser = argparse.ArgumentParser(description="Helper CLI for /project-memory status, wire, doctor, and update.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_status = sub.add_parser("status", help="List and validate in-repo skills and wiring status.")
    p_status.add_argument("repo", nargs="?", default=".", help="Target repository path (default: current dir).")

    p_wire = sub.add_parser("wire", help="Safely wire .claude/skills links (or portable copies) and AGENTS.md trigger.")
    p_wire.add_argument("repo", nargs="?", default=".", help="Target repository path (default: current dir).")
    p_wire.add_argument("--dry-run", action="store_true", help="Preview changes without modifying disk.")
    p_wire.add_argument("--copy", action="store_true", help="Copy skills into .claude/skills/ instead of symlinks/junctions (for dual-boot shared NTFS).")
    p_wire.add_argument("--skip-claude", action="store_true", help="Skip creating .claude/skills links.")
    p_wire.add_argument("--skip-agents-md", action="store_true", help="Skip creating/updating AGENTS.md.")
    p_wire.add_argument("--skip-index", action="store_true", help="Skip generating/refreshing .agents/INDEX.md.")
    p_wire.add_argument(
        "--opencode",
        action="store_true",
        help="Opt-in: install repo-local OpenCode slash command (.opencode/commands/project-memory.md); skills stay native in .agents/skills/.",
    )
    p_wire.add_argument("--trust-hermes", action="store_true", help="Explicitly run 'hermes skills trust <repo>'.")
    p_wire.add_argument(
        "--hooks",
        nargs="?",
        const="auto",
        default=None,
        metavar="TARGETS",
        help="Opt-in: wire deterministic Stop hooks into .agents/hooks.json and/or .claude/settings.json (comma-separated: antigravity,claude).",
    )

    p_drift = sub.add_parser("drift", help="Detect source drift since last skill review/audit (live or CI mode).")
    p_drift.add_argument("repo", nargs="?", default=".", help="Target repository path (default: current dir).")
    p_drift.add_argument(
        "--threshold",
        type=int,
        default=DEFAULT_DRIFT_THRESHOLD,
        help=f"Minimum source files/commits to trigger drift (default: {DEFAULT_DRIFT_THRESHOLD}).",
    )
    p_drift.add_argument("--mark", action="store_true", help="Mark current HEAD and working tree as reviewed.")
    p_drift.add_argument("--ci", action="store_true", help="Use Git-history baseline (.agents/skills/) for CI checks.")
    p_drift.add_argument("--fail-on-drift", action="store_true", help="Exit 1 when drift exceeds threshold.")
    p_drift.add_argument("--json", action="store_true", help="Emit machine-readable JSON output.")

    p_hook = sub.add_parser("hook", help="Fail-open lifecycle hook adapter for Antigravity, Claude Code, and Hermes.")
    p_hook.add_argument("repo", nargs="?", default=None, help="Optional target repository path (defaults to payload cwd).")
    p_hook.add_argument(
        "--harness",
        choices=("auto", "antigravity", "claude", "hermes"),
        default="auto",
        help="Harness JSON dialect (default: auto-detect from stdin).",
    )
    p_hook.add_argument(
        "--threshold",
        type=int,
        default=DEFAULT_DRIFT_THRESHOLD,
        help=f"Minimum source files/commits to nudge (default: {DEFAULT_DRIFT_THRESHOLD}).",
    )
    p_hook.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_HOOK_TIMEOUT,
        help=f"Internal execution time budget in seconds before fail-open (default: {DEFAULT_HOOK_TIMEOUT}).",
    )

    p_doctor = sub.add_parser("doctor", help="Run HEALTHY/UNHEALTHY diagnostics on runtime, global links, and repo.")
    p_doctor.add_argument("repo", nargs="?", default=None, help="Optional target repository path to inspect.")

    p_update = sub.add_parser("update", help="Check for or apply fast-forward updates to project-memory.")
    p_update.add_argument("--check", action="store_true", help="Check for updates without modifying disk.")
    p_update.add_argument("--branch", default=None, help="Compare/update against origin/<branch> instead of upstream.")

    args = parser.parse_args(argv)

    if args.command == "update":
        return cmd_update(check_only=args.check, branch_override=args.branch)

    if args.command == "hook":
        return cmd_hook(
            args.repo,
            harness=args.harness,
            threshold=args.threshold,
            timeout=args.timeout,
        )

    if args.command == "doctor":
        target_repo: Path | None = None
        if args.repo is not None:
            target_repo = Path(args.repo).resolve()
            if not target_repo.is_dir():
                print(f"ERROR: directory not found: {target_repo}", file=sys.stderr)
                return 1
        elif (Path.cwd() / ".agents" / "skills").is_dir():
            target_repo = Path.cwd().resolve()
        return cmd_doctor(target_repo)

    repo = Path(args.repo).resolve()
    if not repo.is_dir():
        print(f"ERROR: directory not found: {repo}", file=sys.stderr)
        return 1

    if args.command == "status":
        return cmd_status(repo)
    if args.command == "drift":
        return cmd_drift(
            repo,
            threshold=args.threshold,
            mark=args.mark,
            ci_mode=args.ci,
            fail_on_drift=args.fail_on_drift,
            as_json=args.json,
        )
    return cmd_wire(
        repo,
        dry_run=args.dry_run,
        skip_claude=args.skip_claude,
        skip_agents_md=args.skip_agents_md,
        trust_hermes=args.trust_hermes,
        copy_mode=args.copy,
        hooks=args.hooks,
        skip_index=args.skip_index,
        opencode_cmd=args.opencode,
    )


if __name__ == "__main__":
    raise SystemExit(main())
