"""Top-level CLI for pyglimmer-stripper.

Built on Typer + Rich. Four user-facing commands, plus a top-level
``--version`` callback:

    sigil version          Print version and exit.
    sigil detect TARGET    Sniff a target and report what protections
                           are present (file kind, magic bytes, layer
                           signatures).  No source is recovered.
    sigil strip TARGET     Run EXTRACT -> UNWRAP -> DECOMPILE -> LLM_CLEANUP
                           on TARGET and write the cleaned source to
                           --out.  Suitable for a single file.
    sigil pipeline TARGET  Auto-detect target kind and run the
                           appropriate pillar.  Alias of ``strip``
                           but documented separately for forward
                           compatibility (v2 will add .NET + PyArmor
                           pillars to ``pipeline``).
    sigil self-test        Run the obfuscated test bench and emit a
                           JSON report.  Used by CI and by humans to
                           verify the install.

The previous ``pyglimmer pyarmor`` and ``pyglimmer dotnet`` subcommands
were dropped in the v1 cut-scope; see ``05_ADVERSARIAL_REVIEW.md``
section 4.3 for the rationale.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from pyglimmer_toolkit import __version__

app = typer.Typer(
    name="sigil",
    help="sigil: generic Python obfuscation stripper with optional LLM cleanup. v1 ships one pillar; .NET and PyArmor support deferred to v2.",
    no_args_is_help=True,
    rich_markup_mode="rich",
    add_completion=False,
)

console = Console(stderr=True)
stdout_console = Console(file=sys.stdout)


def _version_callback(value: bool) -> None:
    """Print version and exit when --version is passed."""
    if value:
        stdout_console.print(f"pyglimmer-stripper {__version__}")
        raise typer.Exit(code=0)


@app.callback()
def main_callback(
    version: Annotated[
        Optional[bool],
        typer.Option(
            "--version",
            callback=_version_callback,
            is_eager=True,
            help="Print version and exit.",
        ),
    ] = None,
) -> None:
    """pyglimmer-stripper: see subcommands below."""


# ---------------------------------------------------------------------------
# version
# ---------------------------------------------------------------------------

@app.command("version")
def version_cmd() -> None:
    """Print version and exit."""
    stdout_console.print(f"pyglimmer-stripper {__version__}")
    raise typer.Exit(code=0)


# ---------------------------------------------------------------------------
# detect
# ---------------------------------------------------------------------------

@app.command("detect")
def detect_cmd(
    target: Annotated[Path, typer.Argument(exists=True, help="File to sniff.")],
) -> None:
    """Sniff TARGET and report what protections are present.

    Reads the first 4KB of the file and matches against known magic
    bytes and obfuscation-layer signatures.  Does NOT recover source.
    Use ``sigil strip`` for that.
    """
    from pyglimmer_toolkit.core.extract import sniff, PYINSTALLER_MAGIC, PYC_MAGIC_TABLE

    kind = sniff(target)
    with target.open("rb") as f:
        head = f.read(64)
    magic_hex = head[:4].hex() if len(head) >= 4 else "(file too small)"

    table = Table(title=f"Detection report: {target.name}", show_header=True,
                  header_style="bold cyan")
    table.add_column("Field", style="cyan")
    table.add_column("Value")
    table.add_row("path", str(target.resolve()))
    table.add_row("size_bytes", str(target.stat().st_size))
    table.add_row("magic_bytes", magic_hex)
    table.add_row("detected_kind", kind)
    if kind == "pyc":
        version_guess = "(unknown)"
        for mag, ver in PYC_MAGIC_TABLE.items():
            if mag == head[:4]:
                version_guess = ver[0] if isinstance(ver, tuple) else str(ver)
                break
        table.add_row("python_version_hint", version_guess)
    if kind == "pyinstaller":
        idx = head.find(PYINSTALLER_MAGIC)
        table.add_row("pyinstaller_cookie_offset", str(idx))
    console.print(table)


# ---------------------------------------------------------------------------
# strip
# ---------------------------------------------------------------------------

@app.command("strip")
def strip_cmd(
    target: Annotated[Path, typer.Argument(exists=True, help="File to strip.")],
    out_dir: Annotated[
        Path, typer.Option("--out", "-o", help="Output directory.")
    ] = Path("./out"),
    decompiler: Annotated[
        Optional[Path],
        typer.Option(
            "--decompiler",
            help="Path to the pycdc binary, or a directory containing it.  "
                 "If not provided, falls back to the in-process dis-fallback "
                 "(dev only) which produces structural source for trivial "
                 "bytecode only.",
        ),
    ] = None,
    llm: Annotated[
        Optional[str],
        typer.Option(
            "--llm",
            help="LLM backend for cleanup pass: 'ollama:model', 'anthropic:model', "
                 "'openai:model', 'custom:model' (needs --llm-base-url), 'passthrough', "
                 "or omit to skip.",
        ),
    ] = None,
    send_to_cloud: Annotated[
        bool,
        typer.Option(
            "--send-to-cloud",
            help="Explicit opt-in to send decompiled source to a cloud LLM "
                 "(Anthropic, OpenAI).  Default OFF.  Ollama (local) does not "
                 "require this flag.",
        ),
    ] = False,
    llm_base_url: Annotated[
        Optional[str],
        typer.Option("--llm-base-url", help="Override the cleanup LLM endpoint "
                     "(required for --llm custom:<model>). OpenAI-compatible."),
    ] = None,
    llm_api_key: Annotated[
        Optional[str],
        typer.Option("--llm-api-key", help="API key for the cleanup LLM "
                     "(forwarded explicitly; never logged)."),
    ] = None,
    timeout: Annotated[
        int,
        typer.Option("--timeout", help="Per-stage timeout in seconds."),
    ] = 120,
    json_output: Annotated[bool, typer.Option("--json")] = False,
    beautify: Annotated[
        bool,
        typer.Option(
            "--beautify/--no-beautify",
            help="Rename _var_var_N placeholders to meaningful names (default on).",
        ),
    ] = True,
    no_cache: Annotated[
        bool,
        typer.Option(
            "--no-cache",
            help="Bypass the decompiler cache (force a fresh decompile).",
        ),
    ] = False,
) -> None:
    """Strip obfuscation layers from TARGET and write the recovered source."""
    from pyglimmer_toolkit.core.generic_python_stripper import (
        GenericPythonStripper, StripperConfig,
    )

    config = StripperConfig(
        target=target,
        out_dir=out_dir,
        decompiler_path=decompiler,
        llm_backend=llm,
        send_to_cloud=send_to_cloud,
        llm_base_url=llm_base_url,
        llm_api_key=llm_api_key,
        timeout_seconds=timeout,
        use_cache=not no_cache,
    )
    stripper = GenericPythonStripper(config)
    with console.status("[bold green]Stripping obfuscation...") as status:
        result = stripper.run_pipeline(
            on_progress=lambda p, m: status.update(f"{p:.0%} {m}")
        )

    if beautify:
        from pyglimmer_toolkit.core.pipeline import beautify_directory
        result.notes.append(f"Beautified: {beautify_directory(out_dir)} file(s)")

    if json_output:
        stdout_console.print_json(data=result.model_dump(mode="json"))
    else:
        console.print(result.summary_panel())

    if not result.success:
        raise typer.Exit(code=1)


# ---------------------------------------------------------------------------
# beautify
# ---------------------------------------------------------------------------

@app.command("beautify")
def beautify_cmd(
    target: Annotated[Path, typer.Argument(exists=True, help="Decompiled .py/.cdc.py to beautify.")],
    out: Annotated[
        Optional[Path],
        typer.Option("--out", "-o", help="Output file. Default: overwrite target."),
    ] = None,
) -> None:
    """Rename _var_var_N placeholders to meaningful names in a decompiled .py."""
    from pyglimmer_toolkit.core._name_recovery import beautify_source

    src = target.read_text(encoding="utf-8")
    new = beautify_source(src)
    (out or target).write_text(new, encoding="utf-8")
    mark = "[green]Rewrote[/green]" if new != src else "[yellow]No change[/yellow]"
    console.print(f"{mark} {target} -> {out or target}")


# ---------------------------------------------------------------------------
# pipeline
# ---------------------------------------------------------------------------

@app.command("pipeline")
def pipeline_cmd(
    target: Annotated[Path, typer.Argument(exists=True, help="File to process.")],
    out_dir: Annotated[
        Path, typer.Option("--out", "-o", help="Output directory.")
    ] = Path("./out"),
    json_output: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Auto-detect TARGET kind and run the appropriate pillar.

    Currently equivalent to ``sigil strip`` (the only v1 pillar is the
    generic Python stripper).  Kept as a separate command so v2 can
    add .NET + PyArmor dispatch without breaking callers.
    """
    from pyglimmer_toolkit.core.pipeline import Pipeline

    pipeline = Pipeline(target=target, out_dir=out_dir)
    with console.status("[bold green]Running pipeline...") as status:
        result = pipeline.run(on_progress=lambda p, m: status.update(f"{p:.0%} {m}"))

    if json_output:
        stdout_console.print_json(data=result.model_dump(mode="json"))
    else:
        console.print(result.summary_panel())

    if not result.success:
        raise typer.Exit(code=1)


