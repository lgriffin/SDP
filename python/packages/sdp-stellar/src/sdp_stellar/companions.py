"""Hidden companions of star-cluster members: the Gaia DR3 trial of the dark-companion screen (EXPLORATORY).

A star with an unseen partner wobbles. Gaia DR3 published an orbit for about 169,000 stars whose wobble
it could fit (``nss_two_body_orbit`` rows with Thiele-Innes elements). From an orbit's size on the sky,
its period and the star's distance, Kepler's third law gives the astrometric mass function

    f = a1^3 / P^2 = M2^3 / (M1 + M2)^2      (a1 in au, P in years, masses in solar masses)

where a1 is the orbit of the visible star about the pair's centre of mass. Taking the photocentre orbit
as a1 assumes the partner gives no light; if it does give light the photocentre moves less than the star,
so the mass found is a lower bound on the partner's mass either way. With the visible star's mass M1
(Gaia's own ``binary_masses``) the equation is solved for M2.

Gaia's own ``binary_masses`` table says, for each orbit combined with the star's mass (``Orbital+M1``),
which flux ratios between partner and star fit two main-sequence stars. When none does
(``fluxratio_upper`` = 0), or Gaia's AMRF test puts the orbit in class III, the partner cannot be an
ordinary star: it is dark. Gaia's ``m2_lower`` (the 16% level of the partner's mass) then sorts it:

* neutron star or black hole: a dark partner above the Chandrasekhar mass, so not one white dwarf;
* dark partner: a dark partner below it (a white dwarf, or a close pair of faint stars).

SDP recomputes the mass function and the partner's mass at Gaia's central M1 beside Gaia's figures, so
a reader can see the two agree (Gaia BH1 gives 12.8 solar masses both ways).

In a cluster the members share one distance, so the cluster's mean parallax replaces each star's own
(as cmd_policy ``cluster-distance`` does for the CMD). Members are found again here, blind to RUWE:
the sweep's catalogue drops stars with a high RUWE, which are exactly the ones that wobble.

The null is the field: for every (G, parallax) bin, the share of all Gaia stars that are wobblers or
that carry a flagged orbit. A cluster's expected count is the sum of its members' field shares, and a
Poisson tail says how often the field alone gives as many. DR4's epoch astrometry will let SDP fit
the orbits and their errors itself instead of taking Gaia's.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import stats
from scipy.spatial import cKDTree

SETTINGS_FILE = "companions.json"
DAYS_PER_YEAR = 365.25
#: the verdicts, from the most to the least remarkable
COMPACT = "neutron-star-or-black-hole"
DARK = "dark-partner"
ORDINARY = "ordinary"
NO_MASS = "no-mass"
UNUSABLE = "orbit-not-used"
VERDICTS = (COMPACT, DARK, ORDINARY, NO_MASS, UNUSABLE)
FLAGGED = (COMPACT, DARK)

Array = NDArray[np.float64]


#: the predeclared Gaia DR4 settings of protocol UC-06 (docs/protocols/uc06-gaia-dr4-clusters.md)
UC06_FILE = "uc06.json"
#: The hash of frozen_part() of uc06.json as Leigh accepted it (17 November 2026; dark partners decide since 18
#: November, after the DR3 dry run). It may change only before
#: the lock (git tag uc06-prereg-v1, by 24 November 2026); after that, only by a dated, labelled amendment.
UC06_V1_FROZEN_SHA256 = "a0b6bcd2fd342aca77915e93ca69f75b6ee8c51f2a260ef16b01f89ba0a79aa0"
#: The hash after amendment 1 (11 December 2026): DR4's names for the orbit settings and its measured flux
#: ratio (docs/protocols/uc06-gaia-dr4-clusters.md, "Amendment 1"). Only ``orbits`` changed; the screen
#: accepts this hash, and a test shows that putting v1's orbit settings back gives v1's hash.
UC06_FROZEN_SHA256 = "c3ba98aca3b1d75131ff44b964228819bcc7da5f41574f2bfb3206100b02794a"
#: The SHA-256 of the cluster list (each cluster's DR3 seed ids) of the DR3 dry run, 18 November 2026. A UC-06
#: run on any other list gives no verdict.
UC06_CLUSTER_LIST_SHA256 = "4e4eb5f32a30e3a633d168a096f61aa5f15f7a02d4e20cb3ec217ec55986ccbd"
#: Gaia BH1, the known answer: a run that does not call it a neutron star or black hole gives no verdict
GAIA_BH1 = 4373465352415301632
#: the settings keys that decide UC-06's result; the rest (status, notes) may be reworded
FROZEN_KEYS = ("protocol", "source_release", "orbits", "mass", "wobble", "membership", "field", "crowding", "test")


def settings_text(name: str = SETTINGS_FILE) -> str:
    return resources.files("sdp_stellar").joinpath(name).read_text("utf-8")


def load_settings(name: str = SETTINGS_FILE) -> dict[str, Any]:
    document: dict[str, Any] = json.loads(settings_text(name))
    return document


def settings_sha256(name: str = SETTINGS_FILE) -> str:
    return hashlib.sha256(settings_text(name).encode("utf-8")).hexdigest()


def frozen_part(settings: Mapping[str, Any]) -> dict[str, Any]:
    """The predeclared part of a settings document: the keys that decide the result."""
    return {k: settings[k] for k in FROZEN_KEYS if k in settings}


def frozen_sha256(settings: Mapping[str, Any]) -> str:
    text = json.dumps(frozen_part(settings), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- orbits to masses -----------------------------------------------------------------------------


def photocentre_semimajor_mas(a: Array, b: Array, f: Array, g: Array) -> Array:
    """The semi-major axis of the orbit on the sky from the Thiele-Innes elements A, B, F, G (same unit)."""
    a, b, f, g = (np.asarray(x, dtype=float) for x in (a, b, f, g))
    u = 0.5 * (a**2 + b**2 + f**2 + g**2)
    v = a * g - b * f
    return np.sqrt(u + np.sqrt(np.clip((u + v) * (u - v), 0.0, None)))


def mass_function_msun(a0_mas: Array, parallax_mas: Array, period_days: Array) -> Array:
    """f = a1^3 / P^2 in solar masses, with a1 = a0 / parallax in au and P in years."""
    a1_au = np.asarray(a0_mas, dtype=float) / np.asarray(parallax_mas, dtype=float)
    p_yr = np.asarray(period_days, dtype=float) / DAYS_PER_YEAR
    out: Array = a1_au**3 / p_yr**2
    return out


def companion_mass(mass_function: Array, m1: Array, iterations: int = 40) -> Array:
    """M2 solving M2^3 / (M1 + M2)^2 = f; NaN where f or M1 is not a finite non-negative number.

    The cubic g(x) = x^3 - f (x + M1)^2 has one positive root, above f, and is convex beyond f/3, so
    Newton's method started above the root falls to it monotonically."""
    f = np.asarray(mass_function, dtype=float)
    m1 = np.broadcast_to(np.asarray(m1, dtype=float), f.shape)
    good = np.isfinite(f) & np.isfinite(m1) & (f >= 0) & (m1 >= 0)
    ff = np.where(good, f, 0.0)
    mm = np.where(good, m1, 0.0)
    x = ff + 2.0 * mm + 1.0
    while True:  # doubled until g(x) >= 0, so the start is at or above the root
        below = x**3 - ff * (x + mm) ** 2 < 0
        if not below.any():
            break
        x = np.where(below, 2.0 * x, x)
    for _ in range(iterations):
        g = x**3 - ff * (x + mm) ** 2
        dg = 3.0 * x**2 - 2.0 * ff * (x + mm)
        step = np.where(dg > 0, g / np.where(dg > 0, dg, 1.0), 0.0)
        x = x - step
    return np.where(good, x, np.nan)


