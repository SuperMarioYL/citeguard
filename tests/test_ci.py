"""Tests for the v0.2.0 CI-mode helpers + CLI integration.

Covers:
* changed-file fixture loading + glob filtering (path filter behaviour)
* the §2b exit-code contract across the three fail-on thresholds
* GitHub workflow-command annotation formatting (incl. escape rules)
* job-summary Markdown shape
* end-to-end CLI dispatch (clean PR → exit 0; bad PR with ``fail-on: miss`` → exit 1)
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest
from click.testing import CliRunner

from citeguard import ci as ci_mod
from citeguard import cli as cli_mod
from citeguard.cli import main as cli_main
from citeguard.models import Citation, ContextSpan, NearestMatch, VerifyResult

FIXTURES = Path(__file__).parent / "fixtures"


# ---------- changed-file fixture + glob filter -----------------------------


def test_load_changed_files_skips_blank_and_comments():
    paths = ci_mod.load_changed_files(FIXTURES / "pr_diff_sample.txt")
    assert "docs/architecture.md" in paths
    assert "paper.tex" in paths
    assert "assets/logo.png" in paths
    # comments + blank lines stripped
    assert not any(p.startswith("#") for p in paths)
    assert "" not in paths


def test_filter_paths_default_glob_keeps_text_drops_binary():
    paths = ci_mod.load_changed_files(FIXTURES / "pr_diff_sample.txt")
    kept = ci_mod.filter_paths(paths, "**/*.pdf,**/*.tex,**/*.md")
    assert "paper.tex" in kept
    assert "docs/architecture.md" in kept
    assert "README.md" in kept
    assert "assets/logo.png" not in kept
    assert "src/citeguard/cli.py" not in kept


def test_filter_paths_empty_glob_keeps_all():
    paths = ["a.py", "docs/b.md"]
    assert ci_mod.filter_paths(paths, "") == paths
    assert ci_mod.filter_paths(paths, "   ") == paths


def test_filter_paths_handles_top_level_files():
    # ``**/*.md`` must match ``README.md`` (top-level, no directory prefix)
    assert "README.md" in ci_mod.filter_paths(["README.md"], "**/*.md")


# ---------- exit-code contract (§2b) ---------------------------------------


def _make_results(hits: int, misses: int, degraded: int) -> list[VerifyResult]:
    out: list[VerifyResult] = []
    for i in range(hits):
        out.append(
            VerifyResult(
                citation=Citation(raw_text="x", kind="doi", identifier=f"10.1/h{i}"),
                status="hit",
                registry="openalex",
                evidence_url="u",
            )
        )
    for i in range(misses):
        out.append(
            VerifyResult(
                citation=Citation(raw_text="x", kind="arxiv", identifier=f"9999.{i:05d}"),
                status="miss",
                registry="arxiv",
            )
        )
    for i in range(degraded):
        out.append(
            VerifyResult(
                citation=Citation(raw_text="x", kind="cve", identifier=f"CVE-2099-{i}"),
                status="degraded",
                registry="nvd",
                note="timeout",
            )
        )
    return out


def test_fail_on_none_always_passes():
    assert ci_mod.should_fail(_make_results(0, 5, 5), fail_on="none", max_misses=0) is False


def test_fail_on_miss_triggers_above_threshold():
    results = _make_results(0, 2, 0)
    assert ci_mod.should_fail(results, fail_on="miss", max_misses=0) is True
    assert ci_mod.should_fail(results, fail_on="miss", max_misses=1) is True
    assert ci_mod.should_fail(results, fail_on="miss", max_misses=2) is False


def test_fail_on_miss_ignores_degraded():
    # 0 misses + 5 degraded should pass under ``fail-on: miss``
    results = _make_results(3, 0, 5)
    assert ci_mod.should_fail(results, fail_on="miss", max_misses=0) is False


def test_fail_on_degraded_counts_both():
    results = _make_results(0, 1, 1)
    # 2 combined > max_misses=0 → fail
    assert ci_mod.should_fail(results, fail_on="degraded", max_misses=0) is True
    assert ci_mod.should_fail(results, fail_on="degraded", max_misses=2) is False


def test_fail_on_unknown_raises():
    with pytest.raises(ValueError):
        ci_mod.should_fail([], fail_on="bogus", max_misses=0)


# ---------- workflow-command annotations -----------------------------------


def test_render_annotations_silent_on_hits():
    assert ci_mod.render_annotations(_make_results(3, 0, 0)) == []


def test_render_annotations_error_for_miss_warning_for_degraded():
    results = _make_results(0, 1, 1)
    lines = ci_mod.render_annotations(results)
    assert len(lines) == 2
    assert any(line.startswith("::error") and "fabricated citation" in line for line in lines)
    assert any(line.startswith("::warning") and "registry degraded" in line for line in lines)


def test_render_annotations_includes_file_when_span_present():
    citation = Citation(
        raw_text="arXiv:9999.00001",
        kind="arxiv",
        identifier="9999.00001",
        context_span=ContextSpan(file="paper.tex", start=10, end=27),
    )
    result = VerifyResult(citation=citation, status="miss", registry="arxiv")
    line = ci_mod.render_annotations([result])[0]
    assert "file=paper.tex" in line


# ---------- v0.8.0: feature-line-precise-annotations ---------------------
#
# Annotations previously emitted only `file=` (ci.py:134-136), so GitHub showed
# a file-level marker with no line anchor.  ContextSpan now carries a 1-based
# line populated at extraction time, and render_annotations emits `line=` when
# present (omitting it when absent, preserving v0.7 behaviour).


def test_render_annotations_include_line_when_span_has_line():
    citation = Citation(
        raw_text="arXiv:9999.00001",
        kind="arxiv",
        identifier="9999.00001",
        context_span=ContextSpan(file="paper.tex", start=10, end=27, line=2),
    )
    result = VerifyResult(citation=citation, status="miss", registry="arxiv")
    line = ci_mod.render_annotations([result])[0]
    assert "file=paper.tex" in line
    assert "line=2" in line


def test_render_annotations_omit_line_when_span_has_none():
    citation = Citation(
        raw_text="arXiv:9999.00001",
        kind="arxiv",
        identifier="9999.00001",
        context_span=ContextSpan(file="paper.tex", start=10, end=27),
    )
    result = VerifyResult(citation=citation, status="miss", registry="arxiv")
    line = ci_mod.render_annotations([result])[0]
    assert "file=paper.tex" in line
    assert "line=" not in line


def test_extract_populates_line_number():
    # The arXiv ID is on the second line of a multi-line document.
    from citeguard.extract import extract_citations

    text = "line one has no citation\nsee arXiv:1706.03762 here\n"
    citations = extract_citations(text, source="paper.md")
    arxiv = [c for c in citations if c.kind == "arxiv"]
    assert arxiv and arxiv[0].context_span is not None
    assert arxiv[0].context_span.line == 2


def test_render_annotations_escapes_newlines_and_percent():
    citation = Citation(raw_text="x", kind="cve", identifier="CVE-2099-1")
    result = VerifyResult(
        citation=citation,
        status="degraded",
        registry="nvd",
        note="rate-limit 50%\nretry later",
    )
    line = ci_mod.render_annotations([result])[0]
    assert "50%25" in line
    assert "%0A" in line


def test_render_annotations_appends_nearest_match_when_present():
    citation = Citation(raw_text="x", kind="doi", identifier="10.9/x")
    result = VerifyResult(
        citation=citation,
        status="miss",
        registry="openalex",
        nearest_matches=[NearestMatch(title="close", identifier="10.9/y", distance=2)],
    )
    line = ci_mod.render_annotations([result])[0]
    assert "nearest match" in line
    assert "10.9/y" in line


# ---------- job-summary Markdown -------------------------------------------


def test_render_job_summary_includes_verdict_and_sticky_marker():
    results = _make_results(1, 1, 0)
    md = ci_mod.render_job_summary(results, fail_on="miss", max_misses=0, failed=True)
    assert "[**FAIL**]" in md
    assert "fail-on: miss" in md
    assert "1 hit · 1 miss · 0 degraded" in md
    assert "<!-- citeguard:sticky -->" in md
    # markdown table header
    assert "| Status | Kind | Identifier | Registry |" in md


def test_render_job_summary_handles_empty_results():
    md = ci_mod.render_job_summary([], fail_on="none", max_misses=0, failed=False)
    assert "no citations found" in md
    assert "[**PASS**]" in md


# ---------- CLI end-to-end (click runner) ----------------------------------


def _write_diff_file(tmp_path: Path, contents: list[str]) -> Path:
    p = tmp_path / "changed.txt"
    p.write_text("\n".join(contents) + "\n", encoding="utf-8")
    return p


def test_cli_ci_clean_pr_exits_zero(tmp_path, monkeypatch):
    """A PR whose changed files contain no citations passes regardless of fail-on."""
    no_cites = tmp_path / "notes.md"
    no_cites.write_text("# release notes\n\nNo citations here.\n", encoding="utf-8")
    diff = _write_diff_file(tmp_path, [str(no_cites)])

    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        [
            "--changed-only",
            str(diff),
            "--fail-on",
            "miss",
            "--paths",
            "**/*.md",
            "--no-cache",
        ],
    )
    assert result.exit_code == ci_mod.EXIT_PASS, result.output


def test_cli_ci_missing_changed_file_emits_warning_not_failure(tmp_path):
    diff = _write_diff_file(tmp_path, ["does_not_exist.md"])
    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        [
            "--changed-only",
            str(diff),
            "--fail-on",
            "miss",
            "--paths",
            "**/*.md",
            "--no-cache",
            "--no-annotations",
        ],
    )
    # No citations gathered → pass under any fail-on setting.
    assert result.exit_code == ci_mod.EXIT_PASS, result.output


def test_cli_ci_writes_summary_when_requested(tmp_path):
    md_path = tmp_path / "clean.md"
    md_path.write_text("Empty.", encoding="utf-8")
    diff = _write_diff_file(tmp_path, [str(md_path)])
    summary = tmp_path / "summary.md"

    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        [
            "--changed-only",
            str(diff),
            "--fail-on",
            "none",
            "--paths",
            "**/*.md",
            "--summary-out",
            str(summary),
            "--no-cache",
        ],
    )
    assert result.exit_code == ci_mod.EXIT_PASS
    assert summary.exists()
    assert "CiteGuard report" in summary.read_text(encoding="utf-8")


def test_cli_ci_writes_github_output(tmp_path, monkeypatch):
    md_path = tmp_path / "clean.md"
    md_path.write_text("nothing.", encoding="utf-8")
    diff = _write_diff_file(tmp_path, [str(md_path)])
    gh_out = tmp_path / "github_output.txt"
    gh_out.touch()
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh_out))

    runner = CliRunner()
    runner.invoke(
        cli_main,
        [
            "--changed-only",
            str(diff),
            "--fail-on",
            "none",
            "--paths",
            "**/*.md",
            "--no-cache",
        ],
    )
    body = gh_out.read_text(encoding="utf-8")
    assert "hit=" in body
    assert "miss=" in body
    assert "failed=false" in body


def test_cli_usage_error_for_missing_input_path():
    runner = CliRunner()
    result = runner.invoke(cli_main, ["/path/that/definitely/does/not/exist.pdf"])
    assert result.exit_code == ci_mod.EXIT_USAGE


# ---------- v0.5.0->v0.7.0: fix-action-version-pin-stale-again ----------------
#
# The composite Action's `version` input defaulted to a stale tag, so the
# Install step ran `pipx install "citeguard==<old>"` predating the current
# correctness fixes, and the same stale `@v<old>` pin was duplicated in the
# example workflow + both READMEs. The original v0.5.0 guard hardcoded the
# expected value and used a regex that only flagged v0.0-v0.4, so a
# one-release-behind pin shipped green. These guards now DERIVE the shipped
# version from pyproject.toml and reject any pin below it, so the next drift
# fails the gate instead of silently passing.

_REPO_ROOT = Path(__file__).resolve().parent.parent
_PYPROJECT = _REPO_ROOT / "pyproject.toml"


def _shipped_version() -> str:
    """The version the Action default + consumer-facing pins must track."""
    data = tomllib.loads(_PYPROJECT.read_text(encoding="utf-8"))
    return data["project"]["version"]


def test_action_version_default_tracks_shipped_version():
    shipped = _shipped_version()
    action = (_REPO_ROOT / "action.yml").read_text(encoding="utf-8")
    assert f'default: "{shipped}"' in action, (
        f"action.yml `version` input default is stale (expected {shipped})"
    )


def test_no_stale_citeguard_action_pin_in_consumer_facing_files():
    shipped = _shipped_version()
    # Widen from the old [0-4] range so a stale v0.5+ pin is no longer
    # invisible. Each matched pin must equal the shipped version — a
    # one-release-behind pin fails the gate.
    # v0.8.0: widen from `v0\.[0-9]\.\d+` (single-digit minor, a no-op at
    # v0.10.0+) to `v\d+\.\d+\.\d+` so the consumer-facing-pin guard survives
    # multi-digit versions and still rejects any pin below the shipped version.
    pin = re.compile(r"citeguard@v\d+\.\d+\.\d+")
    expected = f"citeguard@v{shipped}"
    for rel in ("action.yml", "examples/citeguard-action.yml", "README.md", "README.en.md"):
        body = (_REPO_ROOT / rel).read_text(encoding="utf-8")
        stale = [m.group(0) for m in pin.finditer(body) if m.group(0) != expected]
        assert not stale, f"stale citeguard action pin in {rel}: {stale}"


# ---------- v0.9.0: fix-cli-subcommand-dispatch ----------------------------
#
# ``citeguard extract PATH`` / ``citeguard verify PATH`` are documented
# sub-command forms, but click parses the group's own parameters before
# resolving the sub-command: the optional ``[PATH]`` argument swallowed the
# literal ``extract`` token and the file argument was then rejected as
# "No such command" (exit 2).  Verified on click 8.1.8 and 8.5.0 — the forms
# never worked.  The group now skips the PATH argument when the first raw
# argument names a real sub-command.


def test_cli_dispatches_documented_extract_subcommand():
    runner = CliRunner()
    result = runner.invoke(cli_main, ["extract", str(FIXTURES / "bug_report.md")])
    assert result.exit_code == 0
    # m1 contract: structured citations as JSON, no network.
    assert '"kind":"cve"' in result.output


def test_cli_default_form_still_consumes_path():
    # Regression guard for the skip-path: without a sub-command token the
    # default `citeguard PATH` form must keep consuming PATH (usage error, not
    # "No such command").
    runner = CliRunner()
    result = runner.invoke(cli_main, ["/path/that/definitely/does/not/exist.pdf"])
    assert result.exit_code == ci_mod.EXIT_USAGE
    assert "does not exist" in result.output


# ---------- v0.10.0: fix-io-errors-exit-2 ---------------------------------
#
# The documented exit-code contract is 0 pass / 1 threshold / 2 usage-or-IO
# error, and only the *input* side honoured it (_run_ci already caught OSError
# around the --changed-only read).  Every output side was unguarded, so an
# ordinary path mistake raised a traceback and exited 1 — indistinguishable
# from a threshold failure to the composite Action, whose Enforce step then
# fell through both guards (failed was never written) and reported a green
# check.  All five sites now print `error:` and return EXIT_USAGE.


def test_cli_ci_summary_out_io_error_exits_usage(tmp_path):
    # No citations in the changed file -> no network; the failure is the write.
    clean = tmp_path / "clean.md"
    clean.write_text("nothing to verify.", encoding="utf-8")
    diff = _write_diff_file(tmp_path, [str(clean)])

    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        [
            "--changed-only",
            str(diff),
            "--paths",
            "**/*.md",
            "--summary-out",
            str(tmp_path / "missing" / "summary.md"),
            "--no-cache",
        ],
    )
    assert result.exit_code == ci_mod.EXIT_USAGE
    assert "cannot write job summary" in result.output


def test_cli_ci_github_output_io_error_exits_usage(tmp_path, monkeypatch):
    clean = tmp_path / "clean.md"
    clean.write_text("nothing to verify.", encoding="utf-8")
    diff = _write_diff_file(tmp_path, [str(clean)])
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "missing" / "gh_output.txt"))

    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        ["--changed-only", str(diff), "--paths", "**/*.md", "--no-cache"],
    )
    assert result.exit_code == ci_mod.EXIT_USAGE
    assert "cannot write GITHUB_OUTPUT" in result.output


def test_cli_ci_unreadable_changed_entry_exits_usage(tmp_path):
    # A changed-file entry that exists but is a directory is an input I/O error.
    somedir = tmp_path / "somedir"
    somedir.mkdir()
    diff = _write_diff_file(tmp_path, [str(somedir)])

    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        ["--changed-only", str(diff), "--paths", "", "--no-cache"],
    )
    assert result.exit_code == ci_mod.EXIT_USAGE
    assert "cannot read changed file" in result.output


def test_cli_full_json_sidecar_io_error_exits_usage(tmp_path, monkeypatch):
    paper = tmp_path / "paper.md"
    paper.write_text("DOI: 10.1145/3460120.\n", encoding="utf-8")

    async def _no_network(citations, cache, concurrency=8):  # noqa: ARG001
        return []

    monkeypatch.setattr(cli_mod, "_verify_batch", _no_network)

    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        ["--json", str(tmp_path / "missing" / "out.json"), "--no-cache", str(paper)],
    )
    assert result.exit_code == ci_mod.EXIT_USAGE
    assert "cannot write JSON sidecar" in result.output


def test_cli_full_markdown_report_io_error_exits_usage(tmp_path, monkeypatch):
    paper = tmp_path / "paper.md"
    paper.write_text("DOI: 10.1145/3460120.\n", encoding="utf-8")

    async def _no_network(citations, cache, concurrency=8):  # noqa: ARG001
        return []

    monkeypatch.setattr(cli_mod, "_verify_batch", _no_network)

    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        ["--md", str(tmp_path / "missing" / "out.md"), "--no-cache", str(paper)],
    )
    assert result.exit_code == ci_mod.EXIT_USAGE
    assert "cannot write Markdown report" in result.output


# ---------- v0.10.0: fix-markdown-cell-escaping (job summary) -------------


def test_job_summary_escapes_pipe_and_newline_in_degraded_note():
    result = VerifyResult(
        citation=Citation(raw_text="10.1/x", kind="doi", identifier="10.1/x"),
        status="degraded",
        registry="openalex",
        note="HTTP error | timeout\nsecond line",
    )
    summary = ci_mod.render_job_summary([result], fail_on="degraded", max_misses=0, failed=True)
    assert "HTTP error \\| timeout second line" in summary
    assert "\nsecond line" not in summary


# ---------- v0.11.0: fix-verify-json-io-error-exit-2 -----------------------
#
# cmd_verify called report.write_json without the try/except OSError guard that
# _run_full uses, so a bad --json path exited 1 with a traceback instead of the
# documented exit 2 (usage-or-IO).  Exit 1 is indistinguishable from a threshold
# failure to the composite Action.


def test_cli_verify_json_io_error_exits_usage(tmp_path, monkeypatch):
    paper = tmp_path / "paper.md"
    paper.write_text("DOI: 10.1145/3460120.\n", encoding="utf-8")

    async def _no_network(citations, cache, concurrency=8):  # noqa: ARG001
        return []

    monkeypatch.setattr(cli_mod, "_verify_batch", _no_network)

    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        ["verify", str(paper), "--json", str(tmp_path / "missing" / "out.json"), "--no-cache"],
    )
    assert result.exit_code == ci_mod.EXIT_USAGE
    assert "cannot write JSON sidecar" in result.output


def test_cli_verify_json_writes_sidecar_when_path_is_valid(tmp_path, monkeypatch):
    paper = tmp_path / "paper.md"
    paper.write_text("DOI: 10.1145/3460120.\n", encoding="utf-8")

    async def _no_network(citations, cache, concurrency=8):  # noqa: ARG001
        return []

    monkeypatch.setattr(cli_mod, "_verify_batch", _no_network)

    out = tmp_path / "sidecar.json"
    runner = CliRunner()
    result = runner.invoke(cli_main, ["verify", str(paper), "--json", str(out), "--no-cache"])
    assert result.exit_code == 0, result.output
    assert out.exists()


# ---------- v0.11.0: fix-malformed-input-exit-2 ---------------------------
#
# PdfReader ran outside the per-page guard and pypdf's PyPdfError hierarchy is
# not OSError, so a malformed .pdf produced a traceback and exit 1 in every CLI
# form (default / extract / verify / --changed-only).  In CI mode exit 1 is read
# as a threshold failure and `failed` is never written, so the Action's Enforce
# step reported a green check — a false green.  Input parse errors now exit 2.


def _write_malformed_pdf(tmp_path: Path) -> Path:
    bad = tmp_path / "malformed.pdf"
    bad.write_text("this is not a pdf\n", encoding="utf-8")
    return bad


def test_cli_default_malformed_pdf_exits_usage(tmp_path):
    bad = _write_malformed_pdf(tmp_path)
    runner = CliRunner()
    result = runner.invoke(cli_main, [str(bad)])
    assert result.exit_code == ci_mod.EXIT_USAGE, result.output
    assert "cannot read" in result.output


def test_cli_extract_malformed_pdf_exits_usage(tmp_path):
    bad = _write_malformed_pdf(tmp_path)
    runner = CliRunner()
    result = runner.invoke(cli_main, ["extract", str(bad)])
    assert result.exit_code == ci_mod.EXIT_USAGE, result.output
    assert "cannot read" in result.output


def test_cli_ci_malformed_pdf_exits_usage(tmp_path):
    bad = _write_malformed_pdf(tmp_path)
    diff = _write_diff_file(tmp_path, [str(bad)])
    runner = CliRunner()
    result = runner.invoke(
        cli_main,
        ["--changed-only", str(diff), "--paths", "**/*.pdf", "--no-cache"],
    )
    assert result.exit_code == ci_mod.EXIT_USAGE, result.output
    assert "cannot read changed file" in result.output