# ---------------------------------------------------------------------------
# self-test
# ---------------------------------------------------------------------------

@app.command("self-test")
def self_test_cmd(
    cases_dir: Annotated[
        Path, typer.Option("--cases", help="Eval cases directory.")
    ] = Path("eval/cases"),
    out: Annotated[
        Path, typer.Option("--out", help="Where to write report.json.")
    ] = Path("eval/report.json"),
    decompiler: Annotated[
        Optional[Path],
        typer.Option("--decompiler", help="Path to pycdc binary."),
    ] = None,
    with_cleanup: Annotated[
        bool,
        typer.Option("--with-cleanup", help="Enable LLM cleanup pass."),
    ] = False,
) -> None:
    """Run the obfuscated test bench and write a JSON report.

    Grades Sigil against every case in ``--cases`` for every layer set
    (L1 base64, L2 marshal, L3 zlib+marshal, L5 lambda wall, L6 .pyc).
    Each case x layer is run 5 times with seeded random inputs; output
    is compared to the un-obfuscated case's main() return value.
    """
    import os
    here = Path(__file__).parent.parent  # project root (one above the package)
    cwd_was = os.getcwd()
    try:
        os.chdir(here)
        from eval import run_eval
        rc = run_eval.main([
            "--cases-dir", str(cases_dir),
            "--out", str(out),
            "--seed", "42",
        ] + (["--with-cleanup"] if with_cleanup else [])
          + (["--decompiler-path", str(decompiler)] if decompiler else []))
    finally:
        os.chdir(cwd_was)

    if out.exists():
        report = json.loads(out.read_text(encoding="utf-8"))
        totals = report.get("totals", {})
        matches = totals.get("matches", 0)
        grand = totals.get("total", 0)
        pct = totals.get("percent", 0.0)
        panel = Panel(
            f"[bold]{matches} / {grand} = {pct:.1f}%[/bold]\n"
            f"Report: {out}",
            title="Self-test complete",
            border_style="green" if pct >= 80.0 else "yellow" if pct >= 40.0 else "red",
        )
        console.print(panel)
    else:
        console.print(f"[red]self-test failed; report not written to {out}[/red]")

    raise typer.Exit(code=rc)


