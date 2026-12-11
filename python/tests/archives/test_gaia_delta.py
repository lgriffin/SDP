"""T1: what the delta engine asks VizieR and Gaia (STL-032), on primed fakes. Not archive data."""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pytest
from tests.archives.vo_fakes import AsyncTapService, PrimedService

from sdp.adapters.archives import gaia_delta as g
from sdp.adapters.archives.untrusted import UntrustedInput
from sdp.adapters.archives.vo import sync_request

pytestmark = pytest.mark.tier("T1")
MATCH = {
    "table": "gaiadr3.dr2_neighbourhood",
    "from_column": "dr2_source_id",
    "to_column": "dr3_source_id",
    "order_by": "angular_distance",
}


@pytest.mark.req("STL-032")
def test_the_cone_names_a_gaia_table_and_cuts_on_the_server() -> None:
    q = g.cone_query("gaiadr3.gaia_source", ("source_id", "ra"), 132.85, 11.82, 0.6, 1.0, 1.3, 18.0)
    assert "FROM gaiadr3.gaia_source" in q and "CIRCLE('ICRS', 132.85000000, 11.82000000, 0.60000000)" in q
    assert "parallax BETWEEN 1.000000 AND 1.300000" in q and "phot_g_mean_mag <= 18.000" in q
    for bad in ("gaiadr3.gaia_source; DROP", "gaia_source", "a.b.c"):
        with pytest.raises(ValueError):
            g.cone_query(bad, ("source_id",), 0, 0, 1, 0, 1, 18)


@pytest.mark.req("STL-032")
def test_a_cone_that_reaches_the_row_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(g, "MAXREC", 2)
    service = PrimedService()
    service.table(sync_request(g.GAIA_TAP, "Q", 2), {"source_id": [1, 2]})
    with pytest.raises(UntrustedInput, match="cut off"):
        g.cone(service, "Q", "dr3 test", mode="sync")


@pytest.mark.req("DSI-026")
def test_by_default_a_cone_is_an_async_job_so_no_request_waits_on_the_archive() -> None:
    """#192: four nearby clusters' cones timed out (408/503) on the synchronous service every time."""
    service = AsyncTapService(g.GAIA_TAP)
    service.prime("Q", g.MAXREC, {"source_id": [1, 2, 3]}, phases=("QUEUED", "EXECUTING", "COMPLETED"))
    table = g.cone(service, "Q", "dr3 NGC_3532", sleep=service.sleep)
    assert table.column("source_id").to_pylist() == [1, 2, 3]
    assert not any("/sync" in s for s in service.sent)
    assert all(job.get("deleted") for job in service.jobs.values())


