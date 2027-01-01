import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_DIR = REPO_ROOT / "skills" / "project-memory"
SKILL_MD = SKILL_DIR / "SKILL.md"
SCRIPTS_DIR = SKILL_DIR / "scripts"
VALIDATOR = SCRIPTS_DIR / "validate.py"
PM_CLI = SCRIPTS_DIR / "pm.py"
INSTALLER_PY = REPO_ROOT / "install.py"
INSTALLER_SH = REPO_ROOT / "install.sh"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import _links  # noqa: E402
from _links import (  # noqa: E402
    _detect_linux_fs,
    _detect_macos_fs,
    create_dir_link,
    dir_matches_source,
    file_matches_source,
    hermes_home_dir,
    is_git_symlink_stub,
    is_link_or_junction,
    is_non_portable_fs,
    is_unc_path,
    legacy_windows_hermes_home,
    link_matches_target,
    opencode_config_dir,
    remove_link_safely,
)
import pm  # noqa: E402


def make_home_env(home: Path | None, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    if home is not None:
        env["HOME"] = str(home)
        env["USERPROFILE"] = str(home)
        env["LOCALAPPDATA"] = str(home / "AppData" / "Local")
        env.pop("HERMES_HOME", None)
        env.pop("XDG_CONFIG_HOME", None)
        env.pop("OPENCODE_CONFIG_DIR", None)
    if extra:
        env.update(extra)
    return env


def test_hermes_home(home: Path) -> Path:
    return hermes_home_dir(home, environ=make_home_env(home))


def run_validator(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(VALIDATOR), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def run_pm(
    *args: str,
    home: Path | None = None,
    pm_script: Path = PM_CLI,
    extra_env: dict[str, str] | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(pm_script), *args],
        input=stdin_text,
        capture_output=True,
        text=True,
        env=make_home_env(home, extra_env),
        check=False,
    )


def run_installer(home: Path, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(INSTALLER_PY), *args],
        capture_output=True,
        text=True,
        env=make_home_env(home, extra_env),
        check=False,
    )