def _col(orbits: Mapping[str, Any], name: str, n: int) -> Array:
    value = orbits.get(name)
    if value is None:
        return np.full(n, np.nan)
    return np.asarray(value, dtype=float)


def companion_masses(
    orbits: Mapping[str, Any],
    settings: Mapping[str, Any],
    parallax_mas: Array | None = None,
    parallax_error_mas: Array | None = None,
) -> dict[str, Array]:
    """For each orbit: the photocentre size, the mass function, the partner mass at Gaia's M1 if it is
    dark, and the lower bound on the partner's mass.

    The lower bound is Gaia's own ``m2_lower`` from ``binary_masses``, which carries the full covariance
    of the orbit (the Thiele-Innes elements are strongly correlated, so their quoted errors drawn apart
    would be far too wide). ``parallax_mas`` replaces the orbit's own parallax by a cluster's: the mass
    function at Gaia's lower bound is moved to that distance (it scales as parallax^-3), taken at the
    cluster parallax plus the declared sigmas of its error (nearer means lighter), and solved again at
    Gaia's M1."""
    a, b, f, g = (np.asarray(orbits[f"{x}_thiele_innes"], dtype=float) for x in "abfg")
    n = len(a)
    period = np.asarray(orbits["period"], dtype=float)
    own_plx = np.asarray(orbits["parallax"], dtype=float)
    plx = own_plx if parallax_mas is None else np.asarray(parallax_mas, dtype=float)
    m1 = _col(orbits, "m1", n)
    gaia_low = _col(orbits, "m2_lower", n)

    a0 = photocentre_semimajor_mas(a, b, f, g)
    if "semi_major_axis" in orbits:
        # DR4's Orbital solutions give a0 itself (Campbell elements) and leave A, B, F, G empty
        a0 = np.where(np.isfinite(a0), a0, np.asarray(orbits["semi_major_axis"], dtype=float))
    with np.errstate(divide="ignore", invalid="ignore"):
        fm = mass_function_msun(a0, plx, period)
    m2 = companion_mass(fm, m1)
    if parallax_mas is None:
        low = gaia_low
    else:
        k = float(settings["mass"]["cluster_parallax_sigma"])
        err = np.zeros(n) if parallax_error_mas is None else np.nan_to_num(np.asarray(parallax_error_mas, dtype=float))
        near = plx + k * err
        with np.errstate(divide="ignore", invalid="ignore"):
            f_low = gaia_low**3 / (m1 + gaia_low) ** 2 * (own_plx / near) ** 3
        low = companion_mass(np.where(near > 0, f_low, np.nan), m1)
    return {"a0_mas": a0, "mass_function_msun": fm, "m2_msun": m2, "m2_lower_msun": np.asarray(low, dtype=float)}


def is_dark(orbits: Mapping[str, Any], settings: Mapping[str, Any] | None = None) -> NDArray[np.bool_]:
    """Gaia found no flux ratio that fits two main-sequence stars, or put the orbit in AMRF class III.

    With ``orbits.measured_flux_ratio`` in the settings (UC-06 amendment 1, Gaia DR4): for the listed
    combination methods Gaia measured the flux ratio instead of testing main-sequence ones, so the partner
    is dark when that ratio's upper level is below ``upper_below`` while (with ``partner_heavier``) its
    lower mass bound is above the star's own mass: a main-sequence partner heavier than the star would be
    the brighter of the two."""
    n = len(np.asarray(orbits["source_id"]))
    upper = _col(orbits, "fluxratio_upper", n)
    flag = np.asarray(orbits.get("flag", np.full(n, "")), dtype=object)
    out: NDArray[np.bool_] = (np.isfinite(upper) & (upper == 0.0)) | (flag == "AMRFClassIII")
    measured = (settings or {}).get("orbits", {}).get("measured_flux_ratio")
    if measured:
        method = np.asarray(orbits.get("combination_method", np.full(n, "")), dtype=object)
        chosen = np.isin(method, list(measured["methods"]))
        dark = np.isfinite(upper) & (upper < float(measured["upper_below"]))
        if measured.get("partner_heavier"):
            with np.errstate(invalid="ignore"):
                dark &= _col(orbits, "m2_lower", n) > _col(orbits, "m1", n)
        # a measured flux ratio replaces the main-sequence test for these methods, not adds to it
        out = np.where(chosen, dark, out)
    return out


def verdicts(
    m2_lower: Array, dark: NDArray[np.bool_], usable: NDArray[np.bool_], settings: Mapping[str, Any]
) -> NDArray[np.str_]:
    """The rule in the module docstring, applied to each orbit."""
    chandra = float(settings["mass"]["chandrasekhar_msun"])
    low = np.asarray(m2_lower, dtype=float)
    dark = np.asarray(dark, dtype=bool)
    out = np.full(low.shape, ORDINARY, dtype=object)
    out[dark] = DARK
    out[dark & np.isfinite(low) & (low > chandra)] = COMPACT
    out[~np.isfinite(low)] = NO_MASS
    out[~np.asarray(usable, dtype=bool)] = UNUSABLE
    return out.astype(str)


