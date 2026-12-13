"""T4: `sdp companions` on invented stars: the field list from an orbit table, and a cluster screen over
a bulk Gaia copy with sweep tiles (STL-023). Not Gaia data."""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from typer.testing import CliRunner

from sdp.adapters.archives import gaia_nss as nss
from sdp.adapters.archives.tap import load_sources
from sdp.adapters.bootstrap import artifact_store
from sdp.cli import app as cli
from sdp.cli import companions as cmd

pytestmark = pytest.mark.tier("T4")
runner = CliRunner()
GAIA = load_sources()["gaia"].descriptor
PARQUET = "application/vnd.apache.parquet"
NAMES = ("GaiaSource_000000-000001.csv.gz", "GaiaSource_000002-000003.csv.gz")


def stars(rng: np.random.Generator) -> dict[str, np.ndarray]:
    nf, nc = 30_000, 200
    cl = {
        "source_id": np.arange(1, nc + 1, dtype=np.int64),
        "ra": 60.0 + rng.normal(0.0, 0.4, nc),
        "dec": 20.0 + rng.normal(0.0, 0.4, nc),
        "parallax": rng.normal(5.0, 0.03, nc),
        "pmra": rng.normal(10.0, 0.3, nc),
        "pmdec": rng.normal(-5.0, 0.3, nc),
        "phot_g_mean_mag": rng.uniform(10.0, 18.0, nc),
        "ruwe": 10 ** rng.normal(0.0, 0.03, nc),
    }
    cl["ruwe"][150:160] = 3.0
    fd = {
        "source_id": np.arange(10_000_000, 10_000_000 + nf, dtype=np.int64),
        "ra": rng.uniform(40.0, 80.0, nf),
        "dec": rng.uniform(0.0, 40.0, nf),
        "parallax": rng.uniform(0.5, 10.0, nf),
        "pmra": rng.normal(0.0, 30.0, nf),
        "pmdec": rng.normal(0.0, 30.0, nf),
        "phot_g_mean_mag": rng.uniform(10.0, 18.0, nf),
        "ruwe": 10 ** rng.normal(0.0, 0.03, nf),
    }
    return {k: np.concatenate([fd[k], cl[k]]) for k in fd}


def native(cols: dict[str, Any]) -> pa.Table:
    n = cols["ra"].size
    filled: dict[str, object] = {}
    for c in GAIA.columns:
        if c.name in cols:
            filled[c.name] = cols[c.name]
        elif c.name.endswith("_error"):
            filled[c.name] = np.full(n, 0.03, dtype=np.float32)
        elif c.name == "phot_variable_flag":
            filled[c.name] = ["NOT_AVAILABLE"] * n
        elif c.name == "duplicated_source":
            filled[c.name] = np.zeros(n, dtype=bool)
        else:
            filled[c.name] = np.zeros(n)
    return pa.table(filled)


def store_copy(root: Path, cols: dict[str, Any], prefix: str = "bulk/gaia/gaia_DR3") -> None:
    store = artifact_store(root)
    store.put(
        "".join(f"{'0' * 32}  {name}\n" for name in NAMES).encode(), "text/plain", logical_path=f"{prefix}/_MD5SUM.txt"
    )
    half = cols["ra"].size // 2
    for name, part in zip(NAMES, (slice(0, half), slice(half, None)), strict=True):
        sink = pa.BufferOutputStream()
        pq.write_table(native({k: v[part] for k, v in cols.items()}), sink)
        store.link(f"{prefix}/{name.removesuffix('.csv.gz')}.parquet", store.put(sink.getvalue().to_pybytes(), PARQUET))


