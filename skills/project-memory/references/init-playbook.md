# `/project-memory init` Playbook

Use this playbook only when bootstrapping or refreshing a repository's initial build reference and project memory baseline at `.agents/skills/<repo-slug>/SKILL.md`.

## 1. Document Discovery Order

Start with a **single batched discovery scan** instead of serially reading 15–25 files:
```bash
python3 <skill-dir>/scripts/fast.py init-scan
```
The `<= 8 KB` digest (`ROOT MAP`, `OVERVIEW`, `MANIFESTS`, `DOCS & SPECS`, `EXISTING SKILLS`, `OMITTED`) is a **verified on-disk scan**:
- **Authoritative structure map:** `ROOT MAP` + its `Code tree` is the authoritative repository structure map; do **NOT** run `find`, `ls -R`, or glob commands for repo structure.
- **No manifest re-reads (with WARN escape hatch):** Do **NOT** re-read files whose manifest or schema data already appears in `MANIFESTS` or `DOCS & SPECS` (`package.json`, `pyproject.toml`, `requirements*.txt`, `go.mod`, `Cargo.toml`, `Makefile`, `Dockerfile*`, `docker-compose*.yml`, `.env.example`, `.github/workflows/*.yml`, `schema.prisma`) — **EXCEPT** files that `init-scan` flagged with a `WARN` (max 2 manifest re-reads).
- **Hard read budget (`<= 5` targeted reads total):** After `init-scan`, pick **2–5 high-signal files** for targeted `read_file` calls before writing `SKILL.md`:
  1. **Core narrative docs (1–3 reads):** `README.md`, `ARCHITECTURE.md`, `PRD.md`, `AGENTS.md`/`CLAUDE.md`, or the highest-signal `docs/*.md` / `adr/*.md` needed for cross-cutting invariants (do **not** read every feature doc—defer deep per-feature specs to candidate topic skills).
  2. **Code entry points (1–2 reads):** 1–2 entry points from `ROOT MAP`'s `Code tree` to confirm real implementation vs stub/doc claims.
  3. **Warned manifests only (0–2 reads):** Only files `init-scan` warned on (if any).
  4. **Existing skills (if present):** Triage via `.agents/INDEX.md` or `fast.py outline --all` rather than loading every `SKILL.md`.
- **Large repositories (`> ~300–500` files):** Optionally pass `--code-tree-cap 30` to `fast.py init-scan` (stays within the `8 KB` digest cap) for wider entry-point sampling, and delegate raw exploratory reads to a non-forked read-only subagent that returns a distilled verified text summary to the main session (main session stays within `<= 5` reads; subagent stays read-only and skips clean manifests already extracted by `init-scan`). Keep `init` limited to a thin cross-cutting baseline plus 1–3 topic candidates—never auto-generate an exhaustive inventory of thousands of files or hundreds of routes (use deterministic companion CLIs such as `ctags`/`ast-grep` or the user's repo indexer for structural mapping).

## 2. Docs-vs-Code Conflict Rule

PRDs and architecture docs frequently lag behind implementation.
- Treat `fast.py init-scan` outputs (`ROOT MAP` + `Code tree`, `MANIFESTS` scripts/deps/env keys/services/CI jobs, and `DOCS & SPECS` Prisma models) as verified on-disk facts—do not re-open clean manifests just to re-verify them.
- Spot-check 1–2 code entry points from `Code tree` against architecture/PRD claims to catch unimplemented stubs or drifted boundaries.
- Write **verified current truth** into `SKILL.md`; if a spec or PRD conflicts with the current codebase, flag the discrepancy directly to the user in your summary rather than copying stale doc claims.

## 3. Synthesize the Initial Build Reference

- Target: `.agents/skills/<repo-slug>/SKILL.md` (extend and prune in place if it already exists).
- Start from [project-skill-template.md](./project-skill-template.md).
- Include:
  - **Project Goals & Feature Architecture:** core product goal, hard scope boundaries, and technical approach per major feature area.
  - **Code Map:** only non-obvious directories, entry points, and module ownership boundaries.
  - **Invariants:** cross-cutting auth, data-contract, security, and UI/domain rules.
  - **Commands & Verification:** exact verified install, dev, test, typecheck, lint, and build commands.
  - **Pitfalls & Related Skills:** active baseline traps and cross-check references. Before finalizing `## Related Skills`, check the active harness's in-context skill catalog (descriptions only; do **not** read external files from disk) and cross-reference up to 2 strong complementary installed harness skills by canonical name with `*(optional, if installed in active harness)*` alongside any repo companion/legacy skills without duplicating their rules.
- Keep `SKILL.md` <= 200 lines. Offload dense per-feature specs, endpoint matrices, or schema references into `.agents/skills/<repo-slug>/references/<feature>.md` and link them with relative paths.

## 4. Propose Candidate Topic Skills (Anti-Spam)

Do **not** blindly generate dozens of thin skill files during `init`.
- Using the active harness's in-context skill catalog from Step 3, do **not** propose a generic topic skill an installed skill already covers; propose only repo-specific topic skills that complement those installed skills.
- Identify **1–3 high-value candidate topic skills** from the repo's feature specs or recurring workflows (e.g., `api-be-fe-integration`, `bff-api-development`, `auth-session-flow`).
- List those candidates in your reply so the user can choose which ones to generate via `/project-memory save <topic>`.

## 5. Validate, Check Wiring, and Report

Resolve `<skill-dir>` as the directory containing `project-memory`'s `SKILL.md` (in Hermes: `${HERMES_SKILL_DIR}`).

1. Run `python3 <skill-dir>/scripts/validate.py --strict-hermes .agents/skills/<repo-slug>/SKILL.md` until exit `0`.
2. Run `python3 <skill-dir>/scripts/fast.py index` to create/refresh `.agents/INDEX.md`.
3. Run `python3 <skill-dir>/scripts/pm.py status` to report gitignore visibility, `.agents/INDEX.md` freshness, `.claude/skills/` symlink status, Hermes project trust, and `AGENTS.md` trigger status (suggest `/project-memory wire` if unwired).
4. Emit `project-memory: Skill '<repo-slug>' created! (.agents/skills/<repo-slug>/SKILL.md)` (or `project-memory: Skill '<repo-slug>' patched (...)` if refreshing an existing baseline), followed by the diff/summary and candidate topic skills. If Step 3 captured 1–2 strong installed-skill matches, append a compact **Recommended Companion Skills** block in the active harness's invocation syntax (`/skill-name`, or `$skill-name` in Codex, plus subcommand/mode only if named in its catalog description); skip if none match. Never auto-commit.