def usable_orbits(
    orbits: Mapping[str, Any], settings: Mapping[str, Any], own_parallax: bool = True
) -> NDArray[np.bool_]:
    """Orbits of the declared solution types and significance, combined by Gaia with the star's mass
    the declared way; with ``own_parallax`` also of the declared parallax quality."""
    o = settings["orbits"]
    n = len(np.asarray(orbits["source_id"]))
    kinds = np.asarray(orbits["nss_solution_type"], dtype=object)
    method = np.asarray(orbits.get("combination_method", np.full(n, "")), dtype=object)
    sig = np.asarray(orbits["significance"], dtype=float)
    out: NDArray[np.bool_] = (
        np.isin(kinds, list(o["solution_types"]))
        & np.isin(method, list(o["combination_methods"]))
        & (np.nan_to_num(sig) >= float(o["significance_min"]))
    )
    if own_parallax:
        plx = np.asarray(orbits["parallax"], dtype=float)
        plx_err = np.asarray(orbits["parallax_error"], dtype=float)
        with np.errstate(divide="ignore", invalid="ignore"):
            poe = plx / plx_err
        out &= np.nan_to_num(poe) >= float(o["parallax_over_error_min"])
    return out


def judge(
    orbits: Mapping[str, Any],
    settings: Mapping[str, Any],
    parallax_mas: Array | None = None,
    parallax_error_mas: Array | None = None,
) -> tuple[dict[str, Array], NDArray[np.str_]]:
    """Masses and verdicts for orbits, at their own parallax or (for cluster members) the cluster's."""
    masses = companion_masses(orbits, settings, parallax_mas, parallax_error_mas)
    # the parallax-quality gate holds at a cluster's distance too, so members and field pass the same cut
    usable = usable_orbits(orbits, settings)
    return masses, verdicts(masses["m2_lower_msun"], is_dark(orbits, settings), usable, settings)


def narrow_reading(settings: Mapping[str, Any]) -> dict[str, Any] | None:
    """UC-06 amendment 1's narrower reading, reported beside the verdict and never deciding it: the
    settings without the measured-flux-ratio methods (``ORBITAL_LIA_M1``), so only ``Orbital+M1`` and its
    DR4 name ``ORBITAL_M1`` are judged, by v1's main-sequence rule. None when there is no measured rule."""
    o = settings.get("orbits", {})
    measured = o.get("measured_flux_ratio")
    if not measured:
        return None
    left_out = set(measured["methods"])
    narrow = {k: v for k, v in o.items() if k != "measured_flux_ratio"}
    narrow["combination_methods"] = [m for m in o["combination_methods"] if m not in left_out]
    return {**settings, "orbits": narrow}


# --- the field: wobble baseline and rates ---------------------------------------------------------


def _edges(settings: Mapping[str, Any]) -> tuple[Array, Array, Array]:
    w = settings["wobble"]
    e = w["log_ruwe_edges"]
    g_edges = np.asarray(w["g_bins"], dtype=float)
    plx_edges = np.asarray(settings["field"]["parallax_bins_mas"], dtype=float)
    ruwe_edges = np.linspace(float(e["start"]), float(e["stop"]), int(e["count"]) + 1)
    return g_edges, plx_edges, ruwe_edges


def _bin(values: Array, edges: Array) -> NDArray[np.int64]:
    """Bin index, with values outside the edges clamped to the end bins; NaN gives -1."""
    v = np.asarray(values, dtype=float)
    idx = np.clip(np.searchsorted(edges, v, side="right") - 1, 0, len(edges) - 2)
    return np.where(np.isfinite(v), idx, -1)


def _crowd_edges(settings: Mapping[str, Any]) -> Array:
    """Fine log10 bins of crowding (Gaia sources in a star's HEALPix pixel); one bin when not declared."""
    c = settings.get("crowding")
    if not c:
        return np.asarray([-np.inf, np.inf])
    e = c["log_count_edges"]
    return np.linspace(float(e["start"]), float(e["stop"]), int(e["count"]) + 1)