def orbit_table(ids: list[int], m1: list[float], m2: list[float], plx: list[float], dark: list[bool]) -> pa.Table:
    m1a, m2a, p = np.asarray(m1), np.asarray(m2), np.full(len(ids), 600.0)
    a0 = np.cbrt((m1a + m2a) * (p / 365.25) ** 2) * m2a / (m1a + m2a) * np.asarray(plx)
    n = len(ids)
    cols: dict[str, object] = {
        c: np.full(n, 0.01) for c in (*nss.ORBIT_COLUMNS, *nss.SOURCE_COLUMNS, *nss.MASS_COLUMNS)
    }
    cols |= {
        "source_id": pa.array(ids, type=pa.int64()),
        "nss_solution_type": ["Orbital"] * n,
        "combination_method": ["Orbital+M1"] * n,
        "flag": [""] * n,
        "period": p,
        "a_thiele_innes": a0,
        "b_thiele_innes": np.zeros(n),
        "f_thiele_innes": np.zeros(n),
        "g_thiele_innes": a0,
        "parallax": np.asarray(plx),
        "significance": np.full(n, 30.0),
        "phot_g_mean_mag": np.full(n, 13.0),
        "m1": m1a,
        "m2_lower": m2a * 0.95,
        "fluxratio_upper": np.where(dark, 0.0, 0.5),
    }
    return pa.table(cols).replace_schema_metadata({b"sdp.release": b"gaia:DR3"})


@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("SDP_DATA", str(tmp_path / "data"))
    monkeypatch.setenv("SDP_ARTIFACT_ROOT", str(tmp_path / "data" / "artifacts"))
    cols = stars(np.random.default_rng(17))
    store_copy(tmp_path / "data" / "artifacts", cols)
    target = tmp_path / "data" / "companions" / cmd.ORBITS_FILE
    target.parent.mkdir(parents=True)
    pq.write_table(
        orbit_table(
            [155, 10_000_003, 4373465352415301632],
            [1.0, 1.0, 0.95],
            [3.0, 0.3, 12.0],
            [5.0, 4.0, 2.1],
            [True, False, True],
        ),
        target,
    )
    tiles = tmp_path / "data" / "sweep" / "gaia-dr3" / "tiles"
    tiles.mkdir(parents=True)
    candidate = {
        "candidate_id": "near-b057-t010-c0",
        "status": "potentially_new",
        "n_members": 150,
        "mean_parallax_mas": 5.0,
        "member_keys": [f"gaia:DR3:{i}" for i in range(1, 151)],
        "crossmatch": [],
    }
    (tiles / "near-b057-t010.json").write_text(
        json.dumps({"tile": {"scale": "near"}, "candidates": [candidate]}), "utf-8"
    )
    return tmp_path / "data"


@pytest.mark.req("STL-023")
def test_the_field_list_flags_gaia_bh1_and_says_so(data: Path) -> None:
    result = runner.invoke(cli.app, ["companions", "field"])
    assert result.exit_code == 0, result.output
    report = json.loads(result.stdout)
    assert report["gaia_bh1"]["verdict"] == "neutron-star-or-black-hole"
    assert report["flagged"] == {"neutron-star-or-black-hole": 2}
    assert "Gaia BH1 is flagged" in result.stderr
    assert (data / "companions" / "field.csv").read_text("utf-8").startswith("source_id,verdict")


@pytest.mark.req("STL-023")
def test_a_screen_finds_the_dark_partner_of_a_member_the_sweep_left_out(data: Path) -> None:
    result = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3"])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary["status"] == "EXPLORATORY"
    assert summary["clusters_screened"] == 1 and summary["flagged_in_clusters"] == 1
    (top,) = summary["top"]
    assert top["source_id"] == 155 and top["verdict"] == "neutron-star-or-black-hole" and not top["seed_member"]
    clusters = (data / "companions" / "clusters" / "clusters.csv").read_text("utf-8")
    assert "near-b057-t010-c0" in clusters


@pytest.mark.req("STL-023")
def test_a_screen_needs_one_source_of_clusters_and_a_fetched_orbit_table(data: Path, tmp_path: Path) -> None:
    both = runner.invoke(cli.app, ["companions", "screen"])
    assert both.exit_code != 0 and "exactly one" in str(both.exception)
    elsewhere = runner.invoke(cli.app, ["companions", "field", "--orbits", str(tmp_path / "none.parquet")])
    assert elsewhere.exit_code != 0 and "sdp companions fetch" in str(elsewhere.exception)


