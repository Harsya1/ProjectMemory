---
name: project-memory
description: Use when creating or updating workflow or project SKILL.md.
version: 1.3.0
author: Harsya1 (github.com/Harsya1)
argument-hint: "[init|save|audit|status|wire|doctor|update] [target]"
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    category: software-development
    tags: [skills, memory, meta, agentskills]
---

# Project Memory

Extract and maintain **actionable procedural skills** across AI coding harnesses—defaulting to specific topic/workflow skills at `.agents/skills/<topic-slug>/SKILL.md` (such as `api-be-fe-integration` or `bff-api-development`), plus an optional cross-cutting repo baseline at `.agents/skills/<repo-slug>/SKILL.md`.
Skills are executable playbooks distilled from real tasks, not passive Obsidian-style wiki notes. Every claim and snippet must match the current repository on disk; updates replace and prune stale rules instead of accumulating changelog sediment.

## Commands

Invoke as `/project-memory <subcommand>` (or `$project-memory` in Codex, or natural language). Resolve `<skill-dir>` as the directory containing this `SKILL.md` (in Hermes: `${HERMES_SKILL_DIR}`). On native Windows, use `python` (or `py -3`) where `python3` is shown.

| Command | Action |
| :--- | :--- |
| `/project-memory init` | Read [init-playbook.md](./references/init-playbook.md). Run `python3 <skill-dir>/scripts/fast.py init-scan` (authoritative for layout & manifests; no manifest re-reads unless warned, no structural `find`/glob), then targeted-read `<= 5` docs/entry points to create/refresh `.agents/skills/<repo-slug>/SKILL.md` and propose 1–3 candidate topic skills. |
| `/project-memory save [topic]` *(default)* | Extract or patch a procedural workflow skill at `.agents/skills/<topic-slug>/SKILL.md` (or `~/.agents/skills/<topic-slug>/SKILL.md` only on explicit global request). |
| `/project-memory audit [skill]` | Verify all `.agents/skills/*/SKILL.md` (or named skill) against disk, fix drift, prune fixed pitfalls, validate, and emit `patched` or `up to date`. |
| `/project-memory status` | Run `python3 <skill-dir>/scripts/pm.py status` ([pm.py](./scripts/pm.py)): read-only inventory of skills, strict validation, `.agents/INDEX.md` freshness, Claude links, OpenCode shadow/command status, Hermes trust, `AGENTS.md`/`CLAUDE.md` triggers, and gitignore status. |
| `/project-memory wire` | Run `python3 <skill-dir>/scripts/pm.py wire --dry-run` (then apply on confirmation) to link `.claude/skills/<slug>` (`--copy` on shared NTFS), refresh `.agents/INDEX.md` (`--skip-index` to skip), add the `AGENTS.md` trigger (+ `@AGENTS.md` in existing `CLAUDE.md`), optionally install repo-local OpenCode slash command (`--opencode`), wire opt-in hooks (`--hooks`), and advise on `hermes skills trust` (`--trust-hermes`). |

Maintenance & internal helpers: `/project-memory doctor` (`pm.py doctor [repo]`) for `HEALTHY`/`UNHEALTHY` diagnostics, `/project-memory update` (`pm.py update --check`, then apply on confirmation) for git fast-forward updates; internal scripts `fast.py index|check|outline|section` and `pm.py drift` are invoked by the steps below or CI as needed.

If invoked without a subcommand, route to `save` (or `init` when the user asks to bootstrap a project from its docs).

## When to Use

- After solving a non-trivial workflow, integration, UI pattern, or debugging task worth reusing
- After repeated user corrections on a domain, API contract, or build/test trap
- When bootstrapping or updating cross-cutting repo invariants that span multiple workflows
- When pruning or sharpening an existing skill after a refactor, migration, or milestone

**Do NOT use for:**
- Passive folder inventories, architecture essays, or Obsidian-style notes without actionable steps or checks
- One-off fixes or temporary workarounds that will not recur
- Generic language, framework, or library knowledge the agent already knows
- Unverified assumptions from chat history that were not checked against the repo
- Transient broken commits, unfixed regressions at HEAD, or commit hashes (report them directly to the user instead)
- Chronological session diaries, task logs, or "Phase X DONE" progress snapshots

## Canonical Layout & Target Selection

```text
<target-repo>/
└── .agents/
    └── skills/
        ├── <topic-slug>/        # Default: procedural workflow skill (e.g. api-be-fe-integration, bff-api-development)
        │   ├── SKILL.md         # Required (target <= 200 lines)
        │   └── references/      # Optional deep specs, payloads, or schemas
        └── <repo-slug>/         # Optional: cross-cutting repo baseline only
            └── SKILL.md
```

Choose the target before writing:

| What you solved or learned | Target path | Template |
| :--- | :--- | :--- |
| Reusable workflow, integration, UI pattern, or debugging playbook | `.agents/skills/<topic-slug>/SKILL.md` *(primary default)* | [workflow-skill-template.md](./references/workflow-skill-template.md) |
| Cross-cutting repo invariants, global commands, or non-obvious boundaries | `.agents/skills/<repo-slug>/SKILL.md` *(optional baseline)* | [project-skill-template.md](./references/project-skill-template.md) |
| Already covered by an existing skill in `.agents/skills/` | **Patch that existing skill in place** (never create `-v2` or overlapping siblings) | Existing file |
| Reusable across multiple repos *(only when user explicitly requests global scope)* | `~/.agents/skills/<topic-slug>/SKILL.md` | [workflow-skill-template.md](./references/workflow-skill-template.md) |

- **Naming:** Use specific, kebab-case workflow slugs (`a-z`, `0-9`, `-`, max 64 chars) such as `api-be-fe-integration`, `bff-api-development`, or `cms-form-builder`—never generic slugs (`notes`, `misc`, `project-info`) and never flat `.md` files (`<topic-slug>.md` is NOT auto-discovered across harnesses).
- **Native discovery:** Antigravity, Gemini CLI, Hermes Agent, Codex, Cursor, and OpenCode discover `.agents/skills/*/SKILL.md` directly (in OpenCode, any same-named `.opencode/skills/<slug>` overrides `.agents/skills/<slug>`; use `pm.py wire --opencode` if a repo also needs a project-local `.opencode/commands/project-memory.md` slash command).
- **Claude Code bridge (optional, only if repo uses Claude Code):** expose each skill via `pm.py wire` (relative symlink on single-OS POSIX, NTFS junction on single-OS Windows, or portable copy via `--copy` / automatic fallback on shared NTFS, exFAT, FAT32, or UNC mounts).
- **Trigger reminder (optional):** add a lean section in the repo's `AGENTS.md` (plus `@AGENTS.md` passthrough in existing `CLAUDE.md` via `pm.py wire`) instructing agents to run `project-memory` only after non-obvious workflows, contracts, or repeated traps.

## Procedure

### 1. Survey Existing Skills & Choose Target
Start **index-first**: read `.agents/INDEX.md` if present (or run `python3 <skill-dir>/scripts/fast.py index` when `.agents/skills/` has skills), triage candidates with `fast.py outline <slug>` (or `--all`), and read targeted sections via `fast.py section <slug> <Names>` before loading any full `SKILL.md`. Also inspect `.claude/skills/`, `.opencode/skills/`, `AGENTS.md`, and any active companion or legacy global skills for this repo.
- Check the active harness's in-context skill catalog (the installed-skills list injected each session, including plugin and MCP skills) by description only—do **not** read external global specialist files from disk: capture at most 1–2 strong complementary matches, and never re-create generic guidance an installed skill already covers (capture only repo-specific rules and cross-reference it).
- Apply the **Target Selection** table above: extend and prune an existing skill in place whenever its scope already covers the topic; create a new `<topic-slug>/SKILL.md` only for a distinct, reusable workflow. Never create versioned sibling copies (`-v2`, `-v3`).
- If repo-specific companion or legacy skills already exist (in-repo or global), read them first without deleting or forcing removal. Note what they already cover accurately, what gaps need sharper procedural detail, and where older claims conflict with current code.
- For in-repo targets, check git visibility (`git check-ignore -q .agents/skills/<skill-slug>/SKILL.md`). If gitignored, flag it to the user so they can decide between local-only skills or un-ignoring `.agents/skills/`.
- **Large repositories (`> ~300–500` files):** map incrementally per domain (`/project-memory save <domain>`) instead of one-shot whole-repo inventories; when the active harness supports non-forked read-only subagents, delegate raw exploration there and keep only a compact verified text summary (~1–2K tokens) in the main session.
- Completion criterion: exact `<skill-slug>/SKILL.md` target, gitignore status, and existing companion/legacy skill coverage confirmed.

### 2. Verify Facts Against Disk
Inspect current repository files, config, scripts, and recent git history for every candidate step, snippet, and rule.
- Verify every file path, directory name, route, env var, symbol, code snippet, and shell command directly on disk.
- Discard anything inferred purely from conversation memory that cannot be confirmed in the current tree.
- Completion criterion: every path, snippet, command, and invariant to be written has been checked against current files.