@dataclass
class FieldCounts:
    """Counts of every scanned star by (G bin, parallax bin, crowding bin, log RUWE bin). Without a declared
    ``crowding`` the crowding axis has one bin and everything is as in the DR3 trial."""

    settings: Mapping[str, Any]
    counts: NDArray[np.int64] = field(init=False)

    def __post_init__(self) -> None:
        g, p, r = _edges(self.settings)
        c = _crowd_edges(self.settings)
        self.counts = np.zeros((len(g) - 1, len(p) - 1, len(c) - 1, len(r) - 1), dtype=np.int64)

    def add(self, g_mag: Array, parallax_mas: Array, ruwe: Array, crowding: Array | None = None) -> None:
        g_edges, p_edges, r_edges = _edges(self.settings)
        gi, pi = _bin(g_mag, g_edges), _bin(parallax_mas, p_edges)
        ci = self.crowd_bin(crowding, len(gi))
        with np.errstate(divide="ignore", invalid="ignore"):
            ri = _bin(np.log10(np.asarray(ruwe, dtype=float)), r_edges)
        ok = (gi >= 0) & (pi >= 0) & (ci >= 0) & (ri >= 0) & (np.asarray(parallax_mas, dtype=float) >= p_edges[0])
        np.add.at(self.counts, (gi[ok], pi[ok], ci[ok], ri[ok]), 1)

    def crowd_bin(self, crowding: Array | None, n: int) -> NDArray[np.int64]:
        """Each star's fine crowding bin (0 for all without a declared crowding)."""
        if "crowding" not in self.settings or not self.settings["crowding"]:
            return np.zeros(n, dtype=np.int64)
        if crowding is None:
            raise ValueError("these settings declare a crowding axis: give every star's crowding")
        with np.errstate(divide="ignore", invalid="ignore"):
            return _bin(np.log10(np.asarray(crowding, dtype=float)), _crowd_edges(self.settings))

    def baseline(self) -> tuple[Array, Array]:
        """Median and robust spread (1.4826 MAD) of log RUWE in each G bin, from the histogram."""
        _, _, r_edges = _edges(self.settings)
        centres = 0.5 * (r_edges[:-1] + r_edges[1:])
        per_g = self.counts.sum(axis=(1, 2))
        med = np.full(per_g.shape[0], np.nan)
        mad = np.full(per_g.shape[0], np.nan)
        for i, h in enumerate(per_g):
            if h.sum() == 0:
                continue
            med[i] = _hist_quantile(centres, h, 0.5)
            dev = np.abs(centres - med[i])
            order = np.argsort(dev)
            mad[i] = _hist_quantile(dev[order], h[order], 0.5)
        width = float(r_edges[1] - r_edges[0])
        return med, np.maximum(1.4826 * mad, width)

    def z(self, g_mag: Array, ruwe: Array) -> Array:
        g_edges, _, _ = _edges(self.settings)
        med, spread = self.baseline()
        gi = _bin(g_mag, g_edges)
        with np.errstate(divide="ignore", invalid="ignore"):
            lr = np.log10(np.asarray(ruwe, dtype=float))
        out: Array = np.where(gi >= 0, (lr - med[np.maximum(gi, 0)]) / spread[np.maximum(gi, 0)], np.nan)
        return out

    def stars(self) -> NDArray[np.int64]:
        out: NDArray[np.int64] = self.counts.sum(axis=(2, 3))
        return out

    def _wobblers(self) -> NDArray[np.int64]:
        """Wobblers by (G, parallax, fine crowding) bin."""
        _, _, r_edges = _edges(self.settings)
        centres = 0.5 * (r_edges[:-1] + r_edges[1:])
        med, spread = self.baseline()
        z = (centres[None, :] - med[:, None]) / spread[:, None]
        above = z > float(self.settings["wobble"]["z_min"])
        out: NDArray[np.int64] = (self.counts * above[:, None, None, :]).sum(axis=3)
        return out

    def wobbler_share(self) -> Array:
        """For each (G, parallax) bin, the share of stars with z above the declared threshold."""
        wob = self._wobblers().sum(axis=2)
        total = self.stars()
        with np.errstate(divide="ignore", invalid="ignore"):
            out: Array = np.where(total > 0, wob / total, 0.0)
        return out

    def crowd_groups(self) -> NDArray[np.int64]:
        """The crowding group of every fine crowding bin: the declared number of groups, split at the
        field's own quantiles of crowding (each group edge falls on a fine bin edge)."""
        per_c = self.counts.sum(axis=(0, 1, 3))
        k = int((self.settings.get("crowding") or {}).get("groups", 1))
        if k <= 1 or per_c.sum() == 0:
            return np.zeros(per_c.size, dtype=np.int64)
        cum = np.cumsum(per_c) / per_c.sum()
        cuts = [int(np.searchsorted(cum, q / k, side="left")) for q in range(1, k)]
        out: NDArray[np.int64] = np.searchsorted(np.asarray(cuts), np.arange(per_c.size), side="right").astype(np.int64)
        return out

    def wobbler_share_crowded(self) -> Array:
        """For each (G, parallax, crowding group), the share of stars with z above the threshold."""
        groups = self.crowd_groups()
        k = int(groups.max()) + 1
        wob, total = self._wobblers(), self.counts.sum(axis=3)
        w = np.zeros((*wob.shape[:2], k))
        t = np.zeros((*wob.shape[:2], k))
        for gidx in range(k):
            w[:, :, gidx] = wob[:, :, groups == gidx].sum(axis=2)
            t[:, :, gidx] = total[:, :, groups == gidx].sum(axis=2)
        with np.errstate(divide="ignore", invalid="ignore"):
            out: Array = np.where(t > 0, w / t, 0.0)
        return out


# --- crowding from Gaia source ids ----------------------------------------------------------------


def healpix_pixel(source_id: NDArray[np.int64], level: int) -> NDArray[np.int64]:
    """A Gaia source's nested HEALPix pixel at ``level`` (0 to 12), read from its source_id: Gaia packs
    the level-12 pixel into the bits above 2^35 (Gaia DR3 documentation, source_id)."""
    if not 0 <= level <= 12:
        raise ValueError(f"HEALPix level {level} is outside 0..12")
    shift = 35 + 2 * (12 - level)
    out: NDArray[np.int64] = np.right_shift(np.asarray(source_id, dtype=np.int64), shift)
    return out


@dataclass
class SourceDensity:
    """How many Gaia sources, of any brightness or parallax, fall in each HEALPix pixel of one level:
    the crowding a star sits in (a level-11 pixel is about 3 square arcminutes)."""

    level: int
    counts: NDArray[np.int64] = field(init=False)

    def __post_init__(self) -> None:
        self.counts = np.zeros(12 * 4**self.level, dtype=np.int64)

    def add(self, source_id: NDArray[np.int64]) -> None:
        pixels, n = np.unique(healpix_pixel(source_id, self.level), return_counts=True)
        self.counts[pixels] += n  # unique pixels, so no repeated index is lost; no full-sky temporary

    def of(self, source_id: NDArray[np.int64]) -> NDArray[np.int64]:
        out: NDArray[np.int64] = self.counts[healpix_pixel(source_id, self.level)]
        return out


# --- the stacked test of UC-06 --------------------------------------------------------------------


def holm(p_values: Sequence[float]) -> list[float]:
    """Holm's step-down adjustment of a family of p-values, in the order given."""
    p = np.asarray(p_values, dtype=float)
    order = np.argsort(p)
    m = p.size
    adjusted = np.empty(m)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, min(1.0, float((m - rank) * p[i])))
        adjusted[i] = running
    return [float(x) for x in adjusted]


def _stack(
    used: Sequence[Mapping[str, Any]], count: str, expected_key: str, p_key: str
) -> tuple[int, float, float, list[float]]:
    observed = sum(int(c[count]) for c in used)
    expected = float(sum(float(c[expected_key] or 0.0) for c in used))
    adjusted = holm([poisson_tail(int(c[count]), float(c[expected_key] or 0.0)) for c in used]) if used else []
    return observed, expected, poisson_tail(observed, expected), adjusted