# ---------------------------------------------------------------------------
# gui
# ---------------------------------------------------------------------------


# ── Benchmark ────────────────────────────────────────────────────────────
# Added by autonomous_68h.py — Workflow 5, Phase 1

@app.command("benchmark")
def benchmark_cmd(
    target: Annotated[Path, typer.Argument(exists=True, help="File to benchmark.")],
    iterations: Annotated[int, typer.Option("--iterations", "-n", help="Number of runs.")] = 3,
    decompiler: Annotated[
        Optional[Path],
        typer.Option("--decompiler", help="Path to pycdc binary."),
    ] = None,
) -> None:
    """Benchmark each pipeline stage with real timing data.

    Runs the pipeline N times and reports mean/std per stage.
    """
    import shutil
    import statistics
    import tempfile

    from pyglimmer_toolkit.core.generic_python_stripper import (
        GenericPythonStripper, StripperConfig,
    )

    all_timings: dict[str, list[float]] = {}
    all_stage_timings: list[dict] = []

    console.print(f"Benchmarking {target.name} x {iterations} iterations...\n")

    run_dirs: list[Path] = []
    try:
        for i in range(iterations):
            console.print(f"  Run {i + 1}/{iterations}...", end="", flush=True)

            run_dir = Path(tempfile.mkdtemp(prefix=f"sigil_bench_{i}_"))
            run_dirs.append(run_dir)
            config = StripperConfig(
                target=target,
                out_dir=run_dir,
                decompiler_path=decompiler,
                allow_dis_fallback=True,
            )
            stripper = GenericPythonStripper(config)

            _t = time.perf_counter()
            result = stripper.run_pipeline(on_progress=lambda p, m: None)
            total = time.perf_counter() - _t

            if result.stage_timings:
                for stage, dur in result.stage_timings.items():
                    all_timings.setdefault(stage, []).append(dur)
            else:
                all_timings.setdefault("total", []).append(total)

            all_stage_timings.append(result.stage_timings or {"total": total})

            mark = "[green]ok[/green]" if result.success else "[red]fail[/red]"
            console.print(f" {mark} ({total:.2f}s)")

        # Summary table
        table = Table(title=f"Benchmark: {target.name} ({iterations} runs)",
                      show_header=True, header_style="bold cyan")
        table.add_column("Stage", style="cyan")
        table.add_column("Mean", justify="right")
        table.add_column("Std Dev", justify="right")
        table.add_column("Min", justify="right")
        table.add_column("Max", justify="right")

        for stage in sorted(all_timings.keys()):
            vals = all_timings[stage]
            mean_v = statistics.mean(vals)
            std_v = statistics.stdev(vals) if len(vals) > 1 else 0
            table.add_row(
                stage,
                f"{mean_v:.3f}s",
                f"{std_v:.3f}s",
                f"{min(vals):.3f}s",
                f"{max(vals):.3f}s",
            )

        console.print()
        console.print(table)

        if all_timings.get("total"):
            total_mean = statistics.mean(all_timings["total"])
            console.print(f"\n[bold]Mean total: {total_mean:.2f}s[/bold]")
    finally:
        # Clean up benchmark run dirs on every exit path (don't litter the CWD
        # even if run_pipeline raises — these targets routinely fail mid-pipeline).
        for d in run_dirs:
            shutil.rmtree(d, ignore_errors=True)


