"""Parallel extract stage for multi-file PyInstaller bundles.

Replaces the sequential loop in GenericPythonStripper with ThreadPoolExecutor.
Preserves output order via sorted() on results.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

ProgressCallback = Callable[[float, str], None]


def parallel_extract_files(
    file_paths: list[Path],
    out_dir: Path,
    extract_func: Callable[[Path, Path], bool],
    max_workers: int | None = None,
    on_progress: ProgressCallback | None = None,
) -> list[tuple[Path, bool, str]]:
    """Extract multiple files in parallel.

    Args:
        file_paths: List of files to extract.
        out_dir: Output directory for extracted files.
        extract_func: Callable(path, out_dir) -> bool.  Extracts one file.
        max_workers: Thread count.  Default: min(32, os.cpu_count() + 4).
        on_progress: Optional (fraction, message) callback.

    Returns:
        List of (path, success, note) in the same order as file_paths.
    """
    if max_workers is None:
        max_workers = min(32, (os.cpu_count() or 1) + 4)

    total = len(file_paths)
    done = 0

    def _extract_one(fp: Path) -> tuple[Path, bool, str]:
        try:
            ok = extract_func(fp, out_dir)
            return (fp, ok, "ok" if ok else "extract_failed")
        except Exception as exc:
            return (fp, False, str(exc))

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        # Key by input INDEX, not Path — duplicate Path inputs must not collapse.
        futures = {pool.submit(_extract_one, fp): i for i, fp in enumerate(file_paths)}
        by_index: dict[int, tuple] = {}
        for future in as_completed(futures):
            by_index[futures[future]] = future.result()
            done += 1
            if on_progress:
                on_progress(done / total, f"extracting {done}/{total}")

    return [by_index.get(i, (file_paths[i], False, "missing"))
            for i in range(len(file_paths))]


def parallel_process_files(
    file_paths: list[Path],
    process_func: Callable[[Path], tuple[bool, str]],
    max_workers: int | None = None,
    on_progress: ProgressCallback | None = None,
) -> list[tuple[Path, bool, str]]:
    """Generic parallel file processor.

    Args:
        file_paths: Files to process.
        process_func: Callable(path) -> (success, note).
        max_workers: Thread count.
        on_progress: Optional progress callback.

    Returns:
        List of (path, success, note) in original order.
    """
    if max_workers is None:
        max_workers = min(32, (os.cpu_count() or 1) + 4)

    total = len(file_paths)
    done = 0

    def _process_one(fp: Path) -> tuple[Path, bool, str]:
        try:
            ok, note = process_func(fp)
            return (fp, ok, note)
        except Exception as exc:
            return (fp, False, str(exc))

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        # Key by input INDEX, not Path — duplicate Path inputs must not collapse.
        futures = {pool.submit(_process_one, fp): i for i, fp in enumerate(file_paths)}
        by_index: dict[int, tuple] = {}
        for future in as_completed(futures):
            by_index[futures[future]] = future.result()
            done += 1
            if on_progress:
                on_progress(done / total, f"processing {done}/{total}")

    return [by_index.get(i, (file_paths[i], False, "missing"))
            for i in range(len(file_paths))]
