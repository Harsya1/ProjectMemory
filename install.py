#!/usr/bin/env python3
"""Cross-OS machine-level installer for project-memory (Linux, macOS, Windows)."""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
from pathlib import Path

SKILL_NAME = "project-memory"
REPO_DIR = Path(__file__).resolve().parent
SRC_DIR = REPO_DIR / "skills" / SKILL_NAME
SCRIPTS_DIR = SRC_DIR / "scripts"
OPENCODE_CMD_SRC = SRC_DIR / "assets" / "opencode-command.md"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from _links import (  # noqa: E402
    COPY_IGNORE,
    create_dir_link,
    create_file_link_or_copy,
    dir_matches_source,
    file_matches_source,
    hermes_home_dir,
    is_dangling_link,
    is_link_or_junction,
    is_managed_opencode_command,
    link_matches_target,
    opencode_config_dir,
    portable_copy_reason,
    read_link_target,
    remove_link_safely,
    sync_dir_copy,
)
from validate import parse_frontmatter, read_skill_version  # noqa: E402

ALL_TARGET_NAMES = ("antigravity", "claude", "hermes", "opencode", "agents")
DEFAULT_COPY_TARGETS = frozenset({"antigravity"})


def target_dest(name: str, home: Path) -> Path:
    mapping = {
        "antigravity": home / ".gemini" / "config" / "skills" / SKILL_NAME,
        "claude": home / ".claude" / "skills" / SKILL_NAME,
        "hermes": hermes_home_dir(home) / "skills" / SKILL_NAME,
        "opencode": opencode_config_dir(home) / "skills" / SKILL_NAME,
        "agents": home / ".agents" / "skills" / SKILL_NAME,
    }
    if name not in mapping:
        raise ValueError(f"unknown target {name!r} (expected: {', '.join(ALL_TARGET_NAMES)})")
    return mapping[name]


def detect_targets(home: Path) -> list[str]:
    targets: list[str] = []
    if (home / ".gemini" / "config").is_dir():
        targets.append("antigravity")
    if (home / ".claude").is_dir():
        targets.append("claude")
    if os.environ.get("HERMES_HOME", "").strip() or hermes_home_dir(home).is_dir():
        targets.append("hermes")
    if os.environ.get("OPENCODE_CONFIG_DIR", "").strip() or opencode_config_dir(home).is_dir() or shutil.which("opencode"):
        targets.append("opencode")
    targets.append("agents")
    return targets


