#!/usr/bin/env python3
"""Shared cross-OS path, filesystem, link, and portable copy-sync helpers."""

from __future__ import annotations

from collections.abc import Mapping
import ctypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path, PurePath

FILE_ATTRIBUTE_REPARSE_POINT = 0x400

LINUX_NON_PORTABLE_FS = frozenset(
    {"ntfs", "ntfs3", "fuseblk", "exfat", "vfat", "msdos", "fat", "drvfs", "9p", "cifs", "smbfs", "vboxsf", "vmhgfs"}
)
MACOS_NON_PORTABLE_FS = frozenset({"ntfs", "exfat", "msdos", "smbfs", "cifs", "fusefs", "osxfuse", "macfuse"})
WINDOWS_NON_PORTABLE_FS = frozenset({"unc", "exfat", "fat32", "fat"})

_IGNORED_COPY_NAMES = frozenset({"__pycache__", ".DS_Store", "Thumbs.db"})
_IGNORED_COPY_SUFFIXES = frozenset({".pyc", ".pyo"})
COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".DS_Store", "Thumbs.db")
_ENV_VAR_RE = re.compile(r"%([^%]+)%|\$\{([^}]+)\}|\$([A-Za-z_][A-Za-z0-9_]*)")
_MACOS_MOUNT_RE = re.compile(r"^.+? on (.+?) \(([^,)]+)")
_CMD_UNSAFE_CHARS_RE = re.compile(r'[&|<>^%!"\r\n]')
_WIN_JUNCTION_UNSUPPORTED_ERRORS = frozenset({1, 50, 4390})


def _expand_env_and_home(raw: str, home: Path, env: Mapping[str, str]) -> str:
    env_ci = {k.upper(): v for k, v in env.items()}

    def _sub(match: re.Match[str]) -> str:
        name = match.group(1) or match.group(2) or match.group(3) or ""
        if name in env:
            return env[name]
        if name.upper() in env_ci:
            return env_ci[name.upper()]
        return match.group(0)

    expanded = _ENV_VAR_RE.sub(_sub, raw)
    if expanded == "~" or expanded.startswith(("~/", "~\\")):
        expanded = str(home) + expanded[1:]
    return expanded