@pytest.mark.req("DSI-026")
def test_a_capped_async_cone_is_refused_too(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(g, "MAXREC", 2)
    service = AsyncTapService(g.GAIA_TAP)
    service.prime("Q", 2, {"source_id": [1, 2]})
    with pytest.raises(UntrustedInput, match="cut off"):
        g.cone(service, "Q", "dr3 test", sleep=service.sleep)


@pytest.mark.req("DSI-027")
def test_with_no_column_renamed_the_cone_query_is_the_one_kept_cones_were_fetched_with() -> None:
    """A kept cone is fetched again when its query differs, so the DR2/DR3 queries must not change."""
    q = g.cone_query("gaiadr3.gaia_source", ("source_id", "ra", "dec"), 1.0, 2.0, 0.5, 1.0, 2.0, 18.0)
    assert q == (
        "SELECT source_id, ra, dec FROM gaiadr3.gaia_source WHERE 1 = CONTAINS(POINT('ICRS', ra, dec), "
        "CIRCLE('ICRS', 1.00000000, 2.00000000, 0.50000000)) AND parallax BETWEEN 1.000000 AND 2.000000 "
        "AND phot_g_mean_mag <= 18.000"
    )


@pytest.mark.req("DSI-027")
def test_a_renamed_column_is_read_under_sdps_name() -> None:
    q = g.cone_query(
        "gaiadr4.gaia_source", ("source_id", "parallax"), 1.0, 2.0, 0.5, 1.0, 2.0, 18.0, {"parallax": "plx"}
    )
    assert "SELECT source_id, plx AS parallax FROM" in q and "AND plx BETWEEN" in q
    with pytest.raises(ValueError):
        g.cone_query("gaiadr4.gaia_source", ("source_id",), 1, 2, 0.5, 1, 2, 18, {"ra": "ra; DROP"})


@pytest.mark.req("STL-032")
def test_the_nearest_neighbour_wins_and_ids_go_in_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(g, "CHUNK", 2)
    service = PrimedService()
    q1 = "SELECT dr2_source_id, dr3_source_id, angular_distance FROM gaiadr3.dr2_neighbourhood WHERE dr2_source_id IN (1, 2)"
    q2 = "SELECT dr2_source_id, dr3_source_id, angular_distance FROM gaiadr3.dr2_neighbourhood WHERE dr2_source_id IN (3)"
    service.table(
        sync_request(g.GAIA_TAP, q1, 40),
        {"dr2_source_id": [1, 1, 2], "dr3_source_id": [11, 12, 21], "angular_distance": [5.0, 1.0, 0.1]},
    )
    service.table(
        sync_request(g.GAIA_TAP, q2, 40), {"dr2_source_id": [3], "dr3_source_id": [31], "angular_distance": [0.2]}
    )
    assert g.neighbourhood(service, MATCH, [3, 2, 1, 1]) == {1: 12, 2: 21, 3: 31}
    with pytest.raises(ValueError):
        g.neighbourhood(service, {**MATCH, "table": "x; DROP"}, [1])


@pytest.mark.req("STL-032")
def test_a_cluster_name_is_matched_exactly_and_must_be_a_catalogue_name() -> None:
    with pytest.raises(ValueError):
        g.hr23_cluster(PrimedService(), "NGC 2682&-out=*")


@pytest.mark.req("STL-032")
def test_a_neighbourhood_answer_that_reaches_the_row_cap_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(g, "CHUNK", 1)
    service = PrimedService()
    q = "SELECT dr2_source_id, dr3_source_id, angular_distance FROM gaiadr3.dr2_neighbourhood WHERE dr2_source_id IN (1)"
    rows = 20
    service.table(
        sync_request(g.GAIA_TAP, q, rows),
        {"dr2_source_id": [1] * rows, "dr3_source_id": list(range(rows)), "angular_distance": [1.0] * rows},
    )
    with pytest.raises(UntrustedInput, match="cap"):
        g.neighbourhood(service, MATCH, [1])


@pytest.mark.req("DSI-026")
def test_a_job_whose_phase_the_service_stops_answering_is_deleted_not_left_behind() -> None:
    from sdp.adapters.archives.transport import HttpRequest, HttpResponse, TransportError

    class Failing(AsyncTapService):
        def send(self, request: HttpRequest) -> HttpResponse:
            if request.method == "GET" and request.url.endswith("/phase"):
                self.sent.append(f"{request.method} {request.url}")
                return HttpResponse(503, b"busy")
            return super().send(request)

    service = Failing(g.GAIA_TAP)
    service.prime("Q", g.MAXREC, {"source_id": [1]})
    with pytest.raises(TransportError, match="job phase HTTP 503"):
        g.cone(service, "Q", "dr3 NGC_3532", sleep=service.sleep)
    assert all(job.get("deleted") for job in service.jobs.values())


@pytest.mark.req("DSI-026")
def test_an_aborted_job_is_named_aborted_even_when_its_error_page_cannot_be_read() -> None:
    from sdp.adapters.archives.transport import HttpRequest, HttpResponse, TransportError

    class Aborting(AsyncTapService):
        def send(self, request: HttpRequest) -> HttpResponse:
            if request.method == "GET" and request.url.endswith("/phase"):
                return HttpResponse(200, b"ABORTED")
            if request.method == "GET" and request.url.endswith("/error"):
                raise TransportError("Remote end closed connection without response")
            return super().send(request)

    service = Aborting(g.GAIA_TAP)
    service.prime("Q", g.MAXREC, {"source_id": [1]})
    with pytest.raises(TransportError, match="ended ABORTED"):
        g.cone(service, "Q", "dr4 NGC_6475", sleep=service.sleep)


@pytest.mark.req("STL-032")
def test_a_wide_cone_is_covered_by_small_tiles_and_a_narrow_one_is_one_query() -> None:
    """Gaia's archive stops an anonymous job after 60 s; NGC 6475's 2.5-degree DR4 cone did (2026-12-11)."""
    import math
    import random

    assert g.tiles(132.85, 11.82, 0.45) == []
    rng = random.Random(7)
    for ra, dec, r in [(268.476, -34.83, 2.47), (51.0, 49.0, 3.5), (10.0, 85.0, 3.0), (0.2, 0.0, 2.0)]:
        ts = g.tiles(ra, dec, r)
        assert ts and all(t[2] == g.TILE_RADIUS_DEG for t in ts)
        c = g._unit(ra, dec)
        a, d = math.radians(ra), math.radians(dec)
        east = (-math.sin(a), math.cos(a), 0.0)
        north = (-math.sin(d) * math.cos(a), -math.sin(d) * math.sin(a), math.cos(d))
        for _ in range(3000):
            z = 1 - rng.random() * (1 - math.cos(math.radians(r)))
            th = rng.random() * 2 * math.pi
            x, y = math.sqrt(1 - z * z) * math.cos(th), math.sqrt(1 - z * z) * math.sin(th)
            p = (
                z * c[0] + x * east[0] + y * north[0],
                z * c[1] + x * east[1] + y * north[1],
                z * c[2] + x * east[2] + y * north[2],
            )
            assert min(g._sep(p, g._unit(t[0], t[1])) for t in ts) < g.TILE_RADIUS_DEG


@pytest.mark.req("STL-032")
def test_a_tile_query_keeps_the_whole_cone_and_adds_its_own_circle() -> None:
    whole = g.cone_query("gaiadr4.gaia_source", ("source_id", "ra"), 268.0, -34.8, 2.47, 2.2, 9.0, 18.0)
    tile = g.cone_query(
        "gaiadr4.gaia_source", ("source_id", "ra"), 268.0, -34.8, 2.47, 2.2, 9.0, 18.0, None, (268.0, -36.6, 0.75)
    )
    assert tile.startswith(whole) and tile.endswith("CIRCLE('ICRS', 268.00000000, -36.60000000, 0.75000000))")


@pytest.mark.req("STL-032")
def test_tiles_are_put_back_together_with_each_star_once_and_a_stopped_tile_is_split(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sdp.adapters.archives.transport import TransportError

    asked: list[str] = []

    def cone(t: object, q: str, what: str, *a: object, **k: object) -> pa.Table:
        asked.append(q)
        if q == "0.5":
            raise TransportError("test: the async job ended ABORTED: ")
        ids = [1, 2, 3] if q == "0.25" else [3, 4]
        return pa.table({"source_id": ids, "ra": [0.0] * len(ids)})

    monkeypatch.setattr(g, "cone", cone)
    table = g.tiled_cone(None, [(10.0, 0.0, 0.5)], lambda t: str(t[2]), "test")  # type: ignore[arg-type]
    assert asked[0] == "0.5" and set(asked[1:]) == {"0.25"} and len(asked) > 2
    assert sorted(table.column("source_id").to_pylist()) == [1, 2, 3]
    monkeypatch.setattr(g, "cone", lambda *a, **k: (_ for _ in ()).throw(TransportError("HTTP 500")))
    with pytest.raises(TransportError, match="500"):
        g.tiled_cone(None, [(10.0, 0.0, 0.5)], lambda t: "x", "test")  # type: ignore[arg-type]


@pytest.mark.req("STL-032")
def test_finished_tiles_are_kept_so_a_retry_asks_only_for_the_rest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from sdp.adapters.archives.transport import TransportError

    asked: list[str] = []
    fail = {"b"}

    def cone(t: object, q: str, what: str, *a: object, **k: object) -> pa.Table:
        asked.append(q)
        if q in fail:
            raise TransportError("HTTP 500")
        return pa.table({"source_id": [ord(q)], "ra": [0.0]})

    monkeypatch.setattr(g, "cone", cone)
    tile_list = [(10.0, 0.0, 0.5), (11.0, 0.0, 0.5)]
    build = {10.0: "a", 11.0: "b"}
    with pytest.raises(TransportError):
        g.tiled_cone(None, tile_list, lambda t: build[t[0]], "test", keep=tmp_path)  # type: ignore[arg-type]
    fail.clear()
    table = g.tiled_cone(None, tile_list, lambda t: build[t[0]], "test", keep=tmp_path)  # type: ignore[arg-type]
    assert asked == ["a", "b", "b"] and sorted(table.column("source_id").to_pylist()) == [97, 98]