class TestValidator(unittest.TestCase):
    def test_dogfood_project_memory_skill_strict(self) -> None:
        res = run_validator("--strict-hermes", str(SKILL_MD))
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        self.assertEqual(res.stderr.strip(), "")
        self.assertIn("OK", res.stdout)

    def test_valid_block_scalar_and_directory_arg(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "demo-skill"
            (skill_dir / "references").mkdir(parents=True)
            (skill_dir / "references" / "guide.md").write_text("# Guide\n", encoding="utf-8")
            (skill_dir / "SKILL.md").write_text(
                "---\n"
                "name: demo-skill\n"
                "description: >-\n"
                "  Use when working on demo-skill.\n"
                "---\n\n"
                "# Demo\n\nSee [guide](./references/guide.md).\n",
                encoding="utf-8",
            )
            res = run_validator("--strict-hermes", str(skill_dir))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertEqual(res.stderr.strip(), "")

    def test_rejects_leading_whitespace_before_frontmatter(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "bad-start"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            f.write_text("\n---\nname: bad-start\ndescription: Use when testing.\n---\nBody\n", encoding="utf-8")
            res = run_validator(str(f))
            self.assertEqual(res.returncode, 1)
            self.assertIn("byte 0", res.stderr)

    def test_rejects_name_mismatch_and_invalid_chars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "valid-dir"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            f.write_text("---\nname: Bad_Name\ndescription: Use when testing.\n---\nBody\n", encoding="utf-8")
            res = run_validator(str(f))
            self.assertEqual(res.returncode, 1)
            self.assertIn("Invalid 'name'", res.stderr)
            self.assertIn("does not match parent directory", res.stderr)

    def test_description_hermes_length_warning_and_strict_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "long-desc"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            long_desc = "Use when working on a repository with a description slightly over sixty chars."
            f.write_text(f"---\nname: long-desc\ndescription: {long_desc}\n---\nBody\n", encoding="utf-8")

            warn_res = run_validator(str(f))
            self.assertEqual(warn_res.returncode, 0)
            self.assertIn("WARN", warn_res.stderr)

            strict_res = run_validator("--strict-hermes", str(f))
            self.assertEqual(strict_res.returncode, 1)
            self.assertIn("ERROR", strict_res.stderr)

    def test_rejects_description_over_1024_chars(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "huge-desc"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            huge_desc = "Use when " + ("a" * 1020) + "."
            f.write_text(f"---\nname: huge-desc\ndescription: {huge_desc}\n---\nBody\n", encoding="utf-8")
            res = run_validator(str(f))
            self.assertEqual(res.returncode, 1)
            self.assertIn("max 1024", res.stderr)

    def test_rejects_machine_local_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "local-path"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            f.write_text(
                "---\nname: local-path\ndescription: Use when testing.\n---\n"
                "Open /home/alice/secret or C:\\Users\\alice\\file.txt\n",
                encoding="utf-8",
            )
            res = run_validator(str(f))
            self.assertEqual(res.returncode, 1)
            self.assertIn("machine-local path", res.stderr)

    def test_rejects_global_harness_skill_paths_but_allows_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "harness-paths"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            for bad_ref in (
                "`~/.config/opencode/skills/impeccable/SKILL.md`",
                "~/.claude/skills/security-audit/SKILL.md",
                "`~/.agents/skills/security-audit/SKILL.md`",
                "%LOCALAPPDATA%\\hermes\\skills\\demo\\SKILL.md",
            ):
                f.write_text(
                    "---\nname: harness-paths\ndescription: Use when testing.\n---\n"
                    f"See {bad_ref}\n",
                    encoding="utf-8",
                )
                res = run_validator(str(f))
                self.assertEqual(res.returncode, 1, msg=bad_ref)
                self.assertIn("machine-local path", res.stderr, msg=bad_ref)

            f.write_text(
                "---\nname: harness-paths\ndescription: Use when testing.\n---\n"
                "Global template: `~/.agents/skills/<topic-slug>/SKILL.md`.\n"
                "Hermes Windows dir: `%LOCALAPPDATA%\\hermes`.\n",
                encoding="utf-8",
            )
            ok = run_validator("--strict-hermes", str(f))
            self.assertEqual(ok.returncode, 0, msg=ok.stderr)
            self.assertEqual(ok.stderr.strip(), "")

    def test_rejects_broken_relative_link_and_ignores_code_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "link-check"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            f.write_text(
                "---\nname: link-check\ndescription: Use when testing.\n---\n"
                "Inline `[ignored](./does-not-exist.md)`.\n"
                "Real [broken](./references/missing.md).\n",
                encoding="utf-8",
            )
            res = run_validator(str(f))
            self.assertEqual(res.returncode, 1)
            self.assertIn("./references/missing.md", res.stderr)
            self.assertNotIn("does-not-exist.md", res.stderr)

    def test_warns_when_body_exceeds_200_lines(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "long-body"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            body = "\n".join(f"line {i}" for i in range(205))
            f.write_text(f"---\nname: long-body\ndescription: Use when testing.\n---\n{body}\n", encoding="utf-8")
            res = run_validator(str(f))
            self.assertEqual(res.returncode, 0)
            self.assertIn("WARN", res.stderr)
            self.assertIn("205 lines", res.stderr)

    def test_parses_multiline_quoted_and_inline_comments(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "yaml-edge"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            f.write_text(
                "---\n"
                "name: yaml-edge  # inline comment\n"
                'description: "Use when working on\n'
                '  yaml-edge: strict."\n'
                "---\n\n"
                "# Body\n",
                encoding="utf-8",
            )
            res = run_validator("--strict-hermes", str(f))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertEqual(res.stderr.strip(), "")

    def test_rejects_unclosed_quote_duplicate_key_and_unquoted_colon(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "bad-yaml"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            f.write_text(
                "---\n"
                "name: bad-yaml\n"
                "name: bad-yaml\n"
                "description: Use when testing: unquoted colon.\n"
                'extra: "unclosed\n'
                "---\n\n"
                "# Body\n",
                encoding="utf-8",
            )
            res = run_validator(str(f))
            self.assertEqual(res.returncode, 1)
            self.assertIn("Duplicate frontmatter key", res.stderr)
            self.assertIn("Unquoted ': '", res.stderr)
            self.assertIn("unclosed", res.stderr)

    def test_warns_on_commit_hash_without_hex_color_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "sha-check"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            f.write_text(
                "---\nname: sha-check\ndescription: Use when testing.\n---\n"
                "Brand color #14A1C5 and commit default are fine.\n"
                "Regression fixed in commit `b1a5937`.\n",
                encoding="utf-8",
            )
            res = run_validator("--strict-hermes", str(f))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("b1a5937", res.stderr)
            self.assertNotIn("14A1C5", res.stderr)
            self.assertNotIn("default", res.stderr)

    def test_accepts_in_repo_sibling_related_skill_link_and_backticked_global_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skills_root = Path(tmp) / ".agents" / "skills"
            sibling = skills_root / "domain-guide"
            main_skill = skills_root / "my-app"
            sibling.mkdir(parents=True)
            main_skill.mkdir(parents=True)
            (sibling / "SKILL.md").write_text(
                "---\nname: domain-guide\ndescription: Use when styling domain UI.\n---\n# Guide\n",
                encoding="utf-8",
            )
            f = main_skill / "SKILL.md"
            f.write_text(
                "---\nname: my-app\ndescription: Use when working on my-app.\n---\n"
                "## Related Skills\n"
                "- `legacy-global-skill` — older global skill.\n"
                "- [domain-guide](../domain-guide/SKILL.md) — UI rules.\n",
                encoding="utf-8",
            )
            res = run_validator("--strict-hermes", str(f))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertEqual(res.stderr.strip(), "")

            f.write_text(
                "---\nname: my-app\ndescription: Use when working on my-app.\n---\n"
                "## Related Skills\n"
                "- [missing](../missing-skill/SKILL.md) — broken.\n",
                encoding="utf-8",
            )
            bad = run_validator("--strict-hermes", str(f))
            self.assertEqual(bad.returncode, 1)
            self.assertIn("../missing-skill/SKILL.md", bad.stderr)

    def test_rejects_flat_markdown_skill_filename(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skills_root = Path(tmp) / ".agents" / "skills"
            skills_root.mkdir(parents=True)
            flat_file = skills_root / "api-be-fe-integration.md"
            flat_file.write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE APIs.\n---\n# Playbook\n",
                encoding="utf-8",
            )
            res = run_validator("--strict-hermes", str(flat_file))
            self.assertEqual(res.returncode, 1)
            self.assertIn("must be named 'SKILL.md'", res.stderr)

            proper_dir = skills_root / "api-be-fe-integration"
            proper_dir.mkdir()
            proper_file = proper_dir / "SKILL.md"
            proper_file.write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE APIs.\n---\n# Playbook\n",
                encoding="utf-8",
            )
            ok = run_validator("--strict-hermes", str(proper_file))
            self.assertEqual(ok.returncode, 0, msg=ok.stderr)

    def test_rejects_stripped_placeholders_without_false_positives(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "placeholder-check"
            skill_dir.mkdir()
            f = skill_dir / "SKILL.md"
            # Valid constructs must NOT trigger false positives
            f.write_text(
                "---\n"
                "name: placeholder-check\n"
                "description: Use when testing placeholders.\n"
                "author: Harsya1 (github.com/Harsya1)\n"
                "metadata:\n"
                "  hermes:\n"
                "    category: software-development\n"
                "    tags: [skills, memory]\n"
                "---\n\n"
                "Docs: https://example.com/a/b, block `//` redirects, CommonMark `` `code` ``.\n"
                "Multiple spans: `` `a` `` and `` `b` `` and ``foo`bar``.\n"
                "```ts\n// comment inside fence\nconst x = '';\n```\n",
                encoding="utf-8",
            )
            ok = run_validator("--strict-hermes", str(f))
            self.assertEqual(ok.returncode, 0, msg=ok.stderr)
            self.assertEqual(ok.stderr.strip(), "")

            # Stripped placeholders MUST fail
            f.write_text(
                "---\nname: placeholder-check\ndescription: Use when testing placeholders.\n---\n"
                "Target: .agents/skills//SKILL.md\n"
                "Run `` command.\n"
                "Banner: project-memory: Skill '' created!\n",
                encoding="utf-8",
            )
            bad = run_validator("--strict-hermes", str(f))
            self.assertEqual(bad.returncode, 1)
            self.assertIn("empty path segment '//'", bad.stderr)
            self.assertIn("empty inline backticks", bad.stderr)
            self.assertIn("empty Skill '' banner", bad.stderr)

            # Two stripped placeholders or mixed valid CommonMark + stripped placeholder on one line MUST fail
            for bad_line in (
                "Run `` or `` to deploy.\n",
                "Use `` `code` `` with `` flag.\n",
            ):
                f.write_text(
                    "---\nname: placeholder-check\ndescription: Use when testing placeholders.\n---\n" + bad_line,
                    encoding="utf-8",
                )
                bad_multi = run_validator("--strict-hermes", str(f))
                self.assertEqual(bad_multi.returncode, 1, msg=bad_line)
                self.assertIn("empty inline backticks", bad_multi.stderr, msg=bad_line)

    def test_warns_on_oversized_body_incident_log_and_references_sprawl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            skill_dir = Path(tmp) / "advisory-check"
            refs_dir = skill_dir / "references"
            refs_dir.mkdir(parents=True)
            for idx in range(61):
                (refs_dir / f"r{idx}.md").write_text("# Ref\n", encoding="utf-8")
            f = skill_dir / "SKILL.md"
            filler = ("x" * 200 + "\n") * 125  # 25,125 chars (> 24,000)
            f.write_text(
                "---\nname: advisory-check\ndescription: Use when testing advisories.\n---\n"
                "Colors #000000 and #14A1C5 are safe.\n"
                "Fixed PR #1, PR #2, issue #3, #4, and #5.\n"
                f"{filler}",
                encoding="utf-8",
            )
            res = run_validator("--strict-hermes", str(f))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("oversized-body", res.stderr)
            self.assertIn("references-sprawl", res.stderr)
            self.assertIn("incident-log-shape", res.stderr)


class TestInstaller(unittest.TestCase):
    def test_dry_run_makes_no_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".gemini" / "config").mkdir(parents=True)
            res = run_installer(home, "--dry-run")
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("[dry-run]", res.stdout)
            self.assertFalse((home / ".gemini" / "config" / "skills" / "project-memory").exists())
            self.assertFalse((home / ".agents" / "skills" / "project-memory").exists())

    def test_autodetect_install_idempotent_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            hermes_dir = test_hermes_home(home)
            (home / ".gemini" / "config").mkdir(parents=True)
            hermes_dir.mkdir(parents=True)

            first = run_installer(home)
            self.assertEqual(first.returncode, 0, msg=first.stderr)

            agy_dest = home / ".gemini" / "config" / "skills" / "project-memory"
            hermes_link = hermes_dir / "skills" / "project-memory"
            agents_link = home / ".agents" / "skills" / "project-memory"
            claude_link = home / ".claude" / "skills" / "project-memory"

            self.assertFalse(is_link_or_junction(agy_dest))
            self.assertTrue((agy_dest / "SKILL.md").is_file())
            self.assertTrue(is_link_or_junction(hermes_link))
            self.assertTrue(link_matches_target(hermes_link, SKILL_DIR))
            self.assertTrue(is_link_or_junction(agents_link))
            self.assertFalse(claude_link.exists())

            second = run_installer(home)
            self.assertEqual(second.returncode, 0, msg=second.stderr)
            self.assertIn("already installed (copy)", second.stdout)
            self.assertIn("already linked", second.stdout)

            # Foreign link in .claude must remain untouched during uninstall
            foreign = home / "other-skill"
            foreign.mkdir()
            create_dir_link(claude_link, foreign)

            uninstalled = run_installer(home, "--uninstall")
            self.assertEqual(uninstalled.returncode, 0, msg=uninstalled.stderr)
            self.assertTrue(agy_dest.is_dir())
            self.assertFalse(is_link_or_junction(hermes_link))
            self.assertFalse(is_link_or_junction(agents_link))
            self.assertTrue(is_link_or_junction(claude_link))
            self.assertTrue(link_matches_target(claude_link, foreign))

            # --force removes copied Antigravity skill while still preserving foreign link
            forced = run_installer(home, "--uninstall", "--force")
            self.assertEqual(forced.returncode, 0, msg=forced.stderr)
            self.assertFalse(agy_dest.exists())
            self.assertTrue(is_link_or_junction(claude_link))
            self.assertTrue(link_matches_target(claude_link, foreign))

    def test_copy_mode_and_safe_uninstall_requires_force(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            res = run_installer(home, "--target", "agents", "--copy")
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            dest = home / ".agents" / "skills" / "project-memory"
            self.assertTrue((dest / "SKILL.md").is_file())
            self.assertFalse(is_link_or_junction(dest))

            # Without --force, copied dir is preserved
            keep = run_installer(home, "--uninstall", "--target", "agents")
            self.assertEqual(keep.returncode, 0, msg=keep.stderr)
            self.assertTrue(dest.is_dir())
            self.assertIn("--force", keep.stdout)

            # With --force, copied project-memory dir is cleanly removed
            removed = run_installer(home, "--uninstall", "--force", "--target", "agents")
            self.assertEqual(removed.returncode, 0, msg=removed.stderr)
            self.assertFalse(dest.exists())

    @unittest.skipIf(os.name == "nt", "POSIX shell wrapper")
    def test_install_sh_wrapper_forwards_to_install_py(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            ver = subprocess.run(
                ["bash", str(INSTALLER_SH), "--version"],
                capture_output=True,
                text=True,
                env=make_home_env(home),
                check=False,
            )
            self.assertEqual(ver.returncode, 0, msg=ver.stderr)
            self.assertIn("project-memory 1.3.0", ver.stdout)

            dry = subprocess.run(
                ["bash", str(INSTALLER_SH), "--dry-run"],
                capture_output=True,
                text=True,
                env=make_home_env(home),
                check=False,
            )
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("[dry-run]", dry.stdout)

    def test_links_helper_refuses_real_dir_and_detects_unc(self) -> None:
        self.assertTrue(is_unc_path(Path(r"\\server\share\skills")))
        self.assertFalse(is_unc_path(REPO_ROOT))
        with tempfile.TemporaryDirectory() as tmp:
            real_dir = Path(tmp) / "real"
            real_dir.mkdir()
            with self.assertRaises(ValueError):
                remove_link_safely(real_dir)
            self.assertTrue(real_dir.is_dir())

    def test_opencode_target_installs_skill_and_command_and_uninstalls_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            oc_dir = root / "custom-opencode"
            env = {"OPENCODE_CONFIG_DIR": str(oc_dir)}

            first = run_installer(home, "--target", "opencode", extra_env=env)
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            skill_dest = oc_dir / "skills" / "project-memory"
            cmd_dest = oc_dir / "commands" / "project-memory.md"
            self.assertTrue(is_link_or_junction(skill_dest))
            self.assertTrue(cmd_dest.is_file())
            self.assertIn("$ARGUMENTS", cmd_dest.read_text(encoding="utf-8"))

            second = run_installer(home, "--target", "opencode", extra_env=env)
            self.assertEqual(second.returncode, 0, msg=second.stderr)
            self.assertIn("already linked", second.stdout)

            uninst = run_installer(home, "--uninstall", "--target", "opencode", extra_env=env)
            self.assertEqual(uninst.returncode, 0, msg=uninst.stderr)
            self.assertFalse(skill_dest.exists())
            self.assertFalse(cmd_dest.exists())

            # Customized command file must NOT be deleted on uninstall without --force
            cmd_dest.parent.mkdir(parents=True, exist_ok=True)
            cmd_dest.write_text("---\ndescription: Custom\n---\nMy custom command\n", encoding="utf-8")
            keep = run_installer(home, "--uninstall", "--target", "opencode", extra_env=env)
            self.assertEqual(keep.returncode, 0, msg=keep.stderr)
            self.assertTrue(cmd_dest.is_file())
            self.assertIn("customized", keep.stdout)

            forced = run_installer(home, "--uninstall", "--force", "--target", "opencode", extra_env=env)
            self.assertEqual(forced.returncode, 0, msg=forced.stderr)
            self.assertFalse(cmd_dest.exists())

    def test_refuses_to_overwrite_existing_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            existing = home / ".agents" / "skills" / "project-memory"
            existing.mkdir(parents=True)
            res = run_installer(home, "--target", "agents")
            self.assertEqual(res.returncode, 1)
            self.assertIn("refusing to overwrite", res.stderr)

    def test_copy_flag_converts_existing_link_to_copy_and_preserves_foreign_link(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            first = run_installer(home, "--target", "agents")
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            dest = home / ".agents" / "skills" / "project-memory"
            self.assertTrue(is_link_or_junction(dest))

            dry = run_installer(home, "--target", "agents", "--copy", "--dry-run")
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("convert link to copy", dry.stdout)
            self.assertTrue(is_link_or_junction(dest))

            converted = run_installer(home, "--target", "agents", "--copy")
            self.assertEqual(converted.returncode, 0, msg=converted.stderr)
            self.assertIn("replaced link", converted.stdout)
            self.assertFalse(is_link_or_junction(dest))
            self.assertTrue((dest / "SKILL.md").is_file())

            # Foreign link must still be refused even with --copy
            foreign_src = home / "foreign-skill"
            foreign_src.mkdir()
            claude_dest = home / ".claude" / "skills" / "project-memory"
            create_dir_link(claude_dest, foreign_src)
            refused = run_installer(home, "--target", "claude", "--copy")
            self.assertEqual(refused.returncode, 1)
            self.assertIn("refusing to overwrite", refused.stderr)
            self.assertTrue(link_matches_target(claude_dest, foreign_src))

    def test_opencode_copy_converts_existing_skill_and_command_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            oc_dir = root / "custom-opencode"
            env = {"OPENCODE_CONFIG_DIR": str(oc_dir)}

            first = run_installer(home, "--target", "opencode", extra_env=env)
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            skill_dest = oc_dir / "skills" / "project-memory"
            cmd_dest = oc_dir / "commands" / "project-memory.md"
            self.assertTrue(is_link_or_junction(skill_dest))

            dry = run_installer(home, "--target", "opencode", "--copy", "--dry-run", extra_env=env)
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("convert link to copy", dry.stdout)
            self.assertTrue(is_link_or_junction(skill_dest))

            converted = run_installer(home, "--target", "opencode", "--copy", extra_env=env)
            self.assertEqual(converted.returncode, 0, msg=converted.stderr)
            self.assertFalse(is_link_or_junction(skill_dest))
            self.assertTrue((skill_dest / "SKILL.md").is_file())
            self.assertFalse(cmd_dest.is_symlink())
            self.assertTrue(cmd_dest.is_file())

    def test_antigravity_default_copy_migrates_link_updates_stale_and_supports_link_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            agy_dest = home / ".gemini" / "config" / "skills" / "project-memory"
            create_dir_link(agy_dest, SKILL_DIR)
            self.assertTrue(is_link_or_junction(agy_dest))

            # Default install for antigravity previews and performs link -> copy migration
            dry = run_installer(home, "--target", "antigravity", "--dry-run")
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("convert link to copy", dry.stdout)
            self.assertTrue(is_link_or_junction(agy_dest))

            migrated = run_installer(home, "--target", "antigravity")
            self.assertEqual(migrated.returncode, 0, msg=migrated.stderr)
            self.assertIn("replaced link", migrated.stdout)
            self.assertFalse(is_link_or_junction(agy_dest))
            self.assertTrue((agy_dest / "SKILL.md").is_file())

            # Stale antigravity copy refreshes automatically on plain re-run
            stale_marker = agy_dest / "stale-extra.txt"
            stale_marker.write_text("old\n", encoding="utf-8")
            refreshed = run_installer(home, "--target", "antigravity")
            self.assertEqual(refreshed.returncode, 0, msg=refreshed.stderr)
            self.assertIn("UPDATED", refreshed.stdout)
            self.assertFalse(stale_marker.exists())

            # Explicit --link converts clean copy back to symlink/junction
            dry_link = run_installer(home, "--target", "antigravity", "--link", "--dry-run")
            self.assertEqual(dry_link.returncode, 0, msg=dry_link.stderr)
            self.assertIn("convert copy to link", dry_link.stdout)
            self.assertFalse(is_link_or_junction(agy_dest))

            linked = run_installer(home, "--target", "antigravity", "--link")
            self.assertEqual(linked.returncode, 0, msg=linked.stderr)
            self.assertIn("replaced copy", linked.stdout)
            self.assertTrue(is_link_or_junction(agy_dest))
            self.assertTrue(link_matches_target(agy_dest, SKILL_DIR))

            linked_again = run_installer(home, "--target", "antigravity", "--link")
            self.assertEqual(linked_again.returncode, 0, msg=linked_again.stderr)
            self.assertIn("already linked", linked_again.stdout)

            # Stale copy refuses --link without --force, succeeds with --link --force
            back_to_copy = run_installer(home, "--target", "antigravity")
            self.assertEqual(back_to_copy.returncode, 0, msg=back_to_copy.stderr)
            (agy_dest / "local-edit.txt").write_text("edited\n", encoding="utf-8")
            refused_link = run_installer(home, "--target", "antigravity", "--link")
            self.assertEqual(refused_link.returncode, 1)
            self.assertIn("stale copy", refused_link.stderr)
            forced_link = run_installer(home, "--target", "antigravity", "--link", "--force")
            self.assertEqual(forced_link.returncode, 0, msg=forced_link.stderr)
            self.assertTrue(is_link_or_junction(agy_dest))

            # --copy and --link are mutually exclusive
            conflict = run_installer(home, "--target", "antigravity", "--copy", "--link")
            self.assertNotEqual(conflict.returncode, 0)

    def test_opencode_xdg_config_home_detection_and_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            xdg_home = root / "xdg-cfg"
            explicit_oc = root / "explicit-oc"

            self.assertEqual(opencode_config_dir(home, environ={}), home / ".config" / "opencode")
            self.assertEqual(
                opencode_config_dir(home, environ={"XDG_CONFIG_HOME": str(xdg_home)}),
                xdg_home / "opencode",
            )
            self.assertEqual(
                opencode_config_dir(
                    home,
                    environ={"XDG_CONFIG_HOME": str(xdg_home), "OPENCODE_CONFIG_DIR": str(explicit_oc)},
                ),
                explicit_oc,
            )

            # Auto-detect installs into $XDG_CONFIG_HOME/opencode when that dir exists
            (xdg_home / "opencode").mkdir(parents=True)
            env = {"XDG_CONFIG_HOME": str(xdg_home)}
            res = run_installer(home, extra_env=env)
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertTrue((xdg_home / "opencode" / "skills" / "project-memory" / "SKILL.md").is_file())
            self.assertTrue((xdg_home / "opencode" / "commands" / "project-memory.md").is_file())

            # Doctor also resolves $XDG_CONFIG_HOME/opencode cleanly
            doc = run_pm("doctor", home=home, extra_env=env)
            self.assertEqual(doc.returncode, 0, msg=doc.stdout + doc.stderr)
            self.assertIn("[opencode] slash command installed", doc.stdout)

    def test_opencode_copy_refreshes_managed_command_but_protects_customized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            oc_dir = root / "oc-cfg"
            env = {"OPENCODE_CONFIG_DIR": str(oc_dir)}

            first = run_installer(home, "--target", "opencode", "--copy", extra_env=env)
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            cmd_dest = oc_dir / "commands" / "project-memory.md"
            self.assertTrue(cmd_dest.is_file())

            # Simulate older managed forwarder (different description only)
            older_managed = (
                "---\n"
                "description: Manage project memory skills (old list)\n"
                "---\n\n"
                "Load and strictly follow the `project-memory` skill to handle this request.\n\n"
                "Arguments: $ARGUMENTS\n\n"
                "If no arguments were provided, default to `/project-memory save`.\n"
            )
            cmd_dest.write_text(older_managed, encoding="utf-8")

            plain = run_installer(home, "--target", "opencode", extra_env=env)
            self.assertEqual(plain.returncode, 1)
            self.assertIn("stale copy", plain.stderr)

            refreshed = run_installer(home, "--target", "opencode", "--copy", extra_env=env)
            self.assertEqual(refreshed.returncode, 0, msg=refreshed.stderr)
            self.assertIn("UPDATED  [opencode:cmd]", refreshed.stdout)
            self.assertTrue(file_matches_source(cmd_dest, SKILL_DIR / "assets" / "opencode-command.md"))

            # User adds model/agent override in frontmatter -> treated as customized, protected from --copy
            customized = (
                "---\n"
                "description: Manage project memory skills\n"
                "model: anthropic/claude-sonnet-5-5\n"
                "---\n\n"
                "Load and strictly follow the `project-memory` skill to handle this request.\n\n"
                "Arguments: $ARGUMENTS\n\n"
                "If no arguments were provided, default to `/project-memory save`.\n"
            )
            cmd_dest.write_text(customized, encoding="utf-8")

            blocked = run_installer(home, "--target", "opencode", "--copy", extra_env=env)
            self.assertEqual(blocked.returncode, 1)
            self.assertIn("pass --force to overwrite", blocked.stderr)
            self.assertIn("model: anthropic/claude-sonnet-5-5", cmd_dest.read_text(encoding="utf-8"))

            forced = run_installer(home, "--target", "opencode", "--copy", "--force", extra_env=env)
            self.assertEqual(forced.returncode, 0, msg=forced.stderr)
            self.assertIn("UPDATED  [opencode:cmd]", forced.stdout)
            self.assertTrue(file_matches_source(cmd_dest, SKILL_DIR / "assets" / "opencode-command.md"))

    def test_fresh_copy_uses_atomic_staging_and_leaves_no_partial_dir_on_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dest = root / "skills" / "project-memory"

            def broken_copytree(src: Path, dst: Path, **_kwargs: object) -> None:
                Path(dst).mkdir(parents=True, exist_ok=True)
                (Path(dst) / "partial.txt").write_text("incomplete\n", encoding="utf-8")
                raise OSError("simulated mid-copy failure")

            with mock.patch.object(_links.shutil, "copytree", side_effect=broken_copytree):
                with self.assertRaises(OSError):
                    _links.sync_dir_copy(dest, SKILL_DIR)

            self.assertFalse(dest.exists())
            self.assertEqual(list(dest.parent.glob("*.pm-sync-*")), [])


class TestPmCli(unittest.TestCase):
    def test_status_on_empty_repo_suggests_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            res = run_pm("status", tmp)
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("/project-memory init", res.stdout)
            self.assertIn("AGENTS.md trigger: missing", res.stdout)

    def test_status_reports_valid_and_invalid_skills_and_stray_flat_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            ok_dir = repo / ".agents" / "skills" / "bff-api-development"
            ok_dir.mkdir(parents=True)
            (ok_dir / "SKILL.md").write_text(
                "---\nname: bff-api-development\ndescription: Use when building BFF APIs.\n---\n# BFF\n",
                encoding="utf-8",
            )
            bad_dir = repo / ".agents" / "skills" / "broken-skill"
            bad_dir.mkdir(parents=True)
            (bad_dir / "SKILL.md").write_text(
                "---\nname: wrong-name\ndescription: Missing trigger\n---\n# Broken\n",
                encoding="utf-8",
            )
            (repo / ".agents" / "skills" / "flat-mistake.md").write_text("# Stray\n", encoding="utf-8")

            res = run_pm("status", str(repo))
            self.assertEqual(res.returncode, 1)
            self.assertIn("bff-api-development: OK", res.stdout)
            self.assertIn("broken-skill: ERROR", res.stdout)
            self.assertIn("flat-mistake.md", res.stderr)

    def test_wire_dry_run_makes_no_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            s = repo / ".agents" / "skills" / "api-be-fe-integration"
            s.mkdir(parents=True)
            (s / "SKILL.md").write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE.\n---\n# API\n",
                encoding="utf-8",
            )
            res = run_pm("wire", str(repo), "--dry-run")
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("[dry-run]", res.stdout)
            self.assertFalse((repo / ".claude").exists())
            self.assertFalse((repo / "AGENTS.md").exists())

    def test_wire_links_claude_updates_agents_md_and_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            s = repo / ".agents" / "skills" / "api-be-fe-integration"
            s.mkdir(parents=True)
            (s / "SKILL.md").write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE.\n---\n# API\n",
                encoding="utf-8",
            )
            (repo / "AGENTS.md").write_text("# Repo Rules\n", encoding="utf-8")

            first = run_pm("wire", str(repo))
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            link = repo / ".claude" / "skills" / "api-be-fe-integration"
            self.assertTrue(is_link_or_junction(link))
            self.assertTrue(link_matches_target(link, s))
            if os.name != "nt":
                self.assertEqual(os.readlink(link), "../../.agents/skills/api-be-fe-integration")
            agents_txt = (repo / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn("project-memory", agents_txt)
            self.assertNotIn("2+ source files", agents_txt)
            self.assertIn("non-obvious", agents_txt)
            self.assertLessEqual(len(agents_txt.encode("utf-8")), 350)

            second = run_pm("wire", str(repo))
            self.assertEqual(second.returncode, 0, msg=second.stderr)
            self.assertIn("already linked", second.stdout)
            self.assertIn("already present", second.stdout)
            self.assertFalse((repo / "CLAUDE.md").exists())

    def test_wire_appends_agents_passthrough_to_existing_claude_md_idempotently(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            claude_md = repo / "CLAUDE.md"
            claude_md.write_text("# Claude Project Guide\n", encoding="utf-8")

            st_before = run_pm("status", str(repo))
            self.assertEqual(st_before.returncode, 0, msg=st_before.stderr)
            self.assertIn("CLAUDE.md trigger: missing (@AGENTS.md)", st_before.stdout)

            dry = run_pm("wire", str(repo), "--dry-run")
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("append '@AGENTS.md' passthrough to CLAUDE.md", dry.stdout)
            self.assertNotIn("@AGENTS.md", claude_md.read_text(encoding="utf-8"))

            first = run_pm("wire", str(repo))
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            self.assertIn("UPDATED [CLAUDE.md]", first.stdout)
            self.assertIn("@AGENTS.md", claude_md.read_text(encoding="utf-8"))

            st_after = run_pm("status", str(repo))
            self.assertEqual(st_after.returncode, 0, msg=st_after.stderr)
            self.assertIn("CLAUDE.md trigger: present", st_after.stdout)

            second = run_pm("wire", str(repo))
            self.assertEqual(second.returncode, 0, msg=second.stderr)
            self.assertIn("OK    [CLAUDE.md]", second.stdout)
            self.assertEqual(claude_md.read_text(encoding="utf-8").count("@AGENTS.md"), 1)

    def test_wire_skips_claude_md_when_project_memory_already_mentioned(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            claude_md = repo / "CLAUDE.md"
            claude_md.write_text("# Claude Guide\nRun /project-memory save.\n", encoding="utf-8")

            res = run_pm("wire", str(repo))
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("OK    [CLAUDE.md]", res.stdout)
            self.assertNotIn("@AGENTS.md", claude_md.read_text(encoding="utf-8"))

    def test_wire_refuses_to_overwrite_non_symlink_in_claude_skills(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            s = repo / ".agents" / "skills" / "api-be-fe-integration"
            s.mkdir(parents=True)
            (s / "SKILL.md").write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE.\n---\n# API\n",
                encoding="utf-8",
            )
            existing = repo / ".claude" / "skills" / "api-be-fe-integration"
            existing.mkdir(parents=True)
            res = run_pm("wire", str(repo), "--skip-agents-md")
            self.assertEqual(res.returncode, 1)
            self.assertIn("refusing to overwrite", res.stderr)

    def test_status_and_wire_detect_hermes_trust_and_require_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            hermes_dir = test_hermes_home(home)
            repo = root / "my-repo"
            hermes_dir.mkdir(parents=True)
            (repo / ".agents" / "skills" / "demo-flow").mkdir(parents=True)
            (repo / ".agents" / "skills" / "demo-flow" / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when running demo flow.\n---\n# Demo\n",
                encoding="utf-8",
            )
            cfg = hermes_dir / "config.yaml"
            cfg.write_text("skills:\n  trusted_project_dirs:\n    - /some/other/repo\n", encoding="utf-8")

            st_missing = run_pm("status", str(repo), home=home)
            self.assertEqual(st_missing.returncode, 0, msg=st_missing.stderr)
            self.assertIn("Hermes trust: missing", st_missing.stdout)

            # Default wire advises without mutating trust; --trust-hermes --dry-run previews command
            wire_adv = run_pm("wire", str(repo), "--dry-run", home=home)
            self.assertEqual(wire_adv.returncode, 0, msg=wire_adv.stderr)
            self.assertIn("hermes skills trust", wire_adv.stdout)
            self.assertIn("--trust-hermes", wire_adv.stdout)

            wire_opt = run_pm("wire", str(repo), "--dry-run", "--trust-hermes", home=home)
            self.assertEqual(wire_opt.returncode, 0, msg=wire_opt.stderr)
            self.assertIn(f"[dry-run] hermes skills trust {repo.resolve()}", wire_opt.stdout)

            # Once listed in trusted_project_dirs, status reports trusted
            cfg.write_text(
                f"skills:\n  trusted_project_dirs:\n    - {repo.resolve()}\n",
                encoding="utf-8",
            )
            st_ok = run_pm("status", str(repo), home=home)
            self.assertEqual(st_ok.returncode, 0, msg=st_ok.stderr)
            self.assertIn("Hermes trust: trusted", st_ok.stdout)

    def test_wire_opencode_command_lifecycle_and_shadow_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            repo = root / "oc-repo"
            skill_dir = repo / ".agents" / "skills" / "demo-flow"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when running demo flow.\n---\n# Demo\n",
                encoding="utf-8",
            )

            # Default wire does NOT create .opencode/commands/project-memory.md (strictly opt-in)
            default_w = run_pm("wire", str(repo), home=home)
            self.assertEqual(default_w.returncode, 0, msg=default_w.stderr)
            oc_cmd = repo / ".opencode" / "commands" / "project-memory.md"
            self.assertFalse(oc_cmd.exists())

            # --opencode --dry-run previews without writing
            dry = run_pm("wire", str(repo), "--opencode", "--dry-run", home=home)
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("[dry-run] write .opencode/commands/project-memory.md", dry.stdout)
            self.assertFalse(oc_cmd.exists())

            # --opencode writes repo-local command and second run is idempotent
            w1 = run_pm("wire", str(repo), "--opencode", home=home)
            self.assertEqual(w1.returncode, 0, msg=w1.stderr)
            self.assertIn("WIRED [opencode] wrote .opencode/commands/project-memory.md", w1.stdout)
            self.assertTrue(oc_cmd.is_file())
            self.assertIn("$ARGUMENTS", oc_cmd.read_text(encoding="utf-8"))

            w2 = run_pm("wire", str(repo), "--opencode", home=home)
            self.assertEqual(w2.returncode, 0, msg=w2.stderr)
            self.assertIn("OK    [opencode]", w2.stdout)

            st = run_pm("status", str(repo), home=home)
            self.assertEqual(st.returncode, 0, msg=st.stderr)
            self.assertIn("OpenCode command: installed", st.stdout)

            doc = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc.returncode, 0, msg=doc.stdout + doc.stderr)
            self.assertIn("[PASS] Repo OpenCode command", doc.stdout)

            # Stale managed command -> WARN in status/doctor, refreshed cleanly by wire --opencode
            oc_cmd.write_text(
                "---\ndescription: Old list\n---\n\n"
                "Load and strictly follow the `project-memory` skill to handle this request.\n\n"
                "Arguments: $ARGUMENTS\n",
                encoding="utf-8",
            )
            st_stale = run_pm("status", str(repo), home=home)
            self.assertEqual(st_stale.returncode, 0, msg=st_stale.stderr)
            self.assertIn("OpenCode command: stale", st_stale.stdout)
            self.assertIn("WARN  [opencode]", st_stale.stderr)

            doc_stale = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc_stale.returncode, 0, msg=doc_stale.stdout + doc_stale.stderr)
            self.assertIn("[WARN] Repo OpenCode command", doc_stale.stdout)

            refreshed = run_pm("wire", str(repo), "--opencode", home=home)
            self.assertEqual(refreshed.returncode, 0, msg=refreshed.stderr)
            self.assertIn("UPDATED [opencode]", refreshed.stdout)

            # Customized command is refused by wire --opencode and reported [INFO] by doctor
            oc_cmd.write_text("---\ndescription: Custom\nagent: plan\n---\nCustom body\n", encoding="utf-8")
            refused = run_pm("wire", str(repo), "--opencode", home=home)
            self.assertEqual(refused.returncode, 1)
            self.assertIn("refusing to overwrite", refused.stderr)
            doc_custom = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc_custom.returncode, 0, msg=doc_custom.stdout + doc_custom.stderr)
            self.assertIn("[INFO] Repo OpenCode command", doc_custom.stdout)

            # Separate .opencode/skills/<slug> triggers shadowing WARN in status and doctor
            shadow_dir = repo / ".opencode" / "skills" / "demo-flow"
            shadow_dir.mkdir(parents=True)
            (shadow_dir / "SKILL.md").write_text("---\nname: demo-flow\ndescription: Old.\n---\n# Old\n", encoding="utf-8")
            st_shadow = run_pm("status", str(repo), home=home)
            self.assertEqual(st_shadow.returncode, 0)
            self.assertIn("shadows .agents/skills/demo-flow", st_shadow.stderr)
            doc_shadow = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc_shadow.returncode, 0)
            self.assertIn("OpenCode shadow '.opencode/skills/demo-flow'", doc_shadow.stdout)

            # Symlinking .opencode/skills/<slug> to the canonical skill clears the shadow warning
            shutil.rmtree(shadow_dir)
            create_dir_link(shadow_dir, skill_dir)
            st_linked = run_pm("status", str(repo), home=home)
            self.assertEqual(st_linked.returncode, 0)
            self.assertNotIn("shadows .agents/skills/demo-flow", st_linked.stderr)


class TestDoctorAndUpdate(unittest.TestCase):
    def test_doctor_healthy_on_valid_repo_and_global_links(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            hermes_dir = test_hermes_home(home)
            repo = root / "my-repo"
            hermes_dir.mkdir(parents=True)
            (hermes_dir / "config.yaml").write_text(
                f"skills:\n  write_approval: true\n  trusted_project_dirs:\n    - {repo.resolve()}\n",
                encoding="utf-8",
            )
            install_res = run_installer(home, "--target", "agents,hermes")
            self.assertEqual(install_res.returncode, 0, msg=install_res.stderr)

            skill = repo / ".agents" / "skills" / "api-be-fe-integration"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE.\n---\n# API\n",
                encoding="utf-8",
            )
            wire_res = run_pm("wire", str(repo), home=home)
            self.assertEqual(wire_res.returncode, 0, msg=wire_res.stderr)

            doc = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc.returncode, 0, msg=doc.stdout + doc.stderr)
            self.assertIn("Verdict: HEALTHY", doc.stdout)
            self.assertIn("Hermes skills.write_approval is enabled", doc.stdout)
            self.assertIn("Hermes project trust enabled", doc.stdout)

    def test_doctor_unhealthy_on_dangling_global_link_and_warns_write_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            gone = root / "deleted-target"
            gone.mkdir()
            dangling = home / ".agents" / "skills" / "project-memory"
            create_dir_link(dangling, gone)
            gone.rmdir()

            # Also install into Hermes home without write_approval enabled
            hermes_dir = test_hermes_home(home)
            hermes_dir.mkdir(parents=True)
            create_dir_link(hermes_dir / "skills" / "project-memory", SKILL_DIR)

            doc = run_pm("doctor", home=home)
            self.assertEqual(doc.returncode, 1)
            self.assertIn("Verdict: UNHEALTHY", doc.stdout)
            self.assertIn("dangling link", doc.stdout)
            self.assertIn("write_approval is not enabled", doc.stdout)

    def test_update_check_dirty_refusal_and_fast_forward_with_local_bare_remote(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bare = root / "origin.git"
            work1 = root / "clone1"
            work2 = root / "clone2"

            def git(cwd: Path, *args: str) -> None:
                res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0, msg=f"git {args} failed: {res.stderr}")

            bare.mkdir()
            git(bare, "init", "--bare", "-b", "v1")
            work1.mkdir()
            git(work1, "init", "-b", "v1")
            (work1 / ".gitignore").write_text("__pycache__/\n*.pyc\n", encoding="utf-8")
            shutil.copytree(SKILL_DIR, work1 / "skills" / "project-memory", ignore=_links.COPY_IGNORE)
            skill_md_1 = work1 / "skills" / "project-memory" / "SKILL.md"
            skill_md_1.write_text(
                re.sub(r"version:\s*\S+", "version: 1.0.9", skill_md_1.read_text(encoding="utf-8"), count=1),
                encoding="utf-8",
            )
            git(work1, "add", ".")
            git(work1, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "v1.0.9")
            git(work1, "remote", "add", "origin", str(bare))
            git(work1, "push", "-u", "origin", "v1")

            # Clone 2 pushes version 1.1.0 to bare origin
            res_clone = subprocess.run(
                ["git", "clone", "-b", "v1", str(bare), str(work2)], capture_output=True, text=True, check=False
            )
            self.assertEqual(res_clone.returncode, 0, msg=res_clone.stderr)
            skill_md_2 = work2 / "skills" / "project-memory" / "SKILL.md"
            skill_md_2.write_text(
                re.sub(r"version:\s*\S+", "version: 1.1.0", skill_md_2.read_text(encoding="utf-8"), count=1),
                encoding="utf-8",
            )
            git(work2, "add", ".")
            git(work2, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "v1.1.0")
            git(work2, "push", "origin", "v1")

            pm_in_work1 = work1 / "skills" / "project-memory" / "scripts" / "pm.py"

            # --check sees 1 commit behind without mutating work1
            chk = run_pm("update", "--check", pm_script=pm_in_work1)
            self.assertEqual(chk.returncode, 0, msg=chk.stderr)
            self.assertIn("Update available: 1 commit(s) behind", chk.stdout)

            # Dirty working tree refuses update
            dirty_file = work1 / "dirty.txt"
            dirty_file.write_text("uncommitted\n", encoding="utf-8")
            refused = run_pm("update", pm_script=pm_in_work1)
            self.assertEqual(refused.returncode, 1)
            self.assertIn("uncommitted changes", refused.stderr)
            dirty_file.unlink()

            # Clean update fast-forwards and reports old -> new version
            applied = run_pm("update", pm_script=pm_in_work1)
            self.assertEqual(applied.returncode, 0, msg=applied.stderr)
            self.assertIn("v1.0.9 -> v1.1.0", applied.stdout)

            # Second update reports already up to date
            again = run_pm("update", pm_script=pm_in_work1)
            self.assertEqual(again.returncode, 0, msg=again.stderr)
            self.assertIn("Already up to date", again.stdout)

    def test_update_on_standalone_copy_prints_upgrade_instructions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copy_dir = Path(tmp) / "project-memory"
            shutil.copytree(SKILL_DIR, copy_dir)
            res = run_pm("update", pm_script=copy_dir / "scripts" / "pm.py")
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("standalone non-git copy", res.stdout)
            self.assertIn("npx skills add Harsya1/ProjectMemory", res.stdout)
            self.assertIn("python3 <repo>/install.py  (add --copy only if all targets use copy mode)", res.stdout)

    def test_doctor_checks_opencode_slash_command_present_missing_and_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            oc_dir = root / "opencode-cfg"
            oc_dir.mkdir(parents=True)
            env = {"OPENCODE_CONFIG_DIR": str(oc_dir)}

            # Missing command -> WARN
            missing = run_pm("doctor", home=home, extra_env=env)
            self.assertEqual(missing.returncode, 0, msg=missing.stdout + missing.stderr)
            self.assertIn("[opencode] slash command missing", missing.stdout)

            # Installed via install.py -> PASS
            inst = run_installer(home, "--target", "opencode", extra_env=env)
            self.assertEqual(inst.returncode, 0, msg=inst.stderr)
            ok = run_pm("doctor", home=home, extra_env=env)
            self.assertEqual(ok.returncode, 0, msg=ok.stdout + ok.stderr)
            self.assertIn("[opencode] slash command installed", ok.stdout)

            # Stale / modified copy -> WARN
            cmd_dest = oc_dir / "commands" / "project-memory.md"
            cmd_dest.unlink()
            cmd_dest.write_text("---\ndescription: Old\n---\nStale\n", encoding="utf-8")
            stale = run_pm("doctor", home=home, extra_env=env)
            self.assertEqual(stale.returncode, 0, msg=stale.stdout + stale.stderr)
            self.assertIn("differs from bundled asset", stale.stdout)

    def test_doctor_warns_on_antigravity_symlink_and_passes_on_copy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            agy_dest = home / ".gemini" / "config" / "skills" / "project-memory"
            create_dir_link(agy_dest, SKILL_DIR)

            warn_doc = run_pm("doctor", home=home)
            self.assertEqual(warn_doc.returncode, 0, msg=warn_doc.stdout + warn_doc.stderr)
            self.assertIn("Verdict: HEALTHY", warn_doc.stdout)
            self.assertIn("[WARN] [antigravity]", warn_doc.stdout)
            self.assertIn("--copy", warn_doc.stdout)

            migrated = run_installer(home, "--target", "antigravity")
            self.assertEqual(migrated.returncode, 0, msg=migrated.stderr)

            pass_doc = run_pm("doctor", home=home)
            self.assertEqual(pass_doc.returncode, 0, msg=pass_doc.stdout + pass_doc.stderr)
            self.assertIn("Verdict: HEALTHY", pass_doc.stdout)
            self.assertIn("[PASS] [antigravity] standalone copy", pass_doc.stdout)
            self.assertNotIn("[WARN] [antigravity]", pass_doc.stdout)


class TestCrossOsAndDualBoot(unittest.TestCase):
    def test_hermes_home_dir_cross_os_and_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            win_local = home / "CustomLocal"
            self.assertEqual(
                hermes_home_dir(home, platform_name="win32", environ={"LOCALAPPDATA": str(win_local)}),
                win_local / "hermes",
            )
            self.assertEqual(
                hermes_home_dir(home, platform_name="win32", environ={}),
                home / "AppData" / "Local" / "hermes",
            )
            self.assertEqual(
                hermes_home_dir(home, platform_name="linux", environ={}),
                home / ".hermes",
            )
            self.assertEqual(
                hermes_home_dir(home, platform_name="darwin", environ={}),
                home / ".hermes",
            )
            self.assertEqual(
                hermes_home_dir(home, platform_name="win32", environ={"HERMES_HOME": "~/custom-hermes"}),
                home / "custom-hermes",
            )

            # Legacy ~/.hermes detected on Windows when active home is %LOCALAPPDATA%\hermes
            (home / ".hermes").mkdir()
            self.assertEqual(
                legacy_windows_hermes_home(home, platform_name="win32", environ={"LOCALAPPDATA": str(win_local)}),
                home / ".hermes",
            )
            self.assertIsNone(legacy_windows_hermes_home(home, platform_name="linux", environ={}))

    def test_installer_hermes_home_env_and_idempotent_copy_updates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            custom_hermes = root / "portable-hermes"
            env = {"HERMES_HOME": str(custom_hermes)}

            first = run_installer(home, "--target", "hermes", "--copy", extra_env=env)
            self.assertEqual(first.returncode, 0, msg=first.stderr)
            dest = custom_hermes / "skills" / "project-memory"
            self.assertTrue((dest / "SKILL.md").is_file())
            self.assertFalse(is_link_or_junction(dest))

            # Second run with identical copy is idempotent OK
            second = run_installer(home, "--target", "hermes", extra_env=env)
            self.assertEqual(second.returncode, 0, msg=second.stderr)
            self.assertIn("already installed (copy)", second.stdout)

            # Modify copied file to make it stale
            (dest / "README-stale.txt").write_text("drift\n", encoding="utf-8")
            refused = run_installer(home, "--target", "hermes", extra_env=env)
            self.assertEqual(refused.returncode, 1)
            self.assertIn("stale copy", refused.stderr)

            # Re-running with --copy refreshes cleanly
            updated = run_installer(home, "--target", "hermes", "--copy", extra_env=env)
            self.assertEqual(updated.returncode, 0, msg=updated.stderr)
            self.assertIn("UPDATED", updated.stdout)
            self.assertFalse((dest / "README-stale.txt").exists())

    def test_hermes_trust_windows_yaml_escaping_and_missing_git_check(self) -> None:
        self.assertEqual(pm._parse_yaml_path_scalar(r'"D:\\Shared\\NewProj"'), r"D:\Shared\NewProj")
        self.assertEqual(pm._parse_yaml_path_scalar(r"'D:\Shared\NewProj'"), r"D:\Shared\NewProj")
        self.assertEqual(pm._parse_yaml_path_scalar("/mnt/shared/app  # dual-boot"), "/mnt/shared/app")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            custom_hermes = root / "hermes-home"
            repo = root / "shared-repo"
            custom_hermes.mkdir(parents=True)
            (repo / ".agents" / "skills" / "demo-flow").mkdir(parents=True)
            (repo / ".agents" / "skills" / "demo-flow" / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when running demo flow.\n---\n# Demo\n",
                encoding="utf-8",
            )
            escaped_repo = str(repo.resolve()).replace("\\", "\\\\")
            (custom_hermes / "config.yaml").write_text(
                f'skills:\n  trusted_project_dirs:\n    - "{escaped_repo}"\n',
                encoding="utf-8",
            )
            env = {"HERMES_HOME": str(custom_hermes)}

            st = run_pm("status", str(repo), home=home, extra_env=env)
            self.assertEqual(st.returncode, 0, msg=st.stderr)
            self.assertIn("Hermes trust: trusted", st.stdout)
            self.assertIn("no .git found", st.stdout)

            doc = run_pm("doctor", str(repo), home=home, extra_env=env)
            self.assertEqual(doc.returncode, 0, msg=doc.stdout + doc.stderr)
            self.assertIn("Hermes project trust enabled", doc.stdout)
            self.assertIn("No .git directory found", doc.stdout)

            # Once .git exists, the missing-.git warning disappears
            (repo / ".git").mkdir()
            doc_git = run_pm("doctor", str(repo), home=home, extra_env=env)
            self.assertEqual(doc_git.returncode, 0, msg=doc_git.stdout + doc_git.stderr)
            self.assertNotIn("No .git directory found", doc_git.stdout)

    def test_pm_wire_copy_mode_sync_stale_and_doctor_healthy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            repo = root / "shared-ntfs-repo"
            (repo / ".git").mkdir(parents=True)
            skill_dir = repo / ".agents" / "skills" / "api-be-fe-integration"
            skill_dir.mkdir(parents=True)
            skill_md = skill_dir / "SKILL.md"
            skill_md.write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE.\n---\n# v1\n",
                encoding="utf-8",
            )

            dry = run_pm("wire", str(repo), "--copy", "--dry-run", home=home)
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("[dry-run] copy (portable copy)", dry.stdout)
            self.assertFalse((repo / ".claude").exists())

            wired = run_pm("wire", str(repo), "--copy", home=home)
            self.assertEqual(wired.returncode, 0, msg=wired.stderr)
            self.assertIn("COPIED (portable copy)", wired.stdout)
            mirror = repo / ".claude" / "skills" / "api-be-fe-integration"
            self.assertTrue(mirror.is_dir())
            self.assertFalse(is_link_or_junction(mirror))

            st_ok = run_pm("status", str(repo), home=home)
            self.assertEqual(st_ok.returncode, 0, msg=st_ok.stderr)
            self.assertIn("claude-link: synced (copy)", st_ok.stdout)

            doc_ok = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc_ok.returncode, 0, msg=doc_ok.stdout + doc_ok.stderr)
            self.assertIn("Verdict: HEALTHY", doc_ok.stdout)
            self.assertIn("synced (copy)", doc_ok.stdout)

            # Edit canonical skill -> detected as stale copy, then refreshed by wire without needing --copy
            skill_md.write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE.\n---\n# v2\n",
                encoding="utf-8",
            )
            st_stale = run_pm("status", str(repo), home=home)
            self.assertEqual(st_stale.returncode, 0, msg=st_stale.stderr)
            self.assertIn("stale (copy", st_stale.stdout)

            refreshed = run_pm("wire", str(repo), home=home)
            self.assertEqual(refreshed.returncode, 0, msg=refreshed.stderr)
            self.assertIn("SYNCED [claude]", refreshed.stdout)
            self.assertIn("# v2", (mirror / "SKILL.md").read_text(encoding="utf-8"))

    def test_links_filesystem_parsers_and_auto_copy_fallback(self) -> None:
        sample_proc_mounts = (
            "/dev/nvme0n1p2 / ext4 rw,relatime 0 0\n"
            "/dev/nvme0n1p4 /mnt/Shared\\040Data fuseblk rw,nosuid 0 0\n"
            "C:\\134 /mnt/c 9p rw,aname=drvfs;path=C:\\134 0 0\n"
            "/dev/sdb1 /media/usb exfat rw 0 0\n"
        )
        self.assertEqual(_detect_linux_fs(Path("/home/user/proj"), sample_proc_mounts), "ext4")
        self.assertEqual(_detect_linux_fs(PureWindowsPath("/home/user/proj"), sample_proc_mounts), "ext4")
        self.assertEqual(_detect_linux_fs(Path("/mnt/Shared Data/proj"), sample_proc_mounts), "fuseblk")
        self.assertEqual(_detect_linux_fs(Path("/mnt/c/Users/dev"), sample_proc_mounts), "drvfs")
        self.assertEqual(_detect_linux_fs(Path("/media/usb/repo"), sample_proc_mounts), "exfat")

        sample_macos_mount = (
            "/dev/disk3s1s1 on / (apfs, sealed, local)\n"
            "/dev/disk4s1 on /Volumes/SharedDrive (exfat, local, nodev)\n"
        )
        self.assertEqual(_detect_macos_fs(Path("/Users/dev/proj"), sample_macos_mount), "apfs")
        self.assertEqual(_detect_macos_fs(PureWindowsPath("/Users/dev/proj"), sample_macos_mount), "apfs")
        self.assertEqual(_detect_macos_fs(Path("/Volumes/SharedDrive/proj"), sample_macos_mount), "exfat")

        self.assertTrue(is_non_portable_fs("ntfs3", platform_name="linux"))
        self.assertTrue(is_non_portable_fs("fuseblk", platform_name="linux"))
        self.assertTrue(is_non_portable_fs("exfat", platform_name="win32"))
        self.assertFalse(is_non_portable_fs("ext4", platform_name="linux"))
        self.assertFalse(is_non_portable_fs("ntfs", platform_name="win32"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / ".agents" / "skills" / "demo-flow"
            src.mkdir(parents=True)
            (src / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when testing fs fallback.\n---\n# Demo\n",
                encoding="utf-8",
            )
            dest = root / ".claude" / "skills" / "demo-flow"
            with mock.patch.object(_links, "detect_filesystem_type", return_value="exfat"):
                mode = create_dir_link(dest, src, link_target_str="../../.agents/skills/demo-flow")
            self.assertEqual(mode, "copy")
            self.assertTrue((dest / "SKILL.md").is_file())
            self.assertFalse(is_link_or_junction(dest))

    def test_git_symlink_stub_detection_and_wire_copy_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            skill_dir = repo / ".agents" / "skills" / "api-flow"
            skill_dir.mkdir(parents=True)
            (skill_dir / "SKILL.md").write_text(
                "---\nname: api-flow\ndescription: Use when testing git stubs.\n---\n# API\n",
                encoding="utf-8",
            )
            stub = repo / ".claude" / "skills" / "api-flow"
            stub.parent.mkdir(parents=True)
            stub.write_text("../../.agents/skills/api-flow\n", encoding="utf-8")

            self.assertTrue(is_git_symlink_stub(stub, "../../.agents/skills/api-flow"))
            state = pm.claude_link_state(repo, "api-flow", skill_dir)
            self.assertIn("git symlink stub", state)

            # Default wire refuses to overwrite without --copy
            refused = run_pm("wire", str(repo), "--skip-agents-md")
            self.assertEqual(refused.returncode, 1)
            self.assertIn("git symlink stub", refused.stderr)

            # wire --copy cleanly replaces the text stub with a real portable copy
            fixed = run_pm("wire", str(repo), "--copy", "--skip-agents-md")
            self.assertEqual(fixed.returncode, 0, msg=fixed.stderr)
            self.assertIn("replaced git stub", fixed.stdout)
            self.assertTrue(stub.is_dir())
            self.assertTrue((stub / "SKILL.md").is_file())

    def test_crlf_lf_normalized_matching_for_files_and_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            dst = root / "dst"
            src.mkdir()
            dst.mkdir()
            (src / "SKILL.md").write_bytes(b"---\nname: test\n---\nHello\nWorld\n")
            (dst / "SKILL.md").write_bytes(b"---\r\nname: test\r\n---\r\nHello\r\nWorld\r\n")
            self.assertTrue(file_matches_source(dst / "SKILL.md", src / "SKILL.md"))
            self.assertTrue(dir_matches_source(dst, src))

            # Binary files still require exact byte equality
            (src / "bin.dat").write_bytes(b"\x00\x01\r\n")
            (dst / "bin.dat").write_bytes(b"\x00\x01\n")
            self.assertFalse(file_matches_source(dst / "bin.dat", src / "bin.dat"))
            self.assertFalse(dir_matches_source(dst, src))

    def test_doctor_and_status_flag_wrong_case_skill_md(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            bad_dir = repo / ".agents" / "skills" / "case-trap"
            bad_dir.mkdir(parents=True)
            (bad_dir / "skill.md").write_text(
                "---\nname: case-trap\ndescription: Use when checking file casing.\n---\n# Trap\n",
                encoding="utf-8",
            )
            st = run_pm("status", str(repo))
            self.assertEqual(st.returncode, 1)
            self.assertIn("wrong-case skill file", st.stderr)

            doc = run_pm("doctor", str(repo))
            self.assertEqual(doc.returncode, 1)
            self.assertIn("Wrong-case skill file", doc.stdout)
            self.assertIn("Verdict: UNHEALTHY", doc.stdout)

    def test_windows_junction_prefers_winapi_and_blocks_cmd_metacharacters(self) -> None:
        import types

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_special = root / "R&D%20" / "skill-src"
            src_special.mkdir(parents=True)
            (src_special / "SKILL.md").write_text("---\nname: demo\ndescription: Use when testing.\n---\n", encoding="utf-8")
            dest_special = root / "R&D%20" / "link-dest"

            # 1) _winapi.CreateJunction is preferred with exact (src, dst) order and zero cmd.exe call
            calls: list[tuple[str, str]] = []
            fake_winapi = types.SimpleNamespace(CreateJunction=lambda s, d: calls.append((s, d)))
            with (
                mock.patch.dict(sys.modules, {"_winapi": fake_winapi}),
                mock.patch.object(_links.subprocess, "run", side_effect=AssertionError("cmd.exe must not run")),
            ):
                mode = _links._create_windows_junction(dest_special, src_special)
            self.assertEqual(mode, "junction")
            self.assertEqual(calls, [(str(src_special), str(dest_special))])

            # 2) Non-NTFS winerror=50 falls back cleanly to portable copy
            def raise_not_supported(_s: str, _d: str) -> None:
                err = OSError("not supported")
                err.winerror = 50  # type: ignore[attr-defined]
                raise err

            fake_winapi_unsup = types.SimpleNamespace(CreateJunction=raise_not_supported)
            dest_copy = root / "exfat-dest"
            with mock.patch.dict(sys.modules, {"_winapi": fake_winapi_unsup}):
                mode_copy = _links._create_windows_junction(dest_copy, src_special)
            self.assertEqual(mode_copy, "copy")
            self.assertTrue((dest_copy / "SKILL.md").is_file())

            # 3) Without _winapi: unsafe shell metacharacters are refused without invoking cmd.exe
            with (
                mock.patch.dict(sys.modules, {"_winapi": None}),
                mock.patch.object(_links.subprocess, "run", side_effect=AssertionError("cmd.exe must not run")),
            ):
                with self.assertRaises(OSError) as ctx:
                    _links._create_windows_junction(dest_special, src_special)
            self.assertIn("shell metacharacters", str(ctx.exception))

            # 4) Without _winapi: safe paths use cmd /d /c mklink /J
            safe_src = root / "safe_src"
            safe_src.mkdir()
            safe_dest = root / "safe_dest"
            ok_proc = subprocess.CompletedProcess(["cmd"], 0, stdout="", stderr="")
            with (
                mock.patch.dict(sys.modules, {"_winapi": None}),
                mock.patch.object(_links.subprocess, "run", return_value=ok_proc) as run_mock,
            ):
                mode_cmd = _links._create_windows_junction(safe_dest, safe_src)
            self.assertEqual(mode_cmd, "junction")
            self.assertEqual(
                run_mock.call_args[0][0],
                ["cmd", "/d", "/c", "mklink", "/J", str(safe_dest), str(safe_src)],
            )


class TestDriftAndHooks(unittest.TestCase):
    def _git(self, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        res = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=False)
        self.assertEqual(res.returncode, 0, msg=f"git {args} failed: {res.stderr}")
        return res

    def _init_repo(self, repo: Path) -> None:
        repo.mkdir(parents=True, exist_ok=True)
        self._git(repo, "init", "-b", "main")
        self._git(repo, "config", "user.name", "Test")
        self._git(repo, "config", "user.email", "test@example.com")
        (repo / "src").mkdir(exist_ok=True)
        (repo / "src" / "a.py").write_text("a = 1\n", encoding="utf-8")
        (repo / "src" / "b.py").write_text("b = 2\n", encoding="utf-8")
        self._git(repo, "add", ".")
        self._git(repo, "commit", "-m", "initial")

    def test_drift_live_working_tree_threshold_suppression_and_mark(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "app"
            self._init_repo(repo)

            # Clean tree -> 0 drift
            clean = run_pm("drift", str(repo), "--json")
            self.assertEqual(clean.returncode, 0, msg=clean.stderr)
            self.assertFalse(json.loads(clean.stdout)["needs_review"])

            # 1 dirty source file (< default threshold 2) -> below threshold
            (repo / "src" / "a.py").write_text("a = 10\n", encoding="utf-8")
            one = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(one["needs_review"])
            self.assertEqual(one["dirty_source_files"], ["src/a.py"])

            # 2 dirty source files -> drift detected
            (repo / "src" / "b.py").write_text("b = 20\n", encoding="utf-8")
            two = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertTrue(two["needs_review"])
            self.assertEqual(two["status"], "stale")

            # Touching .agents/skills/ suppresses nag during the same turn
            skill = repo / ".agents" / "skills" / "demo-flow"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when running demo flow.\n---\n# Demo\n",
                encoding="utf-8",
            )
            suppressed = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(suppressed["needs_review"])
            self.assertTrue(suppressed["skills_touched"])

            # Remove skill dirtiness and test --mark clearing + re-trigger on further edit
            shutil.rmtree(repo / ".agents")
            marked = run_pm("drift", str(repo), "--mark")
            self.assertEqual(marked.returncode, 0, msg=marked.stderr)
            self.assertIn("MARKED [drift]", marked.stdout)

            after_mark = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(after_mark["needs_review"])
            self.assertIn("marked reviewed", after_mark["message"])

            # Editing only 1 of the already-dirty files stays below threshold (delta = 1)
            (repo / "src" / "b.py").write_text("b = 30\n", encoding="utf-8")
            one_delta = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(one_delta["needs_review"])
            self.assertEqual(one_delta["changed_since_mark"], ["src/b.py"])

            # Editing a 2nd source file reaches threshold -> triggers again
            (repo / "src" / "a.py").write_text("a = 30\n", encoding="utf-8")
            two_delta = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertTrue(two_delta["needs_review"])
            self.assertEqual(two_delta["changed_since_mark"], ["src/a.py", "src/b.py"])

    def test_drift_ci_chicken_and_egg_regression_and_untracked_graceful(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "ci-repo"
            self._init_repo(repo)

            # Untracked / gitignored skills -> graceful exit 0 even with --fail-on-drift
            (repo / ".gitignore").write_text(".agents/\n", encoding="utf-8")
            (repo / ".agents" / "skills" / "local-only").mkdir(parents=True)
            (repo / ".agents" / "skills" / "local-only" / "SKILL.md").write_text(
                "---\nname: local-only\ndescription: Use when testing local skills.\n---\n# Local\n",
                encoding="utf-8",
            )
            untracked = run_pm("drift", str(repo), "--ci", "--fail-on-drift")
            self.assertEqual(untracked.returncode, 0, msg=untracked.stderr)
            self.assertIn("skills not tracked; CI drift n/a", untracked.stdout)

            # Tracked skills committed at HEAD -> 0 drift (no chicken-and-egg loop!)
            (repo / ".gitignore").unlink()
            self._git(repo, "add", ".agents/skills/local-only/SKILL.md")
            self._git(repo, "commit", "-m", "add project skill")
            audited = run_pm("drift", str(repo), "--ci", "--fail-on-drift")
            self.assertEqual(audited.returncode, 0, msg=audited.stdout + audited.stderr)
            self.assertIn("0 source commits", audited.stdout)

            # Add 2 source commits after skill commit -> CI drift fails with --fail-on-drift
            (repo / "src" / "a.py").write_text("a = 2\n", encoding="utf-8")
            self._git(repo, "add", "src/a.py")
            self._git(repo, "commit", "-m", "change a")
            (repo / "src" / "b.py").write_text("b = 3\n", encoding="utf-8")
            self._git(repo, "add", "src/b.py")
            self._git(repo, "commit", "-m", "change b")

            stale_ci = run_pm("drift", str(repo), "--ci", "--fail-on-drift")
            self.assertEqual(stale_ci.returncode, 1)
            self.assertIn("2 source commit(s)", stale_ci.stdout)

            # Commit a skill update -> returns cleanly to 0 drift
            (repo / ".agents" / "skills" / "local-only" / "SKILL.md").write_text(
                "---\nname: local-only\ndescription: Use when testing local skills.\n---\n# Updated\n",
                encoding="utf-8",
            )
            self._git(repo, "add", ".agents/skills/local-only/SKILL.md")
            self._git(repo, "commit", "-m", "update skill after refactor")
            clean_again = run_pm("drift", str(repo), "--ci", "--fail-on-drift")
            self.assertEqual(clean_again.returncode, 0, msg=clean_again.stdout + clean_again.stderr)
            self.assertIn("0 source commits", clean_again.stdout)

    def test_drift_state_isolated_across_git_worktrees(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main_wt = root / "main-wt"
            side_wt = root / "side-wt"
            self._init_repo(main_wt)
            self._git(main_wt, "worktree", "add", "-b", "feature", str(side_wt))
            self.assertTrue((side_wt / ".git").is_file())

            # Dirty both worktrees
            for wt in (main_wt, side_wt):
                (wt / "src" / "a.py").write_text("a = 99\n", encoding="utf-8")
                (wt / "src" / "b.py").write_text("b = 99\n", encoding="utf-8")

            # Marking main worktree clears ONLY main worktree, not side worktree
            mark_main = run_pm("drift", str(main_wt), "--mark")
            self.assertEqual(mark_main.returncode, 0, msg=mark_main.stderr)
            self.assertFalse(json.loads(run_pm("drift", str(main_wt), "--json").stdout)["needs_review"])
            self.assertTrue(json.loads(run_pm("drift", str(side_wt), "--json").stdout)["needs_review"])

            # Marking side worktree works cleanly even though .git is a worktree file
            mark_side = run_pm("drift", str(side_wt), "--mark")
            self.assertEqual(mark_side.returncode, 0, msg=mark_side.stderr)
            self.assertFalse(json.loads(run_pm("drift", str(side_wt), "--json").stdout)["needs_review"])

    def test_hook_claude_antigravity_hermes_dialects_loop_guards_and_fail_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            # 1) Claude Code: nudge -> loop guard auto-marks -> next fresh turn is clean {}
            repo_c = root / "claude-repo"
            self._init_repo(repo_c)
            (repo_c / "src" / "a.py").write_text("a = 42\n", encoding="utf-8")
            (repo_c / "src" / "b.py").write_text("b = 43\n", encoding="utf-8")

            claude_in = json.dumps({"stop_hook_active": False, "cwd": str(repo_c)})
            res_claude = run_pm("hook", stdin_text=claude_in)
            self.assertEqual(res_claude.returncode, 0, msg=res_claude.stderr)
            out_claude = json.loads(res_claude.stdout)
            self.assertEqual(out_claude.get("decision"), "block")
            self.assertIn("/project-memory save", out_claude.get("reason", ""))
            self.assertIn("already marked", out_claude.get("reason", ""))

            claude_loop = json.dumps({"stop_hook_active": True, "cwd": str(repo_c)})
            res_claude_loop = run_pm("hook", stdin_text=claude_loop)
            self.assertEqual(res_claude_loop.returncode, 0)
            self.assertEqual(json.loads(res_claude_loop.stdout), {})

            # Next fresh turn with no new edits must NOT re-nag (marked on nudge / continuation)
            res_claude_next = run_pm("hook", stdin_text=claude_in)
            self.assertEqual(res_claude_next.returncode, 0)
            self.assertEqual(json.loads(res_claude_next.stdout), {})

            # 2) Antigravity: USER_CANCELED does not mark; missing continuationActive still never loops
            repo_a = root / "agy-repo"
            self._init_repo(repo_a)
            (repo_a / "src" / "a.py").write_text("a = 50\n", encoding="utf-8")
            (repo_a / "src" / "b.py").write_text("b = 51\n", encoding="utf-8")

            agy_cancel = json.dumps(
                {"continuationActive": False, "terminationReason": "USER_CANCELED", "cwd": str(repo_a)}
            )
            self.assertEqual(json.loads(run_pm("hook", stdin_text=agy_cancel).stdout), {})

            # Payload WITHOUT continuationActive or executionNum (matches real CLI quirk)
            agy_minimal = json.dumps({"terminationReason": "NO_TOOL_CALL", "cwd": str(repo_a)})
            res_agy = run_pm("hook", stdin_text=agy_minimal)
            self.assertEqual(res_agy.returncode, 0, msg=res_agy.stderr)
            out_agy = json.loads(res_agy.stdout)
            self.assertEqual(set(out_agy.keys()), {"decision", "reason"})
            self.assertEqual(out_agy["decision"], "continue")
            self.assertIn("already marked", out_agy["reason"])

            # Repeating the exact same minimal payload MUST return {} (mark-on-nudge prevents loops)
            self.assertEqual(json.loads(run_pm("hook", stdin_text=agy_minimal).stdout), {})

            # executionNum > 0 without continuationActive also guards and auto-marks cleanly
            (repo_a / "src" / "a.py").write_text("a = 52\n", encoding="utf-8")
            (repo_a / "src" / "b.py").write_text("b = 53\n", encoding="utf-8")
            agy_exec = json.dumps({"executionNum": 1, "terminationReason": "NO_TOOL_CALL", "cwd": str(repo_a)})
            self.assertEqual(json.loads(run_pm("hook", stdin_text=agy_exec).stdout), {})
            self.assertEqual(json.loads(run_pm("hook", stdin_text=agy_minimal).stdout), {})

            # 3) Hermes pre_verify dialect -> {"action": "continue", "message": ...}
            repo_h = root / "hermes-repo"
            self._init_repo(repo_h)
            (repo_h / "src" / "a.py").write_text("a = 60\n", encoding="utf-8")
            (repo_h / "src" / "b.py").write_text("b = 61\n", encoding="utf-8")

            hermes_in = json.dumps(
                {"hook_event_name": "pre_verify", "cwd": str(repo_h), "profile": "default", "extra": {}}
            )
            res_hermes = run_pm("hook", stdin_text=hermes_in)
            self.assertEqual(res_hermes.returncode, 0, msg=res_hermes.stderr)
            out_hermes = json.loads(res_hermes.stdout)
            self.assertEqual(out_hermes.get("action"), "continue")
            self.assertIn("/project-memory save", out_hermes.get("message", ""))

            # 4) Fail-open on malformed JSON or nonexistent directory
            bad_json = run_pm("hook", stdin_text="{not-valid-json")
            self.assertEqual(bad_json.returncode, 0)
            self.assertEqual(json.loads(bad_json.stdout), {})

            missing_dir = run_pm("hook", str(root / "does-not-exist"), "--harness", "claude", stdin_text="{}")
            self.assertEqual(missing_dir.returncode, 0)
            self.assertEqual(json.loads(missing_dir.stdout), {})

    def test_drift_per_file_delta_ignores_preexisting_untracked_and_harness_rules(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            repo = root / "dirty-target"
            self._init_repo(repo)

            # Simulate real repo with pre-existing untracked docs/reports
            for idx in range(5):
                (repo / f"REPORT_{idx}.md").write_text(f"# Report {idx}\n", encoding="utf-8")

            # wire --hooks automatically seeds baseline so pre-existing files don't trigger false drift
            wired = run_pm("wire", str(repo), "--hooks", "antigravity", "--skip-claude", home=home)
            self.assertEqual(wired.returncode, 0, msg=wired.stderr)
            self.assertIn("BASELINE [drift]", wired.stdout)

            # Harness instruction files (AGENTS.md, CLAUDE.md, GEMINI.md) + 1 source file edit -> no drift
            (repo / "CLAUDE.md").write_text("# Claude rules\n", encoding="utf-8")
            (repo / "GEMINI.md").write_text("# Gemini rules\n", encoding="utf-8")
            (repo / "src" / "a.py").write_text("a = 101\n", encoding="utf-8")
            one = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(one["needs_review"])
            self.assertEqual(one["changed_since_mark"], ["src/a.py"])
            self.assertNotIn("AGENTS.md", one["dirty_source_files"])
            self.assertNotIn("CLAUDE.md", one["dirty_source_files"])
            self.assertNotIn("GEMINI.md", one["dirty_source_files"])

            # Editing a 2nd source file triggers drift cleanly
            (repo / "src" / "b.py").write_text("b = 102\n", encoding="utf-8")
            two = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertTrue(two["needs_review"])
            self.assertEqual(two["changed_since_mark"], ["src/a.py", "src/b.py"])

    def test_drift_ignores_opencode_meta_dir_live_and_ci(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "oc-drift-repo"
            self._init_repo(repo)
            skill = repo / ".agents" / "skills" / "demo-flow"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when running demo flow.\n---\n# Demo\n",
                encoding="utf-8",
            )
            self._git(repo, "add", ".agents/skills/demo-flow/SKILL.md")
            self._git(repo, "commit", "-m", "add canonical skill")

            # Editing 2 files under .opencode/ must NOT count as live source drift
            (repo / ".opencode" / "commands").mkdir(parents=True)
            (repo / ".opencode" / "skills" / "legacy").mkdir(parents=True)
            (repo / ".opencode" / "commands" / "project-memory.md").write_text("---\ndescription: cmd\n---\n", encoding="utf-8")
            (repo / ".opencode" / "skills" / "legacy" / "SKILL.md").write_text("# Legacy\n", encoding="utf-8")
            live = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(live["needs_review"])
            self.assertEqual(live["dirty_source_files"], [])

            # Committing .opencode/ changes must NOT trigger CI source drift either
            self._git(repo, "add", ".opencode")
            self._git(repo, "commit", "-m", "add opencode command and skill")
            ci = json.loads(run_pm("drift", str(repo), "--ci", "--json").stdout)
            self.assertFalse(ci["needs_review"])
            self.assertEqual(ci["source_commits"], [])

    def test_drift_live_baseline_advances_on_skill_commit_and_handles_branch_switch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "baseline-repo"
            self._init_repo(repo)
            self.assertEqual(run_pm("drift", str(repo), "--mark").returncode, 0)

            # Edit 2 source files + update skill -> hook suppresses -> commit all together
            (repo / "src" / "a.py").write_text("a = 2\n", encoding="utf-8")
            (repo / "src" / "b.py").write_text("b = 2\n", encoding="utf-8")
            skill = repo / ".agents" / "skills" / "demo-flow"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when running demo flow.\n---\n# Demo\n",
                encoding="utf-8",
            )
            hook_out = json.loads(
                run_pm("hook", stdin_text=json.dumps({"stop_hook_active": False, "cwd": str(repo)})).stdout
            )
            self.assertEqual(hook_out, {})
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-m", "feat + update skill")

            # Clean tree immediately after skill commit must NOT trigger stale drift
            after_skill = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(after_skill["needs_review"])
            self.assertEqual(after_skill["source_commits"], [])

            # 1 commit after skill -> mark -> 1 more commit stays below threshold (keeps newer mark)
            (repo / "src" / "a.py").write_text("a = 3\n", encoding="utf-8")
            self._git(repo, "add", "src/a.py")
            self._git(repo, "commit", "-m", "commit c")
            self.assertEqual(run_pm("drift", str(repo), "--mark").returncode, 0)

            (repo / "src" / "b.py").write_text("b = 3\n", encoding="utf-8")
            self._git(repo, "add", "src/b.py")
            self._git(repo, "commit", "-m", "commit d")
            after_one = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(after_one["needs_review"])
            self.assertEqual(len(after_one["source_commits"]), 1)

            # Switching to a diverged branch where marked_head is not an ancestor avoids cross-branch drift
            self._git(repo, "checkout", "-b", "feature-branch", "HEAD~2")
            (repo / "src" / "a.py").write_text("a = 99\n", encoding="utf-8")
            self._git(repo, "add", "src/a.py")
            self._git(repo, "commit", "-m", "single feature commit")
            diverged = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertFalse(diverged["needs_review"])
            self.assertEqual(len(diverged["source_commits"]), 1)

    def test_drift_handles_non_ascii_and_arrow_filenames_live_and_ci(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "utf8-drift-repo"
            self._init_repo(repo)
            (repo / "src" / "caf\u00e9.py").write_text("x = 1\n", encoding="utf-8")
            (repo / "src" / "old name.py").write_text("y = 1\n", encoding="utf-8")
            skill = repo / ".agents" / "skills" / "demo-flow"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when running demo flow.\n---\n# Demo\n",
                encoding="utf-8",
            )
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-m", "add utf8 files and skill")

            # Modify UTF-8 file, rename to filename containing ' -> ', and add untracked CJK file
            (repo / "src" / "caf\u00e9.py").write_text("x = 2\n", encoding="utf-8")
            # Windows forbids '>' in filenames, so the arrow variant is POSIX-only
            renamed = "src/new name.py" if os.name == "nt" else "src/new -> name.py"
            self._git(repo, "mv", "src/old name.py", renamed)
            (repo / "src" / "\u65e5\u672c\u8a9e.py").write_text("z = 3\n", encoding="utf-8")

            live = json.loads(run_pm("drift", str(repo), "--json").stdout)
            self.assertTrue(live["needs_review"])
            self.assertEqual(
                live["dirty_source_files"],
                ["src/caf\u00e9.py", renamed, "src/\u65e5\u672c\u8a9e.py"],
            )

            # Mark reviewed, then edit UTF-8 file again -> content hash delta MUST detect it
            self.assertEqual(run_pm("drift", str(repo), "--mark").returncode, 0)
            (repo / "src" / "caf\u00e9.py").write_text("x = 999\n", encoding="utf-8")
            after_edit = json.loads(run_pm("drift", str(repo), "--threshold", "1", "--json").stdout)
            self.assertTrue(after_edit["needs_review"])
            self.assertEqual(after_edit["changed_since_mark"], ["src/caf\u00e9.py"])

            # Commit UTF-8 / arrow changes and verify CI mode parses -z diff cleanly
            self._git(repo, "add", ".")
            self._git(repo, "commit", "-m", "update utf8 and arrow files")
            ci = json.loads(run_pm("drift", str(repo), "--ci", "--json").stdout)
            self.assertTrue(ci["needs_review"])
            self.assertEqual(
                ci["changed_source_files"],
                ["src/caf\u00e9.py", renamed, "src/\u65e5\u672c\u8a9e.py"],
            )

    def test_wire_hooks_non_destructive_merge_idempotent_dry_run_and_refuses_corrupt_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            repo = root / "target-repo"
            repo.mkdir(parents=True)
            # Pre-populate existing foreign hook configs
            agy_hooks = repo / ".agents" / "hooks.json"
            agy_hooks.parent.mkdir(parents=True)
            agy_original = {"lint-checker": {"PostToolUse": [{"matcher": "run_command", "hooks": []}]}}
            agy_hooks.write_text(json.dumps(agy_original, indent=2) + "\n", encoding="utf-8")

            claude_settings = repo / ".claude" / "settings.json"
            claude_settings.parent.mkdir(parents=True)
            claude_original = {
                "permissions": {"allow": ["Bash(npm test)"]},
                "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo user-stop"}]}]},
            }
            claude_settings.write_text(json.dumps(claude_original, indent=2) + "\n", encoding="utf-8")

            # --dry-run previews without modifying files
            dry = run_pm("wire", str(repo), "--hooks", "--dry-run", "--skip-claude", home=home)
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("[dry-run] [hooks:antigravity]", dry.stdout)
            self.assertEqual(json.loads(agy_hooks.read_text(encoding="utf-8")), agy_original)

            # Real merge preserves foreign keys in BOTH files
            wired = run_pm("wire", str(repo), "--hooks", "antigravity,claude", "--skip-agents-md", home=home)
            self.assertEqual(wired.returncode, 0, msg=wired.stderr)
            self.assertIn("WIRED [hooks:antigravity]", wired.stdout)
            self.assertIn("WIRED [hooks:claude]", wired.stdout)

            agy_after = json.loads(agy_hooks.read_text(encoding="utf-8"))
            self.assertIn("lint-checker", agy_after)
            self.assertIn("project-memory-drift", agy_after)

            claude_after = json.loads(claude_settings.read_text(encoding="utf-8"))
            self.assertEqual(claude_after["permissions"], claude_original["permissions"])
            self.assertEqual(len(claude_after["hooks"]["Stop"]), 2)

            # Re-run is idempotent (no duplicate hooks)
            again = run_pm("wire", str(repo), "--hooks", "antigravity,claude", "--skip-agents-md", home=home)
            self.assertEqual(again.returncode, 0, msg=again.stderr)
            self.assertIn("already wired", again.stdout)
            self.assertEqual(len(json.loads(claude_settings.read_text(encoding="utf-8"))["hooks"]["Stop"]), 2)

            # Corrupt JSON is strictly refused without overwriting bytes
            broken_raw = "{corrupt json\n"
            claude_settings.write_text(broken_raw, encoding="utf-8")
            refused = run_pm("wire", str(repo), "--hooks", "claude", "--skip-agents-md", home=home)
            self.assertEqual(refused.returncode, 1)
            self.assertIn("unparseable JSON", refused.stderr)
            self.assertEqual(claude_settings.read_text(encoding="utf-8"), broken_raw)


