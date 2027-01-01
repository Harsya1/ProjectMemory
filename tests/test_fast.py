#!/usr/bin/env python3
"""Offline, cross-OS unit tests for skills/project-memory/scripts/fast.py."""
# All fixtures are built dynamically in TemporaryDirectory; if static fixtures are
# ever committed under tests/fixtures/, add "tests/fixtures/** -text" to .gitattributes.

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "skills" / "project-memory" / "scripts"
FAST = SCRIPTS_DIR / "fast.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fast  # noqa: E402


WORKFLOW_BODY = """# {slug}

## When to Use
- after solving {slug} tasks

## Procedure & Key Patterns
1. step one for {slug}
```bash
# comment inside bash fence must NOT appear in outline
## fake heading inside fence must NOT split section
echo "hello {slug}"
```
2. step two for {slug}

## Pitfalls
- pitfall one for {slug}

## Verification
- [ ] check {slug} output exists
"""

PROJECT_BASELINE_BODY = """# {slug}

## Project Goals & Feature Architecture
- Core goal for {slug}

## Code Map
- `src/` - main source

## Commands & Verification
- Test: `pytest -q`
- Build: `npm run build`
"""


def make_skill(
    root: Path,
    slug: str,
    desc: str,
    body: str | None = None,
    *,
    refs: dict[str, str] | None = None,
    raw_frontmatter: str | None = None,
    bom: bool = False,
    crlf: bool = False,
) -> Path:
    d = root / ".agents" / "skills" / slug
    d.mkdir(parents=True, exist_ok=True)
    if raw_frontmatter is not None:
        text = raw_frontmatter + (body if body is not None else WORKFLOW_BODY.format(slug=slug))
    else:
        text = f'---\nname: {slug}\ndescription: "{desc}"\n---\n'
        text += body if body is not None else WORKFLOW_BODY.format(slug=slug)
    if crlf:
        text = text.replace("\n", "\r\n")
    raw = text.encode("utf-8")
    if bom:
        raw = b"\xef\xbb\xbf" + raw
    (d / "SKILL.md").write_bytes(raw)
    if refs:
        for rel, content in refs.items():
            target = d / "references" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
    return d


def run_fast(
    *args: str,
    cwd: Path,
    extra_env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(FAST), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )


class FastTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class TestIndex(FastTestBase):
    def test_writes_content_only_table_with_pinned_lines_and_refs(self) -> None:
        make_skill(
            self.repo,
            "beta",
            "Use when building beta workers.",
            refs={"api.md": "# API\n", "nested/schema.md": "# Schema\n"},
        )
        make_skill(self.repo, "alpha", "Use when integrating alpha endpoints.")

        r = run_fast("index", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        # stdout clean (empty in non-json mode), status on stderr
        self.assertEqual(r.stdout.strip(), "")
        self.assertIn("OK index written", r.stderr)

        idx = self.repo / ".agents" / "INDEX.md"
        self.assertTrue(idx.is_file())
        content = idx.read_text(encoding="utf-8")
        self.assertIn("| slug | description | lines | refs |", content)
        # alpha must come before beta (deterministic sort)
        self.assertLess(content.index("| alpha |"), content.index("| beta |"))
        expected_body_lines = len(WORKFLOW_BODY.format(slug="beta").strip().splitlines())
        self.assertIn(f"| beta | Use when building beta workers. | {expected_body_lines} | 2 |", content)
        self.assertIn(f"| alpha | Use when integrating alpha endpoints. | {expected_body_lines} | 0 |", content)

    def test_idempotent_second_run_and_crlf_tolerant(self) -> None:
        make_skill(self.repo, "alpha", "Use when integrating alpha endpoints.")
        r1 = run_fast("index", cwd=self.repo)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("OK index written", r1.stderr)

        r2 = run_fast("index", cwd=self.repo)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("OK index unchanged", r2.stderr)

        # Convert INDEX.md to CRLF -> index must still treat it as unchanged
        idx = self.repo / ".agents" / "INDEX.md"
        idx.write_bytes(idx.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))
        r3 = run_fast("index", cwd=self.repo)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertIn("OK index unchanged", r3.stderr)

    def test_dry_run_and_json_mode_write_nothing_and_emit_metrics(self) -> None:
        make_skill(self.repo, "alpha", "Use when integrating alpha endpoints.")

        r_dry = run_fast("index", "--dry-run", cwd=self.repo)
        self.assertEqual(r_dry.returncode, 0, r_dry.stderr)
        self.assertEqual(r_dry.stdout.strip(), "")
        self.assertIn("[dry-run]", r_dry.stderr)
        self.assertFalse((self.repo / ".agents" / "INDEX.md").exists())

        r_json = run_fast("index", "--json", cwd=self.repo)
        self.assertEqual(r_json.returncode, 0, r_json.stderr)
        data = json.loads(r_json.stdout)
        self.assertEqual(data["skills_count"], 1)
        self.assertGreater(data["bytes"], 0)
        self.assertEqual(data["est_tokens"], (data["bytes"] + 3) // 4)
        self.assertEqual(data["skills"][0]["slug"], "alpha")
        self.assertFalse((self.repo / ".agents" / "INDEX.md").exists())

    def test_reuses_validate_yaml_parser_folded_multiline_bom_and_pipe_sanitize(self) -> None:
        make_skill(
            self.repo,
            "folded-skill",
            "",
            raw_frontmatter=(
                "---\n"
                "name: folded-skill  # inline comment\n"
                "description: >-\n"
                "  Use when a | b:\n"
                "  endpoints change.\n"
                "---\n"
            ),
            bom=True,
            crlf=True,
        )
        r = run_fast("index", "--json", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("UTF-8 BOM", r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["skills"][0]["description"], "Use when a / b: endpoints change.")

    def test_trim_ladder_walks_all_rungs_including_terminal_over_cap(self) -> None:
        # Verify all 6 rungs against an explicit fixed 1536-byte cap (bypassing auto-scale)
        for i in range(22):
            make_skill(
                self.repo,
                f"skill-{i:02d}",
                f"Use when handling production workflow number {i:02d} end to end.",
            )
        rows22, _ = fast._collect_rows(self.repo / ".agents" / "skills")
        d22 = fast.build_index_md(rows22, cap_bytes=fast.INDEX_CAP_BYTES)
        self.assertEqual(d22["cap_bytes"], fast.INDEX_CAP_BYTES)
        self.assertLessEqual(d22["bytes"], fast.INDEX_CAP_BYTES)
        self.assertFalse(d22["over_cap"])
        self.assertIn(d22["desc_limit"], (40, 20))

        # 40 skills -> drops description column (no-desc)
        for i in range(22, 40):
            make_skill(
                self.repo,
                f"skill-{i:02d}",
                f"Use when handling production workflow number {i:02d} end to end.",
            )
        rows40, _ = fast._collect_rows(self.repo / ".agents" / "skills")
        d40 = fast.build_index_md(rows40, cap_bytes=fast.INDEX_CAP_BYTES)
        self.assertLessEqual(d40["bytes"], fast.INDEX_CAP_BYTES)
        self.assertEqual(d40["desc_limit"], 0)
        self.assertIn(d40["layout"], ("no-desc", "slug-only"))

        # 75 skills -> hits slug-only rung before terminal truncation
        for i in range(40, 75):
            make_skill(self.repo, f"skill-{i:02d}", f"Use when doing task {i:02d}.")
        rows75, _ = fast._collect_rows(self.repo / ".agents" / "skills")
        d75 = fast.build_index_md(rows75, cap_bytes=fast.INDEX_CAP_BYTES)
        self.assertLessEqual(d75["bytes"], fast.INDEX_CAP_BYTES)
        self.assertEqual(d75["layout"], "slug-only")
        self.assertFalse(d75["over_cap"])

        # 120 skills -> hits terminal rung with (+K more skills) & over_cap=True strictly <= 1536 bytes
        for i in range(75, 120):
            make_skill(self.repo, f"skill-long-workflow-{i:03d}", f"Use when doing task {i:03d}.")
        rows120, _ = fast._collect_rows(self.repo / ".agents" / "skills")
        d120 = fast.build_index_md(rows120, cap_bytes=fast.INDEX_CAP_BYTES)
        self.assertTrue(d120["over_cap"])
        self.assertLessEqual(d120["bytes"], fast.INDEX_CAP_BYTES)
        self.assertIn("| ... (+", d120["markdown"])
        self.assertIn("more skills) |", d120["markdown"])

    def test_adaptive_index_cap_tiers_and_round_trip(self) -> None:
        self.assertEqual(fast.effective_index_cap(0), fast.INDEX_CAP_BYTES)
        self.assertEqual(fast.effective_index_cap(12), fast.INDEX_CAP_BYTES)
        self.assertEqual(fast.effective_index_cap(13), fast.INDEX_MID_CAP_BYTES)
        self.assertEqual(fast.effective_index_cap(25), fast.INDEX_MID_CAP_BYTES)
        self.assertEqual(fast.effective_index_cap(26), fast.INDEX_MAX_CAP_BYTES)

        # 12 skills -> stays in 1536-byte tier
        for i in range(12):
            make_skill(
                self.repo,
                f"skill-{i:02d}",
                f"Use when handling production workflow number {i:02d} end to end.",
            )
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        d12 = json.loads(run_fast("index", "--json", cwd=self.repo).stdout)
        self.assertEqual(d12["cap_bytes"], 1536)
        self.assertLessEqual(d12["bytes"], 1536)

        # Adding 13th skill transitions tier to 2560 -> check reports STALE until re-indexed
        make_skill(
            self.repo,
            "skill-12",
            "Use when handling production workflow number 12 end to end.",
        )
        self.assertEqual(run_fast("check", cwd=self.repo).returncode, 1)
        d13 = json.loads(run_fast("index", "--json", cwd=self.repo).stdout)
        self.assertEqual(d13["cap_bytes"], 2560)
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        self.assertEqual(run_fast("check", cwd=self.repo).returncode, 0)
        c13 = json.loads(run_fast("check", "--json", cwd=self.repo).stdout)
        self.assertEqual(c13["cap_bytes"], 2560)

        # 22 skills -> preserves full 60-char trigger descriptions inside 2560 bytes
        for i in range(13, 22):
            make_skill(
                self.repo,
                f"skill-{i:02d}",
                f"Use when handling production workflow number {i:02d} end to end.",
            )
        d22 = json.loads(run_fast("index", "--json", cwd=self.repo).stdout)
        self.assertEqual(d22["cap_bytes"], 2560)
        self.assertEqual(d22["desc_limit"], 60)
        self.assertFalse(d22["over_cap"])
        self.assertLessEqual(d22["bytes"], 2560)

        # 25 -> 26 boundary transition -> check reports STALE until re-indexed at 4096 bytes
        for i in range(22, 25):
            make_skill(
                self.repo,
                f"skill-{i:02d}",
                f"Use when handling production workflow number {i:02d} end to end.",
            )
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        c25 = json.loads(run_fast("check", "--json", cwd=self.repo).stdout)
        self.assertEqual(c25["status"], "ok")
        self.assertEqual(c25["cap_bytes"], 2560)

        make_skill(
            self.repo,
            "skill-25",
            "Use when handling production workflow number 25 end to end.",
        )
        r_c26_stale = run_fast("check", "--json", cwd=self.repo)
        self.assertEqual(r_c26_stale.returncode, 1)
        self.assertEqual(json.loads(r_c26_stale.stdout)["cap_bytes"], 4096)
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        c26_ok = json.loads(run_fast("check", "--json", cwd=self.repo).stdout)
        self.assertEqual(c26_ok["status"], "ok")
        self.assertEqual(c26_ok["cap_bytes"], 4096)

        # 35 skills still preserve full 60-char descriptions inside 4096 bytes
        for i in range(26, 35):
            make_skill(
                self.repo,
                f"skill-{i:02d}",
                f"Use when handling production workflow number {i:02d} end to end.",
            )
        d35 = json.loads(run_fast("index", "--json", cwd=self.repo).stdout)
        self.assertEqual(d35["cap_bytes"], 4096)
        self.assertEqual(d35["desc_limit"], 60)
        self.assertFalse(d35["over_cap"])
        self.assertLessEqual(d35["bytes"], 4096)

        # 165 skills -> hits terminal rung strictly <= 4096 bytes with WARN on stderr
        for i in range(35, 165):
            make_skill(self.repo, f"skill-long-workflow-{i:03d}", f"Use when doing task {i:03d}.")
        r165 = run_fast("index", cwd=self.repo)
        self.assertEqual(r165.returncode, 0, r165.stderr)
        self.assertIn("WARN", r165.stderr)
        self.assertIn("more skills", r165.stderr)
        idx_bytes = (self.repo / ".agents" / "INDEX.md").read_bytes()
        self.assertLessEqual(len(idx_bytes), 4096)
        idx_text = idx_bytes.decode("utf-8")
        self.assertIn("| ... (+", idx_text)
        self.assertIn("more skills) |", idx_text)

    def test_explicit_cap_bytes_override_in_generate_and_check(self) -> None:
        for i in range(22):
            make_skill(
                self.repo,
                f"skill-{i:02d}",
                f"Use when handling production workflow number {i:02d} end to end.",
            )
        gen = fast.generate_index(self.repo, cap_bytes=fast.INDEX_CAP_BYTES)
        self.assertEqual(gen["cap_bytes"], fast.INDEX_CAP_BYTES)
        self.assertLessEqual(gen["bytes"], fast.INDEX_CAP_BYTES)

        chk_fixed = fast.check_index(self.repo, cap_bytes=fast.INDEX_CAP_BYTES)
        self.assertEqual(chk_fixed["status"], "ok")
        self.assertEqual(chk_fixed["cap_bytes"], fast.INDEX_CAP_BYTES)

        chk_auto = fast.check_index(self.repo)
        self.assertEqual(chk_auto["status"], "stale")
        self.assertEqual(chk_auto["cap_bytes"], fast.INDEX_MID_CAP_BYTES)

    def test_invalid_cap_bytes_and_code_tree_cap_types_raise_value_error(self) -> None:
        make_skill(self.repo, "alpha", "Use when testing alpha.")
        rows, _ = fast._collect_rows(self.repo / ".agents" / "skills")
        fast.generate_index(self.repo)
        orig_index = (self.repo / ".agents" / "INDEX.md").read_bytes()

        for bad in (0, -5, True, False, 1.5, "10"):
            with self.assertRaises(ValueError, msg=f"build_index_md cap_bytes={bad!r}"):
                fast.build_index_md(rows, cap_bytes=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"generate_index cap_bytes={bad!r}"):
                fast.generate_index(self.repo, cap_bytes=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"check_index cap_bytes={bad!r}"):
                fast.check_index(self.repo, cap_bytes=bad)  # type: ignore[arg-type]
        self.assertEqual((self.repo / ".agents" / "INDEX.md").read_bytes(), orig_index)

        for bad in (True, False, 1.5, "10"):
            with self.assertRaises(ValueError, msg=f"code_tree_cap={bad!r}"):
                fast.scan_repo_for_init(self.repo, code_tree_cap=bad)  # type: ignore[arg-type]

    def test_empty_repo_and_missing_skills_dir_exit_zero_and_warn(self) -> None:
        r = run_fast("index", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "")
        self.assertIn("WARN", r.stderr)
        self.assertFalse((self.repo / ".agents" / "INDEX.md").exists())

        r_bad = run_fast("index", "--skills-dir", str(self.repo / "nonexistent-skills"), cwd=self.repo)
        self.assertEqual(r_bad.returncode, 0, r_bad.stderr)
        self.assertIn("WARN", r_bad.stderr)

    def test_wrong_case_skill_md_emits_warning_not_silent_skip(self) -> None:
        d = self.repo / ".agents" / "skills" / "bad-case"
        d.mkdir(parents=True)
        (d / "skill.md").write_text("---\nname: bad-case\ndescription: Use when testing.\n---\n# Body\n", encoding="utf-8")
        r = run_fast("index", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("wrong-case skill file", r.stderr)


class TestCheck(FastTestBase):
    def test_empty_repo_without_index_passes_exit_zero(self) -> None:
        r = run_fast("check", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "")
        self.assertIn("OK index n/a", r.stderr)

    def test_empty_repo_with_leftover_index_fails_phantom(self) -> None:
        (self.repo / ".agents").mkdir(parents=True)
        (self.repo / ".agents" / "INDEX.md").write_text(
            "| slug | description | lines | refs |\n|---|---|---|---|\n| ghost | Use when ghost. | 5 | 0 |\n",
            encoding="utf-8",
        )
        r = run_fast("check", cwd=self.repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("PHANTOM", r.stderr)

    def test_golden_master_passes_on_normal_and_over_cap_90_skills_and_catches_edits(self) -> None:
        for i in range(90):
            make_skill(self.repo, f"skill-long-workflow-{i:03d}", f"Use when doing task {i:03d}.")
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)

        ok90 = run_fast("check", cwd=self.repo)
        self.assertEqual(ok90.returncode, 0, ok90.stderr)
        self.assertIn("OK index consistent (90 skills", ok90.stderr)

        # 165 skills -> hits terminal over-cap rung under adaptive 4096-byte ceiling
        for i in range(90, 165):
            make_skill(self.repo, f"skill-long-workflow-{i:03d}", f"Use when doing task {i:03d}.")
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)

        ok165 = run_fast("check", cwd=self.repo)
        self.assertEqual(ok165.returncode, 0, ok165.stderr)
        self.assertIn("OK index consistent (165 skills", ok165.stderr)

        # Add one more skill -> (+K more skills) count changes -> check fails STALE
        make_skill(self.repo, "skill-long-workflow-199", "Use when doing task 199.")
        stale = run_fast("check", cwd=self.repo)
        self.assertEqual(stale.returncode, 1)
        self.assertIn("FAIL", stale.stderr)

    def test_detects_missing_stale_desc_lines_refs_and_phantom(self) -> None:
        make_skill(self.repo, "alpha", "Use when integrating alpha endpoints.")
        make_skill(self.repo, "beta", "Use when building beta workers.")
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        self.assertEqual(run_fast("check", cwd=self.repo).returncode, 0)

        # Stale description
        alpha_md = self.repo / ".agents" / "skills" / "alpha" / "SKILL.md"
        orig = alpha_md.read_text(encoding="utf-8")
        alpha_md.write_text(orig.replace("integrating alpha", "refactoring alpha"), encoding="utf-8")
        r_desc = run_fast("check", cwd=self.repo)
        self.assertEqual(r_desc.returncode, 1)
        self.assertIn("STALE: 'alpha'", r_desc.stderr)

        # Refresh, then add a reference file -> refs count changes -> STALE
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        ref_file = self.repo / ".agents" / "skills" / "alpha" / "references" / "extra.md"
        ref_file.parent.mkdir(parents=True, exist_ok=True)
        ref_file.write_text("# Extra\n", encoding="utf-8")
        r_refs = run_fast("check", cwd=self.repo)
        self.assertEqual(r_refs.returncode, 1)
        self.assertIn("STALE: 'alpha'", r_refs.stderr)

        # Refresh, then add phantom row
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        idx = self.repo / ".agents" / "INDEX.md"
        idx.write_text(idx.read_text(encoding="utf-8") + "| ghost | Use when ghost. | 5 | 0 |\n", encoding="utf-8")
        r_ph = run_fast("check", cwd=self.repo)
        self.assertEqual(r_ph.returncode, 1)
        self.assertIn("PHANTOM: index row 'ghost'", r_ph.stderr)

        # Remove index -> MISSING
        idx.unlink()
        r_miss = run_fast("check", cwd=self.repo)
        self.assertEqual(r_miss.returncode, 1)
        self.assertIn("MISSING: index file not found", r_miss.stderr)

        # Add new skill after refresh -> MISSING row
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        make_skill(self.repo, "gamma", "Use when gamma happens.")
        r_new = run_fast("check", cwd=self.repo)
        self.assertEqual(r_new.returncode, 1)
        self.assertIn("MISSING: skill 'gamma'", r_new.stderr)


class TestOutline(FastTestBase):
    def test_ignores_code_fences_shows_refs_and_both_verification_headings(self) -> None:
        make_skill(
            self.repo,
            "api-flow",
            "Use when wiring APIs.",
            refs={"contract.md": "# Contract\n"},
        )
        make_skill(
            self.repo,
            "my-repo",
            "Use when working on my-repo.",
            body=PROJECT_BASELINE_BODY.format(slug="my-repo"),
        )

        # Prefix + case-insensitive slug resolution
        r1 = run_fast("outline", "API-", cwd=self.repo)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("# api-flow - outline", r1.stdout)
        self.assertIn("- Procedure & Key Patterns", r1.stdout)
        self.assertIn("References (1): references/contract.md", r1.stdout)
        self.assertIn("## Verification", r1.stdout)
        self.assertIn("- [ ] check api-flow output exists", r1.stdout)
        # Code fence comments must NOT leak into outline
        self.assertNotIn("comment inside bash fence", r1.stdout)
        self.assertNotIn("fake heading inside fence", r1.stdout)
        self.assertNotIn("1. step one for api-flow", r1.stdout)

        # Project baseline template uses `## Commands & Verification`
        r2 = run_fast("outline", "my-repo", cwd=self.repo)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("## Commands & Verification", r2.stdout)
        self.assertIn("pytest -q", r2.stdout)

    def test_outline_all_shrink_ladder_and_multibyte_utf8_cap(self) -> None:
        # 30 skills with multi-byte UTF-8 headings/descriptions
        for i in range(30):
            body = (
                f"# skill-{i:02d}\n\n"
                f"## Panduan — Langkah {i:02d} 🚀\n"
                + "\n".join(f"### Bagian {j} — cek kontrak 日本語" for j in range(6))
                + "\n\n## Verification\n- [ ] jalankan `pytest` — verifikasi selesai\n"
            )
            make_skill(
                self.repo,
                f"skill-{i:02d}",
                f"Use when running workflow {i:02d}.",
                body=body,
                refs={"guide.md": "# Guide\n"},
            )

        r = run_fast("outline", "--all", "--json", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertLessEqual(len(data["text"].encode("utf-8")), fast.OUTLINE_ALL_CAP_BYTES)
        self.assertEqual(data["bytes"], len(data["text"].encode("utf-8")))
        self.assertIn(data["mode"], ("no-verification", "headings-only", "truncated"))

    def test_outline_errors_exit_one(self) -> None:
        self.assertEqual(run_fast("outline", "ghost", cwd=self.repo).returncode, 1)
        make_skill(self.repo, "api-alpha", "Use when alpha.")
        make_skill(self.repo, "api-beta", "Use when beta.")
        self.assertEqual(run_fast("outline", cwd=self.repo).returncode, 1)
        self.assertEqual(run_fast("outline", "ghost", cwd=self.repo).returncode, 1)
        # Ambiguous slug prefix
        amb = run_fast("outline", "api-", cwd=self.repo)
        self.assertEqual(amb.returncode, 1)
        self.assertIn("ambiguous slug prefix", amb.stderr)
        # Nonexistent --skills-dir
        bad_dir = run_fast("outline", "api-alpha", "--skills-dir", str(self.repo / "missing"), cwd=self.repo)
        self.assertEqual(bad_dir.returncode, 1)
        self.assertIn("skills directory not found", bad_dir.stderr)


class TestSection(FastTestBase):
    def setUp(self) -> None:
        super().setUp()
        make_skill(self.repo, "alpha", "Use when wiring alpha.")
        make_skill(
            self.repo,
            "my-repo",
            "Use when working on my-repo.",
            body=PROJECT_BASELINE_BODY.format(slug="my-repo"),
        )

    def test_prefix_substring_multi_batch_and_fenced_blocks_preserved(self) -> None:
        # "Procedure" resolves "Procedure & Key Patterns", keeping code block intact
        r = run_fast("section", "alpha", "Procedure,Pitfalls", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("## Procedure & Key Patterns", r.stdout)
        self.assertIn('echo "hello alpha"', r.stdout)
        self.assertIn("## fake heading inside fence", r.stdout)
        self.assertIn("2. step two for alpha", r.stdout)
        self.assertIn("## Pitfalls", r.stdout)
        self.assertIn("pitfall one for alpha", r.stdout)
        self.assertNotIn("## When to Use", r.stdout)

        # Substring lookup: "Verification" matches "Commands & Verification"
        r2 = run_fast("section", "my-repo", "verification", cwd=self.repo)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("## Commands & Verification", r2.stdout)
        self.assertIn("pytest -q", r2.stdout)

    def test_partial_match_emits_resolved_to_stdout_and_errors_to_stderr_exit_one(self) -> None:
        r = run_fast("section", "alpha", "Pitfalls,Nonexistent", cwd=self.repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("## Pitfalls", r.stdout)
        self.assertIn("pitfall one for alpha", r.stdout)
        self.assertIn("section not found: 'Nonexistent'", r.stderr)
        self.assertIn("Procedure & Key Patterns", r.stderr)

    def test_ambiguous_section_and_missing_skills_dir_exit_one(self) -> None:
        make_skill(
            self.repo,
            "dup-sec",
            "Use when testing ambiguous sections.",
            body="# dup-sec\n\n## API Auth\nA\n\n## API Errors\nB\n",
        )
        r = run_fast("section", "dup-sec", "API", cwd=self.repo)
        self.assertEqual(r.returncode, 1)
        self.assertIn("ambiguous section 'API'", r.stderr)

        r_bad = run_fast("section", "alpha", "Pitfalls", "--skills-dir", str(self.repo / "nope"), cwd=self.repo)
        self.assertEqual(r_bad.returncode, 1)
        self.assertIn("skills directory not found", r_bad.stderr)

    def test_multibyte_utf8_cap_enforced_at_line_boundary(self) -> None:
        big_lines = "\n".join(f"- baris {i:03d}: verifikasi kontrak — 日本語テスト 🚀" for i in range(400))
        make_skill(
            self.repo,
            "huge",
            "Use when testing huge UTF-8.",
            body=f"# huge\n\n## Procedure\n{big_lines}\n",
        )
        r = run_fast("section", "huge", "Procedure", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        out_bytes = r.stdout.rstrip("\n").encode("utf-8")
        self.assertLessEqual(len(out_bytes), fast.SECTION_CAP_BYTES)
        self.assertIn("... (truncated)", r.stdout)


class TestInitScan(FastTestBase):
    def _build_rich_repo(self) -> None:
        # BOM-encoded README
        (self.repo / "README.md").write_bytes(
            b"\xef\xbb\xbf# Cinema XXL\n\n## Architecture\nBooking service.\n\n## Getting Started\nRun npm dev.\n"
        )
        (self.repo / "package.json").write_text(
            json.dumps(
                {
                    "name": "cinema-xxl",
                    "version": "1.0.0",
                    "packageManager": "pnpm@9.0.0",
                    "workspaces": ["apps/*", "packages/*"],
                    "scripts": {"dev": "next dev", "test": "vitest run"},
                    "dependencies": {"next": "15.0.0", "react": "19.0.0"},
                    "devDependencies": {"typescript": "5.7.0"},
                }
            ),
            encoding="utf-8",
        )
        # Depth-2 monorepo package.json
        (self.repo / "web").mkdir()
        (self.repo / "web" / "package.json").write_text(
            json.dumps({"name": "@cinema/web", "scripts": {"build": "next build"}}),
            encoding="utf-8",
        )
        (self.repo / "pyproject.toml").write_text(
            '[project]\nname = "cinema-worker"\nrequires-python = ">=3.10"\n'
            'dependencies = [\n  "fastapi>=0.115",\n  "pydantic>=2.0",\n]\n'
            '[project.scripts]\ncinema-cli = "cinema.cli:main"\n',
            encoding="utf-8",
        )
        (self.repo / "requirements.txt").write_text(
            "# core deps\nuvicorn==0.30.0\n-r base.txt\nhttpx[http2]>=0.27\n",
            encoding="utf-8",
        )
        (self.repo / "go.mod").write_text(
            "module github.com/example/cinema\n\ngo 1.23\n\nrequire (\n"
            "\tgithub.com/go-chi/chi/v5 v5.1.0\n"
            "\tgolang.org/x/sys v0.20.0 // indirect\n)\n",
            encoding="utf-8",
        )
        (self.repo / "Cargo.toml").write_text(
            '[package]\nname = "seat-engine"\nedition = "2021"\n\n'
            '[dependencies]\nserde = "1.0"\ntokio = "1.0"\n',
            encoding="utf-8",
        )
        (self.repo / "Makefile").write_text(".PHONY: test\ntest:\n\tpytest -q\nbuild:\n\tgo build\n", encoding="utf-8")
        (self.repo / "Dockerfile").write_text("FROM node:22-alpine AS builder\nFROM nginx:1.27\n", encoding="utf-8")
        (self.repo / "docker-compose.yml").write_text(
            "services:\n  api:\n    image: node:22\n  postgres:\n    image: postgres:16\n",
            encoding="utf-8",
        )
        wf_dir = self.repo / ".github" / "workflows"
        wf_dir.mkdir(parents=True)
        (wf_dir / "ci.yml").write_text(
            "name: CI\non:\n  push:\n  pull_request:\njobs:\n  lint:\n    runs-on: ubuntu-latest\n  test:\n    runs-on: ubuntu-latest\n",
            encoding="utf-8",
        )
        (self.repo / ".env.example").write_text(
            "# example config\nDATABASE_URL=postgres://SUPER_SECRET_PLACEHOLDER_VALUE\n"
            "export API_TOKEN=DO_NOT_LEAK_ME_12345\n",
            encoding="utf-8",
        )
        docs_dir = self.repo / "docs"
        docs_dir.mkdir()
        (docs_dir / "architecture.md").write_text("# System Design\n## Booking Flow\nDetails.\n", encoding="utf-8")
        prisma_dir = self.repo / "prisma"
        prisma_dir.mkdir()
        (prisma_dir / "schema.prisma").write_text(
            "model Booking {\n  id String @id\n}\nmodel Seat {\n  id String @id\n}\n",
            encoding="utf-8",
        )
        make_skill(self.repo, "cinema-xxl", "Use when working on cinema-xxl.")
        oc_skill = self.repo / ".opencode" / "skills" / "legacy-opencode"
        oc_skill.mkdir(parents=True)
        (oc_skill / "SKILL.md").write_text("---\nname: legacy-opencode\ndescription: Legacy.\n---\n", encoding="utf-8")

    def test_multistack_digest_fixed_order_and_json_telemetry(self) -> None:
        self._build_rich_repo()
        r = run_fast("init-scan", str(self.repo), "--json", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        text = data["text"]
        self.assertLessEqual(len(text.encode("utf-8")), fast.INIT_SCAN_CAP_BYTES)
        self.assertEqual(data["bytes"], len(text.encode("utf-8")))
        self.assertEqual(data["est_tokens"], (data["bytes"] + 3) // 4)
        self.assertEqual(
            data["sections"],
            ["ROOT MAP", "OVERVIEW", "MANIFESTS", "DOCS & SPECS", "EXISTING SKILLS", "OMITTED"],
        )
        # Verify fixed section order in rendered text
        positions = [text.index(f"## {sec}") for sec in data["sections"]]
        self.assertEqual(positions, sorted(positions))

        # Verify manifest & schema extractions
        self.assertIn("cinema-xxl", text)
        self.assertIn("`.opencode/skills/`: legacy-opencode", text)
        self.assertIn("web/package.json", text)
        self.assertIn("cinema-worker", text)
        self.assertIn("httpx", text)
        self.assertIn("github.com/go-chi/chi/v5", text)
        self.assertNotIn("golang.org/x/sys", text)  # indirect skipped
        self.assertIn("seat-engine", text)
        self.assertIn("Makefile", text)
        self.assertIn("node:22-alpine", text)
        self.assertIn("services: api, postgres", text)
        self.assertIn("jobs=[lint, test]", text)
        self.assertIn("API_TOKEN, DATABASE_URL", text)
        self.assertNotIn("SUPER_SECRET_PLACEHOLDER_VALUE", text)
        self.assertNotIn("DO_NOT_LEAK_ME_12345", text)
        self.assertIn("models (2): Booking, Seat", text)

    def test_python310_toml_fallback_parses_pyproject_and_cargo(self) -> None:
        self._build_rich_repo()
        with mock.patch.object(fast, "tomllib", None):
            data = fast.scan_repo_for_init(self.repo)
        text = data["text"]
        self.assertIn("name=cinema-worker", text)
        self.assertIn("python=>=3.10", text)
        self.assertIn("fastapi, pydantic", text)
        self.assertIn("cinema-cli", text)
        self.assertIn("name=seat-engine", text)
        self.assertIn("serde, tokio", text)

    def test_python310_toml_fallback_handles_extras_and_inline_comments(self) -> None:
        toml_text = (
            "[project]\n"
            'name = "edge-app"\n'
            "dependencies = [\n"
            '  "uvicorn[standard]>=0.30",\n'
            '  "fastapi>=0.115", # TODO [fix] "fake-dep"\n'
            '  "pydantic[email]>=2.0",\n'
            "]\n"
            'optional = ["httpx[http2]>=0.27",\n'
            '  "pytest>=8.0",\n'
            "]\n"
        )
        parsed = fast._parse_toml_fallback(toml_text)
        self.assertEqual(
            parsed["project"]["dependencies"],
            ["uvicorn[standard]>=0.30", "fastapi>=0.115", "pydantic[email]>=2.0"],
        )
        self.assertEqual(
            parsed["project"]["optional"],
            ["httpx[http2]>=0.27", "pytest>=8.0"],
        )
        (self.repo / "pyproject.toml").write_text(toml_text, encoding="utf-8")
        with mock.patch.object(fast, "tomllib", None):
            text = fast.scan_repo_for_init(self.repo)["text"]
        self.assertIn("fastapi, pydantic, uvicorn", text)
        self.assertNotIn("fake-dep", text)

    def test_global_secret_denylist_blocks_all_sensitive_files_and_dirs(self) -> None:
        self._build_rich_repo()
        secret_files = {
            ".env": "SECRET_ROOT_ENV=LEAK_001\n",
            ".env.local": "SECRET_LOCAL_ENV=LEAK_002\n",
            "sub/.env.production": "SECRET_SUB_ENV=LEAK_003\n",
            ".npmrc": "//registry.npmjs.org/:_authToken=LEAK_004\n",
            ".netrc": "password LEAK_005\n",
            ".pypirc": "password = LEAK_006\n",
            ".htpasswd": "admin:LEAK_007\n",
            "tls/cert.pem": "-----BEGIN CERTIFICATE-----\nLEAK_008\n",
            "tls/server.key": "-----BEGIN PRIVATE KEY-----\nLEAK_009\n",
            "keys/id_rsa": "PRIVATE_KEY_LEAK_010\n",
            "keys/id_ed25519": "PRIVATE_KEY_LEAK_011\n",
            "secrets/token.json": '{"token": "LEAK_012"}\n',
            "docs/db_credentials.md": "# Creds\nLEAK_013\n",
        }
        for rel, content in secret_files.items():
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")

        r = run_fast("init-scan", str(self.repo), cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        for i in range(1, 14):
            self.assertNotIn(f"LEAK_{i:03d}", r.stdout)
        for forbidden_name in (".env.local", ".npmrc", ".pypirc", "server.key", "id_rsa", "db_credentials.md"):
            self.assertNotIn(forbidden_name, r.stdout)

    def test_skips_noise_dirs_binaries_escaping_symlinks_and_warns_malformed_yaml(self) -> None:
        (self.repo / "README.md").write_text("# Demo\n", encoding="utf-8")
        # Noise dir
        nm = self.repo / "node_modules" / "pkg"
        nm.mkdir(parents=True)
        (nm / "package.json").write_text('{"name": "should-not-scan"}', encoding="utf-8")
        # Binary file disguised as README-like or doc
        docs = self.repo / "docs"
        docs.mkdir()
        (docs / "binary.md").write_bytes(b"\x00\x01\x02binary-content")
        # Malformed compose & workflow -> fail-open WARN, exit 0
        (self.repo / "docker-compose.yml").write_text("not_services: [1, 2]\n", encoding="utf-8")
        wf_dir = self.repo / ".github" / "workflows"
        wf_dir.mkdir(parents=True)
        (wf_dir / "weird.yml").write_text(":::unparseable:::\n", encoding="utf-8")

        # Escaping symlink & broken symlink (POSIX / Windows-safe skip if symlink unsupported)
        with tempfile.TemporaryDirectory() as outside_tmp:
            outside_file = Path(outside_tmp) / "outside.md"
            outside_file.write_text("# OUTSIDE_SECRET_MARKER\n", encoding="utf-8")
            try:
                os.symlink(str(outside_file), str(docs / "escape.md"))
                os.symlink(str(self.repo / "does-not-exist.md"), str(docs / "broken.md"))
            except (OSError, NotImplementedError):
                pass

            r = run_fast("init-scan", str(self.repo), cwd=self.repo)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("WARN", r.stderr)
            self.assertNotIn("should-not-scan", r.stdout)
            self.assertNotIn("OUTSIDE_SECRET_MARKER", r.stdout)
            self.assertNotIn("binary.md", r.stdout)
            # Warned manifest surfaces in Next: escape hatch
            next_line = [ln for ln in r.stdout.splitlines() if ln.startswith("- Next:")][0]
            self.assertIn("docker-compose.yml", next_line)

    def test_hard_max_bytes_utf8_cap_and_missing_repo_error(self) -> None:
        self._build_rich_repo()
        (self.repo / "docs" / "id.md").write_text(
            "# Panduan Arsitektur — 🚀\n" + "\n".join(f"## Bagian {i} 日本語" for i in range(40)),
            encoding="utf-8",
        )
        r = run_fast("init-scan", str(self.repo), "--max-bytes", "900", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLessEqual(len(r.stdout.rstrip("\n").encode("utf-8")), 900)

        r_bad = run_fast("init-scan", str(self.repo / "no-such-dir"), cwd=self.repo)
        self.assertEqual(r_bad.returncode, 1)
        self.assertIn("ERROR", r_bad.stderr)

    def test_code_tree_inside_root_map_prioritizes_entry_points_and_caps_at_15(self) -> None:
        # 18 alphabetical filler files across priority + fallback dirs
        for i in range(12):
            p = self.repo / "src" / f"aaa_helper_{i:02d}.py"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x = 1\n", encoding="utf-8")
        for rel in (
            "lib/util.ts",
            "internal/store.go",
            "services/billing/handler.go",
            "api/routes.py",
            "packages/ui/button.tsx",
            "custom_backend/tasks.py",  # fallback non-priority dir
        ):
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("// code\n", encoding="utf-8")

        # 6 canonical entry points that sort alphabetically AFTER `aaa_helper_*`
        entry_points = [
            "cmd/api/main.go",
            "custom_backend/manage.py",
            "packages/ui/index.tsx",
            "services/gateway/server.ts",
            "src/app.py",
            "worker/main.py",
        ]
        for rel in entry_points:
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# entry\n", encoding="utf-8")

        # Non-code / excluded files must not consume code-tree slots
        (self.repo / "docs").mkdir(exist_ok=True)
        (self.repo / "docs" / "guide.md").write_text("# Guide\n", encoding="utf-8")
        (self.repo / "src" / "README.md").write_text("# Src\n", encoding="utf-8")
        (self.repo / "web").mkdir(exist_ok=True)
        (self.repo / "web" / "package.json").write_text('{"name":"@demo/web"}', encoding="utf-8")

        r = run_fast("init-scan", str(self.repo), "--json", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        text = data["text"]
        code_tree = data["code_tree"]

        # Canonical 6-section order untouched; code tree folded inside ROOT MAP (before OVERVIEW)
        self.assertEqual(
            data["sections"],
            ["ROOT MAP", "OVERVIEW", "MANIFESTS", "DOCS & SPECS", "EXISTING SKILLS", "OMITTED"],
        )
        root_block = text[text.index("## ROOT MAP") : text.index("## OVERVIEW")]
        self.assertIn("- Code tree (15/24 files; entry points first):", root_block)
        self.assertIn("code tree: +9 more", text)

        # Cap strictly <= 15 and all 6 entry points come strictly before any filler file
        self.assertEqual(len(code_tree), fast.INIT_SCAN_CODE_TREE_CAP)
        self.assertEqual(set(code_tree[:6]), set(entry_points))
        self.assertNotIn("web/package.json", code_tree)
        self.assertNotIn("src/README.md", code_tree)
        # Fallback dir entry point (`custom_backend/manage.py`) discovered
        self.assertIn("custom_backend/manage.py", code_tree[:6])

    def test_init_scan_code_tree_cap_override_and_validation(self) -> None:
        for i in range(18):
            p = self.repo / "src" / f"mod_{i:02d}.py"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x = 1\n", encoding="utf-8")
        for rel in (
            "cmd/api/main.go",
            "custom_backend/manage.py",
            "packages/ui/index.tsx",
            "services/gateway/server.ts",
            "src/app.py",
            "worker/main.py",
        ):
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# entry\n", encoding="utf-8")

        r_default = run_fast("init-scan", str(self.repo), "--json", cwd=self.repo)
        self.assertEqual(r_default.returncode, 0, r_default.stderr)
        self.assertEqual(len(json.loads(r_default.stdout)["code_tree"]), 15)

        r22 = run_fast("init-scan", str(self.repo), "--code-tree-cap", "22", "--json", cwd=self.repo)
        self.assertEqual(r22.returncode, 0, r22.stderr)
        d22 = json.loads(r22.stdout)
        self.assertEqual(len(d22["code_tree"]), 22)
        self.assertIn("- Code tree (22/24 files; entry points first):", d22["text"])
        self.assertIn("code tree: +2 more", d22["text"])
        self.assertLessEqual(d22["bytes"], fast.INIT_SCAN_CAP_BYTES)

        # code_tree_cap > total files -> omits /total and records no code-tree omission
        r30 = run_fast("init-scan", str(self.repo), "--code-tree-cap", "30", "--json", cwd=self.repo)
        self.assertEqual(r30.returncode, 0, r30.stderr)
        d30 = json.loads(r30.stdout)
        self.assertEqual(len(d30["code_tree"]), 24)
        self.assertIn("- Code tree (24 files; entry points first):", d30["text"])
        self.assertNotIn("code tree:", d30["text"])

        # Large --code-tree-cap with small --max-bytes and multibyte UTF-8 stays bounded in both text and JSON
        (self.repo / "docs").mkdir(exist_ok=True)
        (self.repo / "docs" / "id.md").write_text(
            "# Arsitektur — 🚀\n" + "\n".join(f"## Bagian {i} 日本語" for i in range(40)),
            encoding="utf-8",
        )
        r_capped = run_fast(
            "init-scan",
            str(self.repo),
            "--code-tree-cap",
            "50",
            "--max-bytes",
            "900",
            cwd=self.repo,
        )
        self.assertEqual(r_capped.returncode, 0, r_capped.stderr)
        self.assertLessEqual(len(r_capped.stdout.rstrip("\n").encode("utf-8")), 900)

        r_capped_json = run_fast(
            "init-scan",
            str(self.repo),
            "--code-tree-cap",
            "50",
            "--max-bytes",
            "900",
            "--json",
            cwd=self.repo,
        )
        self.assertEqual(r_capped_json.returncode, 0, r_capped_json.stderr)
        d_capped = json.loads(r_capped_json.stdout)
        self.assertLessEqual(d_capped["bytes"], 900)
        self.assertLess(len(d_capped["code_tree"]), 24)
        emitted_bytes = len("\n".join(f"  - `{p}`" for p in d_capped["code_tree"]).encode("utf-8"))
        self.assertLessEqual(emitted_bytes, 300)
        self.assertIn(f"- Code tree ({len(d_capped['code_tree'])}/24 files; entry points first):", d_capped["text"])
        self.assertGreaterEqual(d_capped["omitted_count"], 1)

        # Huge code_tree_cap on long nested monorepo paths must not starve OVERVIEW or MANIFESTS
        (self.repo / "README.md").write_text("# Demo Monorepo\n## Overview\n", encoding="utf-8")
        (self.repo / "package.json").write_text('{"name":"demo","scripts":{"test":"echo ok"}}', encoding="utf-8")
        for i in range(100):
            lp = self.repo / "services" / f"domain-billing-module-{i:03d}" / "handlers" / f"endpoint_controller_{i:03d}.py"
            lp.parent.mkdir(parents=True, exist_ok=True)
            lp.write_text("x = 1\n", encoding="utf-8")
        d_huge = fast.scan_repo_for_init(self.repo, max_bytes=8192, code_tree_cap=100000)
        self.assertLessEqual(d_huge["bytes"], 8192)
        self.assertLess(len(d_huge["code_tree"]), 100)
        self.assertIn("## OVERVIEW", d_huge["text"])
        self.assertIn("## MANIFESTS", d_huge["text"])
        self.assertIn("code tree: +", d_huge["text"])

        for bad in ("0", "-5"):
            r_bad = run_fast("init-scan", str(self.repo), "--code-tree-cap", bad, cwd=self.repo)
            self.assertEqual(r_bad.returncode, 1)
            self.assertIn("ERROR", r_bad.stderr)

        with self.assertRaises(ValueError):
            fast.scan_repo_for_init(self.repo, code_tree_cap=0)

    def test_code_tree_inherits_walk_sorted_guards_and_22_file_fixture_under_cap(self) -> None:
        # Realistic 22-file cinema-xxl layout (manifests + docs + prisma + web/worker code)
        self._build_rich_repo()
        for rel, content in (
            ("ARCHITECTURE.md", "# Architecture\n## System Boundaries\n- web & worker\n"),
            ("PRD.md", "# PRD\n## Core Goal\nSeat locking.\n"),
            ("docs/booking-flow.md", "# Booking Flow\n## Steps\n1. Hold\n"),
            ("docs/seat-locking.md", "# Seat Locking\n## Redis\nSETNX\n"),
            ("docs/payment-webhooks.md", "# Webhooks\n## Idempotency\nStripe\n"),
            ("docs/testing-guide.md", "# Testing\nRun tests.\n"),
            ("adr/001-lock-ttl.md", "# ADR 001\n300s TTL.\n"),
            ("web/app/bookings/checkout/page.tsx", "export default function Checkout() { return null; }\n"),
            ("web/components/seats/SeatPickerPanel.tsx", "export function SeatPickerPanel() { return null; }\n"),
            ("worker/main.py", "def run(): pass\n"),
            # Secrets inside code dirs must be blocked by _walk_sorted -> is_secret_path
            ("src/secret_tokens.py", "TOKEN = 'LEAK_CODE_SECRET'\n"),
            ("services/.env", "API_KEY=LEAK_SERVICES_ENV\n"),
            ("api/db_credentials.ts", "export const pw = 'LEAK_CRED';\n"),
        ):
            p = self.repo / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")

        # Internal symlink loop inside code dir + newline filename (POSIX)
        try:
            os.symlink(str(self.repo / "worker"), str(self.repo / "worker" / "loop"))
        except (OSError, NotImplementedError):
            pass
        if os.name != "nt":
            (self.repo / "worker" / "bad\ninjected.py").write_text("x = 1\n", encoding="utf-8")

        r = run_fast("init-scan", str(self.repo), "--json", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        text = data["text"]

        self.assertLessEqual(data["bytes"], fast.INIT_SCAN_CAP_BYTES)
        self.assertEqual(
            data["code_tree"],
            [
                "worker/main.py",
                "web/app/bookings/checkout/page.tsx",
                "web/components/seats/SeatPickerPanel.tsx",
            ],
        )
        # No secret, symlink loop, or newline-injected code file leaks
        for forbidden in ("secret_tokens.py", "services/.env", "db_credentials.ts", "worker/loop", "injected.py"):
            self.assertNotIn(forbidden, text)
        if os.name != "nt":
            self.assertIn("containing newline", r.stderr)
        # Clean manifests must NOT be suggested for re-read in Next:
        next_line = [ln for ln in text.splitlines() if ln.startswith("- Next:")][0]
        self.assertNotIn("package.json", next_line)
        self.assertNotIn("pyproject.toml", next_line)
        self.assertIn("worker/main.py", next_line)


class TestDeterminism(FastTestBase):
    def test_double_run_byte_identical_across_all_subcommands(self) -> None:
        make_skill(self.repo, "zeta", "Use when zeta runs.", refs={"z.md": "# Z\n"})
        make_skill(self.repo, "alpha", "Use when alpha runs.", refs={"a.md": "# A\n", "b.md": "# B\n"})
        (self.repo / "README.md").write_text("# Repo\n## Overview\nText.\n", encoding="utf-8")
        (self.repo / "package.json").write_text('{"name":"demo","scripts":{"test":"echo ok"}}', encoding="utf-8")

        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        idx1 = (self.repo / ".agents" / "INDEX.md").read_bytes()
        (self.repo / ".agents" / "INDEX.md").unlink()
        self.assertEqual(run_fast("index", cwd=self.repo).returncode, 0)
        idx2 = (self.repo / ".agents" / "INDEX.md").read_bytes()
        self.assertEqual(idx1, idx2)

        o1 = run_fast("outline", "--all", cwd=self.repo).stdout
        o2 = run_fast("outline", "--all", cwd=self.repo).stdout
        self.assertEqual(o1, o2)

        oj1 = run_fast("outline", "--all", "--json", cwd=self.repo).stdout
        oj2 = run_fast("outline", "--all", "--json", cwd=self.repo).stdout
        self.assertEqual(oj1, oj2)

        s1 = run_fast("section", "alpha", "Procedure,Pitfalls", cwd=self.repo).stdout
        s2 = run_fast("section", "alpha", "Procedure,Pitfalls", cwd=self.repo).stdout
        self.assertEqual(s1, s2)

        i1 = run_fast("init-scan", str(self.repo), cwd=self.repo).stdout
        i2 = run_fast("init-scan", str(self.repo), cwd=self.repo).stdout
        self.assertEqual(i1, i2)

        ij1 = run_fast("init-scan", str(self.repo), "--json", cwd=self.repo).stdout
        ij2 = run_fast("init-scan", str(self.repo), "--json", cwd=self.repo).stdout
        self.assertEqual(ij1, ij2)

    def test_shuffle_creation_order_determinism(self) -> None:
        def build_in_order(target: Path, seed: int) -> None:
            rng = random.Random(seed)
            ops = [
                lambda: make_skill(target, f"skill-{i:02d}", f"Use when running flow {i:02d}.", refs={"a.md": "# A\n", "b.md": "# B\n"})
                for i in range(8)
            ] + [
                lambda: (target / "README.md").write_text("# Demo\n## Overview\nBody.\n", encoding="utf-8"),
                lambda: (target / "package.json").write_text(
                    '{"name":"demo","scripts":{"z":"echo z","a":"echo a"},"dependencies":{"zod":"3","axios":"1"}}',
                    encoding="utf-8",
                ),
                lambda: (target / "pyproject.toml").write_text(
                    '[project]\nname = "demo"\ndependencies = ["pydantic>=2", "fastapi>=0.1"]\n',
                    encoding="utf-8",
                ),
                lambda: ((target / "docs").mkdir(exist_ok=True), (target / "docs" / "b.md").write_text("# B\n", encoding="utf-8")),
                lambda: ((target / "docs").mkdir(exist_ok=True), (target / "docs" / "a.md").write_text("# A\n", encoding="utf-8")),
                lambda: (
                    (target / ".github" / "workflows").mkdir(parents=True, exist_ok=True),
                    (target / ".github" / "workflows" / "ci.yml").write_text("name: CI\non: [push, pull_request]\njobs:\n  b:\n  a:\n", encoding="utf-8"),
                ),
                lambda: ((target / "src").mkdir(exist_ok=True), (target / "src" / "main.py").write_text("pass\n", encoding="utf-8")),
                lambda: ((target / "src").mkdir(exist_ok=True), (target / "src" / "zeta.py").write_text("pass\n", encoding="utf-8")),
                lambda: ((target / "src").mkdir(exist_ok=True), (target / "src" / "alpha.py").write_text("pass\n", encoding="utf-8")),
                lambda: ((target / "web" / "app").mkdir(parents=True, exist_ok=True), (target / "web" / "app" / "index.tsx").write_text("export {};\n", encoding="utf-8")),
            ]
            rng.shuffle(ops)
            for op in ops:
                op()

        with tempfile.TemporaryDirectory() as t1, tempfile.TemporaryDirectory() as t2:
            r1 = Path(t1) / "repo"
            r2 = Path(t2) / "repo"
            r1.mkdir()
            r2.mkdir()
            build_in_order(r1, seed=1)
            build_in_order(r2, seed=999)

            self.assertEqual(run_fast("index", cwd=r1).returncode, 0)
            self.assertEqual(run_fast("index", cwd=r2).returncode, 0)
            self.assertEqual((r1 / ".agents" / "INDEX.md").read_bytes(), (r2 / ".agents" / "INDEX.md").read_bytes())
            self.assertEqual(run_fast("outline", "--all", cwd=r1).stdout, run_fast("outline", "--all", cwd=r2).stdout)
            self.assertEqual(run_fast("init-scan", str(r1), cwd=r1).stdout, run_fast("init-scan", str(r2), cwd=r2).stdout)
            self.assertEqual(
                run_fast("init-scan", str(r1), "--json", cwd=r1).stdout,
                run_fast("init-scan", str(r2), "--json", cwd=r2).stdout,
            )

    def test_pythonhashseed_variance_byte_identical(self) -> None:
        make_skill(self.repo, "beta", "Use when beta runs.", refs={"x.md": "# X\n", "a.md": "# A\n"})
        make_skill(self.repo, "alpha", "Use when alpha runs.", refs={"z.md": "# Z\n"})
        (self.repo / "README.md").write_text("# Demo\n## Alpha\n## Beta\n", encoding="utf-8")
        (self.repo / "package.json").write_text(
            '{"name":"demo","scripts":{"test":"pytest","build":"tsc"},"dependencies":{"react":"19","next":"15"}}',
            encoding="utf-8",
        )
        (self.repo / ".env.example").write_text("Z_KEY=1\nA_KEY=2\nM_KEY=3\n", encoding="utf-8")
        (self.repo / "src").mkdir(exist_ok=True)
        (self.repo / "src" / "server.ts").write_text("export {};\n", encoding="utf-8")
        (self.repo / "src" / "routes.ts").write_text("export {};\n", encoding="utf-8")
        (self.repo / "backend").mkdir(exist_ok=True)
        (self.repo / "backend" / "manage.py").write_text("pass\n", encoding="utf-8")

        outputs_by_cmd: dict[str, set[str]] = {"index": set(), "outline": set(), "section": set(), "init-scan": set()}
        for seed in ("0", "1", "2", "3"):
            env = {"PYTHONHASHSEED": seed}
            r_idx = run_fast("index", "--json", cwd=self.repo, extra_env=env)
            self.assertEqual(r_idx.returncode, 0, r_idx.stderr)
            outputs_by_cmd["index"].add(r_idx.stdout)

            r_out = run_fast("outline", "--all", cwd=self.repo, extra_env=env)
            self.assertEqual(r_out.returncode, 0, r_out.stderr)
            outputs_by_cmd["outline"].add(r_out.stdout)

            r_sec = run_fast("section", "alpha", "Procedure,Pitfalls", cwd=self.repo, extra_env=env)
            self.assertEqual(r_sec.returncode, 0, r_sec.stderr)
            outputs_by_cmd["section"].add(r_sec.stdout)

            r_init = run_fast("init-scan", str(self.repo), cwd=self.repo, extra_env=env)
            self.assertEqual(r_init.returncode, 0, r_init.stderr)
            outputs_by_cmd["init-scan"].add(r_init.stdout)

        for cmd, seen in outputs_by_cmd.items():
            self.assertEqual(len(seen), 1, f"PYTHONHASHSEED variance detected in {cmd}")


class TestHardeningAndContracts(FastTestBase):
    def test_index_header_and_column_format_snapshot(self) -> None:
        make_skill(self.repo, "alpha", "Use when integrating alpha endpoints.")
        r = run_fast("index", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = (self.repo / ".agents" / "INDEX.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "# Skills Index")
        self.assertEqual(lines[1], "")
        self.assertEqual(lines[2], "Generated by project-memory `fast.py index` - do not edit by hand.")
        self.assertEqual(lines[3], "Read this file FIRST; load only the `SKILL.md` rows relevant to the task.")
        self.assertEqual(lines[4], "")
        self.assertEqual(lines[5], "| slug | description | lines | refs |")
        self.assertEqual(lines[6], "|---|---|---|---|")

    def test_zero_skills_with_phantom_index_warns_and_preserves_file(self) -> None:
        (self.repo / ".agents" / "skills").mkdir(parents=True)
        idx = self.repo / ".agents" / "INDEX.md"
        original = "| slug | description | lines | refs |\n|---|---|---|---|\n| ghost | Use when ghost. | 5 | 0 |\n"
        idx.write_text(original, encoding="utf-8")

        r_idx = run_fast("index", cwd=self.repo)
        self.assertEqual(r_idx.returncode, 0, r_idx.stderr)
        self.assertIn("leftover phantom index", r_idx.stderr)
        self.assertEqual(idx.read_text(encoding="utf-8"), original)

        r_chk = run_fast("check", cwd=self.repo)
        self.assertEqual(r_chk.returncode, 1)
        self.assertIn("PHANTOM", r_chk.stderr)

    def test_internal_symlink_loops_do_not_recurse_in_refs_or_init_scan(self) -> None:
        skill_dir = make_skill(self.repo, "alpha", "Use when alpha runs.", refs={"guide.md": "# Guide\n"})
        docs = self.repo / "docs"
        docs.mkdir()
        (docs / "arch.md").write_text("# Arch\n", encoding="utf-8")

        try:
            os.symlink(str(skill_dir / "references"), str(skill_dir / "references" / "loop"))
            os.symlink(str(docs), str(docs / "loop"))
        except (OSError, NotImplementedError):
            self.skipTest("directory symlinks unavailable on this platform")

        r_idx = run_fast("index", "--json", cwd=self.repo)
        self.assertEqual(r_idx.returncode, 0, r_idx.stderr)
        self.assertIn("skipped symlink directory", r_idx.stderr)
        data = json.loads(r_idx.stdout)
        self.assertEqual(data["skills"][0]["refs"], 1)

        r_init = run_fast("init-scan", str(self.repo), cwd=self.repo)
        self.assertEqual(r_init.returncode, 0, r_init.stderr)
        self.assertEqual(r_init.stdout.count("- `docs/arch.md`"), 1)
        self.assertNotIn("docs/loop", r_init.stdout)

    @unittest.skipIf(os.name == "nt", "Windows disallows newline characters in filenames")
    def test_newline_in_filenames_skipped_with_warning_no_injection(self) -> None:
        make_skill(self.repo, "alpha", "Use when alpha runs.", refs={"ok.md": "# Ok\n"})
        # Malicious skill dir with newline table-row injection
        bad_skill = self.repo / ".agents" / "skills" / "evil\n| injected | pwned | 1 | 0 |"
        bad_skill.mkdir(parents=True)
        (bad_skill / "SKILL.md").write_text("---\nname: evil\ndescription: Use when evil.\n---\n# Evil\n", encoding="utf-8")
        # Reference file with newline
        (self.repo / ".agents" / "skills" / "alpha" / "references" / "bad\nref.md").write_text("# Bad\n", encoding="utf-8")
        # Root file with newline heading injection
        (self.repo / "note\n## INJECTED.md").write_text("# Injected\n", encoding="utf-8")

        r_idx = run_fast("index", cwd=self.repo)
        self.assertEqual(r_idx.returncode, 0, r_idx.stderr)
        self.assertIn("containing newline", r_idx.stderr)
        idx_content = (self.repo / ".agents" / "INDEX.md").read_text(encoding="utf-8")
        self.assertNotIn("injected", idx_content)
        self.assertIn("| alpha | Use when alpha runs. |", idx_content)
        self.assertIn("| 1 |", idx_content)  # only ok.md counted, bad\nref.md skipped

        r_init = run_fast("init-scan", str(self.repo), cwd=self.repo)
        self.assertEqual(r_init.returncode, 0, r_init.stderr)
        self.assertIn("containing newline", r_init.stderr)
        self.assertNotIn("## INJECTED", r_init.stdout)

    def test_exact_byte_cap_boundaries_and_straddling_multibyte_codepoints(self) -> None:
        # Exact boundary: untouched
        exact = "a" * 50 + "\n" + "b" * 49  # exactly 100 bytes
        self.assertEqual(fast.utf8_len(exact), 100)
        self.assertEqual(fast.truncate_lines_utf8(exact, 100), exact)

        # 1 byte over: truncated cleanly at line boundary <= 100 bytes
        over = exact + "c"  # 101 bytes
        out_over = fast.truncate_lines_utf8(over, 100)
        self.assertLessEqual(fast.utf8_len(out_over), 100)
        self.assertTrue(out_over.endswith("... (truncated)"))

        # Single-line 4-byte emoji & 3-byte CJK straddling every odd byte boundary
        for sample in ("🚀" * 40, "日" * 50):
            for cap in (25, 26, 27, 28, 33, 64):
                res = fast.truncate_lines_utf8(sample, cap)
                raw = res.encode("utf-8")
                self.assertLessEqual(len(raw), cap)
                # Must decode cleanly with zero replacement characters
                decoded = raw.decode("utf-8")
                self.assertNotIn("\ufffd", decoded)

    def test_subprocess_cli_stdout_stderr_and_exit_code_contract(self) -> None:
        make_skill(self.repo, "alpha", "Use when alpha runs.")
        (self.repo / "README.md").write_text("# Demo\n## Usage\nRun tests.\n", encoding="utf-8")

        # 1. index: stdout empty, status on stderr, exit 0
        r_idx = run_fast("index", cwd=self.repo)
        self.assertEqual(r_idx.returncode, 0)
        self.assertEqual(r_idx.stdout, "")
        self.assertIn("OK index written", r_idx.stderr)

        # 2. check: stdout empty, status on stderr, exit 0; --json on stdout
        r_chk = run_fast("check", cwd=self.repo)
        self.assertEqual(r_chk.returncode, 0)
        self.assertEqual(r_chk.stdout, "")
        self.assertIn("OK index consistent", r_chk.stderr)
        r_chk_j = run_fast("check", "--json", cwd=self.repo)
        self.assertEqual(r_chk_j.returncode, 0)
        self.assertEqual(json.loads(r_chk_j.stdout)["status"], "ok")

        # 3. outline: payload-only stdout (no OK/WARN banners), valid JSON in --json
        r_out = run_fast("outline", "alpha", cwd=self.repo)
        self.assertEqual(r_out.returncode, 0)
        self.assertTrue(r_out.stdout.startswith("# alpha - outline"))
        self.assertEqual(r_out.stderr, "")
        self.assertEqual(json.loads(run_fast("outline", "alpha", "--json", cwd=self.repo).stdout)["slug"], "alpha")

        # 4. section: payload-only stdout, exit 1 on missing with error on stderr
        r_sec = run_fast("section", "alpha", "Pitfalls", cwd=self.repo)
        self.assertEqual(r_sec.returncode, 0)
        self.assertTrue(r_sec.stdout.startswith("## Pitfalls"))
        self.assertEqual(r_sec.stderr, "")
        r_sec_bad = run_fast("section", "alpha", "NoSuchSection", cwd=self.repo)
        self.assertEqual(r_sec_bad.returncode, 1)
        self.assertEqual(r_sec_bad.stdout, "")
        self.assertIn("ERROR section not found", r_sec_bad.stderr)

        # 5. init-scan: payload-only stdout, parseable JSON
        r_init = run_fast("init-scan", str(self.repo), cwd=self.repo)
        self.assertEqual(r_init.returncode, 0)
        self.assertTrue(r_init.stdout.startswith("# Init Scan:"))
        self.assertEqual(r_init.stderr, "")
        self.assertGreater(json.loads(run_fast("init-scan", str(self.repo), "--json", cwd=self.repo).stdout)["bytes"], 0)

    def test_parallel_index_concurrency_never_tears_file(self) -> None:
        for i in range(10):
            make_skill(self.repo, f"skill-{i:02d}", f"Use when running concurrent task {i:02d}.")

        procs = [
            subprocess.Popen(
                [sys.executable, str(FAST), "index"],
                cwd=str(self.repo),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(4)
        ]
        for proc in procs:
            out, err = proc.communicate(timeout=30)
            self.assertEqual(proc.returncode, 0, msg=f"out={out} err={err}")

        # Resulting file must be complete and pass golden-master check
        r_chk = run_fast("check", cwd=self.repo)
        self.assertEqual(r_chk.returncode, 0, r_chk.stderr)
        expected = fast.build_index_md(fast._collect_rows(self.repo / ".agents" / "skills")[0])["markdown"]
        self.assertEqual((self.repo / ".agents" / "INDEX.md").read_text(encoding="utf-8"), expected)

    def test_atomic_write_retries_transient_windows_sharing_error(self) -> None:
        import _drift

        target = self.repo / ".agents" / "INDEX.md"
        real_replace = os.replace
        calls = {"n": 0}

        def flaky_replace(src: str, dst: str) -> None:
            calls["n"] += 1
            if calls["n"] < 3:
                raise PermissionError(13, "Access is denied")
            real_replace(src, dst)

        with (
            mock.patch.object(_drift, "_is_windows", return_value=True),
            mock.patch.object(_drift.os, "replace", side_effect=flaky_replace),
            mock.patch.object(_drift.time, "sleep"),
        ):
            _drift._atomic_write_text(target, "ok\n")

        self.assertEqual(calls["n"], 3)
        self.assertEqual(target.read_text(encoding="utf-8"), "ok\n")

    def test_windows_cp1252_pipe_encoding_does_not_crash_on_cjk_emoji(self) -> None:
        make_skill(
            self.repo,
            "unicode-skill",
            "Use when handling unicode endpoints.",
            body=(
                "# unicode-skill\n\n"
                "## Panduan — 日本語 🚀\n"
                "1. cek kontrak — selesai\n\n"
                "## Verification\n"
                "- [ ] verifikasi UTF-8 日本語 🚀\n"
            ),
        )
        (self.repo / "README.md").write_text("# Demo — 日本語 🚀\n## Ringkasan\nOK.\n", encoding="utf-8")

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "cp1252"

        for cmd_args in (
            ("index",),
            ("check",),
            ("outline", "unicode-skill"),
            ("section", "unicode-skill", "Verification"),
            ("init-scan", str(self.repo)),
        ):
            r = subprocess.run(
                [sys.executable, str(FAST), *cmd_args],
                cwd=str(self.repo),
                env=env,
                capture_output=True,
                timeout=60,
                check=False,
            )
            self.assertEqual(r.returncode, 0, msg=f"cmd={cmd_args} stderr={r.stderr!r}")
            # Stream was reconfigured to UTF-8, so stdout decodes cleanly as UTF-8
            decoded = r.stdout.decode("utf-8")
            if cmd_args[0] in ("outline", "section", "init-scan"):
                self.assertIn("日本語", decoded)
                self.assertIn("🚀", decoded)


if __name__ == "__main__":
    unittest.main()