def hermes_home_dir(
    home: Path | None = None,
    *,
    platform_name: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Resolve Hermes home matching hermes-agent: HERMES_HOME -> OS default.

    Windows defaults to %LOCALAPPDATA%\\hermes; Linux and macOS default to ~/.hermes.
    """
    env = os.environ if environ is None else environ
    resolved_home = Path.home() if home is None else home
    raw = env.get("HERMES_HOME", "").strip()
    if raw:
        return Path(_expand_env_and_home(raw, resolved_home, env))
    suffix = env.get("HERMES_DATA_DIR_SUFFIX", "")
    plat = sys.platform if platform_name is None else platform_name
    if plat in ("win32", "nt"):
        local_appdata = env.get("LOCALAPPDATA", "").strip()
        base = Path(local_appdata) if local_appdata else (resolved_home / "AppData" / "Local")
        return base / ("hermes" + suffix)
    return resolved_home / (".hermes" + suffix)


def legacy_windows_hermes_home(
    home: Path | None = None,
    *,
    platform_name: str | None = None,
    environ: Mapping[str, str] | None = None,
) -> Path | None:
    """Return legacy ~/.hermes on Windows if it exists separately from active Hermes home."""
    env = os.environ if environ is None else environ
    plat = sys.platform if platform_name is None else platform_name
    if plat not in ("win32", "nt") or env.get("HERMES_HOME", "").strip():
        return None
    resolved_home = Path.home() if home is None else home
    legacy = resolved_home / ".hermes"
    if not legacy.is_dir():
        return None
    active = hermes_home_dir(resolved_home, platform_name=plat, environ=env)
    try:
        if legacy.resolve() == active.resolve():
            return None
    except OSError:
        if os.path.normcase(str(legacy)) == os.path.normcase(str(active)):
            return None
    return legacy


_MANAGED_OPENCODE_CMD_MARKER = "Load and strictly follow the `project-memory` skill to handle this request."


def opencode_config_dir(
    home: Path | None = None,
    *,
    environ: Mapping[str, str] | None = None,
) -> Path:
    """Resolve OpenCode config dir: OPENCODE_CONFIG_DIR -> XDG_CONFIG_HOME/opencode -> ~/.config/opencode."""
    env = os.environ if environ is None else environ
    resolved_home = Path.home() if home is None else home
    override = env.get("OPENCODE_CONFIG_DIR", "").strip()
    if override:
        return Path(_expand_env_and_home(override, resolved_home, env))
    xdg = env.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(_expand_env_and_home(xdg, resolved_home, env)) / "opencode"
    return resolved_home / ".config" / "opencode"


def is_managed_opencode_command(path: Path) -> bool:
    """Return True if path is an unmodified managed project-memory OpenCode command forwarder."""
    if path.is_symlink() or not path.is_file():
        return False
    try:
        text = path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    except OSError:
        return False
    if not re.match(r"^---\r?\n", text):
        return False
    close_match = re.search(r"\r?\n---(?:\r?\n|$)", text[3:])
    if not close_match:
        return False
    fm_lines = [ln.strip() for ln in text[3 : 3 + close_match.start()].splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not fm_lines or any(not re.match(r"^description\s*:", ln) for ln in fm_lines):
        return False
    body_lines = [ln.strip() for ln in text[3 + close_match.end() :].splitlines() if ln.strip()]
    return (
        len(body_lines) <= 3
        and bool(body_lines)
        and body_lines[0] == _MANAGED_OPENCODE_CMD_MARKER
        and any(ln == "Arguments: $ARGUMENTS" for ln in body_lines)
    )


def is_unc_path(path: Path) -> bool:
    raw = str(path)
    return raw.startswith("\\\\") or (os.name == "nt" and raw.startswith("//"))


def _nearest_existing(path: Path) -> Path:
    cur = path
    while not cur.exists() and cur.parent != cur:
        cur = cur.parent
    try:
        return cur.resolve()
    except OSError:
        return cur


def _unescape_proc_mount(raw: str) -> str:
    return (
        raw.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\134", "\\")
    )


def _match_longest_mount(target_str: str, entries: list[tuple[str, str]]) -> str | None:
    best_len = -1
    best_fs: str | None = None
    for mp, fs_type in entries:
        norm_mp = "/" if mp == "/" else mp.rstrip("/")
        if norm_mp == "/":
            matched = target_str.startswith("/")
        else:
            matched = target_str == norm_mp or target_str.startswith(norm_mp + "/")
        if matched and len(norm_mp) > best_len:
            best_len = len(norm_mp)
            best_fs = fs_type
    return best_fs


def _detect_linux_fs(target: PurePath, mounts_text: str | None = None) -> str | None:
    if mounts_text is None:
        try:
            mounts_text = Path("/proc/mounts").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    entries: list[tuple[str, str]] = []
    for line in mounts_text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        mp = _unescape_proc_mount(parts[1])
        fs_type = parts[2].lower()
        opts = parts[3].lower()
        if fs_type == "9p" and "drvfs" in opts:
            fs_type = "drvfs"
        entries.append((mp, fs_type))
    return _match_longest_mount(target.as_posix(), entries)


def _detect_macos_fs(target: PurePath, mount_output: str | None = None) -> str | None:
    if mount_output is None:
        try:
            res = subprocess.run(["mount"], capture_output=True, text=True, check=False)
        except OSError:
            return None
        if res.returncode != 0:
            return None
        mount_output = res.stdout
    entries: list[tuple[str, str]] = []
    for line in mount_output.splitlines():
        m = _MACOS_MOUNT_RE.match(line)
        if m:
            entries.append((m.group(1), m.group(2).strip().lower()))
    return _match_longest_mount(target.as_posix(), entries)


def _detect_windows_fs(target: Path) -> str | None:
    if is_unc_path(target):
        return "unc"
    drive, _ = os.path.splitdrive(str(target))
    if not drive:
        return None
    root = drive + "\\"
    try:
        fs_buf = ctypes.create_unicode_buffer(256)
        ok = ctypes.windll.kernel32.GetVolumeInformationW(  # type: ignore[attr-defined]
            ctypes.c_wchar_p(root),
            None,
            0,
            None,
            None,
            None,
            fs_buf,
            len(fs_buf),
        )
        if ok:
            return fs_buf.value.strip().lower() or None
    except Exception:
        return None
    return None


def detect_filesystem_type(path: Path) -> str | None:
    """Best-effort stdlib detection of the underlying filesystem type (lowercased)."""
    if is_unc_path(path):
        return "unc"
    existing = _nearest_existing(path)
    if is_unc_path(existing):
        return "unc"
    if sys.platform == "win32":
        return _detect_windows_fs(existing)
    if sys.platform == "darwin":
        return _detect_macos_fs(existing)
    if sys.platform.startswith("linux"):
        return _detect_linux_fs(existing)
    return None


def is_non_portable_fs(fs_type: str | None, *, platform_name: str | None = None) -> bool:
    if not fs_type:
        return False
    fs = fs_type.lower()
    plat = sys.platform if platform_name is None else platform_name
    if plat in ("win32", "nt"):
        return fs in WINDOWS_NON_PORTABLE_FS
    if plat == "darwin":
        return fs in MACOS_NON_PORTABLE_FS
    return fs in LINUX_NON_PORTABLE_FS


def portable_copy_reason(dest: Path, target: Path) -> str | None:
    """Return a filesystem label if links at dest are non-portable/unsupported, else None."""
    if is_unc_path(dest) or is_unc_path(target):
        return "unc"
    dest_fs = detect_filesystem_type(dest)
    if is_non_portable_fs(dest_fs):
        return dest_fs
    if os.name == "nt":
        target_fs = detect_filesystem_type(target)
        if target_fs == "unc":
            return "unc"
    return None


def is_link_or_junction(path: Path) -> bool:
    """Return True if path is a symlink or a Windows NTFS directory junction."""
    if path.is_symlink():
        return True
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            if isjunction(path):
                return True
        except OSError:
            pass
    if os.name == "nt":
        try:
            return bool(os.lstat(path).st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT)
        except (OSError, AttributeError):
            return False
    return False


def is_dangling_link(path: Path) -> bool:
    return is_link_or_junction(path) and not path.exists()


def read_link_target(path: Path) -> str:
    try:
        return os.readlink(path)
    except OSError:
        try:
            return str(path.resolve())
        except OSError:
            return "<unreadable>"


def link_matches_target(dest: Path, expected_target: Path) -> bool:
    if not is_link_or_junction(dest) or not dest.exists():
        return False
    try:
        return os.path.normcase(str(dest.resolve())) == os.path.normcase(str(expected_target.resolve()))
    except OSError:
        return False


def is_git_symlink_stub(path: Path, expected_rel_target: str | None = None) -> bool:
    """Return True if path is a plain-text symlink stub written by Git (core.symlinks=false)."""
    if is_link_or_junction(path) or not path.is_file():
        return False
    try:
        if path.stat().st_size > 512:
            return False
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    stripped = raw.rstrip("\r\n")
    if not stripped or "\n" in stripped or "\r" in stripped:
        return False
    if expected_rel_target is not None:
        return stripped == expected_rel_target.replace("\\", "/")
    return stripped.startswith(("../", "./")) and "/" in stripped and " " not in stripped


def _normalize_comparable_bytes(data: bytes) -> bytes:
    if b"\x00" in data:
        return data
    return data.replace(b"\r\n", b"\n")


def _collect_dir_files(root: Path) -> dict[str, Path]:
    files: dict[str, Path] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in _IGNORED_COPY_NAMES)
        base = Path(dirpath)
        for fname in sorted(filenames):
            if fname in _IGNORED_COPY_NAMES or Path(fname).suffix in _IGNORED_COPY_SUFFIXES:
                continue
            fpath = base / fname
            if fpath.is_file():
                files[fpath.relative_to(root).as_posix()] = fpath
    return files


def dir_matches_source(dest: Path, src: Path) -> bool:
    """Return True if dest and src contain identical file trees (CRLF/LF normalized for text)."""
    if not dest.is_dir() or not src.is_dir():
        return False
    try:
        dest_files = _collect_dir_files(dest)
        src_files = _collect_dir_files(src)
        if dest_files.keys() != src_files.keys():
            return False
        for rel, src_path in src_files.items():
            if _normalize_comparable_bytes(dest_files[rel].read_bytes()) != _normalize_comparable_bytes(
                src_path.read_bytes()
            ):
                return False
    except OSError:
        return False
    return True


def sync_dir_copy(dest: Path, src: Path) -> None:
    """Create or safely refresh a real directory copy at dest without touching links."""
    if is_link_or_junction(dest):
        raise ValueError(f"Refusing to copy-sync over link path: {dest}")
    abs_src = src.resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp_root = Path(tempfile.mkdtemp(prefix=f".{dest.name}.pm-sync-", dir=str(dest.parent)))
    staged = tmp_root / "new"
    backup = tmp_root / "old"
    try:
        shutil.copytree(abs_src, staged, ignore=COPY_IGNORE)
        had_dest = dest.exists()
        if had_dest:
            dest.rename(backup)
        try:
            staged.rename(dest)
        except OSError:
            if had_dest and backup.exists() and not dest.exists():
                backup.rename(dest)
            raise
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)


def _create_windows_junction(dest: Path, abs_target: Path) -> str:
    """Create a Windows NTFS directory junction safely without shell injection."""
    winapi_err: OSError | None = None
    try:
        import _winapi  # type: ignore[import-not-found]
    except ImportError:
        create_junction = None
    else:
        create_junction = getattr(_winapi, "CreateJunction", None)

    if create_junction is not None:
        try:
            # _winapi.CreateJunction argument order is (src_target, dst_link), opposite of mklink /J
            create_junction(str(abs_target), str(dest))
            return "junction"
        except OSError as exc:
            winapi_err = exc
            if not dest.exists() and getattr(exc, "winerror", None) in _WIN_JUNCTION_UNSUPPORTED_ERRORS:
                shutil.copytree(abs_target, dest, ignore=COPY_IGNORE)
                return "copy"
            if not isinstance(exc, PermissionError):
                raise OSError(f"Failed to create symlink or NTFS junction at {dest}: {exc}") from exc

    dest_str, target_str = str(dest), str(abs_target)
    if _CMD_UNSAFE_CHARS_RE.search(dest_str) or _CMD_UNSAFE_CHARS_RE.search(target_str):
        detail = f"{winapi_err}; " if winapi_err is not None else ""
        raise OSError(
            f"Failed to create symlink or NTFS junction at {dest}: "
            f"{detail}refusing cmd.exe fallback for path with shell metacharacters (retry with --copy)"
        )

    res = subprocess.run(
        ["cmd", "/d", "/c", "mklink", "/J", dest_str, target_str],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if res.returncode == 0:
        return "junction"
    detail = (res.stderr or res.stdout).strip() or f"exit {res.returncode}"
    if not dest.exists() and ("ntfs" in detail.lower() or "not supported" in detail.lower()):
        shutil.copytree(abs_target, dest, ignore=COPY_IGNORE)
        return "copy"
    raise OSError(f"Failed to create symlink or NTFS junction at {dest}: {detail}")


def create_dir_link(
    dest: Path,
    target: Path,
    link_target_str: str | None = None,
    *,
    force_copy: bool = False,
) -> str:
    """Create a directory symlink (or Windows NTFS junction / portable copy fallback).

    Returns one of: "symlink", "junction", "copy".
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    abs_target = target.resolve()

    if force_copy or portable_copy_reason(dest, abs_target) is not None:
        shutil.copytree(abs_target, dest, ignore=COPY_IGNORE)
        return "copy"

    if os.name != "nt":
        os.symlink(link_target_str or str(abs_target), str(dest))
        return "symlink"

    try:
        os.symlink(link_target_str or str(abs_target), str(dest), target_is_directory=True)
        return "symlink"
    except OSError:
        return _create_windows_junction(dest, abs_target)


def remove_link_safely(path: Path) -> None:
    """Remove a symlink or Windows NTFS junction without ever touching target contents."""
    if not is_link_or_junction(path):
        raise ValueError(f"Refusing to remove non-link path: {path}")
    if os.name == "nt":
        try:
            path.rmdir()
            return
        except OSError:
            pass
    path.unlink()


def create_file_link_or_copy(dest: Path, src: Path, *, force_copy: bool = False) -> str:
    """Link a single file (POSIX/privileged Windows symlink), falling back to copy on Windows/non-portable FS.

    Returns one of: "symlink", "copy".
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    abs_src = src.resolve()

    if force_copy or portable_copy_reason(dest, abs_src) is not None:
        shutil.copy2(abs_src, dest)
        return "copy"

    if os.name != "nt":
        os.symlink(str(abs_src), str(dest))
        return "symlink"

    try:
        os.symlink(str(abs_src), str(dest))
        return "symlink"
    except OSError:
        shutil.copy2(abs_src, dest)
        return "copy"


def file_matches_source(dest: Path, src: Path) -> bool:
    """Return True if dest links to src or has matching content (CRLF/LF normalized for text)."""
    if dest.is_symlink():
        if not dest.exists():
            return False
        try:
            return os.path.normcase(str(dest.resolve())) == os.path.normcase(str(src.resolve()))
        except OSError:
            return False
    if dest.is_file() and src.is_file():
        try:
            return _normalize_comparable_bytes(dest.read_bytes()) == _normalize_comparable_bytes(src.read_bytes())
        except OSError:
            return False
    return False