class TestFastIntegration(unittest.TestCase):
    def test_wire_status_doctor_index_lifecycle_skip_and_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            repo = root / "app-repo"
            skill_dir = repo / ".agents" / "skills" / "api-be-fe-integration"
            skill_dir.mkdir(parents=True)
            skill_md = skill_dir / "SKILL.md"
            skill_md.write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring FE to BE.\n---\n# API\n",
                encoding="utf-8",
            )

            # Before wire: status and doctor warn missing index (advisory, still exit 0 / HEALTHY)
            st_miss = run_pm("status", str(repo), home=home)
            self.assertEqual(st_miss.returncode, 0, msg=st_miss.stderr)
            self.assertIn("Skills index: missing", st_miss.stdout)
            self.assertIn("WARN  [index]", st_miss.stderr)

            doc_miss = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc_miss.returncode, 0, msg=doc_miss.stdout + doc_miss.stderr)
            self.assertIn("Skills index missing at .agents/INDEX.md", doc_miss.stdout)

            # --dry-run previews without creating INDEX.md
            dry = run_pm("wire", str(repo), "--dry-run", home=home)
            self.assertEqual(dry.returncode, 0, msg=dry.stderr)
            self.assertIn("[dry-run] write .agents/INDEX.md", dry.stdout)
            self.assertFalse((repo / ".agents" / "INDEX.md").exists())

            # --skip-index skips writing INDEX.md
            skipped = run_pm("wire", str(repo), "--skip-index", home=home)
            self.assertEqual(skipped.returncode, 0, msg=skipped.stderr)
            self.assertFalse((repo / ".agents" / "INDEX.md").exists())
            agents_txt = (repo / "AGENTS.md").read_text(encoding="utf-8")
            self.assertIn(".agents/INDEX.md", agents_txt)
            self.assertIn("/project-memory save", agents_txt)

            # Default wire writes INDEX.md and second run is idempotent
            w1 = run_pm("wire", str(repo), home=home)
            self.assertEqual(w1.returncode, 0, msg=w1.stderr)
            self.assertIn("INDEX [index] wrote .agents/INDEX.md", w1.stdout)
            self.assertTrue((repo / ".agents" / "INDEX.md").is_file())

            w2 = run_pm("wire", str(repo), home=home)
            self.assertEqual(w2.returncode, 0, msg=w2.stderr)
            self.assertIn("OK    [index] .agents/INDEX.md up to date", w2.stdout)

            # status and doctor now report ok / [PASS]
            st_ok = run_pm("status", str(repo), home=home)
            self.assertEqual(st_ok.returncode, 0, msg=st_ok.stderr)
            self.assertIn("Skills index: ok", st_ok.stdout)

            doc_ok = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc_ok.returncode, 0, msg=doc_ok.stdout + doc_ok.stderr)
            self.assertIn("[PASS] Skills index (.agents/INDEX.md) consistent", doc_ok.stdout)

            # Edit skill -> status & doctor flag stale (advisory WARN, still exit 0)
            skill_md.write_text(
                "---\nname: api-be-fe-integration\ndescription: Use when wiring API v2.\n---\n# API\n",
                encoding="utf-8",
            )
            st_stale = run_pm("status", str(repo), home=home)
            self.assertEqual(st_stale.returncode, 0, msg=st_stale.stderr)
            self.assertIn("Skills index: stale", st_stale.stdout)
            self.assertIn("WARN  [index]", st_stale.stderr)

            doc_stale = run_pm("doctor", str(repo), home=home)
            self.assertEqual(doc_stale.returncode, 0, msg=doc_stale.stdout + doc_stale.stderr)
            self.assertIn("[WARN] Skills index (.agents/INDEX.md) stale", doc_stale.stdout)

            # Forced Windows cp1252 pipe encoding must not crash on em-dash / Unicode output
            cp_env = make_home_env(home, {"PYTHONIOENCODING": "cp1252"})
            r_st_cp = subprocess.run(
                [sys.executable, str(PM_CLI), "status", str(repo)],
                capture_output=True,
                env=cp_env,
                check=False,
            )
            self.assertEqual(r_st_cp.returncode, 0, msg=r_st_cp.stderr)
            r_doc_cp = subprocess.run(
                [sys.executable, str(PM_CLI), "doctor", str(repo)],
                capture_output=True,
                env=cp_env,
                check=False,
            )
            self.assertEqual(r_doc_cp.returncode, 0, msg=r_doc_cp.stderr)
            self.assertIn("Verdict: HEALTHY", r_doc_cp.stdout.decode("utf-8"))

    def test_wire_best_effort_exception_and_missing_fast_module_degrade_cleanly(self) -> None:
        import io
        from contextlib import redirect_stderr, redirect_stdout

        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            s = repo / ".agents" / "skills" / "demo-flow"
            s.mkdir(parents=True)
            (s / "SKILL.md").write_text(
                "---\nname: demo-flow\ndescription: Use when running demo flow.\n---\n# Demo\n",
                encoding="utf-8",
            )

            # Unexpected error in fast_generate_index -> WARN on stderr, wire still exits 0
            out_buf, err_buf = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(pm, "fast_generate_index", side_effect=RuntimeError("unexpected parser bug")),
                redirect_stdout(out_buf),
                redirect_stderr(err_buf),
            ):
                rc = pm.cmd_wire(
                    repo,
                    dry_run=False,
                    skip_claude=True,
                    skip_agents_md=False,
                    trust_hermes=False,
                )
            self.assertEqual(rc, 0)
            self.assertIn("WARN  [index] failed to refresh .agents/INDEX.md", err_buf.getvalue())
            self.assertTrue((repo / "AGENTS.md").is_file())

            # Defensive import missing (fast_check_index=None) -> status & doctor warn without crashing
            out_s, err_s = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(pm, "fast_check_index", None),
                redirect_stdout(out_s),
                redirect_stderr(err_s),
            ):
                rc_st = pm.cmd_status(repo)
            self.assertEqual(rc_st, 0)
            self.assertIn("fast.py unavailable", out_s.getvalue())
            self.assertIn("WARN  [index]", err_s.getvalue())

            out_d, err_d = io.StringIO(), io.StringIO()
            with (
                mock.patch.object(pm, "fast_check_index", None),
                redirect_stdout(out_d),
                redirect_stderr(err_d),
            ):
                pm.cmd_doctor(repo)
            self.assertIn("fast.py unavailable", out_d.getvalue())


if __name__ == "__main__":
    unittest.main()
