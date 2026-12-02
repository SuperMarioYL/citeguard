# Changelog

All notable changes to CiteGuard will be documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); semver per
[SemVer 2.0](https://semver.org/).

## [0.11.0] — 2026-12-03

Correctness release.  Four fixes from the autonomous grill's deep read of the
shipped v0.10.0 source, each empirically reproduced against the shipped tree,
plus the version lockstep and a refreshed demo record.  Three of the four sit
directly on CiteGuard's core promise — a verification record a reviewer can
trust and a CI check that fails closed rather than silently turning green.  No
new audience / distribution channel / out-of-scope expansion.

### Fixed
- **Markdown table cells escape the backslash before the pipe**
  (`fix-markdown-cell-backslash-escape`).  v0.10.0 made registry-supplied text
  safe against `|` and newlines, but `md_cell` never escaped the backslash that
  is Markdown's own escape character: text already containing `\|` became
  `\\|` (an even backslash run plus a pipe), which GFM parses as a literal
  backslash followed by an *unescaped* column separator, so the row split
  anyway.  A registry title carrying LaTeX math makes this reachable.
  Reproduced on v0.10.0: `md_cell(r"a \| b")` returned `a \\| b` (5 GFM cells
  instead of 4).  The helper now doubles backslashes first, then escapes pipes,
  so `to_markdown` and `render_job_summary` both inherit the corrected rule.
- **`citeguard verify --json` exits 2 on a write error** (`fix-verify-json-io-error-exit-2`).
  v0.10.0 guarded every output side it knew about, but `cmd_verify` still called
  `report.write_json` unguarded: `citeguard verify paper.md --json
  /nonexistent/out.json` raised `FileNotFoundError` and exited 1 instead of the
  documented 2 (usage-or-IO).  Exit 1 is indistinguishable from a threshold
  failure to the composite Action.  The sidecar write now prints the same
  `error: cannot write JSON sidecar` line `_run_full` uses and exits 2.
- **A malformed PDF is a clean exit 2, not an exit-1 traceback**
  (`fix-malformed-input-exit-2`).  `PdfReader` ran outside the per-page guard
  and pypdf's `PyPdfError` hierarchy is not `OSError`, so a corrupt `.pdf`
  escaped as a traceback and exit 1 from the default form, `extract`, `verify`
  and `--changed-only`.  In CI mode exit 1 is read as a threshold failure and
  `failed` is never written, so the Action's Enforce step reported a green
  check — a false green.  Reproduced on v0.10.0: `citeguard bad.pdf` →
  `pypdf.errors.PdfStreamError: Stream has ended unexpectedly`, exit 1.  PDF
  parse failures are now translated to `OSError` at the extractor boundary and
  every CLI input call site maps `OSError` to `EXIT_USAGE`.
- **`owner/repo#N` shortcuts extract in punctuation context**
  (`fix-parenthesized-gh-issue-anchor`).  The bare shortcut was left-anchored
  to only start-of-string or whitespace, so the way prose punctuates a
  reference — `(owner/repo#123)`, `[owner/repo#12]`, `` `owner/repo#5` ``,
  `"owner/repo#7"` — produced zero citations and was silently dropped.
  Reproduced on v0.10.0: `extract_citations("(curl/curl#12604)")` → `[]`.  The
  guard now rejects only path/identifier characters (`(?<![\w./-])`); the v0.4
  over-match class (`10.1145/3460120#2`, `build/results/table#3`,
  `example.com/docs#2`) stays rejected, verified against every case in
  `tests/fixtures/gh_issue_overmatch.jsonl`.

### Changed
- **Every version surface moves to 0.11.0 in lockstep, and the demo record is
  refreshed** (`quality-version-lockstep-0-11-0`).  pyproject, `__init__.py`,
  `action.yml`, both README badges, `web/site.json` (`content_version` and the
  demo `tag`) and the `docs/write_content.py` generator literals now agree, as
  do the consumer pins in `examples/citeguard-action.yml` and
  `docs/github-action.md`.  `docs/demo-results.json` was stale at 0.9.0; it (and
  its `web/assets/` copy) is re-recorded from a real `citeguard extract` run,
  with the verbatim output copied rather than fabricated.

## [0.10.0] — 2026-10-27

Correctness + release-hygiene release.  Three fixes from the autonomous grill's
deep read of the shipped v0.9.0 source, each empirically reproduced against the
shipped tree, plus a widened pre-flight gate.  Two of the three sit directly on
CiteGuard's promise that a verification record is trustworthy — an I/O error
must fail closed rather than be indistinguishable from a threshold failure, and
a citation that is present in the document must not be silently dropped.  No new
audience / distribution channel / out-of-scope expansion.

### Fixed
- **Report and summary I/O errors now exit 2 with a clean message instead of
  raising a traceback** (`fix-io-errors-exit-2`).  The documented exit-code
  contract is 0 pass / 1 threshold / 2 usage-or-IO error, and only the input
  side honoured it (`_run_ci` already caught `OSError` around the
  `--changed-only` read).  Every output side was unguarded, so an ordinary path
  mistake produced an unhandled traceback and exit 1:
  `citeguard --json /nonexistent/out.json paper.md` raised `FileNotFoundError`
  out of `cli.py:309` into `report.write_json`; the `--md` sidecar did the same
  at `cli.py:313`; CI mode raised at `cli.py:374` (`--summary-out`) and
  `cli.py:382` (`GITHUB_OUTPUT`); and a changed-file entry that exists but is a
  directory raised `IsADirectoryError` at `cli.py:348`.  Exit 1 is
  indistinguishable from a threshold failure to the composite Action, and
  because `failed` was never written to `GITHUB_OUTPUT` the Enforce step fell
  through both of its guards and reported a green check — the silent-green class
  v0.8.0 already repaired once.  All five sites now print the same `error:` line
  the other usage errors use and return `EXIT_USAGE`.
- **Lowercase and mixed-case CVE references are extracted**
  (`fix-cve-case-insensitive`).  `_CVE_RE` was the only identifier matcher in
  `extract.py` compiled without `re.IGNORECASE`, while its own citation builder
  already called `.upper()` — dead normalisation, because a case-sensitive
  `CVE-` prefix can never produce a non-uppercase match.  A bug report or
  advisory that writes `cve-2024-3094` or `Cve-2024-3094` produced zero
  citations: silently absent from stdout and from the JSON sidecar, never
  queried, never reported.  The matcher is now case-insensitive and those
  references collapse onto the canonical uppercase identifier.
- **Registry-supplied text is escaped in the Markdown report and job summary**
  (`fix-markdown-cell-escaping`).  v0.9.0 stopped rich markup in registry text
  from restyling the terminal table, but `to_markdown` (`report.py`) and
  `render_job_summary` (`ci.py`) still interpolated nearest-match titles,
  degraded notes and evidence URLs straight into `|`-delimited rows: a `|` in a
  title opened an extra column and a newline in a note ended the row and injected
  a bare line into the table.  The job summary is written to
  `$GITHUB_STEP_SUMMARY` and copied verbatim into the sticky PR comment.  Both
  Markdown tables now share one escaping rule owned by the report layer.

### Changed
- **Version surfaces move in lockstep, and the pre-flight gate now watches
  them** (`quality-version-lockstep-0-10-0`).  `scripts/check_version.py` gated
  `pyproject.toml`, `CHANGELOG.md`, `__init__.py` and `action.yml` but never read
  the README version badge or `web/site.json` `meta.content_version` — the two
  surfaces every prior release bumped by hand, and the two
  `docs/write_content.py` regenerates from hardcoded literals.  Editing only
  `README.md` left the gate green while the surfaces disagreed.  The gate now
  also asserts the README badge (both languages), the `write_content.py`
  generator literals and `site.json` `meta.content_version`, with a regression
  test over the real repository.

## [0.9.0] — 2026-09-21

Correctness release.  Three fixes from the autonomous grill's deep read of
the shipped v0.8.0 source, both empirically reproduced: the registry cache
served the first occurrence's file and line for a repeat of the same
identifier, and rich markup inside registry-supplied text was silently
swallowed by the terminal report.  Both sit directly on CiteGuard's core
promise — evidence links and source locations stay accurate in CLI and CI
reports.  No new audience / distribution channel / out-of-scope expansion.

### Fixed
- **A cache hit now carries the citation actually being verified, not the
  first occurrence's file and line** (`fix-cache-returns-wrong-file-span`).
  `RegistryCache` memoises `(kind, identifier) -> VerifyResult`, and the
  cached payload embeds the first occurrence's `context_span`.  `_verify_one`
  returned that result verbatim, so when the same identifier appeared in a
  second changed file (CI mode verifies every changed file in one batch
  without cross-file dedupe) the workflow-command annotation for it carried
  the FIRST file's `file=` and `line=` — landing the reviewer's inline
  annotation on the wrong location.  The same mechanism poisoned the JSON
  sidecar across runs: a cached identifier first verified from paper1.pdf
  made paper2.pdf.citeguard.json record a citation pointing at paper1.pdf.
  The cache hit now reuses the registry verdict (status, registry,
  evidence_url, nearest matches) but re-attaches the current citation, so
  each occurrence reports its own location.
- **Registry-supplied text renders verbatim in the terminal report**
  (`fix-report-markup-injection`).  `render_terminal` handed the evidence cell
  to `rich` as a raw string, which rich interprets as console markup: a
  nearest-match title like "[poster] a study of things" rendered as
  "a study of things" — the bracketed token was silently consumed, corrupting
  the "did you mean" hint the user is told to check, and markup-style tokens
  would restyle the report.  The evidence cell is now built as a plain
  `rich.text.Text` (markup disabled), with the degraded note keeping its
  yellow emphasis via the `Text` style instead of an inline wrapper, so
  registry output appears exactly as returned.
- **The documented `citeguard extract PATH` / `citeguard verify PATH`
  sub-command forms now work** (`fix-cli-subcommand-dispatch`).  The click
  group's optional `[PATH]` argument was parsed before sub-command
  resolution, so it swallowed the literal `extract` / `verify` token and the
  file argument was then rejected with "No such command" (exit 2) — the
  documented forms never worked, verified on click 8.1.8 and 8.5.0.  The
  group now skips the `PATH` argument when the first raw argument names a
  real sub-command; the default `citeguard PATH` form and the
  `--changed-only` CI form are untouched.

## [0.8.0] — 2026-09-05

Correctness + release-hygiene release.  v0.7.0 itself shipped with every
version string frozen at 0.6.0 (the exact drift class the last four releases
hardened) because the pre-flight gate only asked "does tag `v{py}` exist" and
never noticed the higher `v0.7.0` tag — so v0.8.0 closes that gate hole,
aligns the version strings, and fixes three more defects surfaced by the
autonomous grill.  No new audience / distribution channel / out-of-scope
expansion.

### Fixed
- **Version strings aligned to 0.8.0 and the gate no longer blind to a higher
  release tag** (`fix-version-strings-frozen-at-0.6.0`).  The git tag `v0.7.0`
  existed but `pyproject.toml`, `__init__.py`, `CHANGELOG.md`, `action.yml`,
  the example workflow and both READMEs all read `0.6.0`, so `citeguard
  --version` printed 0.6.0 and the composite Action installed
  `citeguard==0.6.0` on a v0.7.0 release.  `scripts/check_version.py` only
  checked "does tag `v{py}` exist" (v0.6.0 did, so it printed OK) and never
  detected the higher `v0.7.0` tag.  All version surfaces are bumped to 0.8.0
  and the gate now enumerates `vX.Y.Z` tags and fails when any is strictly
  greater than the declared version — the "tagged but not bumped" drift class
  can no longer pass `make lint`.  The consumer-facing-pin staleness regex is
  also widened from `v0\.[0-9]\.\d+` (single-digit minor, a no-op at v0.10.0+)
  to `v\d+\.\d+\.\d+`.
- **A hard usage / IO error (exit code 2) no longer turns the GitHub check
  green** (`fix-action-swallows-exit-code-2`).  `action.yml` ran the CLI as
  `citeguard ... || echo "exit code: $?"`, swallowing every non-zero exit, and
  the Enforce step only read `steps.run.outputs.failed`; `_run_ci` returns
  `EXIT_USAGE` (2) for an unreadable `--changed-only` file / missing input path
  WITHOUT writing `failed`, so a usage/IO error silently passed — violating the
  §2b contract that exit 2 always fails.  The Run step now captures the exit
  code and the Enforce step fails on exit 2, while the intentional exit-1
  threshold swallow (so the sticky comment + summary still post) is preserved.
- **The SQLite registry cache now fails soft** (`fix-cache-unhandled-sqlite-error`).
  `cache.get` / `cache.put` had no try/except; under the `asyncio.gather`
  fan-out (concurrency=8) a SQLite error (lock contention / corrupt DB /
  permissions) propagated out of `_verify_one`, cancelled every other task, and
  lost the whole citation batch — breaking the degrade-not-crash invariant every
  resolver already follows.  Cache errors now degrade to skip (get → None,
  put → no-op) so the citation is still verified live.
- **HTTP User-Agent derives from `__version__`** (`fix-stale-useragent-version-strings`).
  The Crossref and GitHub resolvers hardcoded `citeguard/0.1` in their
  User-Agent, frozen since v0.1 — the same single-source-of-truth violation
  v0.6.0 fixed for the JSON sidecar `generator`.  Both now send
  `citeguard/{__version__}` (Crossref keeps the contact URL for the polite pool).

### Added
- **GitHub inline annotations are now line-precise**
  (`feature-line-precise-annotations`).  Annotations previously emitted only
  `file=` so a reviewer saw which file had a fabricated citation but not which
  line.  `ContextSpan` now carries a 1-based `line` populated at extraction
  time, and `render_annotations` emits `line=` when present (omitting it when
  absent, preserving v0.7 behaviour), so a red fabricated-citation annotation
  anchors the reviewer to the exact source line.

## [0.6.0] — 2026-08-21

Correctness + release-hygiene release.  Three fix milestones from the
autonomous grill close defects that let CiteGuard freeze a false
fabricated-citation, ship a stale `citeguard --version`, and emit a JSON
sidecar that mis-reports its producing version — each erodes the
zero-false-alarm / version-consistency promise the last releases hardened.
No new audience / distribution channel / out-of-scope expansion.

### Fixed
- **An OpenAlex miss is no longer cached when the Crossref fallback was
  unreachable** (`fix-crossref-fallback-caches-miss-on-degraded`).
  `_verify_one` only upgraded on a Crossref `hit`; when Crossref was
  transiently unreachable (transport error / 5xx after the 3 tenacity
  retries) it returned `degraded`, the guard kept the OpenAlex `miss`, and
  `cache.put` froze it as a fabricated citation for the 7-day TTL — so a
  real Crossref-but-not-OpenAlex DOI became a false `miss` under
  `--fail-on miss` for a week whenever Crossref hiccupped during the
  fallback.  The fallback now emits a `degraded` result (registry
  `openalex`, note `OpenAlex miss; Crossref fallback unreachable`) so the
  cache (which refuses to persist `degraded`) retries both registries next
  run and the outcome stays advisory under `--fail-on miss` instead of a
  hard fabricated-citation miss.
- **`__version__` bumped to 0.6.0 and the version gate now covers it**
  (`fix-init-version-drift-vs-pyproject`).  `src/citeguard/__init__.py`
  was stuck at `0.4.0` while `pyproject.toml` / `CHANGELOG.md` were
  `0.5.0`, so `citeguard --version` on a 0.5.0 install printed `0.4.0`.
  The m6 `check_version.py` gate only compared pyproject ↔ CHANGELOG ↔
  git tag, never `__init__.py`, so the drift passed every gate.  The gate
  now also asserts `src/citeguard/__init__.py` `__version__` equals the
  pyproject version, catching this third drift source.
- **The JSON sidecar `generator` now tracks the package version**
  (`fix-json-sidecar-stale-generator-string`).  `report.to_json` hardcoded
  `"citeguard/0.2"`, so every `*.citeguard.json` sidecar claimed to be
  produced by citeguard 0.2 forever (stale across v0.3 / v0.4 / v0.5).  It
  now derives the value from `citeguard.__version__`; the README JSON
  snippets (zh + en) are refreshed to match.

### Not changed (still out of scope per `mvp_plan.md` §6)
- GitLab CI integration / CI component.
- SARIF output / GitHub code-scanning Security-tab integration.
- LLM-based extraction recall booster.

## [0.5.0] — 2026-08-01

Correctness + release-hygiene release.  Five fix milestones from the autonomous
grill (signal-harvest → bug-hunt on shipped v0.4.0 source → 4 parallel critics
PASS): the GitHub-Action version pin stops shipping pre-fix logic, two
extraction-regex false-positive holes close, PyPI trusted-publishing is wired,
and the post-ship Apache-2.0 license adoption is reconciled locally.  No new
audience / distribution channel / out-of-scope scope expansion.

### Fixed
- **Action version pin bumped off 0.2.0** (`fix-action-version-pin-stale`).
  The composite Action's `version` input defaulted to `0.2.0`, and the same
  stale `@v0.2.0` pin was duplicated in `examples/citeguard-action.yml`,
  `README.md`, and `README.en.md`.  v0.2.0 predates every v0.4.0 correctness
  fix, so the documented Action channel silently shipped the exact
  false-fabrication regressions v0.4.0 repaired.  The default is now `0.5.0`
  and all consumer-facing pins point at `@v0.5.0`.
- **DOIs followed by `?` or `#` are no longer truncated/dropped**
  (`fix-doi-truncated-before-query-fragment`).  `_DOI_RE`'s right-boundary
  lookahead admitted `.` but not `?`/`#`; a DOI suffix containing a `.` followed
  by `?`/`#` backtracked to the last `.` boundary and returned the truncated
  prefix (e.g. `10.1145/3460120.3484797?ref=x` → `10.1145/3460120`), and a
  no-`.` suffix was dropped entirely.  `?#` was added to the boundary class so
  the full DOI matches and stops at the query/fragment delimiter — this also
  makes the v0.4.0 resolver-side percent-encoding reachable for `?`/`#`.
- **The `gh_issue` shortcut no longer matches DOI fragments / domain paths**
  (`fix-gh-issue-overmatches-dot-owner`).  The owner character class admitted
  `.`, so a bare `10.1145/3460120#2` after whitespace (or `example.com/docs#2`)
  was mis-extracted as a `gh_issue` and dispatched to the GitHub REST API
  (404 → false `miss`/fabricated).  `.` was dropped from the OWNER class
  (`[A-Za-z0-9][A-Za-z0-9_-]{0,38}`); GitHub org/user names never contain
  dots, so no real `owner/repo#N` reference is lost.  The repo class keeps `.`.

### Changed — release hygiene
- **PyPI trusted-publishing repaired** (`repair-pypi-trusted-publishing`).
  v0.3.0/v0.4.0 never reached PyPI (latest = 0.2.0);
  `.github/workflows/release.yml` already wires
  `pypa/gh-action-pypi-publish@release/v1` with `permissions: id-token: write`
  and the `pypi` environment (no API token).  The remaining step is the one-time
  PyPI-side OIDC trusted-publisher enrollment on
  pypi.org/manage/account/publishing (external, non-code) — once confirmed, the
  next tag auto-publishes and `pipx install citeguard==0.5.0` resolves.
- **Apache-2.0 license reconciled locally** (`reconcile-apache2-license`).
  The 2026-07-20 Apache-2.0 adoption had landed GitHub-only (plan/source drift);
  the local build clone still carried MIT.  `LICENSE` is now the canonical
  Apache-2.0 text, `pyproject.toml` `[project].license` is `Apache-2.0` (and the
  trove classifier updated), and the README license badges / sections in both
  locales point at Apache-2.0.

## [0.4.0] — 2026-06-20

Correctness release.  Three false-positive defects let CiteGuard flag real,
verifiable citations as fabricated — exactly the failure mode that erodes
trust in a `--fail-on miss` CI gate.  Plus a pre-flight-gate extension that
generalises the v0.3 lint smoke test.

### Fixed
- **Crossref fallback is now wired in** (`fix-crossref-fallback-unwired`).
  `crossref_resolver` was imported on the surface but never invoked, so an
  OpenAlex 404 became an immediate `miss`.  DOIs that are live on Crossref but
  not yet backfilled into OpenAlex were reported as fabricated.  `_verify_one`
  now falls back to Crossref on an OpenAlex DOI miss and upgrades to `hit` when
  Crossref confirms; a `miss` is emitted only when both registries 404.  The
  post-fallback result is what gets cached.
- **DOIs are percent-encoded before the request path is built**
  (`fix-doi-not-url-encoded`).  The extraction regex admits URL-reserved chars
  (`?`, `#`, `;`); interpolating a raw DOI truncated the path at the query /
  fragment boundary, producing a malformed URL → spurious 404 → false
  fabrication.  Both `openalex` and `crossref` resolvers now wrap the DOI in
  `urllib.parse.quote(doi, safe="")`.
- **The `gh_issue` shortcut regex is left-anchored**
  (`fix-gh-issue-regex-overmatch`).  The bare `owner/repo#N` branch had no
  required anchor, so any `<word>/<word>#<digits>` substring matched — a DOI
  fragment like `10.1145/3460120#2` or a path like `results/table#3` was
  mis-extracted as a `gh_issue`, sent to the GitHub API, and flagged `miss`.
  The shortcut form now fires only at start-of-string or after whitespace; the
  full `github.com/...` URL form remains unconditional.

### Changed — m6_preflight_lint extension
- `make lint` now runs a **version-consistency check** (`make check-version`,
  `scripts/check_version.py`): it asserts `pyproject [project].version` equals
  the top `## [X.Y.Z]` CHANGELOG entry (and the matching git tag, when one
  exists) and fails the gate on drift.  This guards the v0.3.0 publish-day
  defect class where `pyproject` lagged the CHANGELOG and needed a hand-fix.
- The stale-Action-major **grep guard now scans every file under
  `.github/workflows/`** (including `demo.yml` and `release.yml`), not just
  `ci.yml`.  The `ci.yml` self-exemption was removed — the pattern matches a
  literal `@vN` pin, not the regex string documented in the guard step — so the
  Action-pin policy can no longer silently lapse on a new workflow surface.

### Added
- New offline tests + golden fixtures covering each fix:
  `tests/fixtures/crossref_fallback.jsonl`,
  `tests/fixtures/doi_url_encoding.jsonl`,
  `tests/fixtures/gh_issue_overmatch.jsonl`, with matching cases in
  `tests/test_resolvers.py` (httpx `MockTransport`) asserting the
  OpenAlex-404 → Crossref-200 upgrade, the percent-encoded request URL, and
  the gh_issue overmatch rejections.

### Not changed (still out of scope per `mvp_plan.md` §6)
- GitLab CI integration / CI component.
- SARIF output / GitHub code-scanning Security-tab integration.
- LLM-based extraction recall booster.

## [0.3.0] — 2026-05-23

Pre-release smoke gate.  No new user-visible feature; the surface area is
purely developer ergonomics — same milestone (`m6_preflight_lint`) drove
every change.  Triggered by the v0.2.0 release-day pattern (three commits
in five minutes on day zero — initial release + ruff hotfix across 15
files + Action-version bump), all of which a local gate would have caught.

### Added — m6_preflight_lint
- `Makefile` with `help`, `install-dev`, `lint`, `lint-fix`, and `test`
  targets.  `make lint` runs `ruff check .` + `ruff format --check .` and
  is the canonical pre-release gate.
- `.pre-commit-config.yaml` wiring `astral-sh/ruff-pre-commit@v0.7.4` to
  the `pre-push` stage so the same lint that gates a release also fires
  before a `git push` ever reaches CI.  `pre-commit` itself is now a dev
  dependency (`pre-commit>=3.7`).
- New CI job `pin-actions-versions` (`.github/workflows/ci.yml`) that
  `git grep`s the repo for `actions/checkout@v[1-4]` or
  `actions/setup-python@v[1-5]` and fails the build if any are found —
  pinning every workflow to the post-2026-06 Node.js-24 majors
  (`checkout@v5` / `setup-python@v6`).  `.example`-suffixed fixtures are
  excluded from the scan so the in-tree documentation fixture
  (`.github/workflows/_fixture_stale_action.yml.example`) does not trip
  the guard.

### Changed
- `action.yml` and `examples/citeguard-action.yml` bumped from
  `setup-python@v5` / `checkout@v4` to `setup-python@v6` / `checkout@v5`
  to satisfy the new grep guard.
- README.md and README.en.md gained a small note in the existing
  `开发` / `Development` section pointing first-time contributors at
  `make lint` and `pre-commit install --hook-type pre-push`.
- `BUILD_SETUP_NEXT_STEPS.md` updated with the v0.3 first-time-contributor
  setup (`pip install -e .[dev]` + `pre-commit install --hook-type
  pre-push`).
- `pyproject.toml` dev extras gain `pre-commit>=3.7`.  No runtime
  dependency change.

### Not changed (still out of scope per `mvp_plan.md` §6)
- GitLab CI integration / CI component (still deferred — no external usage
  signal yet).
- SARIF output / GitHub code-scanning Security-tab integration.
- Windows pipx binary.
- `--strict` LLM-based extraction recall booster.

## [0.2.0] — 2026-05-20

Headline feature: **CiteGuard runs in CI**. A composite GitHub Action wraps
the CLI; every PR gets its citations verified, with a sticky red/green PR
comment, job summary, and inline annotations.

### Added — m4_cli_ci_mode
- New CLI flags backing CI mode: `--changed-only PATH`, `--fail-on
  {none,miss,degraded}`, `--max-misses N`, `--paths "<glob>,<glob>"`, and
  `--summary-out PATH`.
- Stable v0.2 §2b exit-code contract:
  - `0` — all citations within threshold (pass).
  - `1` — `miss` / `degraded` count crossed threshold (CI fail when
    `fail-on != none`).
  - `2` — usage / IO error (always fails).
- GitHub workflow-command annotation output (`::error file=…::` for misses,
  `::warning::` for degraded), with the proper `%` / `\r` / `\n` escapes.
- Job-summary Markdown writer that appends to `$GITHUB_STEP_SUMMARY` and
  carries a `<!-- citeguard:sticky -->` marker for the PR-comment upsert.
- New module `citeguard.ci` housing the platform-neutral CI helpers
  (`load_changed_files`, `filter_paths`, `should_fail`, `render_annotations`,
  `render_job_summary`).
- 14 new tests in `tests/test_ci.py` covering glob filtering, the three
  fail-on thresholds (`none` / `miss` / `degraded`), annotation formatting +
  escaping, summary Markdown, GITHUB_OUTPUT writeback, and CLI end-to-end
  dispatch via `click.testing.CliRunner`.

### Added — m5_github_action
- `action.yml` — composite Action that installs `citeguard` from PyPI via
  `pipx`, computes the PR diff with `gh pr diff --name-only`, runs the CLI in
  CI mode, upserts a sticky PR comment (edit-in-place via `gh api`), writes
  the job summary, and exits non-zero when the fail-on threshold is crossed.
- `examples/citeguard-action.yml` — copy-paste consumer workflow.
- `docs/github-action.md` — full Action reference: inputs, outputs,
  permissions, threshold-picking guide, security notes, self-hosted runner
  network allowlist, versioning policy.
- `.github/workflows/release.yml` — tag-driven PyPI publish via trusted
  publishing (no API token), with a tag-vs-pyproject version verification
  step.
- Action `branding`: `icon=check-circle, color=green` for the Marketplace
  listing.

### Changed
- Package version bumped to `0.2.0`; JSON sidecar `generator` field bumped to
  `citeguard/0.2` (the test only asserts the `citeguard/` prefix, so the
  schema remains backward-compatible).
- README + README.en gained a new `GitHub Action (new in v0.2)` section, an
  expanded configuration table covering the four CI flags, and an updated
  roadmap that ticks off m4 and m5.

### Not changed (still out of scope per `mvp_plan.md` §6)
- GitLab CI integration / CI component (deferred to v0.3; the CLI flags are
  already platform-neutral).
- SARIF output / GitHub code-scanning Security-tab integration.
- GitHub Marketplace paid or verified-publisher listing (free listing only).
- Auto-fixing fabricated citations (CiteGuard still only reports existence).
- LLM-based extraction.

## [0.1.0] — 2026-05-20

First public release covering all three v0.1 milestones from the MVP plan.

### Added — m1_extract_refs
- Deterministic regex-based extraction of DOI, arXiv (new and legacy), CVE,
  GitHub commit SHA, and `owner/repo#issue` identifiers.
- File-type dispatch covering PDF (text layer via `pypdf`), LaTeX, Markdown,
  and plain text.
- Stable `Citation` model with `(kind, identifier)` de-duplication.

### Added — m2_resolve_batch
- Async resolver fan-out across five registries: OpenAlex, Crossref, arXiv,
  NVD, GitHub REST.
- Tenacity-driven exponential backoff with stop-after-three on transport
  errors and 5xx responses.
- SQLite cache (`~/.cache/citeguard/registry.db`) with a 7-day TTL and a
  refusal to memoise `degraded` outcomes.
- Bounded concurrency (semaphore of 8) so a 30-reference paper does not
  self-DoS NVD's per-IP quota.

### Added — m3_render_report
- Rich red/green terminal table with status glyph, kind, identifier,
  registry, and evidence column.
- JSON sidecar (`<input>.citeguard.json`) and Markdown report exports.
- "Nearest match" candidates for missed DOIs (OpenAlex title fuzzy search) and
  CVEs (year-neighbour heuristic).
- Three golden fixtures (a withdrawn paper, a clean paper, an OSS bug report)
  driving the end-to-end test path.

### Added — packaging
- `pipx install citeguard` entry point, Apache 2.0 licensed.
- Bilingual README (zh-CN primary, English sibling).
- GitHub Actions CI matrix: Python 3.11 + 3.12 on Ubuntu + macOS.
- `vhs` tape under `assets/demo.tape` that regenerates the 30-second README
  recording on demand.
