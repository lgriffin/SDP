"""What the DR4 delta engine (Discovery Roadmap C5) reads: the seed clusters, their stars in each Gaia
release, and how stars of one release map to the next.

* Hunt & Reffert 2023's cluster rows and DR3 member lists come from VizieR's classic interface (ASU),
  at CDS or the first official mirror that answers (``MirrorTransport``): TAPVizieR is often refused.
* Each cluster's stars in a release come from the Gaia archive's TAP service: one cone of the cluster's
  tidal radius, cut to a parallax window and a magnitude limit on the server, run as an async job so no
  request stays open while the archive works (#192: the synchronous service gave 408 and 503 on the
  biggest nearby cones however often it was retried).
* DR2 sources are matched to DR3 through Gaia's ``dr2_neighbourhood`` table, nearest neighbour first.

Everything goes through a Transport, so tests replay without the network (ADR-015).
"""

from __future__ import annotations

import hashlib
import math
import time
import urllib.parse
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import pyarrow as pa
import pyarrow.parquet as pq

from sdp.adapters.archives import votable
from sdp.adapters.archives.benchmarks import VIZIER_MIRRORS
from sdp.adapters.archives.transport import HttpRequest, MirrorTransport, Transport, TransportError
from sdp.adapters.archives.untrusted import UntrustedInput, validate_votable
from sdp.adapters.archives.vo import run_async, run_sync, sync_request

GAIA_TAP = "https://gea.esac.esa.int/tap-server/tap"
HR23_CLUSTERS = "J/A+A/673/A114/clusters"
HR23_MEMBERS = "J/A+A/673/A114/members"
CLUSTER_COLUMNS = ("Name", "ID", "N", "RA_ICRS", "DE_ICRS", "rt", "pmRA", "s_pmRA", "pmDE", "s_pmDE", "Plx", "s_Plx")
#: rows allowed per Gaia cone; an answer this long was cut off and is refused
MAXREC = 500_000
MAX_MEMBERS = 100_000
#: source_ids per neighbourhood query
CHUNK = 500


def vizier(inner: Transport) -> Transport:
    """VizieR at CDS, or the first mirror that answers."""
    return MirrorTransport(inner, {VIZIER_MIRRORS[0]: VIZIER_MIRRORS[1:]})


def _asu(source: str, name: str, columns: Sequence[str], max_rows: int) -> HttpRequest:
    query = urllib.parse.urlencode(
        {"-source": source, "Name": name, "-out": ",".join(columns), "-out.max": str(max_rows)}
    )
    return HttpRequest("GET", f"{VIZIER_MIRRORS[0]}/viz-bin/votable?{query}")


def _votable(transport: Transport, request: HttpRequest, what: str) -> pa.Table:
    response = transport.send(request)
    if response.status != 200:
        raise TransportError(f"{what}: HTTP {response.status}", response.status)
    validate_votable(response.body)
    return votable.parse(response.body)


def _safe_name(name: str) -> str:
    if not name or not all(c.isalnum() or c in "_-+." for c in name):
        raise ValueError(f"not a catalogue name: {name!r}")
    return name


def hr23_cluster(transport: Transport, name: str) -> dict[str, Any]:
    """One cluster's HR23 row, matched exactly by name."""
    rows = [
        r
        for r in _votable(
            transport, _asu(HR23_CLUSTERS, f"={_safe_name(name)}", CLUSTER_COLUMNS, 5), f"HR23 {name}"
        ).to_pylist()
        if str(r.get("Name", "")).strip() == name
    ]
    if len(rows) != 1:
        raise LookupError(f"HR23 lists {len(rows)} clusters named {name!r}, not one")
    found: dict[str, Any] = rows[0]
    return found


def hr23_members(transport: Transport, name: str) -> list[int]:
    """The Gaia DR3 source_ids HR23 gives as the cluster's members."""
    table = _votable(
        transport, _asu(HR23_MEMBERS, f"={_safe_name(name)}", ("Name", "GaiaDR3"), MAX_MEMBERS), f"HR23 members {name}"
    )
    if table.num_rows >= MAX_MEMBERS:
        raise UntrustedInput(f"HR23 members of {name}: {table.num_rows} rows reached the cap")
    return [int(r["GaiaDR3"]) for r in table.to_pylist() if str(r.get("Name", "")).strip() == name]