def stacked_test(clusters: Sequence[Mapping[str, Any]], settings: Mapping[str, Any]) -> dict[str, Any]:
    """UC-06's decision: every screened cluster up to the declared size, its members with a flagged dark
    partner and the field's expectation for them summed, one Poisson tail, and the declared verdict rule.
    The wobble excess is computed the same way and reported beside it, with the DR3 dry run as its
    baseline; it does not decide (Gaia DR3 already showed it, 18 November 2026). Per-cluster Holm
    p-values are reported and do not change the verdict."""
    t = settings["test"]
    cap = int(t["max_members"])
    used = [c for c in clusters if c.get("members") and int(c["members"]) <= cap]
    left = [c["cluster_id"] for c in clusters if c.get("members") and int(c["members"]) > cap]
    dark, dark_exp, dark_p, dark_holm = _stack(used, "flagged_orbits", "flagged_expected", "flagged_field_p")
    if not used:
        verdict = "no-clusters"
    elif dark_p < float(t["h1_p_below"]) and dark >= int(t["h1_min_members"]):
        verdict = "H1"
    elif dark_p > float(t["h0_p_above"]) and dark_exp >= float(t["h0_min_expected"]):
        verdict = "H0"
    else:
        verdict = "inconclusive"
    wob, wob_exp, wob_p, wob_holm = _stack(used, "wobblers", "wobblers_expected", "wobblers_field_p")
    narrow: dict[str, Any] = {}
    if used and all("flagged_orbits_narrow" in c for c in used):
        n_obs, n_exp, n_p, n_holm = _stack(
            used, "flagged_orbits_narrow", "flagged_expected_narrow", "flagged_field_p_narrow"
        )
        reading = narrow_reading(settings)
        narrow = {
            "narrow_reading": {
                "reported_only": True,
                "why": "UC-06 amendment 1 promises this count beside the verdict: ORBITAL_M1 only, the closest "
                "literal match to v1",
                "combination_methods": reading["orbits"]["combination_methods"] if reading else None,
                "dark_partners": n_obs,
                "dark_partners_expected": _r(n_exp),
                "p": _r(n_p),
                "holm_p": {c["cluster_id"]: _r(x) for c, x in zip(used, n_holm, strict=True)},
            }
        }
    return {
        "verdict": verdict,
        "decided_by": "dark-partners",
        "clusters_in_test": len(used),
        "clusters_over_size_cap": left,
        "dark_partners": dark,
        "dark_partners_expected": _r(dark_exp),
        "p": _r(dark_p),
        "holm_p": {c["cluster_id"]: _r(x) for c, x in zip(used, dark_holm, strict=True)},
        "wobble": {
            "reported_only": True,
            "wobblers": wob,
            "wobblers_expected": _r(wob_exp),
            "excess_fraction": _r((wob - wob_exp) / wob_exp) if wob_exp > 0 else None,
            "p": _r(wob_p),
            "holm_p": {c["cluster_id"]: _r(x) for c, x in zip(used, wob_holm, strict=True)},
            "dr3_baseline": t["wobble"]["dr3_dry_run"],
        },
        **narrow,
    }


def _hist_quantile(x: Array, h: NDArray[np.int64], q: float) -> float:
    c = np.cumsum(h)
    return float(x[int(np.searchsorted(c, q * c[-1]))])


def bin_index(
    g_mag: Array, parallax_mas: Array, settings: Mapping[str, Any]
) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    g_edges, p_edges, _ = _edges(settings)
    return _bin(g_mag, g_edges), _bin(parallax_mas, p_edges)


def poisson_tail(observed: int, expected: float) -> float:
    """P(N >= observed) for N ~ Poisson(expected): how often the field alone gives this many."""
    if observed <= 0:
        return 1.0
    if expected <= 0:
        return 0.0
    return float(stats.poisson.sf(observed - 1, expected))


# --- clusters and their members -------------------------------------------------------------------


def _unit(ra_deg: Array, dec_deg: Array) -> Array:
    ra, dec = np.radians(np.asarray(ra_deg, dtype=float)), np.radians(np.asarray(dec_deg, dtype=float))
    return np.stack([np.cos(dec) * np.cos(ra), np.cos(dec) * np.sin(ra), np.sin(dec)], axis=-1)


def _sep_deg(u1: Array, u2: Array) -> Array:
    return np.degrees(2.0 * np.arcsin(np.clip(np.linalg.norm(u1 - u2, axis=-1) / 2.0, 0.0, 1.0)))


@dataclass(frozen=True)
class Cluster:
    cluster_id: str
    status: str
    matches: str
    seed_ids: frozenset[int]


def clusters_from_tiles(results: Iterable[Mapping[str, Any]], statuses: Sequence[str] = ()) -> list[Cluster]:
    """One cluster per distinct sweep candidate (cross-shell copies dropped), its members' Gaia source_ids."""
    from sdp_stellar.sweep import distinct

    out = []
    for c in distinct(list(results))[0]:
        if statuses and c["status"] not in statuses:
            continue
        ids = frozenset(int(k.rsplit(":", 1)[1]) for k in c.get("member_keys", []) if k.startswith("gaia:"))
        names = sorted({m["name"] for x in c.get("crossmatch", []) for m in x.get("matches", [])})
        out.append(Cluster(str(c["candidate_id"]), str(c["status"]), ", ".join(names), ids))
    return out


def clusters_from_rows(rows: Iterable[Mapping[str, str]]) -> list[Cluster]:
    """Clusters from a plain table of (cluster, source_id) rows, e.g. a published member list."""
    groups: dict[str, set[int]] = {}
    for r in rows:
        groups.setdefault(str(r["cluster"]), set()).add(int(r["source_id"]))
    return [Cluster(name, "listed", "", frozenset(ids)) for name, ids in sorted(groups.items())]


@dataclass(frozen=True)
class Footprint:
    """Where a cluster's seed members are, used to find its members again, blind to RUWE."""

    unit: Array
    radius_deg: float
    pmra: float
    pmdec: float
    pm_spread: float
    parallax: float
    parallax_spread: float
    seeds_found: int


def footprint(
    stars: Mapping[str, Array], seed_rows: NDArray[np.int64], settings: Mapping[str, Any]
) -> Footprint | None:
    """Centre, radius, motion and parallax of the seed members found in the scanned stars."""
    if len(seed_rows) < 3:
        return None
    m = settings["membership"]
    u = _unit(stars["ra"][seed_rows], stars["dec"][seed_rows])
    centre = u.mean(axis=0)
    centre /= np.linalg.norm(centre)
    radius = float(np.max(_sep_deg(u, centre[None, :]))) * float(m["radius_factor"])
    pmra, pmdec = stars["pmra"][seed_rows], stars["pmdec"][seed_rows]
    plx = stars["parallax"][seed_rows]

    def spread(x: Array) -> float:
        return float(1.4826 * np.median(np.abs(x - np.median(x))))

    pm_spread = max(math.hypot(spread(pmra), spread(pmdec)) / math.sqrt(2.0), float(m["pm_floor_masyr"]))
    return Footprint(
        centre,
        radius,
        float(np.median(pmra)),
        float(np.median(pmdec)),
        pm_spread,
        float(np.median(plx)),
        spread(plx),
        len(seed_rows),
    )