def handle_opencode_command(home: Path, args: argparse.Namespace) -> int:
    if not OPENCODE_CMD_SRC.is_file():
        print(f"ERROR    [opencode:cmd] asset not found: {OPENCODE_CMD_SRC}", file=sys.stderr)
        return 1
    cmd_dest = opencode_config_dir(home) / "commands" / f"{SKILL_NAME}.md"

    if args.uninstall:
        if cmd_dest.is_symlink():
            if link_matches_target(cmd_dest, OPENCODE_CMD_SRC) or (
                is_dangling_link(cmd_dest) and read_link_target(cmd_dest) == str(OPENCODE_CMD_SRC)
            ):
                if args.dry_run:
                    print(f"[dry-run] remove command link {cmd_dest}")
                else:
                    cmd_dest.unlink()
                    print(f"REMOVED  [opencode:cmd] {cmd_dest}")
            else:
                print(f"SKIP     [opencode:cmd] {cmd_dest} points elsewhere ({read_link_target(cmd_dest)})")
        elif cmd_dest.is_file():
            if file_matches_source(cmd_dest, OPENCODE_CMD_SRC) or args.force:
                if args.dry_run:
                    print(f"[dry-run] rm {cmd_dest}")
                else:
                    cmd_dest.unlink()
                    print(f"REMOVED  [opencode:cmd] {cmd_dest}")
            else:
                print(f"SKIP     [opencode:cmd] {cmd_dest} was customized (pass --force to remove)")
        else:
            print(f"SKIP     [opencode:cmd] {cmd_dest} not installed")
        return 0

    if cmd_dest.is_symlink():
        if link_matches_target(cmd_dest, OPENCODE_CMD_SRC):
            if args.copy:
                if args.dry_run:
                    print(f"[dry-run] convert command link to copy {cmd_dest} <- {OPENCODE_CMD_SRC}")
                    return 0
                cmd_dest.unlink()
                shutil.copy2(OPENCODE_CMD_SRC, cmd_dest)
                print(f"COPIED   [opencode:cmd] {cmd_dest} <- {OPENCODE_CMD_SRC} (replaced link)")
                return 0
            print(f"OK       [opencode:cmd] already linked: {cmd_dest}")
            return 0
        print(
            f"ERROR    [opencode:cmd] {cmd_dest} already links to {read_link_target(cmd_dest)} (refusing to overwrite)",
            file=sys.stderr,
        )
        return 1
    if cmd_dest.exists():
        if file_matches_source(cmd_dest, OPENCODE_CMD_SRC):
            if args.link and portable_copy_reason(cmd_dest, OPENCODE_CMD_SRC) is None:
                if args.dry_run:
                    print(f"[dry-run] convert command copy to link {cmd_dest} -> {OPENCODE_CMD_SRC}")
                    return 0
                cmd_dest.unlink()
                mode = create_file_link_or_copy(cmd_dest, OPENCODE_CMD_SRC)
                label = "COPIED" if mode == "copy" else "LINKED"
                print(f"{label:8s} [opencode:cmd] {cmd_dest} -> {OPENCODE_CMD_SRC} (replaced copy)")
                return 0
            print(f"OK       [opencode:cmd] already installed: {cmd_dest}")
            return 0
        if not cmd_dest.is_file():
            print(
                f"ERROR    [opencode:cmd] {cmd_dest} exists and is not a file (refusing to overwrite)",
                file=sys.stderr,
            )
            return 1
        managed_cmd = is_managed_opencode_command(cmd_dest)
        if args.force or (args.copy and managed_cmd):
            if args.dry_run:
                print(f"[dry-run] overwrite {cmd_dest} <- {OPENCODE_CMD_SRC}")
                return 0
            shutil.copy2(OPENCODE_CMD_SRC, cmd_dest)
            print(f"UPDATED  [opencode:cmd] {cmd_dest} <- {OPENCODE_CMD_SRC}")
            return 0
        if managed_cmd:
            print(
                f"ERROR    [opencode:cmd] {cmd_dest} is a stale copy (re-run with --copy or --force to update)",
                file=sys.stderr,
            )
        else:
            print(
                f"ERROR    [opencode:cmd] {cmd_dest} exists with different content (pass --force to overwrite)",
                file=sys.stderr,
            )
        return 1

    if args.dry_run:
        mode = "copy" if args.copy else "link"
        print(f"[dry-run] {mode} {OPENCODE_CMD_SRC} -> {cmd_dest}")
        return 0
    if args.copy:
        cmd_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(OPENCODE_CMD_SRC, cmd_dest)
        print(f"COPIED   [opencode:cmd] {cmd_dest} <- {OPENCODE_CMD_SRC}")
        return 0
    mode = create_file_link_or_copy(cmd_dest, OPENCODE_CMD_SRC)
    label = "COPIED" if mode == "copy" else "LINKED"
    print(f"{label:8s} [opencode:cmd] {cmd_dest} -> {OPENCODE_CMD_SRC}")
    return 0


def is_copied_project_memory(dest: Path) -> bool:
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
    return fields.get("name") == SKILL_NAME