# ── Batch processing ─────────────────────────────────────────────────────
# Added by autonomous_68h.py — Workflow 5, Phase 2

@app.command("batch")
def batch_cmd(
    targets_file: Annotated[Path, typer.Argument(help="Text file with one target path per line.")],
    out_dir: Annotated[Path, typer.Option("--out", "-o", help="Output directory.")] = Path("./batch_out"),
    decompiler: Annotated[
        Optional[Path],
        typer.Option("--decompiler", help="Path to pycdc binary."),
    ] = None,
    llm: Annotated[
        Optional[str],
        typer.Option("--llm", help="LLM backend for cleanup."),
    ] = None,
) -> None:
    """Batch-process multiple targets from a file list.

    Reads one target path per line from TARGETS_FILE and runs
    sigil strip on each, writing results to OUT_DIR.
    """
    from pyglimmer_toolkit.core.generic_python_stripper import (
        GenericPythonStripper, StripperConfig,
    )

    if not targets_file.exists():
        console.print(f"[red]Targets file not found: {targets_file}[/red]")
        raise typer.Exit(code=1)

    targets = [
        Path(l.strip())
        for l in targets_file.read_text(encoding="utf-8").splitlines()
        if l.strip() and not l.startswith("#")
    ]

    if not targets:
        console.print("[yellow]No targets found.[/yellow]")
        raise typer.Exit(code=0)

    out_dir.mkdir(parents=True, exist_ok=True)
    console.print(f"Batch processing {len(targets)} targets -> {out_dir}\n")

    results = {"success": 0, "failed": 0, "skipped": 0}
    for i, target in enumerate(targets):
        if not target.exists():
            console.print(f"  [yellow]SKIP[/yellow] {target} (not found)")
            results["skipped"] += 1
            continue

        console.print(f"  [{i + 1}/{len(targets)}] {target.name}...", end="", flush=True)
        try:
            config = StripperConfig(
                target=target,
                out_dir=out_dir / target.stem,
                decompiler_path=decompiler,
                llm_backend=llm,
            )
            stripper = GenericPythonStripper(config)
            result = stripper.run_pipeline(on_progress=lambda p, m: None)
            mark = "[green]OK[/green]" if result.success else "[red]FAIL[/red]"
            console.print(f" {mark}")
            results["success" if result.success else "failed"] += 1
        except Exception as exc:
            console.print(f" [red]ERROR[/red] {exc}")
            results["failed"] += 1

    console.print(f"\n[bold]Batch complete:[/bold] {results}")

# ── Rule introspection ───────────────────────────────────────────────────
# Added by autonomous_68h.py — Workflow 5, Phase 3