def members(
    stars: Mapping[str, Array], fp: Footprint, candidates: NDArray[np.int64], settings: Mapping[str, Any]
) -> NDArray[np.int64]:
    """The candidate rows inside the footprint whose motion and parallax agree with the cluster's, within
    the declared sigmas of the cluster's spread and each star's own errors. RUWE is never looked at."""
    m = settings["membership"]
    if len(candidates) == 0:
        return candidates
    u = _unit(stars["ra"][candidates], stars["dec"][candidates])
    inside = _sep_deg(u, fp.unit[None, :]) <= fp.radius_deg
    dpm = np.hypot(stars["pmra"][candidates] - fp.pmra, stars["pmdec"][candidates] - fp.pmdec)
    pm_err = np.hypot(np.nan_to_num(stars["pmra_error"][candidates]), np.nan_to_num(stars["pmdec_error"][candidates]))
    pm_ok = dpm <= float(m["pm_sigma"]) * np.sqrt(fp.pm_spread**2 + pm_err**2)
    dplx = np.abs(stars["parallax"][candidates] - fp.parallax)
    plx_err = np.nan_to_num(stars["parallax_error"][candidates])
    plx_ok = dplx <= float(m["parallax_sigma"]) * np.sqrt(fp.parallax_spread**2 + plx_err**2)
    out: NDArray[np.int64] = candidates[inside & pm_ok & plx_ok]
    return out


def near_any(footprints: Sequence[Footprint], ra_deg: Array, dec_deg: Array) -> NDArray[np.bool_]:
    """Stars inside at least one cluster's footprint radius (the rows the second scan keeps)."""
    out = np.zeros(len(np.asarray(ra_deg)), dtype=bool)
    if not footprints or len(out) == 0:
        return out
    tree = cKDTree(_unit(ra_deg, dec_deg))  # one tree of the file's stars, one ball query per cluster
    for fp in footprints:
        hits = tree.query_ball_point(fp.unit, 2.0 * math.sin(math.radians(fp.radius_deg) / 2.0) + 1e-12)
        if hits:
            out[np.asarray(hits, dtype=np.int64)] = True
    return out


# --- the screen -----------------------------------------------------------------------------------


