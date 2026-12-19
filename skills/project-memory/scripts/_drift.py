#!/usr/bin/env python3
"""Deterministic drift detection, multi-harness lifecycle hooks, and safe JSON hook wiring."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from typing import Any

STATE_FILENAME = "project-memory-state.json"
ANTIGRAVITY_HOOK_NAME = "project-memory-drift"
DEFAULT_DRIFT_THRESHOLD = 2
DEFAULT_HOOK_TIMEOUT = 2.0
_MAX_HASH_BYTES = 256 * 1024

_META_PREFIXES = (".agents/", ".claude/", ".hermes/", ".opencode/", ".git/")
_META_EXACT = frozenset({".agents", ".claude", ".hermes", ".opencode", ".git"})
_HARNESS_RULE_FILES = frozenset({"agents.md", "claude.md", "gemini.md"})
_NOISE_BASENAMES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lockb",
        "poetry.lock",
        "Cargo.lock",
        "go.sum",
        "uv.lock",
        "Gemfile.lock",
        "composer.lock",
        ".DS_Store",
        "Thumbs.db",
    }
)
_NOISE_SUFFIXES = frozenset({".pyc", ".pyo"})


def _norm_repo_key(repo: Path) -> str:
    try:
        resolved = repo.resolve()
    except OSError:
        resolved = repo
    return os.path.normcase(str(resolved))


def _remaining_timeout(deadline: float | None) -> float | None:
    if deadline is None:
        return None
    rem = deadline - time.monotonic()
    if rem <= 0.05:
        raise TimeoutError("hook time budget exceeded")
    return rem


def _git_run(repo: Path, args: list[str], *, deadline: float | None = None) -> subprocess.CompletedProcess[str]:
    timeout = _remaining_timeout(deadline)
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "core.quotepath=false", *args],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=timeout,
    )


def git_common_dir(repo: Path, *, deadline: float | None = None) -> Path | None:
    """Return resolved shared .git directory (works in normal repos and git worktrees)."""
    try:
        res = _git_run(repo, ["rev-parse", "--git-common-dir"], deadline=deadline)
    except (FileNotFoundError, OSError, subprocess.TimeoutExpired, TimeoutError):
        return None
    if res.returncode != 0 or not res.stdout.strip():
        return None
    raw = Path(res.stdout.strip())
    resolved = (repo / raw) if not raw.is_absolute() else raw
    try:
        return resolved.resolve()
    except OSError:
        return resolved


def _is_skills_path(rel_posix: str) -> bool:
    return rel_posix == ".agents/skills" or rel_posix.startswith(".agents/skills/")


def _is_meta_path(rel_posix: str) -> bool:
    return rel_posix in _META_EXACT or rel_posix.startswith(_META_PREFIXES)


def _is_source_path(rel_posix: str) -> bool:
    if not rel_posix or _is_meta_path(rel_posix):
        return False
    parts = rel_posix.split("/")
    if "__pycache__" in parts:
        return False
    base = parts[-1]
    if base.lower() in _HARNESS_RULE_FILES:
        return False
    if base in _NOISE_BASENAMES:
        return False
    if Path(base).suffix.lower() in _NOISE_SUFFIXES:
        return False
    return True


def _normalize_git_relpath(raw: str) -> str:
    rel = raw.replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    return rel.rstrip("/")


def _parse_porcelain_z(raw: str) -> list[tuple[str, str, str | None]]:
    """Parse NUL-delimited `git status --porcelain=v1 -z` output without path quoting."""
    entries: list[tuple[str, str, str | None]] = []
    tokens = raw.split("\0")
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if len(token) < 4:
            i += 1
            continue
        status = token[:2]
        rel = _normalize_git_relpath(token[3:])
        orig_rel: str | None = None
        if status[0] in ("R", "C") or status[1] in ("R", "C"):
            if i + 1 < len(tokens):
                orig_rel = _normalize_git_relpath(tokens[i + 1]) or None
            i += 2
        else:
            i += 1
        if rel:
            entries.append((status, rel, orig_rel))
    return entries


def _is_windows() -> bool:
    return os.name == "nt"


def _atomic_write_text(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.tmp-", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        for attempt in range(10):
            try:
                os.replace(str(tmp_path), str(path))
                break
            except PermissionError:
                if not _is_windows() or attempt == 9:
                    raise
                time.sleep(0.02 * (attempt + 1))
            except OSError as exc:
                if not _is_windows() or getattr(exc, "winerror", None) not in (5, 32) or attempt == 9:
                    raise
                time.sleep(0.02 * (attempt + 1))
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _read_state_file(state_path: Path) -> dict[str, Any]:
    if not state_path.is_file():
        return {"version": 1, "repos": {}}
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"version": 1, "repos": {}}
    if not isinstance(data, dict) or not isinstance(data.get("repos"), dict):
        return {"version": 1, "repos": {}}
    return data


def _hash_dirty_files(repo: Path, dirty_entries: list[tuple[str, str]]) -> dict[str, str]:
    """Return {rel_posix: hash16} per dirty source file so pre-existing untouched files are ignored."""
    hashes: dict[str, str] = {}
    for status, rel in sorted(dirty_entries, key=lambda item: (item[1], item[0])):
        h = hashlib.sha256()
        h.update(f"{status}:{rel}:".encode("utf-8"))
        fpath = repo / rel
        if fpath.is_file() and not fpath.is_symlink():
            try:
                st = fpath.stat()
                if st.st_size <= _MAX_HASH_BYTES:
                    h.update(hashlib.sha256(fpath.read_bytes()).hexdigest().encode("ascii"))
                else:
                    h.update(f"stat:{st.st_size}:{st.st_mtime_ns}".encode("ascii"))
            except OSError:
                h.update(b"unreadable")
        else:
            h.update(b"missing-or-dir")
        hashes[rel] = h.hexdigest()[:16]
    return hashes


def _compute_tree_fingerprint(head_sha: str, file_hashes: dict[str, str]) -> str:
    h = hashlib.sha256()
    h.update(f"head:{head_sha}\n".encode("utf-8"))
    for rel, digest in sorted(file_hashes.items()):
        h.update(f"{rel}:{digest}\n".encode("utf-8"))
    return h.hexdigest()[:16]


def _scan_working_tree(
    repo: Path, *, deadline: float | None = None
) -> tuple[list[str], dict[str, str], bool]:
    porcelain = _git_run(repo, ["status", "--porcelain=v1", "-uall", "-z"], deadline=deadline)
    dirty_entries: list[tuple[str, str]] = []
    skills_touched = False
    if porcelain.returncode == 0:
        for st, rel, orig_rel in _parse_porcelain_z(porcelain.stdout):
            if _is_skills_path(rel) or (orig_rel is not None and _is_skills_path(orig_rel)):
                skills_touched = True
            elif _is_source_path(rel):
                dirty_entries.append((st, rel))
    dirty_files = sorted({rel for _, rel in dirty_entries})
    file_hashes = _hash_dirty_files(repo, dirty_entries)
    return dirty_files, file_hashes, skills_touched


def has_drift_baseline(repo: Path, *, deadline: float | None = None) -> bool:
    """Return True if a drift review/baseline entry already exists for this repo."""
    common_dir = git_common_dir(repo, deadline=deadline)
    if common_dir is None:
        return False
    state = _read_state_file(common_dir / STATE_FILENAME)
    return isinstance(state.get("repos", {}).get(_norm_repo_key(repo)), dict)


def _get_head_sha(repo: Path, *, deadline: float | None = None) -> str:
    res = _git_run(repo, ["rev-parse", "--verify", "HEAD"], deadline=deadline)
    if res.returncode != 0:
        return ""
    return res.stdout.strip()


def _last_skill_commit(repo: Path, *, deadline: float | None = None) -> str:
    res = _git_run(repo, ["log", "-1", "--format=%H", "--", ".agents/skills"], deadline=deadline)
    if res.returncode != 0:
        return ""
    return res.stdout.strip()


def _is_ancestor(
    repo: Path, ancestor_sha: str, descendant_sha: str, *, deadline: float | None = None
) -> bool:
    if not ancestor_sha or not descendant_sha:
        return False
    if ancestor_sha == descendant_sha:
        return True
    res = _git_run(repo, ["merge-base", "--is-ancestor", ancestor_sha, descendant_sha], deadline=deadline)
    return res.returncode == 0


def _resolve_live_baseline(
    repo: Path,
    head_sha: str,
    marked_head: str,
    *,
    deadline: float | None = None,
) -> str:
    """Pick the most recent valid commit baseline on the current branch."""
    if not head_sha:
        return ""
    if marked_head and marked_head == head_sha:
        return head_sha
    last_skill = _last_skill_commit(repo, deadline=deadline)
    if not marked_head:
        return last_skill
    if not _is_ancestor(repo, marked_head, head_sha, deadline=deadline):
        return last_skill
    if last_skill and _is_ancestor(repo, marked_head, last_skill, deadline=deadline):
        return last_skill
    return marked_head


def _source_commits_since(
    repo: Path,
    baseline_sha: str,
    *,
    head_sha: str = "",
    deadline: float | None = None,
) -> tuple[list[str], list[str]]:
    """Return (commit_onelines, changed_source_files) between baseline_sha..HEAD excluding meta dirs."""
    if not baseline_sha or (head_sha and baseline_sha == head_sha):
        return [], []
    verify = _git_run(repo, ["rev-parse", "--verify", f"{baseline_sha}^{{commit}}"], deadline=deadline)
    if verify.returncode != 0:
        return [], []
    diff_res = _git_run(
        repo,
        ["diff", "--name-only", "-z", f"{baseline_sha}..HEAD", "--", ".", ":!.agents", ":!.claude", ":!.hermes", ":!.opencode"],
        deadline=deadline,
    )
    if diff_res.returncode != 0:
        return [], []
    changed_files = sorted(
        {
            rel
            for raw in diff_res.stdout.split("\0")
            if (rel := _normalize_git_relpath(raw)) and _is_source_path(rel)
        }
    )
    if not changed_files:
        return [], []
    log_res = _git_run(
        repo,
        ["log", "--oneline", f"{baseline_sha}..HEAD", "--", ".", ":!.agents", ":!.claude", ":!.hermes", ":!.opencode"],
        deadline=deadline,
    )
    commits = [line.strip() for line in log_res.stdout.splitlines() if line.strip()] if log_res.returncode == 0 else []
    return commits, changed_files


def compute_drift(
    repo: Path,
    *,
    threshold: int = DEFAULT_DRIFT_THRESHOLD,
    ci_mode: bool = False,
    deadline: float | None = None,
) -> dict[str, Any]:
    """Compute deterministic skill drift for live sessions (working tree + state) or CI (Git history)."""
    threshold = max(1, threshold)
    try:
        inside = _git_run(repo, ["rev-parse", "--is-inside-work-tree"], deadline=deadline)
    except FileNotFoundError:
        return {"status": "no_git", "needs_review": False, "message": "git not found"}
    except (subprocess.TimeoutExpired, TimeoutError):
        return {"status": "timeout", "needs_review": False, "message": "drift check timed out"}

    if inside.returncode != 0:
        stderr_lower = (inside.stderr or "").lower()
        if "dubious ownership" in stderr_lower:
            return {
                "status": "dubious_ownership",
                "needs_review": False,
                "message": f"git dubious ownership (run: git config --global --add safe.directory {repo})",
            }
        return {"status": "not_a_git_repo", "needs_review": False, "message": "not a git repository"}

    head_sha = _get_head_sha(repo, deadline=deadline)

    if ci_mode:
        tracked = _git_run(repo, ["ls-files", "-z", ".agents/skills"], deadline=deadline)
        tracked_files = [rel for raw in tracked.stdout.split("\0") if (rel := _normalize_git_relpath(raw))] if tracked.returncode == 0 else []
        if not tracked_files:
            return {
                "status": "not_tracked",
                "needs_review": False,
                "mode": "ci",
                "head": head_sha,
                "baseline": "",
                "source_commits": [],
                "changed_source_files": [],
                "message": "skills not tracked; CI drift n/a",
            }
        baseline = _last_skill_commit(repo, deadline=deadline)
        if not baseline:
            return {
                "status": "not_tracked",
                "needs_review": False,
                "mode": "ci",
                "head": head_sha,
                "baseline": "",
                "source_commits": [],
                "changed_source_files": [],
                "message": "skills not tracked in git history; CI drift n/a",
            }
        commits, files = _source_commits_since(repo, baseline, head_sha=head_sha, deadline=deadline)
        stale = len(commits) >= threshold or len(files) >= threshold
        if not commits:
            msg = f"up to date (0 source commits since skill audit at {baseline[:7]})"
        elif stale:
            msg = f"stale: {len(commits)} source commit(s) / {len(files)} file(s) since last skill commit ({baseline[:7]})"
        else:
            msg = f"below threshold: {len(commits)} source commit(s) / {len(files)} file(s) since {baseline[:7]} (threshold {threshold})"
        return {
            "status": "stale" if stale else "clean",
            "needs_review": stale,
            "mode": "ci",
            "head": head_sha,
            "baseline": baseline,
            "source_commits": commits,
            "changed_source_files": files,
            "threshold": threshold,
            "message": msg,
        }

    # Live session mode: working-tree per-file delta + committed drift since local review marker
    dirty_files, file_hashes, skills_touched = _scan_working_tree(repo, deadline=deadline)
    fingerprint = _compute_tree_fingerprint(head_sha, file_hashes)

    common_dir = git_common_dir(repo, deadline=deadline)
    repo_key = _norm_repo_key(repo)
    marked_entry: dict[str, Any] = {}
    if common_dir is not None:
        state = _read_state_file(common_dir / STATE_FILENAME)
        entry = state.get("repos", {}).get(repo_key)
        if isinstance(entry, dict):
            marked_entry = entry

    marked_head = str(marked_entry.get("head", "") or "")
    marked_fp = str(marked_entry.get("fingerprint", "") or "")
    raw_marked_hashes = marked_entry.get("file_hashes")
    marked_hashes: dict[str, str] | None = raw_marked_hashes if isinstance(raw_marked_hashes, dict) else None

    if marked_hashes is not None:
        changed_since_mark = sorted(
            rel for rel, digest in file_hashes.items() if marked_hashes.get(rel) != digest
        )
    else:
        changed_since_mark = list(dirty_files)

    baseline = _resolve_live_baseline(repo, head_sha, marked_head, deadline=deadline)
    commits, committed_files = (
        _source_commits_since(repo, baseline, head_sha=head_sha, deadline=deadline) if baseline else ([], [])
    )

    if skills_touched:
        return {
            "status": "clean",
            "needs_review": False,
            "mode": "live",
            "head": head_sha,
            "fingerprint": fingerprint,
            "dirty_source_files": dirty_files,
            "changed_since_mark": changed_since_mark,
            "has_baseline": marked_hashes is not None,
            "skills_touched": True,
            "source_commits": commits,
            "changed_source_files": committed_files,
            "threshold": threshold,
            "message": "skills already updated in working tree",
        }

    if marked_fp and marked_fp == fingerprint and marked_head == head_sha:
        return {
            "status": "clean",
            "needs_review": False,
            "mode": "live",
            "head": head_sha,
            "fingerprint": fingerprint,
            "dirty_source_files": dirty_files,
            "changed_since_mark": [],
            "has_baseline": marked_hashes is not None,
            "skills_touched": False,
            "source_commits": commits,
            "changed_source_files": committed_files,
            "threshold": threshold,
            "message": "already marked reviewed for current state",
        }

    tree_trigger = len(changed_since_mark) >= threshold
    commit_trigger = len(commits) >= threshold or len(committed_files) >= threshold
    needs_review = tree_trigger or commit_trigger

    parts: list[str] = []
    if changed_since_mark:
        if marked_hashes is not None and len(changed_since_mark) != len(dirty_files):
            parts.append(
                f"{len(changed_since_mark)} changed source file(s) since last mark ({len(dirty_files)} total dirty)"
            )
        else:
            parts.append(f"{len(changed_since_mark)} modified source file(s) in working tree")
    if commits:
        parts.append(f"{len(commits)} source commit(s) since last audit")
    if needs_review:
        msg = "drift detected: " + "; ".join(parts)
    elif parts:
        msg = f"below threshold ({threshold}): " + "; ".join(parts)
    else:
        msg = "up to date (0 source changes since last review)"

    return {
        "status": "stale" if needs_review else "clean",
        "needs_review": needs_review,
        "mode": "live",
        "head": head_sha,
        "fingerprint": fingerprint,
        "dirty_source_files": dirty_files,
        "changed_since_mark": changed_since_mark,
        "has_baseline": marked_hashes is not None,
        "skills_touched": False,
        "source_commits": commits,
        "changed_source_files": committed_files,
        "threshold": threshold,
        "message": msg,
    }


def mark_drift_reviewed(repo: Path, *, deadline: float | None = None) -> dict[str, Any]:
    """Persist current HEAD, fingerprint, and per-file hashes into shared .git state keyed by repo path."""
    common_dir = git_common_dir(repo, deadline=deadline)
    if common_dir is None:
        raise RuntimeError(f"Not a git repository: {repo}")
    inside = _git_run(repo, ["rev-parse", "--is-inside-work-tree"], deadline=deadline)
    if inside.returncode != 0:
        detail = (inside.stderr or "").strip() or "not a git repository"
        raise RuntimeError(detail)

    head_sha = _get_head_sha(repo, deadline=deadline)
    dirty_files, file_hashes, _ = _scan_working_tree(repo, deadline=deadline)
    fingerprint = _compute_tree_fingerprint(head_sha, file_hashes)

    state_path = common_dir / STATE_FILENAME
    state = _read_state_file(state_path)
    repos = state.setdefault("repos", {})
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    entry = {
        "head": head_sha,
        "fingerprint": fingerprint,
        "file_hashes": file_hashes,
        "marked_at": now_iso,
    }
    repos[_norm_repo_key(repo)] = entry
    _atomic_write_text(state_path, json.dumps(state, indent=2, sort_keys=True) + "\n")
    return {
        "state_file": str(state_path),
        "head": entry["head"],
        "fingerprint": entry["fingerprint"],
        "dirty_count": len(dirty_files),
        "marked_at": now_iso,
    }


def _detect_hook_dialect(payload: dict[str, Any], requested: str) -> str | None:
    if requested != "auto":
        return requested
    if any(
        k in payload
        for k in ("continuationActive", "terminationReason", "hookEventName", "workspacePaths", "executionNum")
    ):
        return "antigravity"
    if "stop_hook_active" in payload or "transcript_path" in payload:
        return "claude"
    if "hook_event_name" in payload and ("profile" in payload or "extra" in payload):
        return "hermes"
    return None


def run_hook(
    stdin_text: str,
    repo_override: Path | None = None,
    *,
    harness: str = "auto",
    threshold: int = DEFAULT_DRIFT_THRESHOLD,
    timeout: float = DEFAULT_HOOK_TIMEOUT,
) -> dict[str, Any]:
    """Evaluate lifecycle hook payload and emit harness-specific JSON (total fail-open)."""
    try:
        deadline = time.monotonic() + max(0.2, float(timeout))
        raw = (stdin_text or "").strip()
        payload: dict[str, Any] = {}
        if raw:
            parsed = json.loads(raw)
            if not isinstance(parsed, dict):
                return {}
            payload = parsed

        dialect = _detect_hook_dialect(payload, harness)
        if dialect is None:
            return {}

        if repo_override is not None:
            repo = repo_override.resolve()
        else:
            cwd_val = str(payload.get("cwd", "") or "").strip()
            if not cwd_val and isinstance(payload.get("workspacePaths"), list) and payload["workspacePaths"]:
                cwd_val = str(payload["workspacePaths"][0])
            repo = Path(cwd_val).resolve() if cwd_val else Path.cwd().resolve()

        # Loop & non-normal-stop guards (auto-mark on normal continuation outside sandbox)
        if dialect == "claude":
            if payload.get("stop_hook_active"):
                if repo.is_dir():
                    try:
                        mark_drift_reviewed(repo, deadline=deadline)
                    except BaseException:
                        pass
                return {}
        elif dialect == "antigravity":
            term = payload.get("terminationReason")
            is_continuation = bool(payload.get("continuationActive")) or int(payload.get("executionNum") or 0) > 0
            if is_continuation:
                if (not term or term == "NO_TOOL_CALL") and repo.is_dir():
                    try:
                        mark_drift_reviewed(repo, deadline=deadline)
                    except BaseException:
                        pass
                return {}
            if term and term != "NO_TOOL_CALL":
                return {}
        elif dialect == "hermes":
            extra = payload.get("extra") if isinstance(payload.get("extra"), dict) else {}
            if extra.get("stop_hook_active") or int(extra.get("retry_count") or 0) > 0:
                if repo.is_dir():
                    try:
                        mark_drift_reviewed(repo, deadline=deadline)
                    except BaseException:
                        pass
                return {}

        if not repo.is_dir():
            return {}

        info = compute_drift(repo, threshold=threshold, ci_mode=False, deadline=deadline)
        if not info.get("needs_review"):
            return {}

        # Harness-independent loop guard: mark immediately on nudge outside sandbox so Stop #2
        # exits {} even if a harness omits continuationActive / executionNum / stop_hook_active.
        try:
            mark_drift_reviewed(repo, deadline=deadline)
        except BaseException:
            pass

        msg = (
            f"project-memory: {info['message']}. "
            "Review if reusable workflow or pitfall knowledge should be saved: "
            "run `/project-memory save` (or `/project-memory audit`) and show the status banner and diff. "
            "If changes are trivial or one-off, reply normally "
            "(drift is already marked for this review pass — no manual `pm.py drift --mark` needed)."
        )
        if dialect == "claude":
            return {"decision": "block", "reason": msg}
        if dialect == "antigravity":
            return {"decision": "continue", "reason": msg}
        if dialect == "hermes":
            return {"action": "continue", "message": msg}
        return {}
    except BaseException:
        return {}


def build_hook_command(harness: str, pm_script: Path, home: Path | None = None) -> tuple[str, bool]:
    """Return (command_string, is_portable_global_path)."""
    resolved_home = Path.home() if home is None else home
    global_pm = resolved_home / ".agents" / "skills" / "project-memory" / "scripts" / "pm.py"
    if global_pm.is_file():
        if os.name == "nt":
            return (
                f'python "%USERPROFILE%\\.agents\\skills\\project-memory\\scripts\\pm.py" hook --harness {harness}',
                True,
            )
        return (f"python3 ~/.agents/skills/project-memory/scripts/pm.py hook --harness {harness}", True)

    abs_pm = str(pm_script.resolve())
    py_cmd = "python" if os.name == "nt" else "python3"
    return (f'{py_cmd} "{abs_pm}" hook --harness {harness}', False)


def _load_json_object(path: Path) -> tuple[dict[str, Any] | None, str | None]:
    if not path.exists():
        return {}, None
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"unparseable JSON in {path}: {exc} (refusing to overwrite)"
    if not isinstance(data, dict):
        return None, f"expected top-level JSON object in {path} (refusing to overwrite)"
    return data, None


def _is_pm_hook_command(cmd: Any) -> bool:
    return isinstance(cmd, str) and "pm.py" in cmd and " hook" in cmd


def wire_antigravity_hook(
    repo: Path,
    pm_script: Path,
    *,
    dry_run: bool = False,
    home: Path | None = None,
) -> tuple[str, str]:
    """Non-destructively wire Antigravity Stop hook into .agents/hooks.json."""
    hooks_path = repo / ".agents" / "hooks.json"
    data, err = _load_json_object(hooks_path)
    if err is not None or data is None:
        return "error", err or "invalid JSON"

    # Detect existing project-memory Stop hook anywhere in hooks.json
    for hook_name, spec in data.items():
        if not isinstance(spec, dict):
            continue
        stop_list = spec.get("Stop")
        if isinstance(stop_list, list):
            for handler in stop_list:
                if isinstance(handler, dict) and _is_pm_hook_command(handler.get("command")):
                    return "ok", f"already wired in .agents/hooks.json (key '{hook_name}')"

    if ANTIGRAVITY_HOOK_NAME in data:
        return (
            "error",
            f"key '{ANTIGRAVITY_HOOK_NAME}' already exists in {hooks_path} with custom config (refusing to overwrite)",
        )

    cmd, portable = build_hook_command("antigravity", pm_script, home=home)
    new_entry = {
        "Stop": [
            {
                "type": "command",
                "command": cmd,
                "timeout": 5,
            }
        ]
    }
    existed = hooks_path.exists()
    if dry_run:
        action = "merge key" if existed else "create"
        note = "" if portable else " (fallback to local pm.py path)"
        return "dry-run", f"{action} '{ANTIGRAVITY_HOOK_NAME}.Stop' in .agents/hooks.json -> {cmd}{note}"

    updated = dict(data)
    updated[ANTIGRAVITY_HOOK_NAME] = new_entry
    _atomic_write_text(hooks_path, json.dumps(updated, indent=2) + "\n")
    note = "" if portable else " (used local pm.py path; install globally for cross-machine portability)"
    verb = "merged" if existed else "created"
    return verb, f"{verb} key '{ANTIGRAVITY_HOOK_NAME}.Stop' in .agents/hooks.json{note}"


def wire_claude_hook(
    repo: Path,
    pm_script: Path,
    *,
    dry_run: bool = False,
    home: Path | None = None,
) -> tuple[str, str]:
    """Non-destructively wire Claude Code Stop hook into .claude/settings.json."""
    settings_path = repo / ".claude" / "settings.json"
    data, err = _load_json_object(settings_path)
    if err is not None or data is None:
        return "error", err or "invalid JSON"

    hooks_obj = data.get("hooks")
    if hooks_obj is not None and not isinstance(hooks_obj, dict):
        return "error", f"'hooks' in {settings_path} is not a JSON object (refusing to overwrite)"
    hooks_dict = dict(hooks_obj) if isinstance(hooks_obj, dict) else {}

    stop_obj = hooks_dict.get("Stop")
    if stop_obj is not None and not isinstance(stop_obj, list):
        return "error", f"'hooks.Stop' in {settings_path} is not a JSON array (refusing to overwrite)"
    stop_list = list(stop_obj) if isinstance(stop_obj, list) else []

    for group in stop_list:
        if not isinstance(group, dict):
            continue
        inner = group.get("hooks")
        if isinstance(inner, list):
            for handler in inner:
                if isinstance(handler, dict) and _is_pm_hook_command(handler.get("command")):
                    return "ok", "already wired in .claude/settings.json (hooks.Stop)"
        elif _is_pm_hook_command(group.get("command")):
            return "ok", "already wired in .claude/settings.json (hooks.Stop)"

    cmd, portable = build_hook_command("claude", pm_script, home=home)
    new_group = {
        "hooks": [
            {
                "type": "command",
                "command": cmd,
                "timeout": 5,
            }
        ]
    }
    existed = settings_path.exists()
    if dry_run:
        action = "append to" if existed else "create"
        note = "" if portable else " (fallback to local pm.py path)"
        return "dry-run", f"{action} 'hooks.Stop' in .claude/settings.json -> {cmd}{note}"

    stop_list.append(new_group)
    hooks_dict["Stop"] = stop_list
    updated = dict(data)
    updated["hooks"] = hooks_dict
    _atomic_write_text(settings_path, json.dumps(updated, indent=2) + "\n")
    note = "" if portable else " (used local pm.py path; install globally for cross-machine portability)"
    verb = "merged" if existed else "created"
    return verb, f"{verb} 'hooks.Stop' entry in .claude/settings.json{note}"
