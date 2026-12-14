<picture>
  <source media="(prefers-color-scheme: dark)" srcset="./docs/assets/lockup-dark.svg">
  <source media="(prefers-color-scheme: light)" srcset="./docs/assets/lockup-light.svg">
  <img alt="project-memory — Procedural Memory for AI Coding Agents" src="./docs/assets/lockup-light.svg" width="480">
</picture>

# project-memory

A cross-harness meta-skill built on the [Agent Skills (`agentskills.io`)](https://agentskills.io/specification) open standard.

Install `project-memory` once globally so any coding agent—**Antigravity / Gemini CLI**, **Claude Code**, **Hermes Agent**, **Codex**, **Cursor**, or **OpenCode**—can organically extract, update, validate, and prune **actionable procedural skills** inside a repository (default: `.agents/skills/<topic-slug>/SKILL.md`, e.g. `api-be-fe-integration` or `bff-api-development`, plus an optional cross-cutting repo baseline).

## Why

- **Procedural playbooks, not passive notes:** Captures concrete workflow steps, wrong-vs-right code snippets, pitfalls, and verification checks after real tasks—so harnesses load only the topic skill needed for the current job.
- **Coexistence & cross-check:** Builds continuously on existing project/domain skills without forcing removal—filling missing details and setting clear precedence when older skills conflict with disk.
- **Anti-drift by default:** Updates replace stale rules and prune obsolete items instead of appending session logs or creating `-v2` / `-v3` copies.
- **Zero dependencies:** Pure Markdown + a Python 3 stdlib validator + a minimal symlink installer.

## Quick Start

### Option A — 1-Line Install (Windows, macOS, Linux via Node.js)

```bash
npx skills add Harsya1/project-memory
```

### Option B — Git Clone (Zero Node.js, Multi-Harness Links)

Stable default branch is `v1` (Python 3.10+ required):

```bash
git clone https://github.com/Harsya1/project-memory.git
cd project-memory
```

**Linux / macOS / WSL:**
```bash
./install.sh --dry-run   # preview detected harnesses
./install.sh             # symlink into detected harnesses + ~/.agents/skills
```

**Windows (PowerShell / cmd):**
```powershell
python install.py --dry-run
python install.py        # uses NTFS Directory Junction (no Admin required)
```

Options supported by both `install.py` and `./install.sh`:

```bash
python3 install.py --target antigravity,claude,hermes,opencode,agents
python3 install.py --all
python3 install.py --copy              # standalone copy fallback (e.g. non-NTFS drives)
python3 install.py --uninstall         # safely removes repo links (--force for copies)
python3 install.py --version
```

**WSL repo + Windows OpenCode:** If `opencode` is installed on Windows while your clone lives in WSL, run from Windows PowerShell so `%USERPROFILE%\.config\opencode\commands\project-memory.md` is installed (UNC paths automatically fall back to copy):

```powershell
python \\wsl.localhost\Ubuntu\home\<user>\projects\project-memory\install.py --target opencode
```

> **Boundary:** `install.py` manages **machine-level** global harness installations (`~/.gemini`, `~/.claude`, `~/.hermes`, `~/.agents`), while `pm.py wire` manages **repo-level** plumbing (`.claude/skills/<slug>`, `AGENTS.md`, Hermes project trust). Both share `skills/project-memory/scripts/_links.py`.

## Harness Discovery Matrix

| Harness | Global Skill Path | In-Repo Project Skill Path |
| :--- | :--- | :--- |
| **Antigravity / Gemini CLI** | `~/.gemini/config/skills/` | `.agents/skills/` |
| **Hermes Agent** | `~/.hermes/skills/` *(Linux/macOS)* or `%LOCALAPPDATA%\hermes\skills\` *(Windows, or `$HERMES_HOME`)* | `.agents/skills/` *(requires `.git` + per-OS `hermes skills trust`)* |
| **OpenCode** | `~/.config/opencode/skills/` + `commands/project-memory.md` (`/`) | `.agents/skills/` |
| **Codex / Cursor** | `~/.agents/skills/` | `.agents/skills/` |
| **Claude Code** | `~/.claude/skills/` | `.claude/skills/` *(symlink to `.agents/skills/`)* |

For repos that also use **Claude Code**, expose each skill without duplicating files:

```bash
mkdir -p .claude/skills
ln -sfn ../../.agents/skills/<skill-slug> .claude/skills/<skill-slug>
```

## Commands

Invoke directly as `/project-memory <subcommand>` in Antigravity, Claude Code, Hermes, OpenCode, or Cursor (`$project-memory` in Codex):

![Core Skill Lifecycle & Command Router (v1.2.0)](./docs/assets/skill-lifecycle-flowchart-v1.2.0.png)

| Command | Purpose |
| :--- | :--- |
| `/project-memory init` | Run `scripts/fast.py init-scan` for an authoritative `<= 8 KB` digest (`ROOT MAP` + `Code tree`, manifests, schemas, docs; no structural `find`/glob and no manifest re-reads unless warned), then targeted-read `<= 5` narrative docs/entry points to create `.agents/skills/<repo-slug>/SKILL.md` and propose 1–3 candidate topic skills. |
| `/project-memory save [topic]` *(default)* | Extract or patch a procedural workflow skill at `.agents/skills/<topic-slug>/SKILL.md` (or `~/.agents/skills/<topic-slug>/SKILL.md` on explicit global request). |
| `/project-memory audit [skill]` | Verify all `.agents/skills/*/SKILL.md` (or a named skill) against disk, fix drift, and prune fixed pitfalls. |
| `/project-memory index` | Generate or refresh `.agents/INDEX.md` (`<= 1.5 KB` Level-0 table with `slug \| description \| lines \| refs`; verify round-trip consistency via `scripts/fast.py check`). |
| `/project-memory outline [slug]` | Print a skill's heading skeleton, `references/` list, and verification checklist without loading the full `SKILL.md` (`scripts/fast.py outline <slug>` or `--all`). |
| `/project-memory section <slug> <Names>` | Read named `##` sections in one batched call (`scripts/fast.py section <slug> "Procedure,Pitfalls"`). |
| `/project-memory status` | Read-only inventory, line counts, strict validation, `.agents/INDEX.md` freshness, `.claude/skills` links, Hermes project trust, `AGENTS.md` trigger, and `.gitignore` check (`scripts/pm.py status`). |
| `/project-memory wire` | Safely create `.claude/skills/<slug>` links (auto-copy on cross-OS/non-POSIX filesystems, or `--copy` for dual-boot shared NTFS), best-effort refresh `.agents/INDEX.md` (`--skip-index` to skip), append the conditional `AGENTS.md` trigger, opt-in wire `Stop` hooks (`--hooks [antigravity,claude]`), and advise on per-OS `hermes skills trust` (`--trust-hermes` to run it). |
| `/project-memory drift` | Detect source changes since the last skill review (`scripts/pm.py drift`), mark reviewed (`--mark`), or run Git-history CI drift checks (`--ci`, optional `--fail-on-drift`). |
| `/project-memory doctor` | Full `HEALTHY` / `UNHEALTHY` diagnostic across Python/git runtime, global harness links, Hermes `write_approval`, and target repo skills (`scripts/pm.py doctor`). |
| `/project-memory update` | Check (`--check`) or apply fast-forward updates (`v<old> -> v<new>`) for git installs, or print the exact upgrade command for standalone installs (`scripts/pm.py update`). |

## Topic Skills vs Repo Baseline

Every skill uses the standard `<skill-slug>/SKILL.md` folder layout (never flat `.md` files) so all harnesses auto-discover it:

- **Topic / workflow skill (default):** `.agents/skills/api-be-fe-integration/SKILL.md`, `.agents/skills/bff-api-development/SKILL.md` — actionable playbook created or patched after non-trivial work (`references/workflow-skill-template.md`).
- **Repo baseline (optional):** `.agents/skills/<repo-slug>/SKILL.md` — slim cross-cutting invariants and commands (`references/project-skill-template.md`).
- **Cross-project global skill (explicit opt-in only):** `~/.agents/skills/<topic-slug>/SKILL.md` when you explicitly want a workflow reused across multiple repos.
- **Level-0 Skills Index (`.agents/INDEX.md`):** Generated derived table (`<= 1.5 KB`, content-only columns `slug | description | lines | refs`, zero git-hash churn) created by `scripts/fast.py index` or `scripts/pm.py wire`. Target repositories should **commit `.agents/INDEX.md`** alongside `.agents/skills/` so fresh clones get Level-0 lookup immediately (if `.agents/` is gitignored, add `!.agents/INDEX.md` alongside `!.agents/skills/**`). Machine-level `install.py --uninstall` never touches target-repo content such as `.agents/INDEX.md`.

## Triggering Updates in Target Projects

Skills are passive until invoked. Add this index-first lookup + conditional Definition-of-Done rule to a target repo's `AGENTS.md` (and `CLAUDE.md` if used) so every harness knows how to look up and maintain skills:

```markdown
## Project Memory

- **Skill lookup (index-first):** If `.agents/INDEX.md` exists, read it first to pick the relevant skill instead of scanning or loading every `SKILL.md` in full.
- **Definition of Done:** Before reporting a task complete after modifying 2+ source files or resolving a non-trivial workflow, integration, or repeated debugging trap: run `/project-memory save` (or `/project-memory audit`) and show the `project-memory:` status banner and diff for review.
```

## Deterministic Automation (Hooks, Hermes Cron & CI Drift Net)

Instructions in `AGENTS.md` are probabilistic. For deterministic reminders (**deterministic drift detection → agent decides & verifies → human approves diff**):

1. **Antigravity & Claude Code session-end `Stop` hooks (opt-in):**
   ```bash
   python3 skills/project-memory/scripts/pm.py wire /path/to/target-repo --hooks --dry-run
   python3 skills/project-memory/scripts/pm.py wire /path/to/target-repo --hooks
   ```
   - Safely deep-merges `project-memory-drift` into `.agents/hooks.json` (Antigravity) and `hooks.Stop` into `.claude/settings.json` (Claude Code) without touching foreign keys, refusing corrupt JSON, and writing atomically.
   - `pm.py hook` is strictly fail-open (`exit 0`, `{}`) with a 2-second time budget, loop guards (`stop_hook_active`, `continuationActive`, `executionNum > 0`) plus **harness-independent mark-on-nudge** outside the sandbox (zero loops, zero sandbox errors, zero permission prompts even if a CLI build omits continuation flags), and automatic suppression when `.agents/skills/` was already updated in the working tree.
   - State is stored outside the working tree in `<git-common-dir>/project-memory-state.json` (keyed by repo path with per-file content hashes so git worktrees stay isolated and pre-existing untracked docs don't trigger false alarms on 1-file edits; `wire --hooks` automatically seeds the initial baseline).
   - *Sandboxed CLI tip:* if your harness runs agent commands in a strict per-workspace sandbox that blocks symlinks to other repos, install globally with `python3 install.py --copy` so bundled scripts (`validate.py`, `pm.py`) remain readable directly inside the sandbox.

2. **Hermes Agent scheduled repo audit & optional `pre_verify` hook:**
   ```bash
   hermes cron add --workdir /path/to/target-repo --schedule "0 18 * * 1-5" --message "Run /project-memory audit"
   ```
   For in-session nudges, Hermes shell hooks (`pre_verify` in `config.yaml`) can invoke `pm.py hook --harness hermes`.

3. **CI drift net for target repos tracking `.agents/skills/`:**
   Target repositories that commit `.agents/skills/` can add an advisory (or `--fail-on-drift`) CI step:
   ```yaml
   - name: Check project-memory skill drift
     run: python3 ~/.agents/skills/project-memory/scripts/pm.py drift . --ci
   ```
   Repos where `.agents/skills/` is gitignored (including the `project-memory` distribution repo itself, which keeps `.agents/` ignored so `npx skills add` stays clean) exit `0` gracefully with `skills not tracked; CI drift n/a`.

## Status Output

Every harness using `project-memory` reports a consistent, non-colliding status line before its diff and summary:

```text
project-memory: Skill '<skill-slug>' created! (.agents/skills/<skill-slug>/SKILL.md)
project-memory: Skill '<skill-slug>' patched (.agents/skills/<skill-slug>/SKILL.md)
project-memory: Skill '<skill-slug>' up to date (.agents/skills/<skill-slug>/SKILL.md)
```

## Dual-Boot & Shared Partitions (Linux + Windows + macOS)

When one repository on a shared partition (NTFS / exFAT) is accessed from multiple operating systems:

- **Per-OS Hermes setup:** Native Windows Hermes stores config and global skills in `%LOCALAPPDATA%\hermes` (or `$HERMES_HOME`), while Linux/macOS use `~/.hermes`. Run `install.py` once per OS, and trust the shared repo once per OS (Hermes stores OS-specific absolute paths in `skills.trusted_project_dirs` and requires a `.git` root):
  ```powershell
  # Windows (PowerShell)
  python <project-memory-path>\install.py --target hermes --copy
  hermes skills trust D:\path\to\shared-repo
  ```
  ```bash
  # Linux / macOS
  python3 <project-memory-path>/install.py --target hermes
  hermes skills trust /mnt/shared/path/to/shared-repo
  ```
- **Portable `.claude/skills/` mirrors (no broken cross-OS symlinks):** Linux symlinks written onto NTFS/exFAT break on Windows, and Windows NTFS junctions (`D:\...`) break on Linux/macOS. `pm.py wire` automatically falls back to portable copy-sync on non-POSIX/cross-OS mounts (`ntfs`, `ntfs3`, `fuseblk`, `drvfs`, `exfat`, `vfat`, `unc`), and on Windows NTFS you can explicitly opt in with `python skills/project-memory/scripts/pm.py wire --copy` (re-running `wire` refreshes stale copies).
- **Shared NTFS Git ownership:** If Git reports `dubious ownership` on a dual-boot NTFS drive, run `git config --global --add safe.directory <repo-path>` on that OS (`pm.py status` and `pm.py doctor` detect this automatically).

## Safety & Write-Protection (Hermes)

- **Repo-local project skills (`.agents/skills/`):** Never auto-mutated by Hermes's global background curator. To allow Hermes to load project-local skills in a repo, explicitly trust the project once with `hermes skills trust <repo>` (or run `python3 skills/project-memory/scripts/pm.py wire <repo> --trust-hermes`).
- **Global meta-skill symlink (`~/.hermes/skills/project-memory`):** Global user skills are agent-writable by default in Hermes. To prevent background reviews from mutating `project-memory` itself, set `skills.write_approval: true` in `~/.hermes/config.yaml` and review staged edits via `/skills pending` and `/skills diff`.

## Distribution & Branches

- **Branch convention:** `v1` is the default release branch (release tags such as `v1.2.0` always land on `v1`), `main` is synced as the mirror trunk, and `sandbox` is used for incubation.
- **Upgrading from `v1.1.x`:** Symlinked/junctioned git installs get `fast.py` automatically after `git pull` (or `/project-memory update`). Standalone/copied machine-level installs (`install.py --copy` or `npx skills add`) should pull the latest `v1` and re-run `python3 install.py` (or `npx skills add Harsya1/project-memory`) so `scripts/fast.py` is installed alongside `pm.py`.
- Because `project-memory` follows `agentskills.io` and Hermes HARDLINE metadata, releases can be published directly from a tagged `v1` commit:

```bash
hermes skills publish skills/project-memory --to github --repo Harsya1/project-memory
```

## Validation & Tests

```bash
python3 skills/project-memory/scripts/validate.py --strict-hermes skills/project-memory/SKILL.md
python3 skills/project-memory/scripts/pm.py doctor /path/to/target-repo
python3 skills/project-memory/scripts/pm.py update --check
python3 skills/project-memory/scripts/pm.py status /path/to/target-repo
python3 skills/project-memory/scripts/pm.py drift /path/to/target-repo
python3 skills/project-memory/scripts/pm.py wire /path/to/target-repo --hooks --dry-run
python3 skills/project-memory/scripts/fast.py index /path/to/target-repo --dry-run
python3 skills/project-memory/scripts/fast.py check /path/to/target-repo
python3 skills/project-memory/scripts/fast.py init-scan /path/to/target-repo --json
python3 -m unittest discover -s tests -v
bash -n install.sh
```

## Changelog & License

- Release history: [CHANGELOG.md](./CHANGELOG.md)
- License: [MIT](./LICENSE)
