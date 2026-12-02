"""Resolver-layer tests.

We avoid hitting real registries from CI — instead each resolver is exercised
via httpx's transport-mocking so we can assert their hit / miss / degraded
contract deterministically.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from rich.console import Console

from citeguard import __version__
from citeguard import cli as cli_mod
from citeguard.cli import _verify_one
from citeguard.extract import extract_citations, extract_from_path
from citeguard.models import Citation, ContextSpan, NearestMatch, VerifyResult
from citeguard.report import render_terminal, to_json, to_markdown
from citeguard.resolvers import RegistryCache
from citeguard.resolvers import arxiv as arxiv_resolver
from citeguard.resolvers import crossref as crossref_resolver
from citeguard.resolvers import github as github_resolver
from citeguard.resolvers import nvd as nvd_resolver
from citeguard.resolvers import openalex as openalex_resolver

FIXTURES = Path(__file__).parent / "fixtures"


def _load_jsonl(name: str) -> list[dict]:
    """Load a `.jsonl` golden-case fixture (one JSON object per non-blank line)."""
    path = FIXTURES / name
    cases: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            cases.append(json.loads(line))
    return cases


# ---------- m1: extraction -------------------------------------------------


def test_extract_finds_all_kinds_in_markdown():
    citations = extract_from_path(FIXTURES / "withdrawn_paper.md")
    kinds = {c.kind for c in citations}
    assert {"arxiv", "doi", "cve", "commit"}.issubset(kinds)
    by_kind = {c.kind: c.identifier for c in citations}
    assert by_kind["arxiv"] == "9999.00001"
    assert by_kind["cve"] == "CVE-9999-99999"
    assert by_kind["doi"].startswith("10.9999/")


def test_extract_handles_tex_fixture():
    citations = extract_from_path(FIXTURES / "clean_paper.tex")
    arxiv_ids = sorted(c.identifier for c in citations if c.kind == "arxiv")
    assert arxiv_ids == ["1409.3215", "1706.03762"]
    assert any(c.kind == "gh_issue" and c.identifier == "curl/curl#12604" for c in citations)


def test_extract_reads_pdf_text_layer():
    citations = extract_from_path(FIXTURES / "sample_paper.pdf")
    kinds = {c.kind for c in citations}
    assert {"arxiv", "doi", "cve"}.issubset(kinds)


def test_extract_dedupes_repeated_identifiers():
    text = "See arXiv:2401.12345. Again arXiv:2401.12345. Once more arXiv:2401.12345."
    citations = extract_citations(text)
    assert len(citations) == 1


def test_extract_refuses_bare_40_hex():
    # A bare SHA without `commit ` / `sha:` / URL context must NOT be picked up.
    text = "Hash digest 0123456789abcdef0123456789abcdef01234567 is not a citation."
    citations = extract_citations(text)
    assert all(c.kind != "commit" for c in citations)


# ---------- m2: resolvers (mocked transports) ------------------------------


def _mock_client(handler):
    transport = httpx.MockTransport(handler)
    return httpx.AsyncClient(transport=transport)


@pytest.mark.asyncio
async def test_openalex_hit_returns_evidence_url():
    def handler(request: httpx.Request) -> httpx.Response:
        # DOI path segment is percent-encoded as of v0.4.0 (fix-doi-not-url-encoded).
        assert "/works/doi:10.1145%2Ffoo" in str(request.url)
        return httpx.Response(200, json={"id": "https://openalex.org/W1234567"})

    citation = Citation(raw_text="doi:10.1145/foo", kind="doi", identifier="10.1145/foo")
    async with _mock_client(handler) as client:
        result = await openalex_resolver.verify(client, citation)
    assert result.status == "hit"
    assert result.evidence_url == "https://openalex.org/W1234567"


@pytest.mark.asyncio
async def test_openalex_miss_returns_nearest_matches():
    def handler(request: httpx.Request) -> httpx.Response:
        if "/works/doi:" in str(request.url):
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Roughly Similar Paper",
                        "doi": "https://doi.org/10.1/similar",
                        "id": "x",
                    },
                    {
                        "title": "Another Candidate",
                        "doi": "https://doi.org/10.1/another",
                        "id": "y",
                    },
                ]
            },
        )

    citation = Citation(
        raw_text="doi:10.9999/not-real-fake-12345",
        kind="doi",
        identifier="10.9999/not-real-fake-12345",
    )
    async with _mock_client(handler) as client:
        result = await openalex_resolver.verify(client, citation)
    assert result.status == "miss"
    assert len(result.nearest_matches) >= 1


@pytest.mark.asyncio
async def test_crossref_hit():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"DOI": "10.1145/foo"}})

    citation = Citation(raw_text="doi:10.1145/foo", kind="doi", identifier="10.1145/foo")
    async with _mock_client(handler) as client:
        result = await crossref_resolver.verify(client, citation)
    assert result.status == "hit"
    assert result.evidence_url == "https://doi.org/10.1145/foo"


@pytest.mark.asyncio
async def test_arxiv_miss_when_feed_empty():
    feed = '<?xml version="1.0"?>\n<feed xmlns="http://www.w3.org/2005/Atom"></feed>'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=feed)

    citation = Citation(raw_text="arXiv:9999.00001", kind="arxiv", identifier="9999.00001")
    async with _mock_client(handler) as client:
        result = await arxiv_resolver.verify(client, citation)
    assert result.status == "miss"


@pytest.mark.asyncio
async def test_arxiv_hit_when_entry_present():
    feed = (
        '<?xml version="1.0"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><summary>Real abstract</summary></entry>"
        "</feed>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=feed)

    citation = Citation(raw_text="arXiv:1706.03762", kind="arxiv", identifier="1706.03762")
    async with _mock_client(handler) as client:
        result = await arxiv_resolver.verify(client, citation)
    assert result.status == "hit"
    assert result.evidence_url and "1706.03762" in result.evidence_url


@pytest.mark.asyncio
async def test_nvd_miss_offers_year_neighbours():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"totalResults": 0, "vulnerabilities": []})

    citation = Citation(raw_text="CVE-2099-12345", kind="cve", identifier="CVE-2099-12345")
    async with _mock_client(handler) as client:
        result = await nvd_resolver.verify(client, citation)
    assert result.status == "miss"
    assert any(m.identifier.startswith("CVE-2099-") for m in result.nearest_matches)


@pytest.mark.asyncio
async def test_github_commit_with_repo_context_hits():
    def handler(request: httpx.Request) -> httpx.Response:
        if "/repos/foo/bar/commits/" in str(request.url):
            return httpx.Response(200, json={"sha": "abcdef" + "0" * 34})
        return httpx.Response(404)

    citation = Citation(
        raw_text="github.com/foo/bar/commit/abcdef" + "0" * 34,
        kind="commit",
        identifier="abcdef" + "0" * 34,
    )
    async with _mock_client(handler) as client:
        result = await github_resolver.verify(client, citation)
    assert result.status == "hit"


@pytest.mark.asyncio
async def test_github_issue_miss():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    citation = Citation(
        raw_text="curl/curl#999999",
        kind="gh_issue",
        identifier="curl/curl#999999",
    )
    async with _mock_client(handler) as client:
        result = await github_resolver.verify(client, citation)
    assert result.status == "miss"


# ---------- m2: cache layer ------------------------------------------------


def test_cache_round_trip(tmp_path):
    cache = RegistryCache(path=tmp_path / "cache.db", ttl_seconds=3600)
    citation = Citation(raw_text="arXiv:2401.12345", kind="arxiv", identifier="2401.12345")
    result = VerifyResult(citation=citation, status="hit", registry="arxiv", evidence_url="x")
    cache.put(result)
    fetched = cache.get("arxiv", "2401.12345")
    assert fetched is not None
    assert fetched.status == "hit"


def test_cache_does_not_persist_degraded(tmp_path):
    cache = RegistryCache(path=tmp_path / "cache.db")
    citation = Citation(raw_text="x", kind="arxiv", identifier="9999.99999")
    cache.put(VerifyResult(citation=citation, status="degraded", registry="arxiv", note="timeout"))
    assert cache.get("arxiv", "9999.99999") is None


# ---------- m3: report rendering ------------------------------------------


def test_to_json_round_trips_results():
    citation = Citation(raw_text="x", kind="doi", identifier="10.1/x")
    payload = to_json(
        [
            VerifyResult(citation=citation, status="hit", registry="openalex", evidence_url="u"),
            VerifyResult(
                citation=Citation(raw_text="y", kind="cve", identifier="CVE-2024-1"),
                status="miss",
                registry="nvd",
                nearest_matches=[
                    NearestMatch(title="adjacent", identifier="CVE-2024-2", distance=1)
                ],
            ),
        ]
    )
    parsed = json.loads(payload)
    assert parsed["generator"].startswith("citeguard/")
    assert len(parsed["results"]) == 2
    assert parsed["results"][1]["nearest_matches"][0]["identifier"] == "CVE-2024-2"


def test_to_markdown_includes_status_glyphs():
    citation = Citation(raw_text="x", kind="doi", identifier="10.1/x")
    md = to_markdown(
        [
            VerifyResult(citation=citation, status="hit", registry="openalex", evidence_url="u"),
        ]
    )
    assert "✓" in md
    assert "openalex" in md
    assert "1 hit · 0 miss · 0 degraded" in md


# ---------- v0.4.0: fix-crossref-fallback-unwired --------------------------


def _fallback_handler(openalex_status: int, crossref_status: int):
    """Route OpenAlex vs Crossref requests to the per-registry status codes."""

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "openalex" in host:
            if "/works/doi:" in str(request.url):
                # `_nearest` reuses the same base for its title search; only the
                # primary lookup carries the 404, the search just returns empty.
                if request.url.params.get("search") is not None:
                    return httpx.Response(200, json={"results": []})
                return httpx.Response(openalex_status, json={"id": "https://openalex.org/W1"})
            return httpx.Response(200, json={"results": []})
        # Crossref host.
        return httpx.Response(crossref_status, json={"message": {}})

    return handler


@pytest.mark.parametrize("case", _load_jsonl("crossref_fallback.jsonl"), ids=lambda c: c["name"])
@pytest.mark.asyncio
async def test_crossref_fallback_cases(case):
    citation = Citation(raw_text=case["doi"], kind="doi", identifier=case["doi"])
    handler = _fallback_handler(case["openalex_status"], case["crossref_status"])
    async with _mock_client(handler) as client:
        result = await _verify_one(client, None, citation)
    assert result.status == case["expected_status"]
    assert result.registry == case["expected_registry"]


@pytest.mark.asyncio
async def test_crossref_fallback_caches_post_fallback_result(tmp_path):
    """The cached entry must be the upgraded Crossref hit, not the OpenAlex miss."""
    cache = RegistryCache(path=tmp_path / "cache.db")
    citation = Citation(
        raw_text="10.1145/3460120.3484797",
        kind="doi",
        identifier="10.1145/3460120.3484797",
    )
    handler = _fallback_handler(openalex_status=404, crossref_status=200)
    async with _mock_client(handler) as client:
        result = await _verify_one(client, cache, citation)
    assert result.status == "hit"
    cached = cache.get("doi", citation.identifier)
    assert cached is not None
    assert cached.status == "hit"
    assert cached.registry == "crossref"


# ---------- v0.4.0: fix-doi-not-url-encoded --------------------------------


@pytest.mark.parametrize("case", _load_jsonl("doi_url_encoding.jsonl"), ids=lambda c: c["name"])
@pytest.mark.asyncio
async def test_openalex_percent_encodes_doi(case):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"id": "https://openalex.org/W1"})

    citation = Citation(raw_text=case["doi"], kind="doi", identifier=case["doi"])
    async with _mock_client(handler) as client:
        await openalex_resolver.verify(client, citation)
    assert seen, "no request was issued"
    # The encoded DOI must appear in the path, and the raw reserved chars must not
    # leak through into the request path/query/fragment.
    assert case["expected_encoded"] in seen[0]
    assert "#" not in seen[0]
    assert "?" not in seen[0].split("/works/", 1)[1]


@pytest.mark.parametrize("case", _load_jsonl("doi_url_encoding.jsonl"), ids=lambda c: c["name"])
@pytest.mark.asyncio
async def test_crossref_percent_encodes_doi(case):
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, json={"message": {}})

    citation = Citation(raw_text=case["doi"], kind="doi", identifier=case["doi"])
    async with _mock_client(handler) as client:
        await crossref_resolver.verify(client, citation)
    assert seen, "no request was issued"
    assert case["expected_encoded"] in seen[0]
    assert "#" not in seen[0]
    assert "?" not in seen[0].split("/works/", 1)[1]


# ---------- v0.4.0: fix-gh-issue-regex-overmatch ---------------------------


@pytest.mark.parametrize("case", _load_jsonl("gh_issue_overmatch.jsonl"), ids=lambda c: c["name"])
def test_gh_issue_overmatch_cases(case):
    citations = extract_citations(case["text"])
    gh = [c for c in citations if c.kind == "gh_issue"]
    if case["expect_gh_issue"]:
        assert [c.identifier for c in gh] == [case["expected_identifier"]]
    else:
        assert gh == [], f"unexpected gh_issue extraction: {[c.identifier for c in gh]}"


# ---------- v0.5.0: fix-doi-truncated-before-query-fragment ----------------
#
# `_DOI_RE`'s right-boundary lookahead admitted `.` but NOT `?` or `#`.  When a
# DOI suffix containing a `.` was followed by `?`/`#` the greedy class could not
# satisfy the lookahead at the real end, so the engine backtracked to the last
# `.` boundary and returned the TRUNCATED prefix (`10.1145/3460120` instead of
# `10.1145/3460120.3484797`); when the suffix had no `.` the DOI was dropped
# entirely.  These cases assert the full DOI is extracted and stops at the
# query/fragment delimiter.


@pytest.mark.parametrize(
    ("text", "expected_doi"),
    [
        # `?` after a `.`-containing suffix: pre-fix backtracks to the last `.`
        # boundary and returns the TRUNCATED prefix 10.1145/3460120.
        ("see 10.1145/3460120.3484797?ref=x", "10.1145/3460120.3484797"),
        # `#` fragment after a `.`-containing suffix: same `.`-backtracking truncation.
        ("see https://doi.org/10.1145/3460120.3484797#sec1 here", "10.1145/3460120.3484797"),
        # `#` fragment after a no-`.` suffix: pre-fix the DOI is DROPPED entirely
        # (no boundary char satisfies the lookahead, no `.` to backtrack to).
        ("see 10.1234/foo#section-2 in the text", "10.1234/foo"),
        # bare DOI fragment `#<digits>` in prose: pre-fix dropped; post-fix the `#`
        # is a right boundary so the DOI (sans fragment) is extracted.
        ("see 10.1145/3460120#2 in the text", "10.1145/3460120"),
        # regression guard: a plain DOI followed by whitespace still extracts fully.
        ("plain 10.1145/3460120.3484797 end", "10.1145/3460120.3484797"),
    ],
)
def test_doi_not_truncated_before_query_fragment(text, expected_doi):
    citations = extract_citations(text)
    dois = [c.identifier for c in citations if c.kind == "doi"]
    assert expected_doi in dois, f"expected DOI {expected_doi!r}; got {dois}"


# ---------- v0.6.0: fix-crossref-fallback-caches-miss-on-degraded --------
#
# `_verify_one` only upgraded on a Crossref `hit`.  When Crossref was
# transiently unreachable it returned `degraded`, the guard kept the OpenAlex
# `miss`, and `cache.put` froze it as a fabricated citation for the 7-day TTL
# — a real Crossref-but-not-OpenAlex DOI became a false `miss` for a week
# whenever Crossref hiccupped during the fallback, defeating the cache's
# "never freeze a hiccup" invariant.  The fallback now emits `degraded` so it
# is neither cached nor a hard miss under `--fail-on miss`.


@pytest.mark.asyncio
async def test_crossref_fallback_degraded_is_not_cached_as_miss(tmp_path):
    cache = RegistryCache(path=tmp_path / "cache.db")
    citation = Citation(
        raw_text="10.1145/3460120.3484797",
        kind="doi",
        identifier="10.1145/3460120.3484797",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "openalex" in host:
            if "/works/doi:" in str(request.url):
                # OpenAlex has no record of this DOI; its `_nearest` search
                # reuses the same base and is answered below.
                if request.url.params.get("search") is not None:
                    return httpx.Response(200, json={"results": []})
                return httpx.Response(404)
            return httpx.Response(200, json={"results": []})
        # Crossref is transiently unreachable → crossref.verify returns
        # `degraded`.  A non-TransportError is raised so the tenacity retry
        # (which only retries TransportError / HTTPStatusError) does not add
        # ~1.5s of backoff to the test; the end state is identical.
        raise RuntimeError("crossref: simulated transient outage")

    async with _mock_client(handler) as client:
        result = await _verify_one(client, cache, citation)

    assert result.status == "degraded"
    assert result.registry == "openalex"
    assert "Crossref fallback unreachable" in result.note
    # The degraded result must NOT have been cached — the next run retries.
    assert cache.get("doi", citation.identifier) is None


# ---------- v0.6.0: fix-json-sidecar-stale-generator-string --------------
#
# `report.to_json` hardcoded `"citeguard/0.2"`, so every JSON sidecar claimed
# to be produced by citeguard 0.2 forever (stale across v0.3/v0.4/v0.5).  The
# existing `test_to_json_round_trips_results` only asserted the `citeguard/`
# prefix, so the drift was invisible.  The generator now derives from
# `citeguard.__version__`.


def test_to_json_generator_tracks_package_version():
    citation = Citation(raw_text="x", kind="doi", identifier="10.1/x")
    payload = to_json(
        [VerifyResult(citation=citation, status="hit", registry="openalex", evidence_url="u")]
    )
    parsed = json.loads(payload)
    assert parsed["generator"] == f"citeguard/{__version__}"


# ---------- v0.8.0: fix-stale-useragent-version-strings ------------------
#
# v0.6.0 made the JSON sidecar `generator` derive from `__version__`, but the
# Crossref and GitHub resolvers still sent a hardcoded `citeguard/0.1`
# User-Agent — frozen since v0.1, the same single-source-of-truth violation.
# The UA now derives from `citeguard.__version__`.


@pytest.mark.asyncio
async def test_crossref_user_agent_tracks_package_version():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("user-agent", ""))
        return httpx.Response(200, json={"message": {}})

    citation = Citation(raw_text="doi:10.1145/foo", kind="doi", identifier="10.1145/foo")
    async with _mock_client(handler) as client:
        await crossref_resolver.verify(client, citation)
    assert seen, "no request was issued"
    ua = seen[0]
    assert ua.startswith("citeguard/"), f"UA should start with citeguard/: {ua!r}"
    assert ua != "citeguard/0.1", "UA must not be the stale hardcoded citeguard/0.1"
    assert __version__ in ua, f"UA should embed __version__: {ua!r}"


@pytest.mark.asyncio
async def test_github_user_agent_tracks_package_version():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("user-agent", ""))
        return httpx.Response(404)

    citation = Citation(raw_text="curl/curl#999999", kind="gh_issue", identifier="curl/curl#999999")
    async with _mock_client(handler) as client:
        await github_resolver.verify(client, citation)
    assert seen, "no request was issued"
    ua = seen[0]
    assert ua.startswith("citeguard/"), f"UA should start with citeguard/: {ua!r}"
    assert ua != "citeguard/0.1", "UA must not be the stale hardcoded citeguard/0.1"
    assert __version__ in ua, f"UA should embed __version__: {ua!r}"


# ---------- v0.8.0: fix-cache-unhandled-sqlite-error ----------------------
#
# Every resolver wraps its network call in try/except -> degraded, so a registry
# hiccup never crashes the run.  The SQLite cache broke that invariant: a
# corrupt DB / lock contention raised sqlite3.Error out of cache.get/put and
# cancelled the whole asyncio.gather batch.  The cache now degrades to skip
# (get -> None, put -> no-op) on sqlite3.Error, matching the network layer.


def test_cache_get_put_fail_soft_on_corrupt_db(tmp_path):
    db = tmp_path / "corrupt.db"
    db.write_bytes(b"not a database")  # SQLITE_NOTADB -> sqlite3.DatabaseError
    cache = RegistryCache(path=db)
    citation = Citation(raw_text="x", kind="arxiv", identifier="9999.00001")
    result = VerifyResult(citation=citation, status="hit", registry="arxiv", evidence_url="u")

    # Neither call raises despite the corrupt DB.
    assert cache.get("arxiv", "9999.00001") is None
    cache.put(result)  # must not raise


@pytest.mark.asyncio
async def test_verify_one_survives_cache_failure(tmp_path):
    db = tmp_path / "corrupt.db"
    db.write_bytes(b"not a database")
    cache = RegistryCache(path=db)
    citation = Citation(raw_text="arXiv:1706.03762", kind="arxiv", identifier="1706.03762")

    feed = (
        '<?xml version="1.0"?>\n<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><summary>Real abstract</summary></entry>"
        "</feed>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=feed)

    async with _mock_client(handler) as client:
        out = await _verify_one(client, cache, citation)
    # The corrupt cache must not abort the verify; the citation is still resolved.
    assert out is not None
    assert out.status == "hit"


# ---------- v0.9.0: fix-cache-returns-wrong-file-span ---------------------
#
# RegistryCache memoises (kind, identifier) -> VerifyResult, and the cached
# payload embeds the FIRST occurrence's citation with its context_span
# (file/line).  _verify_one returned that result verbatim, so a second
# occurrence of the same identifier — another changed file in CI mode, or a
# later run on a different document — was annotated (file=/line=) and exported
# (sidecar context_span) under the first occurrence's location.  The cache now
# reuses the registry verdict but re-attaches the citation actually being
# verified.


@pytest.mark.asyncio
async def test_cache_hit_keeps_cached_verdict_but_current_span(tmp_path):
    cache = RegistryCache(path=tmp_path / "cache.db")
    cite_a = Citation(
        raw_text="10.1234/abc",
        kind="doi",
        identifier="10.1234/abc",
        context_span=ContextSpan(file="paper_a.md", start=0, end=11, line=5),
    )
    cache.put(
        VerifyResult(
            citation=cite_a,
            status="hit",
            registry="openalex",
            evidence_url="https://openalex.org/W1",
        )
    )
    cite_b = Citation(
        raw_text="10.1234/abc",
        kind="doi",
        identifier="10.1234/abc",
        context_span=ContextSpan(file="paper_b.md", start=3, end=14, line=9),
    )

    async def unexpected_live_call(client, citation):  # pragma: no cover
        raise AssertionError("live resolver must not run for a cached identifier")

    async with httpx.AsyncClient() as client:
        original_pick = cli_mod._pick_resolver
        cli_mod._pick_resolver = lambda c: unexpected_live_call
        try:
            result = await _verify_one(client, cache, cite_b)
        finally:
            cli_mod._pick_resolver = original_pick

    # Registry verdict reused from the cache…
    assert result.status == "hit"
    assert result.registry == "openalex"
    assert result.evidence_url == "https://openalex.org/W1"
    # …but the location must be THIS occurrence's, not the cached one's.
    assert result.citation.context_span.file == "paper_b.md"
    assert result.citation.context_span.line == 9


@pytest.mark.asyncio
async def test_same_identifier_in_two_files_keeps_own_span(tmp_path, monkeypatch):
    """The CI-batch scenario: two changed files citing the same DOI.

    Both citations flow through _verify_one (as in _run_ci's cross-file batch);
    each must come back annotated with its own file and line while the second
    reuses the first's registry verdict from the cache.
    """
    cache = RegistryCache(path=tmp_path / "cache.db")
    cite_a = Citation(
        raw_text="10.1234/abc",
        kind="doi",
        identifier="10.1234/abc",
        context_span=ContextSpan(file="paper_a.md", start=0, end=11, line=1),
    )
    cite_b = Citation(
        raw_text="10.1234/abc",
        kind="doi",
        identifier="10.1234/abc",
        context_span=ContextSpan(file="paper_b.md", start=0, end=11, line=4),
    )

    async def fake_verify(client, citation):
        return VerifyResult(citation=citation, status="hit", registry="openalex", evidence_url="u")

    monkeypatch.setattr(cli_mod, "_pick_resolver", lambda c: fake_verify)
    async with httpx.AsyncClient() as client:
        res_a = await _verify_one(client, cache, cite_a)
        res_b = await _verify_one(client, cache, cite_b)

    assert res_a.citation.context_span.file == "paper_a.md"
    assert res_b.citation.context_span.file == "paper_b.md"
    assert res_b.citation.context_span.line == 4
    assert res_b.status == "hit"


# ---------- v0.9.0: fix-report-markup-injection ---------------------------
#
# render_terminal handed registry-supplied evidence (nearest-match titles,
# degraded notes) to rich as raw strings, which rich interprets as console
# markup: a nearest-match title like "[poster] a study of things" silently lost
# the bracketed token (and markup-style tokens would restyle the report).  The
# evidence cell is now a plain Text, so registry output renders verbatim.


def test_render_terminal_shows_bracketed_title_verbatim():
    console = Console(record=True, width=200, force_terminal=False)
    citation = Citation(raw_text="10.1/x", kind="doi", identifier="10.1/x")
    result = VerifyResult(
        citation=citation,
        status="miss",
        registry="openalex",
        nearest_matches=[
            NearestMatch(title="[poster] a study of things", identifier="10.9/y", distance=3)
        ],
    )
    render_terminal([result], console=console)
    text = console.export_text()
    assert "[poster] a study of things" in text


def test_render_terminal_shows_degraded_note_verbatim():
    console = Console(record=True, width=200, force_terminal=False)
    citation = Citation(raw_text="10.1/x", kind="doi", identifier="10.1/x")
    result = VerifyResult(
        citation=citation,
        status="degraded",
        registry="openalex",
        note="[err] transient outage",
    )
    render_terminal([result], console=console)
    text = console.export_text()
    assert "[err] transient outage" in text


def test_render_terminal_degraded_note_keeps_yellow_style():
    console = Console(record=True, width=200, force_terminal=True, color_system="standard")
    citation = Citation(raw_text="10.1/x", kind="doi", identifier="10.1/x")
    result = VerifyResult(
        citation=citation,
        status="degraded",
        registry="openalex",
        note="[err] transient outage",
    )
    render_terminal([result], console=console)
    styled = console.export_text(styles=True)
    assert "[err] transient outage" in styled
    assert "\x1b[33m" in styled  # standard-color yellow still applied


# ---------- v0.10.0: fix-cve-case-insensitive -----------------------------
#
# _CVE_RE was the only identifier matcher in extract.py compiled without
# re.IGNORECASE, while its own citation builder already called `.upper()` —
# dead normalisation, because a case-sensitive `CVE-` prefix can never yield a
# non-uppercase match.  A bug report or advisory writing `cve-2024-3094` (or
# `Cve-...`) therefore produced zero citations: silently absent from stdout and
# from the JSON sidecar, never queried, never reported.


def test_extract_cve_is_case_insensitive():
    text = "advisory: cve-2024-3094\nsecond: Cve-2021-44228\n"
    cites = extract_citations(text, "advisory.md")
    assert [(c.kind, c.identifier) for c in cites] == [
        ("cve", "CVE-2024-3094"),
        ("cve", "CVE-2021-44228"),
    ]
    # The reported line is the lowercase occurrence's own line, not the first
    # uppercase one.
    assert cites[0].context_span.line == 1
    assert cites[1].context_span.line == 2


def test_extract_cve_case_variants_dedupe_to_canonical_form():
    cites = extract_citations("CVE-2024-3094\ncve-2024-3094\n", "x.md")
    assert [(c.kind, c.identifier) for c in cites] == [("cve", "CVE-2024-3094")]


# ---------- v0.10.0: fix-markdown-cell-escaping ---------------------------
#
# v0.9.0 stopped rich markup in registry-supplied text from restyling the
# terminal table, but to_markdown / render_job_summary still interpolated
# nearest-match titles, degraded notes and evidence URLs straight into
# `|`-delimited rows: a `|` in a title opened an extra column and a newline in
# a note ended the row and injected a bare line into the table.  The job summary
# is written to $GITHUB_STEP_SUMMARY and copied into the sticky PR comment.


def _miss_with_title(title: str) -> VerifyResult:
    return VerifyResult(
        citation=Citation(raw_text="10.1/x", kind="doi", identifier="10.1/x"),
        status="miss",
        registry="openalex",
        nearest_matches=[NearestMatch(title=title, identifier="10.9/y", distance=3)],
    )


def _degraded_with_note(note: str) -> VerifyResult:
    return VerifyResult(
        citation=Citation(raw_text="10.1/x", kind="doi", identifier="10.1/x"),
        status="degraded",
        registry="openalex",
        note=note,
    )


def test_to_markdown_escapes_pipe_in_nearest_match_title():
    md = to_markdown([_miss_with_title("A | B study of things")])
    assert "≈ A \\| B study of things" in md
    # The escaped pipe must not split the row into an extra column: five cells
    # means exactly six *unescaped* pipes (the row delimiters) reach the table.
    row = next(line for line in md.splitlines() if "study of things" in line)
    assert row.count("|") - row.count("\\|") == 6


def test_to_markdown_collapses_newline_in_degraded_note():
    md = to_markdown([_degraded_with_note("HTTP error | timeout\nsecond line")])
    assert "HTTP error \\| timeout second line" in md
    assert "\nsecond line" not in md


# ---------- v0.11.0: fix-markdown-cell-backslash-escape -------------------
#
# md_cell collapsed CR/LF and escaped `|` but never escaped the backslash that
# is Markdown's own escape character.  Registry text already containing `\|`
# became `\\|` (two backslashes + pipe), which GFM reads as a literal backslash
# followed by an *unescaped* column separator — the row breaks, which is what
# the v0.10.0 escaping fix was meant to prevent.  LaTeX math in a paper title
# (`\alpha`) makes this reachable untrusted text.


def _gfm_cells(row: str) -> list[str]:
    """Split a Markdown table row on pipes not escaped by an odd backslash run."""
    cells: list[str] = []
    current = ""
    backslashes = 0
    for ch in row:
        if ch == "\\":
            backslashes += 1
            current += ch
            continue
        if ch == "|" and backslashes % 2 == 0:
            cells.append(current)
            current = ""
        else:
            current += ch
        backslashes = 0
    cells.append(current)
    return cells


def test_md_cell_doubles_backslash_before_escaping_pipe():
    from citeguard.report import md_cell

    assert md_cell(r"a \| b") == r"a \\\| b"
    # Escaping order is backslash first, then pipe: the pipe is preceded by an
    # odd backslash run, so GFM treats it as escaped, not a delimiter.
    assert _gfm_cells("| " + md_cell(r"a \| b") + " |") == ["", r" a \\\| b ", ""]


def test_to_markdown_escapes_backslash_before_pipe():
    md = to_markdown([_miss_with_title(r"A \| B study of things")])
    row = next(line for line in md.splitlines() if "study of things" in line)
    # 2 outer empties + Status/Kind/Identifier/Registry/Evidence = 7 parts.
    assert len(_gfm_cells(row)) == 7
    assert r"≈ A \\\| B study of things" in md


# ---------- v0.11.0: fix-parenthesized-gh-issue-anchor ---------------------
#
# The owner/repo#N shortcut was left-anchored to only BOS / whitespace, so the
# way prose usually punctuates a reference — (owner/repo#123), [owner/repo#12],
# `owner/repo#5`, "owner/repo#7" — produced zero citations and was silently
# dropped.  The guard now rejects only path/identifier characters, so those
# contexts extract while the v0.4 over-match class stays rejected (see
# tests/fixtures/gh_issue_overmatch.jsonl).


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("(curl/curl#12604)", "curl/curl#12604"),
        ("[owner/repo#12]", "owner/repo#12"),
        ("`owner/repo#5`", "owner/repo#5"),
        ('"owner/repo#7"', "owner/repo#7"),
        ("The (foo/bar#9).", "foo/bar#9"),
    ],
)
def test_gh_issue_shortcut_in_punctuation_context(text, expected):
    gh = [c.identifier for c in extract_citations(text) if c.kind == "gh_issue"]
    assert gh == [expected]
