"""Parallel decompile stage using ProcessPoolExecutor.

CPU-bound pycdc/pylingual subprocess calls benefit from process parallelism
rather than threads (avoids GIL contention). REQUIRES the entry script to
call multiprocessing.freeze_support() before any pool is created (Windows
frozen-exe spawn start method). See sigil_simple_gui.py main guard.

Ships DORMANT: StripperConfig.parallel_decompile defaults to False. The
wiring here is correct and picklable, but the flag is off until the
DecompilerCache concurrency note (see _decompile_one_pyc in
generic_python_stripper.py) is resolved with a file lock.
"""
from __future__ import annotations

import os
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

ProgressCallback = Callable[[float, str], None]


def _decompile_one(args):
    """Module-level worker (picklable). ``args = (pyc_path, decompile_func)``.

    ``decompile_func`` must itself be a top-level callable (or
    functools.partial of one) with no captured closure state. It takes a
    single Path and returns ``(ok, result)``.
    """
    pyc_path, decompile_func = args
    try:
        ok, result = decompile_func(pyc_path)
        return (pyc_path, ok, result)
    except Exception as exc:
        return (pyc_path, False, str(exc))


def parallel_decompile_files(
    pyc_paths: list[Path],
    decompile_func: Callable[[Path], tuple[bool, str]],
    max_workers: int | None = None,
    on_progress: ProgressCallback | None = None,
) -> list[tuple[Path, bool, str]]:
    """Decompile multiple .pyc files in parallel via ProcessPoolExecutor.

    Args:
        pyc_paths: .pyc files to decompile.
        decompile_func: Picklable callable(Path) -> (ok, result). Must be
            module-level or a functools.partial of a module-level function.
        max_workers: Process count. Default: os.cpu_count() (min 1).
        on_progress: Optional (fraction, message) callback.

    Returns:
        List of (path, success, note) in the same order as pyc_paths.
    """
    if max_workers is None:
        max_workers = max(1, os.cpu_count() or 1)

    total = len(pyc_paths)
    done = 0
    by_index: dict[int, tuple] = {}

    with ProcessPoolExecutor(max_workers=max_workers) as pool:
        # Key by input INDEX, not Path — duplicate Path inputs must not collapse.
        futures = {pool.submit(_decompile_one, (p, decompile_func)): i
                   for i, p in enumerate(pyc_paths)}
        for future in as_completed(futures):
            by_index[futures[future]] = future.result()
            done += 1
            if on_progress:
                on_progress(done / total, f"decompiling {done}/{total}")

    return [by_index.get(i, (pyc_paths[i], False, "missing"))
            for i in range(len(pyc_paths))]