### 3. Write Procedural Playbook, Replace, and Prune
- **New topic skill (default):** start from [workflow-skill-template.md](./references/workflow-skill-template.md) with concrete steps, minimal **Wrong vs Right** code snippets from real code, real pitfalls, and a verification command.
- **New cross-cutting repo baseline (optional):** start from [project-skill-template.md](./references/project-skill-template.md); delegate deep recurring workflows to topic skills instead of bloating the baseline.
- **Existing skill:** audit every existing section against current code first. Replace outdated wording and delete obsolete rules before adding new ones.
- **Continuity & cross-check:** when repo companion/legacy skills exist or Step 1 matched installed harness skills, do not duplicate their accurate specialist rules verbatim. Fill missing gaps and deeper verified details, then list them under `## Related Skills` in two formats only: in-repo siblings as relative links (`- [sibling-skill](../<sibling-slug>/SKILL.md) — <scope>`) and global skills as backticked canonical names (never copy their instructions; never machine-local paths), marking general installed harness skills with `*(optional, if installed in active harness)*` (max 2)—with the precedence rule: agents may continue using existing skills and cross-check here, and when an older skill conflicts with current code on disk, this verified `SKILL.md` wins.
- **Compression-mode boundary:** Output-compression or minimalism modes (such as `caveman` or `ponytail`) apply to chat replies and code diffs only—never strip verified technical facts, module relationships, step order, or verification coverage inside `SKILL.md` or `references/`. For massive code or route mapping, rely on a deterministic companion CLI (such as `ctags` or `ast-grep`) or repo indexer outside the main prompt loop and record only durable non-obvious workflows here.
- **Frontmatter rules:**
  - `name` matches `<skill-slug>` (parent directory name).
  - `description` starts with `Use when`, states triggering context only (never summarizes workflow), ends with a period, and stays **<= 60 characters** so Hermes Agent does not clip or reject it.
- **Size discipline:** keep `SKILL.md` <= 200 lines. Move bulky specs, schema tables, or deep guides into `references/<topic>.md` and link them with relative paths (`./references/<topic>.md`).
- Completion criterion: `SKILL.md` is an actionable, verified playbook containing only current, durable truth.

### 4. Validate
Run the bundled validator [validate.py](./scripts/validate.py) through Python explicitly (never rely on executable bits):

```bash
python3 <skill-dir>/scripts/validate.py --strict-hermes <path-to-skill>/SKILL.md
```

Fix every reported error and warning until exit code is `0`.
- Completion criterion: validator exits `0` with zero errors.

### 5. Emit Status Banner and Present Diff
Start the memory update report with the exact status line matching what happened:
- Created new skill: `project-memory: Skill '<skill-slug>' created! (<path>)`
- Updated or pruned existing skill: `project-memory: Skill '<skill-slug>' patched (<path>)`
- Audited against disk with no changes needed: `project-memory: Skill '<skill-slug>' up to date (<path>)`

Follow the banner with `git diff` and a brief **Added / Updated / Pruned** summary. When the skill is untracked or gitignored (`git diff` is empty), show the exact changed or created lines directly and state its gitignored/untracked status.
- After creating or patching an in-repo skill, refresh the derived Level-0 index: `python3 <skill-dir>/scripts/fast.py index`.
- If Step 1 captured 1–2 strong installed-skill matches, append a compact **Recommended Companion Skills** block to the chat summary using the active harness's invocation syntax (`/skill-name` in most harnesses, `$skill-name` in Codex, plus subcommand/mode only if explicitly named in its catalog description); skip the block entirely when there is no strong match.
- When a `Stop` hook is wired via `pm.py wire --hooks`, drift is marked automatically outside the sandbox on the hook nudge/continuation pass (no manual `pm.py drift --mark` needed); if invoking `/project-memory save` or `audit` manually without an active `Stop` hook, run `python3 <skill-dir>/scripts/pm.py drift --mark` to clear drift for the reviewed state.
- Do NOT auto-commit or push unless the user explicitly asks.
- Note that most harnesses load skill indexes at session start, so a newly created skill appears in the next fresh session.
- Completion criterion: exact status banner emitted and user has a visible diff/summary to approve, even when `.agents/` is gitignored.

## Anti-Drift Invariants

- **Procedural, not passive notes:** a topic skill must teach how to execute or avoid breaking a workflow (steps, wrong-vs-right patterns, pitfalls, verification)—never a passive directory listing or meeting note.
- **No machine-local paths:** never write user home directories, OS drive letters, or WSL UNC paths; use repo-relative paths only.
- **No silent duplication:** one rule lives in one place; do not copy `AGENTS.md` or companion skill rules verbatim into `SKILL.md`.
- **No ephemeral status prose:** state what the codebase IS today, not historical sprint progress.
- **No transient breakages or commit hashes:** report fresh regressions or compile errors in your reply; only record durable structural traps (and prune known baseline issues once fixed).
- **No unverified edits:** if a command, snippet, or file path was not checked in the repo, leave it out.
- **No style-compression truncation:** keep written `SKILL.md` and `references/` facts, relationships, and checks complete even when terse chat or minimalism modes are active.

## Verification

- [ ] Target uses folder format `<skill-slug>/SKILL.md` (specific workflow slug or optional repo baseline; never flat `.md`, never `-v2`/`-v3`)
- [ ] Content is actionable/procedural (not a passive note), with every path, snippet, and command verified on disk
- [ ] `description` starts with `Use when`, ends with `.`, and is <= 60 characters
- [ ] `validate.py --strict-hermes` exits `0`
- [ ] Companion/legacy skills (if any) cross-referenced in `## Related Skills` with precedence rule instead of duplicated; installed harness skills as backticked canonical names with `*(optional, if installed in active harness)*` (max 2)
- [ ] Exact `project-memory:` status banner (`created!`, `patched`, or `up to date`) plus diff and Added/Updated/Pruned summary presented to the user
