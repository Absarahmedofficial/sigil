"""DEPENDENCY MANAGER — External tool lifecycle for Sigil.

Covers: pycdc, pylingual, uv, git.

Each tool has a detection method that returns a canonical result dict:

    {found: bool, path: str, version: str}

And an install method that returns True on success.  Install methods
accept an optional progress_callback(progress: float 0..1, message: str)
so the GUI can wire up a progress bar.

Design goals:
  - Zero unexpected side-effects — all network calls are opt-in (install*).
  - Existing binaries are never overwritten unless the caller explicitly
    requests a reinstall.
  - Detection is fast: every check is a single subprocess call or a
    lightweight filesystem read.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
import urllib.error
from pathlib import Path
from typing import Callable, Optional


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Root of the sigil-dist bundle (one level above pyglimmer_toolkit).
_BUNDLE_ROOT = Path(__file__).resolve().parent.parent.parent

TOOLS_DIR        = _BUNDLE_ROOT / "tools"
PYCDC_DIR        = TOOLS_DIR / "pycdc"
PYLingual_DIR    = TOOLS_DIR / "pylingual"
PYCDC_EXE        = PYCDC_DIR / "pycdc.exe"
PYLINGUAL_CLONE  = PYLingual_DIR          # source is checked-out here already

GITHUB_PYCDC_REPO = "extremecoders-re/pycdc"
GITHUB_API_LATEST = f"https://api.github.com/repos/{GITHUB_PYCDC_REPO}/releases/latest"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _run(args: list[str], timeout: int = 10,
         capture: bool = True) -> tuple[int, str, str]:
    """Run a command, return (returncode, stdout, stderr).  Swallow OSError."""
    try:
        proc = subprocess.run(
            args,
            capture_output=capture,
            text=True,
            timeout=timeout,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except OSError:
        return -1, "", "command not found"
    except subprocess.TimeoutExpired:
        return -2, "", "timed out"


def _which(exe_name: str) -> str | None:
    """Return the full path to an executable on PATH, or None."""
    path = shutil.which(exe_name)
    return path if path else None


def _parse_version_output(output: str, patterns: list[str]) -> str:
    """Pull a version string from command output using the first matching regex."""
    for pat in patterns:
        m = re.search(pat, output, re.IGNORECASE)
        if m:
            return m.group(1).strip()
    return output.split("\n")[0] if output else "unknown"


def _report(progress: float, message: str,
            callback: Callable[[float, str], None] | None) -> None:
    if callback:
        callback(progress, message)


# ---------------------------------------------------------------------------
# DependencyChecker
# ---------------------------------------------------------------------------

class DependencyChecker:
    """Detect presence and version of every external tool Sigil needs."""

    # ------------------------------------------------------------------
    # pycdc
    # ------------------------------------------------------------------
    def check_pycdc(self) -> dict:
        """Check if pycdc exists.

        Search order:
          1. tools/pycdc/pycdc.exe  (bundled binary)
          2. PATH

        Returns ``{'found': bool, 'path': str, 'version': str}``.
        """
        # 1 — bundled binary
        if PYCDC_EXE.is_file():
            return {"found": True, "path": str(PYCDC_EXE), "version": "bundled"}

        # 2 — on PATH
        path = _which("pycdc")
        if path:
            rc, out, _ = _run([path, "--version"])
            ver = _parse_version_output(out, [r"v?(\d+\.\d+\.\d+)"]) if rc == 0 else "unknown"
            return {"found": True, "path": path, "version": ver}

        return {"found": False, "path": "", "version": ""}

    # ------------------------------------------------------------------
    # pylingual
    # ------------------------------------------------------------------
    def check_pylingual(self) -> dict:
        """Check if pylingual is installed as a uv tool.

        Search order:
          1. uv tool list  (covers `uv tool install ./pylingual`)
          2. tools/pylingual/ source tree  (already cloned — always found)
          3. PATH

        Returns ``{'found': bool, 'path': str, 'version': str}``.
        """
        # 1 — uv tool list
        rc, out, _ = _run(["uv", "tool", "list"])
        if rc == 0:
            for line in out.splitlines():
                if "pylingual" in line.lower():
                    # e.g. "pylingual v0.1.0"
                    ver = _parse_version_output(line, [r"v?(\d+\.\d+\.\d+)"])
                    return {"found": True, "path": "uv:tool:pylingual", "version": ver}

        # 2 — source tree (always present in bundle)
        if PYLINGUAL_CLONE.is_dir():
            return {"found": True, "path": str(PYLINGUAL_CLONE), "version": "source"}

        # 3 — on PATH
        path = _which("pylingual")
        if path:
            rc, out, _ = _run([path, "--version"])
            ver = _parse_version_output(out, [r"v?(\d+\.\d+\.\d+)"]) if rc == 0 else "unknown"
            return {"found": True, "path": path, "version": ver}

        return {"found": False, "path": "", "version": ""}

    # ------------------------------------------------------------------
    # uv
    # ------------------------------------------------------------------
    def check_uv(self) -> dict:
        """Check if uv exists.

        Search order:
          1. PATH  (uv is typically on PATH after install)
          2. uv --version

        Returns ``{'found': bool, 'path': str, 'version': str}``.
        """
        path = _which("uv")
        if path:
            rc, out, _ = _run(["uv", "--version"])
            ver = _parse_version_output(out, [r"uv (v?[\d\.\w\-]+)"]) if rc == 0 else "unknown"
            return {"found": True, "path": path, "version": ver}

        # uv might not be on PATH yet — try invoking it directly as a fallback
        rc, out, _ = _run(["uv", "--version"])
        if rc == 0:
            ver = _parse_version_output(out, [r"uv (v?[\d\.\w\-]+)"])
            return {"found": True, "path": "uv", "version": ver}

        return {"found": False, "path": "", "version": ""}

    # ------------------------------------------------------------------
    # git
    # ------------------------------------------------------------------
    def check_git(self) -> dict:
        """Check if git exists.

        Returns ``{'found': bool, 'path': str, 'version': str}``.
        """
        path = _which("git")
        if path:
            rc, out, _ = _run(["git", "--version"])
            ver = _parse_version_output(out, [r"git version ([\d\.\w\-]+)"]) if rc == 0 else "unknown"
            return {"found": True, "path": path, "version": ver}

        # fallback — git might be on PATH despite which() returning None
        rc, out, _ = _run(["git", "--version"])
        if rc == 0:
            ver = _parse_version_output(out, [r"git version ([\d\.\w\-]+)"])
            return {"found": True, "path": "git", "version": ver}

        return {"found": False, "path": "", "version": ""}

    # ------------------------------------------------------------------
    # Aggregate
    # ------------------------------------------------------------------
    def check_all(self) -> dict:
        """Run every dependency check and return a dict of results.

        Returns:
            {
                'pycdc':    {'found', 'path', 'version'},
                'pylingual':{'found', 'path', 'version'},
                'uv':       {'found', 'path', 'version'},
                'git':      {'found', 'path', 'version'},
            }
        """
        return {
            "pycdc":     self.check_pycdc(),
            "pylingual": self.check_pylingual(),
            "uv":        self.check_uv(),
            "git":       self.check_git(),
        }


# ---------------------------------------------------------------------------
# DependencyInstaller
# ---------------------------------------------------------------------------

class DependencyInstaller:
    """Install (or reinstall) external tools with optional progress reporting."""

    def __init__(self) -> None:
        self._checker = DependencyChecker()

    # ------------------------------------------------------------------
    # pycdc
    # ------------------------------------------------------------------
    def install_pycdc(
        self,
        progress_callback: Callable[[float, str], None] | None = None,
        reinstall: bool = False,
    ) -> bool:
        """Download pycdc from GitHub releases and save to tools/pycdc/.

        Args:
            progress_callback: Optional fn(progress 0..1, message).
            reinstall:         Overwrite existing binary even if it already works.

        Returns True on success, False on any failure.
        """
        # Already present and working — unless reinstall requested
        if not reinstall:
            info = self._checker.check_pycdc()
            if info["found"]:
                _report(1.0, "pycdc already installed", progress_callback)
                return True

        _report(0.05, "Querying GitHub releases API …", progress_callback)

        try:
            req = urllib.request.Request(
                GITHUB_API_LATEST,
                headers={"Accept": "application/vnd.github+json",
                         "User-Agent": "PyGlimmer-Sigil/1.0"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode())
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
            _report(0, f"GitHub API request failed: {exc}", progress_callback)
            return False

        assets: list[dict] = data.get("assets", [])
        win_asset: dict | None = None
        for a in assets:
            name: str = a.get("name", "")
            if name.endswith(".exe") and ("windows" in name.lower()
                                           or "win" in name.lower()
                                           or "x86_64" in name.lower()):
                # prefer pycdc over pycdc-old; prefer windows in name over bare x86_64
                if win_asset is None or ("windows" in name.lower() and "windows" not in win_asset["name"].lower()):
                    win_asset = a

        if not win_asset:
            _report(0, "No Windows .exe asset found in latest pycdc release", progress_callback)
            return False

        download_url: str = win_asset["browser_download_url"]
        total_size: int = win_asset.get("size", 0)
        dest: Path = PYCDC_DIR / win_asset["name"]

        _report(0.1, f"Downloading {win_asset['name']} ({total_size // 1024} KB) …", progress_callback)

        try:
            req_dl = urllib.request.Request(
                download_url,
                headers={"User-Agent": "PyGlimmer-Sigil/1.0"},
            )
            with urllib.request.urlopen(req_dl, timeout=120) as resp, \
                 open(dest, "wb") as out_f:

                if total_size > 0:
                    downloaded = 0
                    block_sz = 8192
                    while True:
                        buf = resp.read(block_sz)
                        if not buf:
                            break
                        downloaded += len(buf)
                        out_f.write(buf)
                        pct = 0.1 + 0.85 * (downloaded / total_size)
                        _report(pct, f"Receiving … {downloaded * 100 // total_size}%", progress_callback)
                else:
                    out_f.write(resp.read())

        except (urllib.error.URLError, OSError) as exc:
            _report(0, f"Download failed: {exc}", progress_callback)
            return False

        # Rename to canonical pycdc.exe
        if dest.name != "pycdc.exe" and not PYCDC_EXE.exists():
            try:
                shutil.move(str(dest), str(PYCDC_EXE))
            except OSError:
                pass  # already at pycdc.exe or move failed; use what we have

        _report(1.0, "pycdc installed successfully", progress_callback)
        return True

    # ------------------------------------------------------------------
    # pylingual
    # ------------------------------------------------------------------
    def install_pylingual(
        self,
        progress_callback: Callable[[float, str], None] | None = None,
    ) -> bool:
        """Install pylingual as a uv tool from the bundled source tree.

        Steps:
          1. Verify uv is available.
          2. Run ``uv tool install ./tools/pylingual``.

        Returns True on success, False on any failure.
        """
        _report(0.0, "Checking uv …", progress_callback)

        uv_info = self._checker.check_uv()
        if not uv_info["found"]:
            _report(0, "uv not found — cannot install pylingual", progress_callback)
            return False

        _report(0.1, "Installing pylingual via uv …", progress_callback)

        try:
            rc, stdout, stderr = _run(
                ["uv", "tool", "install", str(PYLINGUAL_CLONE)],
                timeout=300,
            )
        except Exception as exc:
            _report(0, f"uv tool install failed: {exc}", progress_callback)
            return False

        if rc == 0:
            _report(1.0, "pylingual installed successfully", progress_callback)
            return True
        else:
            _report(0, f"uv tool install failed (exit {rc}): {stderr}", progress_callback)
            return False

    # ------------------------------------------------------------------
    # uv
    # ------------------------------------------------------------------
    def install_uv(
        self,
        progress_callback: Callable[[float, str], None] | None = None,
    ) -> bool:
        """Install uv via pip.

        Runs: pip install uv

        Returns True on success, False on any failure.
        """
        _report(0.0, "Installing uv via pip …", progress_callback)

        try:
            rc, stdout, stderr = _run(
                [sys.executable, "-m", "pip", "install", "uv"],
                timeout=120,
            )
        except Exception as exc:
            _report(0, f"pip install uv failed: {exc}", progress_callback)
            return False

        if rc == 0:
            _report(1.0, "uv installed successfully", progress_callback)
            return True
        else:
            _report(0, f"pip install uv failed (exit {rc}): {stderr}", progress_callback)
            return False

    # ------------------------------------------------------------------
    # Aggregate
    # ------------------------------------------------------------------
    def install_all(
        self,
        progress_callback: Callable[[float, str], None] | None = None,
    ) -> dict:
        """Attempt to install every missing dependency.

        Each key maps to True (succeeded) or False (failed or already present).

        Note: git is NOT installed by this method (system-level install).

        Returns:
            {'pycdc': bool, 'pylingual': bool, 'uv': bool}
        """
        results: dict[str, bool] = {}

        # uv first — needed to install pylingual
        uv_info = self._checker.check_uv()
        if not uv_info["found"]:
            results["uv"] = self.install_uv(progress_callback)
        else:
            results["uv"] = True
            _report(0.5, f"uv already present ({uv_info['version']})", progress_callback)

        # pycdc
        pycdc_info = self._checker.check_pycdc()
        if not pycdc_info["found"]:
            results["pycdc"] = self.install_pycdc(progress_callback)
        else:
            results["pycdc"] = True
            _report(0.7, f"pycdc already present ({pycdc_info['path']})", progress_callback)

        # pylingual
        pylingual_info = self._checker.check_pylingual()
        # pylingual is "found" if source tree exists; uv tool install is optional
        if pylingual_info["found"] and pylingual_info["version"] != "source":
            results["pylingual"] = True
            _report(0.9, f"pylingual already installed ({pylingual_info['version']})", progress_callback)
        elif pylingual_info["found"] and pylingual_info["version"] == "source":
            results["pylingual"] = self.install_pylingual(progress_callback)
        else:
            results["pylingual"] = False

        return results


# ---------------------------------------------------------------------------
# Self-test when run directly
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    print("=== Dependency Check ===\n")
    dc = DependencyChecker()
    results = dc.check_all()
    for tool, info in results.items():
        status = "FOUND" if info["found"] else "MISSING"
        print(f"{tool}: {status}")
        print(f"  path    = {info['path'] or '(none)'}")
        print(f"  version = {info['version'] or '(none)'}")
        print()
