---
name: <project-slug>
description: Use when working on <project-name> (<repo-scope>).
---

# <Project Name>

<1-2 sentences: what this repository does, core tech stack, and hard scope boundaries (e.g., FE-only, monorepo, external API constraints). Keep this file focused on cross-cutting repo invariants; extract recurring workflows into dedicated topic skills (`../<topic-slug>/SKILL.md`).>

## Project Goals & Feature Architecture

High-level objectives and technical boundaries per major feature area (verified against current code, citing authoritative PRDs/ADRs when present):
- **Core goal:** <what the product delivers and its primary boundary>
- **<Feature / Subsystem A>:** <architectural approach, entry point, and contract>
- **<Feature / Subsystem B>:** <architectural approach, entry point, and contract>

## Code Map

List only non-obvious entry points, module boundaries, or directories an agent would otherwise misplace changes into.
- `<path/>` — <responsibility>
- `<path/file>` — <single source of truth for X>

## Invariants

Hard architectural, security, domain, or UI rules that break the system if violated. State each rule concretely and verify it against the repo.
- **<Invariant name>:** <exact rule and affected boundary>.

## Commands & Verification

Exact commands verified to run in this repository:
- Test: `<exact command>`
- Typecheck / Lint: `<exact command>`
- Build: `<exact command>`

## Pitfalls

Durable, recurring failure modes encountered in this repo and their verified fixes. Do not record transient broken commits or commit hashes (report those directly to the user); remove entries once fixed permanently.
- **<Symptom or trap>:** <root cause and concrete fix>.

## Related Skills

List existing companion or legacy skills for this repo (remove this section if none exist). Two formats only: in-repo siblings as relative links; installed harness skills as backticked canonical names (max 2; never copy their instructions; no machine-local paths). Agents accustomed to an existing skill may keep using it and cross-check here; when an older skill disagrees with current code on disk, this verified `SKILL.md` takes precedence.
- [sibling-skill](../<sibling-slug>/SKILL.md) — <in-repo sibling scope>
- `<skill-name>` *(optional, if installed in active harness)* — <when to invoke; do not duplicate its rules here>

## References

Link deep specs, API contracts, or multi-step runbooks kept outside `SKILL.md` to stay under 200 lines. Remove this section if unused.
- [topic-name.md](./references/topic-name.md) — <when to read this file>
