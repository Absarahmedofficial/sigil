"""PyLingual executable location helper for Sigil GUI.

This module provides utilities to locate the pylingual decompilation tool,
supporting installation via uv tool, direct PATH lookup, or local source.
"""

import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional


def find_pylingual() -> Optional[Path]:
    """Locate the pylingual executable.

    Searches in order:
    1. uv tool list output (pylingual installed via uv)
    2. System PATH (shutil.which)
    3. Local tools/pylingual/ directory

    Returns:
        Path to pylingual executable, or None if not found.
    """
    # Try uv tool list first
    try:
        result = subprocess.run(
            ["uv", "tool", "list"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if "pylingual" in result.stdout:
            # Found via uv - try to get the actual path
            which_path = shutil.which("pylingual")
            if which_path:
                return Path(which_path)
    except (subprocess.SubprocessError, FileNotFoundError):
        pass

    # Try PATH lookup
    which_path = shutil.which("pylingual")
    if which_path:
        return Path(which_path)

    # Try local tools/pylingual/
    root = Path(__file__).parent.parent.parent
    local_pylingual = root / "tools" / "pylingual"
    if local_pylingual.exists():
        # Return the main.py module path for local execution
        main_py = local_pylingual / "pylingual" / "main.py"
        if main_py.exists():
            return main_py

        # Check if there's a bin/script entry point
        for exe in ["pylingual.py", "pylingual"]:
            exe_path = local_pylingual / exe
            if exe_path.exists():
                return exe_path

    return None


def get_pylingual_cmd() -> list:
    """Get the proper command list to invoke pylingual.

    Returns the command as a list suitable for subprocess calls.

    Returns:
        Command list like ["pylingual"] or ["python", "-m", "pylingual"]
        Raises RuntimeError if pylingual cannot be found.
    """
    pylingual_path = find_pylingual()

    if pylingual_path is None:
        raise RuntimeError(
            "pylingual not found. Install with: uv tool install ./tools/pylingual"
        )

    pylingual_str = str(pylingual_path)

    # If it's a .py file, we need to run it with python
    if pylingual_str.endswith(".py"):
        return [sys.executable, pylingual_str]

    # If it's a standalone executable (uv tool), use it directly
    # On Windows, .local/bin might have .exe or no extension
    return [pylingual_str]


def is_pylingual_available() -> bool:
    """Check if pylingual is available for use.

    Returns:
        True if pylingual can be found and invoked.
    """
    try:
        cmd = get_pylingual_cmd()
        result = subprocess.run(
            cmd + ["--help"],
            capture_output=True,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return result.returncode == 0 or "Usage:" in result.stdout
    except (subprocess.SubprocessError, RuntimeError):
        return False