@pytest.mark.req("STL-023")
def test_fetch_writes_the_orbit_table_through_the_transport(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []

    def fake(transport: object, progress: Any = None, parts_dir: Path | None = None, release: Any = None) -> pa.Table:
        assert release is not None and release.label == "gaia:DR3"
        calls.append(1)
        return orbit_table([1], [1.0], [0.5], [3.0], [False])

    monkeypatch.setattr(nss, "fetch_orbits", fake)
    monkeypatch.setattr(cmd, "transport", lambda: None)
    out = data / "companions" / "fresh.parquet"
    result = runner.invoke(cli.app, ["companions", "fetch", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert calls == [1] and pq.read_table(out).num_rows == 1


@pytest.mark.req("STL-023")
def test_the_cluster_table_keeps_every_column_when_some_clusters_are_not_screened(data: Path, tmp_path: Path) -> None:
    listed = tmp_path / "members.csv"
    listed.write_text(
        "cluster,source_id\n" + "".join(f"A,{i}\n" for i in range(1, 151)) + "gone,999999999\ngone,888888888\n",
        "utf-8",
    )
    result = runner.invoke(cli.app, ["companions", "screen", "--members", str(listed)])
    assert result.exit_code == 0, result.output
    with (data / "companions" / "clusters" / "clusters.csv").open(newline="", encoding="utf-8") as handle:
        table = list(csv.DictReader(handle))
    assert {r["cluster_id"] for r in table} == {"A", "gone"}
    assert "wobblers_field_p" in table[0] and "note" in table[0]


@pytest.mark.req("STL-023")
def test_the_field_list_fails_when_gaia_bh1_is_not_flagged(data: Path, tmp_path: Path) -> None:
    without = tmp_path / "no-bh1.parquet"
    pq.write_table(orbit_table([155], [1.0], [3.0], [5.0], [True]), without)
    result = runner.invoke(cli.app, ["companions", "field", "--orbits", str(without), "--out", str(tmp_path)])
    assert result.exit_code != 0 and "Gaia BH1" in str(result.exception)
    assert (tmp_path / "field.csv").exists()


@pytest.mark.req("STL-036")
def test_a_screen_with_isochrones_fits_each_cluster_and_needs_a_fetched_grid(data: Path, tmp_path: Path) -> None:
    from tests.stellar.mist_toy import toy_cmd_text

    from sdp.cli.isochrones import GRID_FILE
    from sdp_stellar import isochrones as iso

    no_grid = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--isochrones"])
    assert no_grid.exit_code != 0 and "sdp isochrones fetch" in str(no_grid.exception)
    ages = tuple(round(8.0 + 0.1 * i, 2) for i in range(16))
    grid = iso.grid_from_files([iso.parse_cmd(toy_cmd_text(f, ages)) for f in (-0.25, 0.0)], iso.load_settings())
    (data / "isochrones").mkdir()
    pq.write_table(grid.to_table(), data / "isochrones" / GRID_FILE)
    result = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--isochrones", "--name", "iso"])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary["flagged_in_clusters"] == 1  # the verdicts are Gaia's rule, as without isochrones
    assert summary["isochrones"]["clusters_fitted"] == 1 and summary["isochrones"]["grid"]["mist_version"] == "1.2"
    header = (data / "companions" / "iso" / "clusters.csv").read_text("utf-8").splitlines()[0]
    assert "iso_log_age" in header and "iso_heaviest_living_msun" in header
    assert "m1_mist_msun" in (data / "companions" / "iso" / "candidates.csv").read_text("utf-8").splitlines()[0]
    # step 2's fits are reused: the same answers, without fitting the cluster again
    with (data / "companions" / "iso" / "clusters.csv").open(encoding="utf-8") as handle:
        row = next(r for r in csv.DictReader(handle) if r.get("iso_log_age"))
    earlier = {
        row["cluster_id"]: {
            **{k: float(row[f"iso_{k}"]) for k in ("log_age", "feh", "av", "distance_modulus", "on_isochrone_share")},
            "heaviest_living_msun": float(row["iso_heaviest_living_msun"]),
            "turnoff_initial_msun": float(row["iso_turnoff_initial_msun"]),
        }
    }
    run = tmp_path / "run"
    run.mkdir()
    fits = run / "fits.json"
    fits.write_text(json.dumps(earlier), "utf-8")
    made = {"settings_sha256": iso.settings_sha256(), "grid": {"source_sha256": grid.meta.get("source_sha256")}}
    (run / "summary.json").write_text(json.dumps(made), "utf-8")
    reused = runner.invoke(
        cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--isochrones", "--fits", str(fits), "--name", "re"]
    )
    assert reused.exit_code == 0, reused.output
    again = json.loads(reused.stdout)
    assert again["isochrones"]["fits_reused"] == 1 and again["flagged_in_clusters"] == 1
    # fits from other settings, or a file that is not fits, are refused before any Gaia file is read
    (run / "summary.json").write_text(json.dumps({**made, "settings_sha256": "0" * 64}), "utf-8")
    stale = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--isochrones", "--fits", str(fits)])
    assert stale.exit_code != 0 and "other isochrone settings" in str(stale.exception)
    (run / "summary.json").write_text(json.dumps(made), "utf-8")
    fits.write_text(json.dumps({"c1": {"log_age": 9.0}}), "utf-8")
    partial = runner.invoke(
        cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--isochrones", "--fits", str(fits)]
    )
    assert partial.exit_code != 0 and "lack" in str(partial.exception)
    lone = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--fits", str(fits)])
    assert lone.exit_code != 0 and "--fits needs --isochrones" in str(lone.exception)


@pytest.mark.req("STL-044")
def test_a_uc06_screen_matches_the_field_on_crowding_and_gives_the_stacked_verdict(data: Path) -> None:
    result = runner.invoke(
        cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--protocol", "uc06", "--stars", "dr3"]
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary["protocol"] == "uc06-gaia-dr4-clusters" and summary["settings_file"] == "uc06.json"
    assert summary["stars_release"] == "gaia:DR3" and summary["seeds_release"] == "gaia:DR3"
    assert summary["test"]["clusters_in_test"] == 1
    assert summary["test"]["verdict"] in ("H1", "H0", "inconclusive")
    # invented DR3 stars and an invented sweep: the verdict is shown but does not count
    assert summary["test"]["counts"] is False and summary["predeclared_test_counts"] is False
    why = " ".join(summary["test"]["not_counted_because"])
    assert "not gaia:DR4" in why and "not the predeclared one" in why
    assert summary["test"]["gaia_bh1_flagged"] is True and "Gaia BH1" not in why
    assert summary["test"]["h2_search"].startswith("not searched")
    assert summary["test"]["narrow_reading"]["combination_methods"] == ["Orbital+M1", "ORBITAL_M1"]
    listing = (data / "companions" / "clusters" / "cluster-list.json").read_bytes()
    assert hashlib.sha256(listing).hexdigest() == summary["cluster_list_sha256"]
    bad = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--protocol", "dr9"])
    assert bad.exit_code != 0 and "'trial' or 'uc06'" in str(bad.exception)


@pytest.mark.req("STL-044")
def test_a_screen_whose_uc06_test_counts_says_so_beside_its_exploratory_candidates(
    data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = cmd._uc06_test

    def counted(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {**real(*args, **kwargs), "counts": True, "not_counted_because": []}

    monkeypatch.setattr(cmd, "_uc06_test", counted)
    result = runner.invoke(
        cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--protocol", "uc06", "--stars", "dr3"]
    )
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary["predeclared_test_counts"] is True and summary["status"] == "EXPLORATORY"


def _dr4_unconfirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """gaia_releases.yaml as it was before release day: DR4's names not yet checked."""
    from dataclasses import replace

    from sdp.adapters.archives import gaia_releases

    real = gaia_releases.load_releases()
    patched = {**real, "dr4": replace(real["dr4"], confirmed=False, confirmed_on=None)}
    monkeypatch.setattr(gaia_releases, "load_releases", lambda path=None: patched)


def _as_dr4(orbits: pa.Table) -> pa.Table:
    """An invented DR3 orbit table as DR4 writes it: DR3's Orbital+M1 is DR4's ORBITAL_M1 (amendment 1)."""
    i = orbits.column_names.index("combination_method")
    methods = ["ORBITAL_M1" if m == "Orbital+M1" else m for m in orbits.column(i).to_pylist()]
    dr4 = orbits.set_column(i, "combination_method", pa.array(methods, type=pa.string()))
    return dr4.replace_schema_metadata({b"sdp.release": b"gaia:DR4"})


def _dr4_confirmed(monkeypatch: pytest.MonkeyPatch) -> None:
    """gaia_releases.yaml as it will be on release day: DR4's names confirmed."""
    from dataclasses import replace

    from sdp.adapters.archives import gaia_releases

    real = gaia_releases.load_releases()
    patched = {**real, "dr4": replace(real["dr4"], confirmed=True, confirmed_on="2026-12-02")}
    monkeypatch.setattr(gaia_releases, "load_releases", lambda path=None: patched)


@pytest.mark.req("DSI-027")
def test_a_uc06_screen_reads_dr4_by_default_and_refuses_while_its_names_are_unconfirmed(
    data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dr4_unconfirmed(monkeypatch)
    result = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--protocol", "uc06"])
    assert result.exit_code != 0
    assert "gaia-check --release dr4" in str(result.exception)
    fetch = runner.invoke(cli.app, ["companions", "fetch", "--release", "dr4"])
    assert fetch.exit_code != 0 and "not yet checked" in str(fetch.exception)
    # a DR4-labelled orbit table on disk does not get past the gate either
    dr3 = pq.read_table(data / "companions" / cmd.ORBITS_FILE)
    pq.write_table(_as_dr4(dr3), data / "companions" / cmd.orbits_file("dr4"))
    field = runner.invoke(cli.app, ["companions", "field", "--protocol", "uc06"])
    assert field.exit_code != 0 and "not yet checked" in str(field.exception)


@pytest.mark.req("STL-045")
def test_a_dr4_screen_fixes_footprints_from_dr3_seeds_and_reads_members_and_field_from_dr4(
    data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _dr4_confirmed(monkeypatch)
    # the same sky in DR4, but every star under a new source_id: the DR3 seed ids are not in it, so members
    # can only be found through footprints fixed from the DR3 copy
    cols = stars(np.random.default_rng(23))
    cols["source_id"] = cols["source_id"] + 50_000_000
    store_copy(data / "artifacts", cols, prefix="bulk/gaia/gaia_DR4")
    dr3 = pq.read_table(data / "companions" / cmd.ORBITS_FILE)
    pq.write_table(_as_dr4(dr3), data / "companions" / cmd.orbits_file("dr4"))
    result = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--protocol", "uc06"])
    assert result.exit_code == 0, result.output
    summary = json.loads(result.stdout)
    assert summary["stars_release"] == "gaia:DR4" and summary["seeds_release"] == "gaia:DR3"
    assert summary["orbits_release"] == "gaia:DR4"
    assert summary["members"] > 100
    with (data / "companions" / "clusters" / "candidates.csv").open(encoding="utf-8") as handle:
        assert all(int(r["source_id"]) not in range(1, 201) for r in csv.DictReader(handle))
    why = " ".join(summary["test"]["not_counted_because"])
    # DR4 stars and orbits: only the invented sweep's cluster list keeps this verdict from counting
    assert "orbits are" not in why and "stars are" not in why and "not the predeclared one" in why


@pytest.mark.req("STL-045")
def test_the_uc06_field_list_reads_the_declared_releases_orbits(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _dr4_confirmed(monkeypatch)
    missing = runner.invoke(cli.app, ["companions", "field", "--protocol", "uc06"])
    assert missing.exit_code != 0 and cmd.orbits_file("dr4") in str(missing.exception)
    dr3 = pq.read_table(data / "companions" / cmd.ORBITS_FILE)
    pq.write_table(_as_dr4(dr3), data / "companions" / cmd.orbits_file("dr4"))
    result = runner.invoke(cli.app, ["companions", "field", "--protocol", "uc06"])
    assert result.exit_code == 0, result.output
    assert (data / "companions" / "field-uc06.csv").exists()
    assert json.loads(result.stdout)["gaia_bh1"]["verdict"] == "neutron-star-or-black-hole"


@pytest.mark.req("STL-045")
def test_a_missing_dr4_copy_stops_the_screen_before_any_pass(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _dr4_confirmed(monkeypatch)
    passes: list[str] = []
    real = cmd._scan

    def counted(*args: Any, **kwargs: Any) -> Any:
        passes.append(str(kwargs.get("release")))
        return real(*args, **kwargs)

    monkeypatch.setattr(cmd, "_scan", counted)
    dr3 = pq.read_table(data / "companions" / cmd.ORBITS_FILE)
    pq.write_table(_as_dr4(dr3), data / "companions" / cmd.orbits_file("dr4"))
    result = runner.invoke(cli.app, ["companions", "screen", "--sweep", "gaia-dr3", "--protocol", "uc06"])
    assert result.exit_code != 0 and "bulk Gaia DR4 copy is missing" in str(result.exception)
    assert passes == [], "no pass over any copy starts before both copies are known complete"
