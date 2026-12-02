"""Terminal red/green table + JSON / Markdown exporters."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.text import Text

from citeguard import __version__
from citeguard.models import VerifyResult

_STATUS_GLYPH = {"hit": "✓", "miss": "✗", "degraded": "?"}
_STATUS_STYLE = {"hit": "bold green", "miss": "bold red", "degraded": "bold yellow"}


def _shorten(s: str, n: int = 60) -> str:
    s = s.replace("\n", " ").strip()
    return s if len(s) <= n else s[: n - 1] + "…"


def md_cell(text: str) -> str:
    """Escape one value for a Markdown table cell.

    The Markdown exporters interpolate registry-supplied text (nearest-match
    titles, degraded notes that embed exception strings) into `|`-delimited
    rows.  A `|` in that text opens an extra column and a newline ends the row,
    corrupting the table a reviewer is meant to read — the same untrusted-text
    problem the terminal renderer already handles by building a plain
    `rich.text.Text`.  Collapse CR/LF to spaces and backslash-escape pipes so
    registry output cannot restructure the table.

    Backslash is Markdown's own escape character, so it has to be doubled
    *before* the pipe is escaped.  Escaping the pipe first turns an existing
    `\\|` into `\\\\|` (an even backslash run followed by a pipe), which GFM
    parses as a literal backslash plus an *unescaped* column separator — the
    row breaks anyway.  Registry titles routinely carry backslashes (LaTeX
    math such as `\\alpha`).
    """
    escaped = (
        text.replace("\r\n", " ")
        .replace("\n", " ")
        .replace("\r", " ")
        .replace("\\", "\\\\")
        .replace("|", "\\|")
    )
    return escaped


def render_terminal(results: Iterable[VerifyResult], console: Console | None = None) -> None:
    """Print a `rich` table summarising every :class:`VerifyResult`."""
    console = console or Console()
    results = list(results)

    table = Table(show_lines=False, expand=True, header_style="bold")
    table.add_column("", width=2, justify="center")
    table.add_column("Kind", width=10)
    table.add_column("Identifier", overflow="fold", min_width=20)
    table.add_column("Registry", width=10)
    table.add_column("Evidence / nearest match", overflow="fold")

    for r in results:
        glyph = Text(_STATUS_GLYPH[r.status], style=_STATUS_STYLE[r.status])
        # Evidence cells carry registry-supplied text (nearest-match titles,
        # degraded notes that embed exception strings).  Handing that to rich as
        # a raw string means it is interpreted as console markup: a title like
        # "[poster] a study of things" silently loses the bracketed token, and
        # markup-style tokens would restyle the report.  Build a plain Text so
        # registry output renders verbatim; the degraded note keeps its yellow
        # emphasis via the Text style rather than an inline markup wrapper.
        evidence = Text(r.evidence_url or "")
        if r.status == "miss" and r.nearest_matches:
            evidence = Text(
                "\n".join(
                    f"≈ {_shorten(m.title, 40)}  ({m.identifier})  d={m.distance}"
                    for m in r.nearest_matches
                )
            )
        if r.status == "degraded" and r.note:
            evidence = Text(r.note, style="yellow")
        table.add_row(glyph, r.citation.kind, r.citation.identifier, r.registry, evidence)

    console.print(table)

    hit = sum(1 for r in results if r.status == "hit")
    miss = sum(1 for r in results if r.status == "miss")
    degraded = sum(1 for r in results if r.status == "degraded")
    summary = Text(
        f"{hit} hit · ",
        style="bold green",
    )
    summary.append(f"{miss} miss", style="bold red")
    summary.append(" · ", style="dim")
    summary.append(f"{degraded} degraded", style="bold yellow")
    console.print(summary)


def to_json(results: Iterable[VerifyResult]) -> str:
    """Stable JSON sidecar.  Schema is `{generator, results:[VerifyResult]}`."""
    payload = {
        "generator": f"citeguard/{__version__}",
        "results": [r.model_dump(mode="json") for r in results],
    }
    return json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False)


def to_markdown(results: Iterable[VerifyResult]) -> str:
    """Markdown report suitable for pasting into a PR or issue."""
    lines: list[str] = [
        "# CiteGuard report",
        "",
        "| Status | Kind | Identifier | Registry | Evidence / nearest match |",
        "| :---: | :--- | :--- | :--- | :--- |",
    ]
    results = list(results)
    for r in results:
        glyph = {"hit": "✓", "miss": "✗", "degraded": "?"}[r.status]
        if r.status == "miss" and r.nearest_matches:
            evidence = "<br>".join(
                f"≈ {_shorten(m.title, 50)} (`{m.identifier}`, d={m.distance})"
                for m in r.nearest_matches
            )
        elif r.status == "degraded" and r.note:
            evidence = r.note
        else:
            evidence = r.evidence_url or ""
        lines.append(
            f"| {glyph} | {r.citation.kind} | `{md_cell(r.citation.identifier)}`"
            f" | {md_cell(r.registry)} | {md_cell(evidence)} |"
        )

    hit = sum(1 for r in results if r.status == "hit")
    miss = sum(1 for r in results if r.status == "miss")
    degraded = sum(1 for r in results if r.status == "degraded")
    lines.extend(["", f"**{hit} hit · {miss} miss · {degraded} degraded**", ""])
    return "\n".join(lines)


def write_json(results: Iterable[VerifyResult], path: Path) -> None:
    path.write_text(to_json(results), encoding="utf-8")


def write_markdown(results: Iterable[VerifyResult], path: Path) -> None:
    path.write_text(to_markdown(results), encoding="utf-8")