def cone_query(
    table: str,
    columns: Sequence[str],
    ra: float,
    dec: float,
    radius: float,
    plx_lo: float,
    plx_hi: float,
    g_max: float,
    names: Mapping[str, str] | None = None,
    tile: tuple[float, float, float] | None = None,
) -> str:
    """``names`` maps SDP's column name to the release's own where a release renamed one; the answer keeps
    SDP's names. With none renamed the query is the one every kept cone was fetched with. ``tile`` (ra, dec,
    radius) asks for the part of the cone inside that small circle only."""
    if not all(part.isidentifier() for part in table.split(".")) or table.count(".") != 1:
        raise ValueError(f"not a Gaia table name: {table!r}")
    n = dict(names or {})
    if not all(k.isidentifier() and v.isidentifier() for k, v in n.items()):
        raise ValueError(f"not column names: {n!r}")

    def col(c: str) -> str:
        return n.get(c, c)

    select = ", ".join(c if col(c) == c else f"{col(c)} AS {c}" for c in columns)
    return (
        f"SELECT {select} FROM {table} "
        f"WHERE 1 = CONTAINS(POINT('ICRS', {col('ra')}, {col('dec')}), "
        f"CIRCLE('ICRS', {ra:.8f}, {dec:.8f}, {radius:.8f})) "
        f"AND {col('parallax')} BETWEEN {plx_lo:.6f} AND {plx_hi:.6f} AND {col('phot_g_mean_mag')} <= {g_max:.3f}"
        + _tile(col("ra"), col("dec"), tile)
    )


def _tile(ra: str, dec: str, tile: tuple[float, float, float] | None) -> str:
    if tile is None:
        return ""
    t_ra, t_dec, t_r = tile
    return f" AND 1 = CONTAINS(POINT('ICRS', {ra}, {dec}), CIRCLE('ICRS', {t_ra:.8f}, {t_dec:.8f}, {t_r:.8f}))"


#: Gaia's archive stops an anonymous job after 60 seconds. A 2.5-degree DR4 cone toward the bulge (NGC 6475)
#: took longer, and so did a declination strip of it and a 0.75-degree tile at its dense edge; a 0.5-degree
#: tile there took about 20 seconds (11 December 2026). A wider cone is therefore asked for as tiles: small
#: circles on a square grid whose spacing is below a tile's radius times sqrt(2), so together they cover the
#: cone. A tile the archive still stops is split into tiles of half its radius.
TILE_RADIUS_DEG = 0.5
TILE_SPACING_DEG = 0.6
#: a tile is not split below this radius; one that still fails fails the cone
TILE_MIN_RADIUS_DEG = 0.125


def tiles(
    ra: float, dec: float, radius: float, tile_radius: float = TILE_RADIUS_DEG, spacing: float = TILE_SPACING_DEG
) -> list[tuple[float, float, float]]:
    """Small circles (ra, dec, radius) that together cover the cone; none for a cone that is one tile."""
    if radius <= tile_radius:
        return []
    n = math.ceil((radius + tile_radius) / spacing)
    out: list[tuple[float, float, float]] = []
    centre = _unit(ra, dec)
    for j in range(-n, n + 1):
        t_dec = dec + j * spacing
        if abs(t_dec) >= 90.0:
            continue
        # columns spaced in true degrees at this tile row's declination, so they stay 0.9 degrees apart
        step = spacing / max(math.cos(math.radians(t_dec)), 1e-6)
        m = min(math.ceil(180.0 / step), n + 1 if step <= 360.0 else 0)
        for i in range(-m, m + 1):
            t_ra = (ra + i * step) % 360.0
            if _sep(centre, _unit(t_ra, t_dec)) <= radius + tile_radius:
                out.append((t_ra, t_dec, tile_radius))
    return out


def _unit(ra: float, dec: float) -> tuple[float, float, float]:
    r, d = math.radians(ra), math.radians(dec)
    return (math.cos(d) * math.cos(r), math.cos(d) * math.sin(r), math.sin(d))


def _sep(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    dot = max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1] + a[2] * b[2]))
    return math.degrees(math.acos(dot))


