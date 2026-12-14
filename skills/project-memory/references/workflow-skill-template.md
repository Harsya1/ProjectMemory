---
name: <topic-slug>
description: Use when <specific workflow trigger or symptom>.
---

# <Workflow / Topic Title>

<1-2 sentences: what workflow or integration this skill governs and its hard boundary.>

## When to Use

- <Concrete task, endpoint, module, or error symptom that triggers this skill>
- <Second concrete trigger>

**Do NOT use for:**
- <Adjacent task owned by another skill or out of scope>

## Procedure & Key Patterns

### 1. <Step or Pattern Name>
<Concise rule explaining WHY, followed by one minimal verified snippet from this codebase.>

```ts
// WRONG: <why this fails in this stack>
...
// RIGHT: <verified working pattern>
...
```

### 2. <Next Step or Pattern Name>
<Concrete actionable steps in execution order.>

## Pitfalls

Durable failure modes encountered in this workflow and their verified fixes. Do not log transient broken commits or commit hashes; remove entries once fixed permanently.
- **<Symptom or error>:** <root cause and exact fix>.

## Verification

Exact check proving the workflow succeeded:
- `<exact test, typecheck, or runtime command>`

## Related Skills

Optional cross-check links (remove this section if none). Two formats only: in-repo siblings as relative links; installed harness skills as backticked canonical names (max 2; never copy their instructions; no machine-local paths). Agents accustomed to an existing skill may keep using it and cross-check here; current repo on disk + verified in-repo skills win on conflict.
- [sibling-skill](../<sibling-slug>/SKILL.md) — <scope>
- `<skill-name>` *(optional, if installed in active harness)* — <when to invoke; do not duplicate its rules here>