def _replace_copy_with_link(dest: Path, src: Path) -> str:
    """Replace a managed copied skill directory with a symlink/junction, rolling back on error."""
    tmp_root = Path(tempfile.mkdtemp(prefix=f".{dest.name}.pm-link-", dir=str(dest.parent)))
    backup = tmp_root / "old"
    try:
        dest.rename(backup)
        try:
            mode = create_dir_link(dest, src)
        except OSError:
            if backup.exists() and not dest.exists():
                backup.rename(dest)
            raise
        return mode
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Install or uninstall the project-memory skill across AI harnesses (Linux, macOS, Windows)."
    )
    parser.add_argument(
        "--target",
        help="Comma-separated subset of targets: antigravity,claude,hermes,opencode,agents",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Install into all supported harnesses (creates missing parent dirs).",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--copy",
        action="store_true",
        help="Copy skill files instead of creating a symlink/junction (also converts existing repo links to copies).",
    )
    mode_group.add_argument(
        "--link",
        action="store_true",
        help="Force symlink/junction mode even for targets that default to standalone copy (e.g. antigravity).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned changes without modifying disk.",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove symlinks/junctions pointing to this repository.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite stale/customized installs (or remove copied skills/commands with --uninstall).",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print bundled project-memory version and exit.",
    )
    args = parser.parse_args(argv)

    if args.version:
        print(f"{SKILL_NAME} {read_skill_version(SRC_DIR / 'SKILL.md')}")
        return 0

    if not (SRC_DIR / "SKILL.md").is_file():
        print(f"ERROR: source skill not found at {SRC_DIR / 'SKILL.md'}", file=sys.stderr)
        return 1

    home = Path.home()
    if args.target:
        targets = [t.strip() for t in args.target.split(",")]
    elif args.all or args.uninstall:
        targets = list(ALL_TARGET_NAMES)
    else:
        targets = detect_targets(home)

    status = 0
    for name in targets:
        try:
            dest = target_dest(name, home)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1

        if args.uninstall:
            if is_link_or_junction(dest):
                if link_matches_target(dest, SRC_DIR) or (
                    is_dangling_link(dest) and read_link_target(dest) == str(SRC_DIR)
                ):
                    if args.dry_run:
                        print(f"[dry-run] remove link {dest}")
                    else:
                        remove_link_safely(dest)
                        print(f"REMOVED  [{name}] {dest}")
                else:
                    print(f"SKIP     [{name}] {dest} points elsewhere ({read_link_target(dest)})")
            elif dest.exists():
                if args.force and dest.is_dir() and is_copied_project_memory(dest):
                    if args.dry_run:
                        print(f"[dry-run] rm -rf {dest}")
                    else:
                        shutil.rmtree(dest)
                        print(f"REMOVED  [{name}] {dest} (copied dir)")
                else:
                    hint = " (pass --force to remove copied skill)" if is_copied_project_memory(dest) else ""
                    print(f"SKIP     [{name}] {dest} is not a link (left untouched){hint}")
            else:
                print(f"SKIP     [{name}] {dest} not installed")
            if name == "opencode" and handle_opencode_command(home, args) != 0:
                status = 1
            continue

        use_copy = args.copy or (name in DEFAULT_COPY_TARGETS and not args.link)

        if is_link_or_junction(dest):
            if link_matches_target(dest, SRC_DIR):
                if use_copy:
                    if args.dry_run:
                        print(f"[dry-run] convert link to copy {dest} <- {SRC_DIR}")
                    else:
                        remove_link_safely(dest)
                        sync_dir_copy(dest, SRC_DIR)
                        print(f"COPIED   [{name}] {dest} <- {SRC_DIR} (replaced link)")
                else:
                    print(f"OK       [{name}] already linked: {dest} -> {SRC_DIR}")
            else:
                print(
                    f"ERROR    [{name}] {dest} already links to {read_link_target(dest)} (refusing to overwrite)",
                    file=sys.stderr,
                )
                status = 1
        elif dest.exists():
            if dest.is_dir() and is_copied_project_memory(dest):
                if args.link:
                    if not dir_matches_source(dest, SRC_DIR) and not args.force:
                        print(
                            f"ERROR    [{name}] {dest} is a stale copy (re-run with --link --force to replace with link)",
                            file=sys.stderr,
                        )
                        status = 1
                    else:
                        reason = portable_copy_reason(dest, SRC_DIR)
                        if reason is not None:
                            print(f"OK       [{name}] keeping copy ({reason} does not support portable links): {dest}")
                        elif args.dry_run:
                            print(f"[dry-run] convert copy to link {dest} -> {SRC_DIR}")
                        else:
                            try:
                                mode = _replace_copy_with_link(dest, SRC_DIR)
                            except OSError as exc:
                                print(f"ERROR    [{name}] {exc} (retry with --copy)", file=sys.stderr)
                                status = 1
                            else:
                                label = (
                                    f"COPIED ({reason or 'portable'} fallback)"
                                    if mode == "copy"
                                    else f"LINKED ({mode})"
                                )
                                print(f"{label:8s} [{name}] {dest} -> {SRC_DIR} (replaced copy)")
                elif dir_matches_source(dest, SRC_DIR):
                    print(f"OK       [{name}] already installed (copy): {dest}")
                elif use_copy or args.force:
                    if args.dry_run:
                        print(f"[dry-run] update copy {SRC_DIR} -> {dest}")
                    else:
                        sync_dir_copy(dest, SRC_DIR)
                        print(f"UPDATED  [{name}] {dest} <- {SRC_DIR} (copy)")
                else:
                    print(
                        f"ERROR    [{name}] {dest} is a stale copy (re-run with --copy or --force to update)",
                        file=sys.stderr,
                    )
                    status = 1
            else:
                print(
                    f"ERROR    [{name}] {dest} exists and is not a link (refusing to overwrite)",
                    file=sys.stderr,
                )
                status = 1
        elif args.dry_run:
            mode = "copy" if use_copy else "link"
            print(f"[dry-run] {mode} {SRC_DIR} -> {dest}")
        elif use_copy:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(SRC_DIR, dest, ignore=COPY_IGNORE)
            print(f"COPIED   [{name}] {dest} <- {SRC_DIR}")
        else:
            reason = portable_copy_reason(dest, SRC_DIR)
            try:
                mode = create_dir_link(dest, SRC_DIR)
            except OSError as exc:
                print(f"ERROR    [{name}] {exc} (retry with --copy)", file=sys.stderr)
                status = 1
            else:
                label = f"COPIED ({reason or 'portable'} fallback)" if mode == "copy" else f"LINKED ({mode})"
                print(f"{label:8s} [{name}] {dest} -> {SRC_DIR}")
        if name == "opencode" and handle_opencode_command(home, args) != 0:
            status = 1

    return status


if __name__ == "__main__":
    raise SystemExit(main())