@app.command("rule-info")
def rule_info_cmd(
    rule: Annotated[
        Optional[str],
        typer.Option("--rule", "-r", help="Show details for a specific rule ID."),
    ] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show full classify_uncached() source (requires --rule).")] = False,
) -> None:
    """Inspect name recovery rules.

    Lists all classification rules with their IDs and descriptions.
    Use --rule RULE_ID to see a specific rule's source.
    """
    try:
        # W1 cache note: the rules live in classify_uncached; the cached
        # `classify` wrapper has no return tuples for the regex to find.
        from pyglimmer_toolkit.core._name_recovery import classify_uncached
        import inspect
    except ImportError:
        console.print("[red]_name_recovery not available.[/red]")
        raise typer.Exit(code=1)

    if rule:
        # Show specific rule
        try:
            src = inspect.getsource(classify_uncached)
            lines = src.splitlines()
            # Find the rule in the source
            found = False
            for i, line in enumerate(lines):
                if rule in line:
                    start = max(0, i - 2)
                    end = min(len(lines), i + 5)
                    for j in range(start, end):
                        prefix = "[bold yellow]>[/bold yellow]" if j == i else " "
                        console.print(f"{prefix} {j + 1:4d}  {lines[j]}")
                    found = True
                    console.print()  # blank line between matches
            if not found:
                console.print(f"[yellow]Rule '{rule}' not found in classify_uncached() source.[/yellow]")
                console.print("Use without --rule to list all rules.")
            if verbose:
                console.print("\n[bold]Full classify_uncached() source:[/bold]")
                console.print(src)
        except (OSError, TypeError):
            console.print(f"[red]Could not get source for rule '{rule}'.[/red]")
    else:
        # List all rules
        table = Table(title="Name Recovery Rules", show_header=True, header_style="bold cyan")
        table.add_column("Rule ID", style="cyan", no_wrap=True)
        table.add_column("New Name", style="green")
        table.add_column("Description", style="white")

        # Extract rule IDs from classify_uncached source
        try:
            src = inspect.getsource(classify_uncached)
            for m in re.finditer(r'return\s+"(\w+)",\s*"(\w+)"', src):
                new_name, rule_id = m.group(1), m.group(2)
                # Find the comment/description above this return
                pos = m.start()
                context = src[max(0, pos - 200):pos]
                desc_m = re.search(r'#.*?(\n|$)', context)
                desc = desc_m.group(0).strip("# \n") if desc_m else ""
                if desc:
                    table.add_row(rule_id, new_name, desc)
                else:
                    table.add_row(rule_id, new_name, "")
        except (OSError, TypeError):
            table.add_row("[red]error[/red]", "", "Could not inspect source")

        console.print(table)
        console.print(f"\n[dim]Source: {inspect.getfile(classify_uncached)}[/dim]")

# ── Cache management ──────────────────────────────────────────────────────
# Added by autonomous_68h.py — Workflow 2, Phase 3

@app.command("cache")
def cache_cmd(
    action: Annotated[str, typer.Argument(help="Action: stats, clear, path")] = "stats",
) -> None:
    """Manage the decompiler result cache.

    stats   — show cache size, entry count, tool breakdown
    clear   — invalidate all cache entries
    path    — print the cache directory location
    """
    try:
        from pyglimmer_toolkit.core.cache import DecompilerCache
    except ImportError:
        console.print("[red]Cache module not available.[/red]")
        raise typer.Exit(code=1)

    cache = DecompilerCache()

    if action == "path":
        console.print(f"Cache dir: {cache.cache_dir}")
        raise typer.Exit(code=0)

    if action == "clear":
        n = len(cache)
        cache.invalidate()
        console.print(f"[green]Cleared {n} cache entries.[/green]")
        raise typer.Exit(code=0)

    # default: stats
    stats = cache.stats()
    table = Table(title="Decompiler Cache", show_header=True, header_style="bold cyan")
    table.add_column("Metric", style="cyan")
    table.add_column("Value")
    table.add_row("Entries", str(stats["entries"]))
    table.add_row("Size", f"{stats['size_mb']} MB")
    table.add_row("Cache dir", stats["cache_dir"])
    for tool, count in stats.get("tools", {}).items():
        table.add_row(f"  {tool}", str(count))
    console.print(table)

@app.command("gui")
def gui_cmd() -> None:
    """Launch the Majestic Sigil GUI."""
    from pyglimmer_toolkit.gui.main import main as gui_main
    raise typer.Exit(code=gui_main())


def cli_entry() -> int:
    """Synchronous entry point used by both __main__.py and the script."""
    try:
        app()
        return 0
    except SystemExit as e:
        return int(e.code or 0)


if __name__ == "__main__":
    sys.exit(cli_entry())