def tiled_cone(
    transport: Transport,
    tile_list: Sequence[tuple[float, float, float]],
    build: Callable[[tuple[float, float, float]], str],
    what: str,
    service_url: str = GAIA_TAP,
    sleep: Callable[[float], None] = time.sleep,
    keep: Path | None = None,
) -> pa.Table:
    """A cone fetched as overlapping tiles (one async job each; ``build`` gives a tile's query), put back
    together with each star once. A tile the archive stops (ABORTED: its time limit) is asked for again as
    tiles of half its radius, down to TILE_MIN_RADIUS_DEG. With ``keep``, each finished tile is saved there
    under a name drawn from its service and query, so a run that fails late asks again only for what it lacks;
    the caller removes the folder once the whole cone is kept."""
    parts: list[pa.Table] = []
    todo = list(tile_list)
    done = 0
    while todo:
        t_ = todo.pop(0)
        query = build(t_)
        saved = None
        if keep is not None:
            saved = keep / (hashlib.sha256(f"{service_url}\n{query}".encode()).hexdigest()[:24] + ".parquet")
            if saved.exists():
                parts.append(pq.read_table(saved))
                done += 1
                continue
        try:
            part = cone(transport, query, f"{what} tile {done + 1}/{done + 1 + len(todo)}", service_url, sleep=sleep)
            if saved is not None:
                saved.parent.mkdir(parents=True, exist_ok=True)
                tmp = saved.with_suffix(".tmp")
                pq.write_table(part, tmp)
                tmp.replace(saved)
            parts.append(part)
            done += 1
        except TransportError as exc:
            half = t_[2] / 2.0
            if "ABORTED" not in str(exc) or half < TILE_MIN_RADIUS_DEG:
                raise
            todo[:0] = tiles(t_[0], t_[1], t_[2], half, half * TILE_SPACING_DEG / TILE_RADIUS_DEG)
    table = pa.concat_tables(parts, promote_options="permissive")
    seen: set[int] = set()
    first: list[int] = []
    for i, sid in enumerate(table.column("source_id").to_pylist()):
        if sid not in seen:
            seen.add(sid)
            first.append(i)
    return table.take(pa.array(first, type=pa.int64()))


def cone(
    transport: Transport,
    query: str,
    what: str,
    service_url: str = GAIA_TAP,
    mode: Literal["async", "sync"] = "async",
    sleep: Callable[[float], None] = time.sleep,
) -> pa.Table:
    """One cluster's cone, as an async job (the default, #192) or a synchronous request."""
    if mode == "async":
        table = run_async(transport, service_url, query, MAXREC, what, sleep=sleep)
    else:
        table = run_sync(transport, sync_request(service_url, query, MAXREC), what)
    if table.num_rows >= MAXREC:
        raise UntrustedInput(f"{what}: {table.num_rows} rows reached the {MAXREC} cap, so the cone was cut off")
    return table


def neighbourhood(transport: Transport, match: Mapping[str, Any], source_ids: Iterable[int]) -> dict[int, int]:
    """Earlier source_id -> later source_id, the nearest neighbour Gaia's table gives for each."""
    for key in ("table", "from_column", "to_column", "order_by"):
        if not str(match[key]).replace(".", "_").isidentifier():
            raise ValueError(f"not an identifier: {match[key]!r}")
    ids = sorted({int(i) for i in source_ids})
    best: dict[int, tuple[float, int]] = {}
    for start in range(0, len(ids), CHUNK):
        part = ids[start : start + CHUNK]
        query = (
            f"SELECT {match['from_column']}, {match['to_column']}, {match['order_by']} FROM {match['table']} "
            f"WHERE {match['from_column']} IN ({', '.join(str(i) for i in part)})"
        )
        table = run_sync(transport, sync_request(GAIA_TAP, query, CHUNK * 20), "Gaia neighbourhood")
        if table.num_rows >= CHUNK * 20:
            # a cut-off answer could lack a source's nearest neighbour, and the match is kept
            raise UntrustedInput(f"Gaia neighbourhood: {table.num_rows} rows reached the {CHUNK * 20} cap")
        for r in table.to_pylist():
            a, b, d = int(r[match["from_column"]]), int(r[match["to_column"]]), float(r[match["order_by"]])
            if a not in best or d < best[a][0]:
                best[a] = (d, b)
    return {a: b for a, (_, b) in best.items()}
