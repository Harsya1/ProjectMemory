# Changelog

All notable changes to `project-memory` are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and [Semantic Versioning](https://semver.org/).

## [1.3.0] - 2027-01-01

### Added
- Deterministic count-tiered `INDEX.md` byte cap in `skills/project-memory/scripts/fast.py` (`effective_index_cap()`: `<= 12` skills -> `1536 B`, `13–25` -> `2560 B`, `26+` -> `4096 B`) with explicit `cap_bytes` override support and `"cap_bytes"` JSON telemetry across `build_index_md()`, `generate_index()`, and `check_index()`.
- Opt-in `--code-tree-cap` flag on `fast.py init-scan` (`code_tree_cap` parameter on `scan_repo_for_init()`, default `15`, rejecting values `< 1` while still obeying `--max-bytes`).
- Large-repository procedural guidance in `skills/project-memory/SKILL.md` and `references/init-playbook.md`: incremental per-domain mapping (`/project-memory save <domain>`), non-forked read-only subagent offloading for raw exploration, and explicit anti-compression-leak boundaries for output-compression/minimalism modes (`caveman`, `ponytail`).
- Zero-LLM-token companion CLI recipes in `README.md` (`ctags --output-format=json`, `rg --json`, native framework route dumpers, and a Python 3.10+ stdlib `openapi.json` compact route table one-liner) under the `Large repositories` guide.

### Changed
- Trimmed `AGENTS_MD_SNIPPET` in `skills/project-memory/scripts/pm.py` and `README.md` (`~36%` smaller baseline), replacing the mechanical `"2+ source files"` trigger with a lean judgment-gated rule for non-obvious workflows, contracts, and repeated traps, plus a `Stop`-hook `--threshold` tuning tip for large repos.

## [1.2.2] - 2026-12-19

### Added
- Opt-in repo-local OpenCode slash-command wiring (`pm.py wire --opencode` -> `.opencode/commands/project-memory.md`), `.opencode/skills/<slug>` shadowing detection in `pm.py status` and `pm.py doctor`, `.opencode/skills/` discovery in `fast.py init-scan`, and `.opencode/` exclusion from live and CI drift checks.
- Documentation for OpenCode `XDG_CONFIG_HOME` resolution, `npx skills add` slash-command setup notes, and `wire --opencode` across `README.md` and `skills/project-memory/SKILL.md`.

### Changed
- Defaulted `antigravity` in `install.py` to standalone copy (`DEFAULT_COPY_TARGETS`, migrating existing symlinks on re-run and keeping `--link` opt-in), with `--copy` converting existing repo links across targets and refreshing managed OpenCode command copies while protecting user customizations.
- Aligned `docs/assets/skill-lifecycle-{light,dark}.png` with the 5-core-command UX and updated the standalone `pm.py update` hint to avoid recommending unconditional `--copy`.

### Fixed
- Resolved OpenCode `XDG_CONFIG_HOME` precedence (`OPENCODE_CONFIG_DIR -> XDG_CONFIG_HOME/opencode -> ~/.config/opencode`) in `skills/project-memory/scripts/_links.py` and `install.py`.
- Advanced live drift baseline in `skills/project-memory/scripts/_drift.py` when a newer `.agents/skills/` commit lands, ignored diverged branch marks, short-circuited `baseline == HEAD`, and switched Git `status`/`diff`/`ls-files` parsing to NUL-delimited (`-z`) UTF-8 output with `core.quotepath=false`.
- Hardened Windows NTFS junction creation in `skills/project-memory/scripts/_links.py` by preferring `_winapi.CreateJunction`, falling back to copy on unsupported Win32 reparse errors, and blocking `cmd.exe` fallback when paths contain shell metacharacters.
- Tracked `[`/`]` bracket depth outside quotes and comments in `fast.py`'s Python 3.10 TOML fallback so PEP 508 extras (e.g. `uvicorn[standard]`) do not truncate `dependencies`.
- Replaced the `len == 1` empty-backtick heuristic in `validate.py` with linear `_has_empty_backticks()` to catch multiple and mixed stripped placeholders, and routed fresh directory copies through atomic `sync_dir_copy()`.

## [1.2.1] - 2026-12-15

### Added
- Installed harness-skill companion matching in `skills/project-memory/SKILL.md` (Steps 1, 3, and 5), `references/init-playbook.md` (Step 4), and both skill templates: inspects the active harness's in-context skill catalog (including plugin and MCP skills) for up to 2 complementary specialist matches, records portable backticked canonical names with `*(optional, if installed in active harness)*` under `## Related Skills` without duplicating their instructions, and appends a compact **Recommended Companion Skills** chat block using the active harness's invocation syntax (`/skill` or `$skill`).
- Cross-harness `CLAUDE.md` `@AGENTS.md` passthrough in `skills/project-memory/scripts/pm.py` (`wire` appends `@AGENTS.md` idempotently only when `CLAUDE.md` already exists without a trigger; `status` reports `CLAUDE.md trigger` when present), backed by offline unit tests.
- "The Weaver" Neo-Brutalist brand lockups (`docs/assets/lockup-light.svg`, `docs/assets/lockup-dark.svg`) and theme-aware Core Skill Lifecycle & Command Router v2 compressed PNGs (`docs/assets/skill-lifecycle-light.png`, `docs/assets/skill-lifecycle-dark.png`, `127 KB` each).

### Changed
- Simplified public slash-command surface in `skills/project-memory/SKILL.md`, `skills/project-memory/assets/opencode-command.md`, and `README.md` to 5 core user commands (`init`, `save`, `audit`, `status`, `wire`) plus compact `doctor`/`update` maintenance notes while keeping `fast.py` and `pm.py drift` as internal/CLI helpers.
- Redesigned `README.md` with theme-aware `<picture>` lockup and lifecycle diagram, quick-navigation bar, Without-vs-With comparison table, streamlined command table, and progressive-disclosure `<details>` operational guides.
- Updated repository URLs and install references to `Harsya1/ProjectMemory` across `README.md`, `install.sh`, `skills/project-memory/scripts/pm.py`, and `tests/test_project_memory.py`.

### Fixed
- Hardened `LOCAL_PATH_PATTERNS` in `skills/project-memory/scripts/validate.py` to reject concrete global harness skill paths (`~/.config/opencode/skills/...`, `~/.claude/skills/...`, `~/.gemini/.../skills/...`, `~/.hermes/skills/...`, `~/.agents/skills/<slug>`, and Windows `%USERPROFILE%`/`%LOCALAPPDATA%` equivalents) while preserving template placeholders and bare directory references, with regression test coverage in `tests/test_project_memory.py`.
- Deduplicated shared helper functions by consolidating `opencode_config_dir()` into `skills/project-memory/scripts/_links.py` and `read_skill_version()` into `skills/project-memory/scripts/validate.py`.

## [1.2.0] - 2026-12-11

### Added
- Zero-dependency Python 3.10+ stdlib speed suite (`skills/project-memory/scripts/fast.py`) adapting turn-cutting techniques into a cross-harness, file-based CLI with clean `stdout` (payload/JSON only) vs `stderr` (status/warnings/errors) contracts:
  - `fast.py index` — deterministic Level-0 index at `.agents/INDEX.md` (`<= 1.5 KB` hard UTF-8 cap, content-only columns `slug | description | lines | refs`, 6-rung trim ladder with terminal `(+K more skills)` row, zero `git` calls, CRLF-tolerant idempotence, atomic LF writes via `_drift._atomic_write_text()`, `--dry-run`, `--json`).
  - `fast.py check` — golden-master round-trip index verifier with granular `MISSING` / `PHANTOM` / `STALE` diagnostics (`exit 0` on clean/empty repos, `exit 1` on drift or phantom leftover index).
  - `fast.py outline <slug> | --all` — fence-aware heading skeleton + `references/` list + verification block (`## Verification` and `## Commands & Verification`), case-insensitive/prefix slug lookup, line-boundary UTF-8 caps (`2 KB` single / `8 KB` `--all` 4-rung shrink ladder).
  - `fast.py section <slug> "Procedure,Pitfalls"` — batched multi-section reader (`exact -> unique prefix -> unique substring`) ignoring fenced `## ` headings, emitting partial resolved hits to `stdout` while reporting missing/ambiguous errors to `stderr`.
  - `fast.py init-scan` — single-call `<= 8 KB` discovery digest in fixed canonical section order (`ROOT MAP -> OVERVIEW -> MANIFESTS -> DOCS & SPECS -> EXISTING SKILLS -> OMITTED`) featuring an entry-point-first `Code tree` (`<= 15` paths inside `ROOT MAP`), global secret denylist across all subdirectories (allowing key-only `.env.example`/`.env.sample`/`.env.template`), Python 3.10 TOML fallback, depth-2 monorepo `*/package.json`, `requirements*.txt`, fail-open YAML-less `docker-compose`/GitHub Actions extractors, `utf-8-sig` BOM handling, and symlink-loop/newline-filename guards.
- `pm.py` index lifecycle integration with defensive `try/except ImportError` fallback: best-effort `.agents/INDEX.md` refresh in `pm.py wire` (`--skip-index` opt-out, `--dry-run` preview), advisory freshness reporting in `pm.py status` and `pm.py doctor`, and non-mutating post-fast-forward stale index warnings in `pm.py update`.
- Dedicated offline cross-OS test suite (`tests/test_fast.py`, 36 tests covering trim/shrink ladders, double-run/shuffle/`PYTHONHASHSEED` determinism, symlink loops, newline-filename injection, exact UTF-8 byte boundaries, parallel atomic writes, and `PYTHONIOENCODING=cp1252` CJK/emoji output) plus a 3-OS CI `cp1252` Unicode canary in `.github/workflows/ci.yml`.

### Changed
- Updated `AGENTS_MD_SNIPPET` in `pm.py` and `README.md` to combine index-first `.agents/INDEX.md` lookup with the conditional Definition-of-Done `/project-memory save` rule.
- Updated `skills/project-memory/SKILL.md` (`index`, `outline`, `section`, Step 1 index-first triage, Step 5 `fast.py index` refresh) and `skills/project-memory/references/init-playbook.md` to make `fast.py init-scan` authoritative for repo layout (`ROOT MAP` + `Code tree`) and clean manifests (explicitly forbidding structural `find`/glob and manifest re-reads except up to 2 `WARN`-flagged manifests, with a hard `<= 5` targeted-read budget).
- Documented `.agents/INDEX.md` commit guidance (`!.agents/INDEX.md`), upgrade steps from `v1.1.x`, and repository branch conventions (`sandbox` = incubation, `main` = mirror trunk, `v1` = default release branch) in `README.md`.

### Fixed
- Reconfigured `sys.stdout` and `sys.stderr` to UTF-8 (`errors="replace"`) in `fast.py` and `pm.py` entry points to prevent `UnicodeEncodeError` crashes on native Windows `cp1252` pipes when outputting CJK/emoji headings or non-ASCII paths.
- Retried transient Windows NTFS sharing/access errors (`WinError 5` / `WinError 32`) in `_drift._atomic_write_text()` so concurrent `fast.py index` and hook state writes never fail on Windows.
- Removed a stray `oke ` typo in `skills/project-memory/references/project-skill-template.md`.

## [1.1.2] - 2026-12-10

### Added
- Deterministic drift detection (`pm.py drift`, `--mark`, `--ci`, `--fail-on-drift`, `--json`) via new stdlib module `skills/project-memory/scripts/_drift.py`: live per-file hash delta tracking in worktree-safe `<git-common-dir>/project-memory-state.json` (excluding `AGENTS.md`/`CLAUDE.md`/`GEMINI.md` and pre-existing untouched untracked files), smart suppression when `.agents/skills/` is already updated, and Git-history CI baseline (`git log -1 -- .agents/skills/`) with graceful exit on untracked skills.
- Multi-harness fail-open lifecycle hook adapter (`pm.py hook --harness auto|antigravity|claude|hermes`) with stdin dialect sniffing, `stop_hook_active` / `continuationActive` / `executionNum` / `terminationReason` loop guards plus harness-independent mark-on-nudge outside the sandbox, and a 2-second internal time budget.
- Opt-in non-destructive hook wiring (`pm.py wire --hooks [antigravity,claude]`) with `--dry-run` preview, initial drift baseline seeding, atomic tmp+replace JSON writes, duplicate detection, and strict refusal on unparseable JSON, plus Hermes `cron add --workdir` & `pre_verify` guidance.
- Cross-OS Hermes home resolution (`HERMES_HOME` env override, `%LOCALAPPDATA%\hermes` on Windows, `~/.hermes` on Linux/macOS) in shared `_links.py`, `install.py`, and `pm.py`, plus legacy Windows `~/.hermes` migration warnings in `pm.py doctor`.
- Stdlib filesystem detection across Linux (`/proc/mounts`), macOS (`mount`), and Windows (`GetVolumeInformationW` / UNC) with automatic portable copy-sync fallback on non-POSIX/cross-OS filesystems (`ntfs`, `ntfs3`, `fuseblk`, `drvfs`, `9p`, `exfat`, `vfat`, `fat32`, `unc`).
- `pm.py wire --copy` portable mirror mode for dual-boot shared NTFS repositories, managed copy sync/stale detection (`synced (copy)` / `stale`), Git `core.symlinks=false` text-stub detection and recovery, exact `SKILL.md` casing checks, `.git` requirement warnings for Hermes, and Git `dubious ownership` diagnostics.
- Dual-Boot & Shared Partitions and Deterministic Automation guides in `README.md`, plus `pm.py drift --mark` integration in `SKILL.md` Step 5.

### Changed
- Upgraded `AGENTS.md` trigger snippet in `pm.py` and `README.md` from a passive reminder to an imperative conditional Definition-of-Done (`>=2` source files or non-trivial workflows).
- Separated meta-repo vs target-repo `.gitignore` visibility messaging in `pm.py status` and `pm.py wire`.

### Fixed
- Windows YAML double-quoted escaped backslash decoding (`"D:\\path\\repo"`) and case-insensitive path matching in `parse_hermes_trusted_dirs()`.
- Line-ending (`CRLF`/`LF`) normalization in `file_matches_source()` and `dir_matches_source()` to prevent false-positive stale warnings across Windows and Linux/macOS, plus idempotent updates for copied `project-memory` installs in `install.py`.

## [1.1.1] - 2026-12-09

### Added
- First-class OpenCode `/` slash command support via `skills/project-memory/assets/opencode-command.md` (`$ARGUMENTS` forwarder with zero duplicated instructions).
- `opencode` target in `install.py` (respecting `OPENCODE_CONFIG_DIR` or `~/.config/opencode/`) installing both `skills/project-memory` and `commands/project-memory.md`, plus safe uninstall preserving customized command files.
- Single-file cross-OS link helpers (`create_file_link_or_copy`, `file_matches_source`) in `skills/project-memory/scripts/_links.py`.
- OpenCode skill and slash-command health checks in `pm.py doctor`, plus WSL-to-Windows OpenCode setup instructions in `README.md`.

## [1.1.0] - 2026-12-09

### Added
- Cross-OS machine-level installer `install.py` (POSIX symlinks, Windows NTFS Directory Junctions without Admin/Developer Mode, `--copy` fallback, `--version`, `--force` for copied uninstall).
- Shared link module `skills/project-memory/scripts/_links.py` used by both `install.py` and `pm.py` (including Python 3.10–3.14 junction detection, UNC copy fallback, and safe link removal).
- `/project-memory doctor` (`pm.py doctor`) reporting `[PASS]`/`[WARN]`/`[FAIL]` and `Verdict: HEALTHY` or `UNHEALTHY` across runtime, global harness links, Hermes `skills.write_approval`, and target repo skills.
- `/project-memory update` (`pm.py update [--check] [--branch NAME]`) supporting fast-forward git updates (`v<old> -> v<new>`, dirty-tree refusal) and upgrade hints for standalone installs.
- 3-OS GitHub Actions CI matrix (`ubuntu-latest`, `macos-latest`, `windows-latest`) targeting default branch `v1`, `main`, and `sandbox`.

### Changed
- Converted `install.sh` into a thin POSIX wrapper calling `install.py` with a macOS Xcode CLT Python stub check.
- Updated `README.md` with 1-line `npx skills add Harsya1/project-memory`, 3-OS git install, installer-vs-wire boundary, and `v1` default branch docs.

## [1.0.3] - 2026-12-09

### Added
- Stripped-placeholder error checks in `validate.py` (empty path segments `//`, isolated empty backticks, empty `Skill ''` banners) plus 3 advisory Hermes parity warnings (`oversized-body`, `references-sprawl`, `incident-log-shape`).
- Hermes project trust detection (`skills.trusted_project_dirs`) in `pm.py status` and safe opt-in `--trust-hermes` in `pm.py wire`.
- `author` and `metadata.hermes.{category, tags}` frontmatter in `SKILL.md`, explicit `<skill-dir>` / `${HERMES_SKILL_DIR}` script resolution, and Hermes write-protection docs.

### Changed
- **Breaking (banner prefix):** Renamed status banner prefix from `Self-improvement review:` to `project-memory:` to avoid colliding with Hermes's native background review.

## [1.0.2] - 2026-12-09

### Added
- Slash command router in `SKILL.md` (`argument-hint`) supporting `/project-memory init`, `save`, `audit`, `status`, and `wire`.
- On-demand `references/init-playbook.md` for bootstrapping a repository's initial goals, feature architecture, and build reference.
- Bundled zero-dependency helper CLI `skills/project-memory/scripts/pm.py` for deterministic `status` and `wire`.

## [1.0.1] - 2026-12-09

### Added
- Primary playbook template `references/workflow-skill-template.md` for Hermes-style topic-scoped procedural skills (e.g. `api-be-fe-integration`, `bff-api-development`).
- Flat-`.md` filename rejection in `validate.py` enforcing `<skill-slug>/SKILL.md`.

### Changed
- Shifted default target from a single repo wiki note to specific procedural workflow skills, keeping `<repo-slug>/SKILL.md` as an optional cross-cutting baseline and allowing global `~/.agents/skills/` only on explicit user request.

## [1.0.0] - 2026-12-09

### Added
- Initial cross-harness `project-memory` skill (`agentskills.io` + Hermes ≤60-char description), `project-skill-template.md`, zero-dependency `validate.py`, `install.sh`, unit tests, and GitHub Actions CI.
- Continuity & cross-check precedence rules (`## Related Skills`), `.gitignore` awareness, and anti-drift rules against transient breakages and commit hashes.