def field_orbit_share(
    orbits: Mapping[str, Any], field: FieldCounts, settings: Mapping[str, Any]
) -> NDArray[np.float64]:
    """The field share of stars with a flagged orbit in each (G, parallax) bin: every orbit star judged at
    its own parallax, counted once however many solutions it has, and only inside the scanned parallax
    range (the bins clamp, so a nearer-than-floor star would otherwise land in the first bin)."""
    orbit_ids = np.asarray(orbits["source_id"], dtype=np.int64)
    _, own_verdict = judge(orbits, settings)
    own_plx = np.asarray(orbits["parallax"], dtype=float)
    gi_o, pi_o = bin_index(np.asarray(orbits["phot_g_mean_mag"], dtype=float), own_plx, settings)
    total = field.stars()
    flagged = np.zeros(total.shape)
    floor = float(np.asarray(settings["field"]["parallax_bins_mas"], dtype=float)[0])
    ok = (gi_o >= 0) & (pi_o >= 0) & (own_plx >= floor) & np.isin(own_verdict, FLAGGED)
    first = np.zeros(len(orbit_ids), dtype=bool)
    seen: set[int] = set()
    for i in np.flatnonzero(ok):
        if int(orbit_ids[i]) not in seen:
            seen.add(int(orbit_ids[i]))
            first[i] = True
    np.add.at(flagged, (gi_o[first], pi_o[first]), 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(total > 0, flagged / total, 0.0)


def _narrow_counts(
    row: dict[str, Any], share: NDArray[np.float64], gi: NDArray[np.int64], pi: NDArray[np.int64]
) -> dict[str, Any]:
    observed = int(row.get("flagged_orbits_narrow", 0))
    expected = float(share[gi, pi].sum())
    return {
        "flagged_orbits_narrow": observed,
        "flagged_expected_narrow": expected,
        "flagged_field_p_narrow": _r(poisson_tail(observed, expected)),
    }


def screen(
    clusters: Sequence[Cluster],
    stars: Mapping[str, Array],
    orbits: Mapping[str, Any],
    field: FieldCounts,
    settings: Mapping[str, Any],
    grid: Any = None,
    fits: Mapping[str, Mapping[str, Any]] | None = None,
    seed_stars: Mapping[str, Array] | None = None,
) -> dict[str, Any]:
    """Every cluster's members found again, their wobble z and any published orbit's partner mass, and
    each cluster's counts against what the field gives for stars of the same G and parallax.

    ``stars`` holds the scanned rows (``source_id``, ``ra``, ``dec``, ``parallax``, ``parallax_error``,
    ``pmra``, ``pmra_error``, ``pmdec``, ``pmdec_error``, ``phot_g_mean_mag``, ``ruwe``) of every seed
    member and every star near a cluster; ``orbits`` the Gaia orbit table with ``binary_masses``.

    With a MIST ``grid`` (sdp_stellar.isochrones.Grid) and a ``bp_rp`` column, each cluster's members are
    also fitted with an isochrone (STL-036): the cluster's row gains its age, [Fe/H], A_V and distance
    modulus, and each orbit's row gains the visible star's mass on that isochrone, the partner's masses
    with it, and whether the partner's lower bound is heavier than any star still alive at the cluster's
    age. The verdicts stay Gaia's rule (STL-020); the isochrone columns sit beside them. ``fits`` (by
    cluster id, as ``sdp isochrones fit`` writes them) are used instead of fitting a cluster again.

    ``seed_stars``, when given, holds the seed members' rows from another release than ``stars``: each
    footprint is fixed from them, and the members are found in ``stars`` (UC-06: footprints from DR3, members
    in DR4). Without it the seeds are looked up in ``stars``."""
    ids = np.asarray(stars["source_id"], dtype=np.int64)
    row_of = {int(s): i for i, s in enumerate(ids)}
    seed_source = stars if seed_stars is None else seed_stars
    seed_row_of = (
        row_of
        if seed_stars is None
        else {int(s): i for i, s in enumerate(np.asarray(seed_stars["source_id"], dtype=np.int64))}
    )
    orbit_ids = np.asarray(orbits["source_id"], dtype=np.int64)
    orbit_rows: dict[int, list[int]] = {}
    for i, s in enumerate(orbit_ids):
        orbit_rows.setdefault(int(s), []).append(i)
    orbit_share = field_orbit_share(orbits, field, settings)
    narrow = narrow_reading(settings)
    narrow_share = field_orbit_share(orbits, field, narrow) if narrow is not None else None
    crowded = bool(settings.get("crowding"))
    if crowded and "crowding" not in stars:
        raise ValueError("these settings declare a crowding axis: the stars need a crowding column")
    wobble_share = field.wobbler_share_crowded() if crowded else field.wobbler_share()
    groups = field.crowd_groups()
    z_all = field.z(np.asarray(stars["phot_g_mean_mag"], dtype=float), np.asarray(stars["ruwe"], dtype=float))
    z_min = float(settings["wobble"]["z_min"])

    tree = cKDTree(_unit(stars["ra"], stars["dec"])) if len(ids) else None
    rows: list[dict[str, Any]] = []
    summary: list[dict[str, Any]] = []
    for c in clusters:
        seeds = np.asarray(sorted(seed_row_of[s] for s in c.seed_ids if s in seed_row_of), dtype=np.int64)
        fp = footprint(seed_source, seeds, settings)
        if fp is None:
            floor = float(settings["membership"]["parallax_min_mas"])
            summary.append(
                {
                    "cluster_id": c.cluster_id,
                    "status": c.status,
                    "matches": c.matches,
                    "members": 0,
                    "seeds": len(c.seed_ids),
                    "seeds_in_scan": len(seeds),
                    "out_of_scope": len(seeds) == 0,
                    "note": (
                        f"out of scope: none of its seed members is inside the scan (parallax >= {floor:g} mas)"
                        if len(seeds) == 0
                        else f"fewer than 3 seed members found in the scan ({len(seeds)} of {len(c.seed_ids)})"
                    ),
                }
            )
            continue
        assert tree is not None
        chord = 2.0 * math.sin(math.radians(fp.radius_deg) / 2.0) + 1e-12
        near = np.asarray(sorted(tree.query_ball_point(fp.unit, chord)), dtype=np.int64)
        mem = members(stars, fp, near, settings)
        gi, pi = bin_index(stars["phot_g_mean_mag"][mem], stars["parallax"][mem], settings)
        good = (gi >= 0) & (pi >= 0)
        if crowded:
            ci = field.crowd_bin(stars["crowding"][mem], len(mem))
            good &= ci >= 0
            expected_wob = float(wobble_share[gi[good], pi[good], groups[ci[good]]].sum())
        else:
            expected_wob = float(wobble_share[gi[good], pi[good]].sum())
        expected_orb = float(orbit_share[gi[good], pi[good]].sum())
        narrow_row: dict[str, Any] = {}
        wob = int(np.sum(z_all[mem] > z_min))
        with_orbit = [(r, o) for r in mem for o in orbit_rows.get(int(ids[r]), [])]
        fp_err = fp.parallax_spread / math.sqrt(max(len(mem), 1))
        names = [c.cluster_id, *[m.strip() for m in str(c.matches or "").split(",") if m.strip()]]
        iso_fit, iso_row = _isochrone(stars, mem, fp.parallax, fp_err, grid, (fits or {}).get(c.cluster_id), names)
        flagged_members: set[int] = set()
        if with_orbit:
            o_idx = np.asarray([o for _, o in with_orbit])
            sub = {k: np.asarray(v)[o_idx] for k, v in orbits.items()}
            masses, verdict = judge(sub, settings, np.full(len(o_idx), fp.parallax), np.full(len(o_idx), fp_err))
            if narrow is not None:
                _, narrow_verdict = judge(sub, narrow, np.full(len(o_idx), fp.parallax), np.full(len(o_idx), fp_err))
                narrow_row["flagged_orbits_narrow"] = len(
                    {int(ids[r]) for j, (r, _) in enumerate(with_orbit) if str(narrow_verdict[j]) in FLAGGED}
                )
            mist = _mist_masses(stars, [r for r, _ in with_orbit], sub, masses, iso_fit, grid)
            for j, (r, _) in enumerate(with_orbit):
                v = str(verdict[j])
                if v in FLAGGED:
                    flagged_members.add(int(ids[r]))
                rows.append(
                    {
                        "cluster_id": c.cluster_id,
                        "cluster_status": c.status,
                        "cluster_matches": c.matches,
                        "source_id": int(ids[r]),
                        "seed_member": int(ids[r]) in c.seed_ids,
                        "verdict": v,
                        "m2_lower_msun": _r(masses["m2_lower_msun"][j]),
                        "m2_dark_msun": _r(masses["m2_msun"][j]),
                        "m1_msun": _r(sub["m1"][j]),
                        "gaia_m2_lower_msun": _r(sub["m2_lower"][j]),
                        "fluxratio_upper": _r(sub["fluxratio_upper"][j]),
                        "gaia_flag": str(sub["flag"][j] or ""),
                        "period_days": _r(sub["period"][j]),
                        "a0_mas": _r(masses["a0_mas"][j]),
                        "solution_type": str(sub["nss_solution_type"][j]),
                        "significance": _r(sub["significance"][j]),
                        "cluster_parallax_mas": _r(fp.parallax),
                        "own_parallax_mas": _r(stars["parallax"][r]),
                        "g_mag": _r(stars["phot_g_mean_mag"][r]),
                        "ruwe": _r(stars["ruwe"][r]),
                        "wobble_z": _r(z_all[r]),
                        **{k: v[j] for k, v in mist.items()},
                    }
                )
        summary.append(
            {
                "cluster_id": c.cluster_id,
                "status": c.status,
                "matches": c.matches,
                "seeds_found": fp.seeds_found,
                "members": len(mem),
                "parallax_mas": _r(fp.parallax),
                "radius_deg": _r(fp.radius_deg),
                "wobblers": wob,
                "wobblers_expected": expected_wob,
                "wobblers_field_p": _r(poisson_tail(wob, expected_wob)),
                "orbits": len({r for r, _ in with_orbit}),
                "flagged_orbits": len(flagged_members),
                "flagged_expected": expected_orb,
                "flagged_field_p": _r(poisson_tail(len(flagged_members), expected_orb)),
                **(_narrow_counts(narrow_row, narrow_share, gi[good], pi[good]) if narrow_share is not None else {}),
                **iso_row,
            }
        )
    order = {v: i for i, v in enumerate(VERDICTS)}
    rows.sort(key=lambda r: (order.get(r["verdict"], 9), -(r["m2_lower_msun"] or 0.0)))
    _, own_verdict = judge(orbits, settings)
    field_verdicts = {v: int(np.sum(own_verdict == v)) for v in VERDICTS}
    return {"candidates": rows, "clusters": summary, "field_orbit_verdicts": field_verdicts}


def _isochrone(
    stars: Mapping[str, Array],
    mem: NDArray[np.int64],
    parallax: float,
    parallax_err: float,
    grid: Any,
    earlier: Mapping[str, Any] | None = None,
    names: Sequence[str] = (),
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """The cluster's isochrone fit and its columns for clusters.csv; nothing without a grid or colours.
    An ``earlier`` fit of the same cluster is used as it is, saving the fit."""
    if grid is None or "bp_rp" not in stars:
        return None, {}
    from sdp_stellar import isochrones

    if earlier is not None:
        # the cluster's isochrone (age, [Fe/H], A_V, distance) from the earlier fit of its seed members; the
        # share on it is measured again on the members found here, which are the stars the masses are for
        fit: dict[str, Any] | None = dict(earlier)
        row = {f"iso_{k}": earlier[k] for k in ("log_age", "feh", "av", "distance_modulus")}
        on = isochrones.member_masses(
            np.asarray(stars["bp_rp"], dtype=float)[mem],
            np.asarray(stars["phot_g_mean_mag"], dtype=float)[mem],
            earlier,
            grid,
        )
        measured = np.isfinite(on["distance"])
        row["iso_on_isochrone_share"] = round(float(on["on_isochrone"][measured].mean()), 4) if measured.any() else None
        row["iso_heaviest_living_msun"] = earlier["heaviest_living_msun"]
        row["iso_turnoff_initial_msun"] = earlier["turnoff_initial_msun"]
        row["iso_from"] = "the sweep fit of the seed members"
        row["iso_seed_on_isochrone_share"] = earlier["on_isochrone_share"]
        row["iso_feh_prior"] = _prior_text(earlier.get("feh_prior"))
        return fit, row
    settings = isochrones.load_settings()
    zp = float(settings["parallax"]["zero_point_mas"])
    feh_prior = isochrones.metallicity_prior(
        names,
        np.asarray(stars["ra"], dtype=float)[mem] if "ra" in stars and len(mem) else None,
        np.asarray(stars["dec"], dtype=float)[mem] if "dec" in stars and len(mem) else None,
        1000.0 / (parallax - zp) if parallax - zp > 0 else None,
        settings,
    )
    try:
        fit = isochrones.fit_cluster(
            np.asarray(stars["bp_rp"], dtype=float)[mem],
            np.asarray(stars["phot_g_mean_mag"], dtype=float)[mem],
            parallax,
            parallax_err,
            grid,
            settings,
            feh_prior,
        )
    except ValueError as exc:  # no metallicity in range, or no distance from the parallax: this cluster only
        return None, {"iso_note": f"no isochrone fit: {exc}"}
    if fit is None:
        return None, {"iso_note": "too few members with a colour for an isochrone fit"}
    row = {f"iso_{k}": fit[k] for k in ("log_age", "feh", "av", "distance_modulus", "on_isochrone_share")}
    row["iso_heaviest_living_msun"] = fit["heaviest_living_msun"]
    row["iso_turnoff_initial_msun"] = fit["turnoff_initial_msun"]
    row["iso_feh_prior"] = _prior_text(fit.get("feh_prior"))
    return fit, row


def _prior_text(prior: Mapping[str, Any] | None) -> str:
    """The [Fe/H] prior a fit used, as clusters.csv shows it; "none" when it had none."""
    return "{mean} ± {sigma} ({source})".format(**prior) if prior else "none"


def _mist_masses(
    stars: Mapping[str, Array],
    rows: Sequence[int],
    sub: Mapping[str, Any],
    masses: Mapping[str, Array],
    fit: Mapping[str, Any] | None,
    grid: Any,
) -> dict[str, list[Any]]:
    """Per orbit: the visible star's current mass on the cluster's isochrone, the dark partner's mass
    with it, Gaia's lower bound carried over to it (the same mass function at the new M1), and whether
    that bound is heavier than any living star of the cluster. Empty without a fit."""
    if fit is None:
        return {}
    from sdp_stellar import isochrones

    r = np.asarray(rows, dtype=np.int64)
    on = isochrones.member_masses(
        np.asarray(stars["bp_rp"], dtype=float)[r], np.asarray(stars["phot_g_mean_mag"], dtype=float)[r], fit, grid
    )
    m1 = on["star_mass"]
    low = np.asarray(masses["m2_lower_msun"], dtype=float)
    gaia_m1 = _col(sub, "m1", r.size)
    with np.errstate(divide="ignore", invalid="ignore"):
        f_low = low**3 / (gaia_m1 + low) ** 2
    m2_dark = companion_mass(masses["mass_function_msun"], m1)
    m2_low = companion_mass(f_low, m1)
    heaviest = float(fit["heaviest_living_msun"])
    return {
        "m1_mist_msun": [_r(x) for x in m1],
        "m1_mist_on_isochrone": [bool(x) for x in on["on_isochrone"]],
        "m1_mist_g_offset_mag": [_r(x) for x in on["g_offset"]],
        "m2_dark_mist_msun": [_r(x) for x in m2_dark],
        "m2_lower_mist_msun": [_r(x) for x in m2_low],
        "heavier_than_living": [bool(math.isfinite(x) and x > heaviest) for x in m2_low],
    }


def _r(x: Any, digits: int = 6) -> float | None:
    v = float(x)
    return round(v, digits) if math.isfinite(v) else None


def field_orbits(orbits: Mapping[str, Any], settings: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every published orbit screened with its own parallax, no clusters: the known-answer check
    (Gaia BH1 must come out a neutron star or black hole) and the field's own list of flagged orbits."""
    masses, verdict = judge(orbits, settings)
    keep = np.flatnonzero(np.isin(verdict, FLAGGED))
    rows = [
        {
            "source_id": int(orbits["source_id"][i]),
            "verdict": str(verdict[i]),
            "m2_lower_msun": _r(masses["m2_lower_msun"][i]),
            "m2_dark_msun": _r(masses["m2_msun"][i]),
            "m1_msun": _r(orbits["m1"][i]),
            "period_days": _r(orbits["period"][i]),
            "parallax_mas": _r(orbits["parallax"][i]),
            "g_mag": _r(orbits["phot_g_mean_mag"][i]),
            "solution_type": str(orbits["nss_solution_type"][i]),
            "significance": _r(orbits["significance"][i]),
            "gaia_flag": str(orbits["flag"][i] or ""),
        }
        for i in keep
    ]
    rows.sort(key=lambda r: (r["verdict"] != COMPACT, -float(r["m2_lower_msun"] or 0.0)))
    return rows
