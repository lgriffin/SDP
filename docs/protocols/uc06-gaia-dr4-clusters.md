# Protocol UC-06: star clusters in Gaia DR4, predeclared before the release

- Protocol id: `uc06-gaia-dr4-clusters`, version 1.1.0 (1.0.0 locked on 18 November 2026; amendment 1 on 11 December 2026, below): tag [`uc06-prereg-v1`](https://github.com/lgriffin/SDP/releases/tag/uc06-prereg-v1) (commit 35ded1b), deposited on Zenodo as [doi:10.5281/zenodo.24354087](https://doi.org/10.5281/zenodo.24354087) (all versions: [10.5281/zenodo.24354086](https://doi.org/10.5281/zenodo.24354086)). The deposited text is this file as of that tag; later edits are listed under "History"
- Modules: `sdp_stellar.dr4_delta` (Part A), `sdp_stellar.companions` (Part B)
- Predeclared Part B settings: [`sdp_stellar/uc06.json`](../../python/packages/sdp-stellar/src/sdp_stellar/uc06.json). The hash of its deciding keys is pinned as `UC06_FROZEN_SHA256` (at the lock `a0b6bcd2fd342aca77915e93ca69f75b6ee8c51f2a260ef16b01f89ba0a79aa0`, kept as `UC06_V1_FROZEN_SHA256`; after amendment 1 `c3ba98aca3b1d75131ff44b964228819bcc7da5f41574f2bfb3206100b02794a`; the declared release, `gaia:DR4`, is part of it), a test checks it, and `sdp companions screen --protocol uc06` refuses any other settings. Requirement STL-044.
- Lock deadline: Monday 24 November 2026 (met on 18 November). The Gaia archive goes offline on 25 November and Gaia DR4 is released on 2 December 2026.
- Rule of this protocol: it is committed, tagged and deposited publicly before any Gaia DR4 data is read. Anything changed after the lock is a dated, labelled amendment and is reported as such.

- Cluster list (DR3 seeds of every cluster screened): SHA-256 `4e4eb5f32a30e3a633d168a096f61aa5f15f7a02d4e20cb3ec217ec55986ccbd`, from the DR3 dry run of 18 November 2026. The DR4 run must give the same hash.

## Research questions

- **Part A (measurement, sure to give a result):** for the 24 seed clusters frozen on 5 November 2026, how do member counts, mean parallax, distance and mean proper motion change from Gaia DR3 to DR4 under one fixed selection?
- **Part B (test, may give a null):** do star-cluster members hold more unseen (dark) orbital partners than field stars of the same brightness and distance, and is any of them heavier than 1.4 solar masses?

Part A is already frozen (`sdp_stellar.dr4_delta.FROZEN_SHA256`, PR #191; see [docs/dr4-delta.md](../dr4-delta.md)). This protocol adopts it unchanged and adds nothing to it.

## Part B: hypotheses

| Id | Statement |
|---|---|
| UC06-H1 | Cluster members, taken together, hold more Gaia DR4 orbits with a dark partner than field stars of the same G and parallax. |
| UC06-H0 | They hold no more than the field. |
| UC06-H2 | At least one cluster member has a Gaia DR4 orbit whose dark partner's lower mass bound is above 1.4 solar masses and is heavier than any star still alive at the cluster's age. |

H1 is decided by one stacked test. H2 is a search: a hit is a named candidate, not a population claim.

## Part B: clusters and members (fixed from DR3, before DR4)

- **Cluster list:** the clusters of the DR3 whole-sky sweep (`gaia-dr3`, the run of 4 November 2026) with status known, inconclusive or potentially new, and at least 3 seed members at parallax 1 mas or more. This is the 52 clusters screened on 4 November. The 62 clusters whose seeds lie beyond 1 kpc are out of scope, and the screen now says so for each (`out_of_scope`).
- **Scope: 1 kpc** (accepted). The wobble a dark partner causes shrinks with distance, and the 4 November run already peaked at 23.6 GB.
- **Members:** found again in DR4 from each cluster's DR3 seed footprint, motion and parallax, blind to RUWE (STL-022), with the membership settings of `uc06.json` (the same as the DR3 trial's).
- **Large groups:** a group of more than 3,000 members is reported but left out of the stacked test, because the two DR3 near-misses (4,696 and 26,425 members) look like field structure, not clusters. The cap is 3,000 members (accepted).

Every screen writes the cluster list with each cluster's seed ids (`cluster-list.json`) and its SHA-256. The DR3 dry run's hash goes into version 1.0.0 of this protocol, and the DR4 run must give the same hash.

## Part B: the dark-partner test (decides H1)

- **Dark partner:** a member's Gaia DR4 two-body orbit judged by STL-020's rule at the cluster's parallax: no main-sequence flux ratio fits the partner (or Gaia's AMRF class III), so the partner is dark. Members with a neutron star or black hole candidate are counted with it and also reported on their own.
- **Field null:** each member's chance of having one is the field share of stars with a flagged orbit in its (G, parallax) bin, from the whole DR4 orbit table judged the same way.
- **Statistic:** members with a dark partner over all clusters in the test, against the total the field predicts. One-sided Poisson tail.
- **Verdict rule:** H1 if p < 0.001 **and** at least 3 members have a dark partner. H0 if p > 0.05 **and** the field expects at least 3 (so that a null has power: DR3's 0 against 0.3 expected is not a null). Anything else is inconclusive.
- **When a verdict counts:** only when the orbits and the stars are both Gaia DR4, the cluster list's hash is the one above, and Gaia BH1 is flagged as a neutron star or black hole under these same settings. Otherwise the run says why, and its verdict is not reported as UC-06's.
- **Per-cluster results** are reported with Holm-corrected p-values. They do not change the verdict.

## Part B: the wobble excess (reported, never decides)

- **Wobbler:** a star whose log RUWE is more than 3 robust sigma above the field median at its G (STL-021, z_min 3.0), the baseline recomputed from DR4 itself.
- **Field null:** matched on G, parallax and **crowding**: the number of Gaia sources, of any brightness or parallax, in the star's HEALPix level-11 pixel (about 3 square arcminutes, read from the source_id), in 4 groups split at the field's own quartiles. Cluster cores are crowded, and crowding alone can raise RUWE.
- It is summed and tested as above and reported with its DR3 baseline. It does not decide, because the DR3 dry run already showed it (below), and an excess of wobblers can come from ordinary binaries, leftover crowding or field stars among the members, not only dark partners.
- **Epoch astrometry:** if DR4 publishes per-transit astrometry for members, a residual-based wobble statistic is reported too. It never decides; its noise model is unknown until release.

## The DR3 dry run (18 November 2026)

Run on Leigh's PC with these settings on Gaia DR3 (commit 5489ff7, 1 h 11 min). Results: branch `claude/uc06-dr3-dryrun-data`, `data/uc06-dr3/`.

- Gaia BH1 flagged as a neutron star or black hole (dark partner 12.81 solar masses, lower bound 10.49).
- 114 clusters listed, 62 beyond 1 kpc, 52 screened (679,351 members), 32 of them over 3,000 members, so **20 clusters in the test**.
- 30 members have a DR3 orbit; **0 dark partners** (about 0.3 expected).
- Wobble excess: 1,419 wobblers against 1,265.1 expected (+12.2%, p = 1.1 × 10⁻⁵). Under the earlier draft this was H1 on DR3 itself, which is why the wobble no longer decides.

## Part B: dark partners (H2)

- DR4's two-body orbit table, judged by STL-020's rule: a partner is a neutron star or black hole candidate only when no main-sequence flux ratio fits it and its lower mass bound is above 1.4 solar masses.
- The member's mass and the cluster's age come from the MIST isochrone fit (STL-036). A partner is reported as heavier than any living star when its lower bound exceeds the turn-off mass at that age.
- The known-answer check is Gaia BH1. If the field run does not flag BH1, the run fails and no verdict is written.

## What would be reported whatever the outcome

The verdict, the counts and expected counts, the per-cluster table, every flagged orbit, the settings SHA-256s, and the list of clusters and stars dropped with the reason. A null is written up exactly as a positive would be.

## Known weaknesses, declared now

- The Gaia collaboration will publish its own DR4 black hole searches. This protocol's claim is its predeclared cluster-against-field comparison, not being first to any one object.
- DR4 column and table names are not public before release. Mapping them is allowed after the lock and is not an amendment, provided no selection value changes.
- Gaia DR3 gave about 0.3 expected dark partners in these clusters; DR4 should publish many more orbits, but if it does not, the test may end inconclusive for lack of power. That would be reported as such.
- 32 of the 52 screened groups exceed the 3,000-member cap, so the test rests on 20 clusters.
- Membership is found from DR3 seeds, so clusters DR3 missed cannot be tested.

## Amendment 1: Gaia DR4's binary-mass vocabulary (11 December 2026)

**Status: adopted. Proposed by Claude on 11 December 2026 for Leigh's review; Leigh merged it on 11 December 2026 (PR #217), before any DR4 cluster was screened.**

**When and what was seen.** Gaia DR4 was released on 2 December 2026. On 11 December the DR4 table and
column names were checked against the archive's `TAP_SCHEMA` (PR #217). Only one DR4 star was looked at
under any dark-partner rule: Gaia BH1, the known answer. No cluster was screened and no field rate,
count or member list was computed before this amendment was written.

**Why a mapping is not enough.** The lock's "Known weaknesses" allows DR4 names to be mapped without an
amendment "provided no selection value changes". Three things in DR4 are values, not names:

1. Gaia's mass table writes the combination DR3 called `Orbital+M1` as `ORBITAL_M1`, and adds
   `ORBITAL_LIA_M1`: the same `Orbital` solution combined with Gaia's RVS orbit of the same star. Gaia BH1
   has only an `ORBITAL_LIA_M1` row.
2. For `ORBITAL_LIA_M1` Gaia *measures* the G-band flux ratio (16% and 84% levels) instead of testing
   which main-sequence flux ratios fit. So the v1 rule "`fluxratio_upper` = 0" no longer means what it
   meant. BH1's measured ratio is -0.10 (16%: -0.23, 84%: 0.038), which is clearly dark but not exactly 0.
3. DR4 has no AMRF class III flag and no `OrbitalTargetedSearchValidated` or
   `OrbitalAlternativeValidated` solution types.

Under v1's settings, DR4 would give no usable orbit with a mass, and BH1 would fail the known-answer
check. No verdict could count.

**The change** (in `uc06.json` `orbits` only; nothing else in the file changes, and nothing is removed):

| Setting | v1 (18 November) | Amendment 1 |
|---|---|---|
| `combination_methods` | `Orbital+M1` | `Orbital+M1`, `ORBITAL_M1`, `ORBITAL_LIA_M1` |
| `measured_flux_ratio` | (none) | for `ORBITAL_LIA_M1`: dark when the flux ratio's 84% level is below 1 **and** Gaia's 16% partner mass is above the star's own mass |
| `solution_types` | `Orbital`, `OrbitalTargetedSearchValidated`, `OrbitalAlternativeValidated` | unchanged (in DR4 only `Orbital` matches) |

The measured rule follows STL-020's meaning ("no main-sequence flux ratio fits the partner"): a
main-sequence partner heavier than the star would be the brighter of the two (flux ratio above 1). So a
measured ratio below 1, together with a partner whose lower mass bound is above the star's mass, rules
out a main-sequence partner. For `ORBITAL_M1` Gaia still tests main-sequence flux ratios, and v1's rule
(`fluxratio_upper` = 0) applies unchanged. DR4 gives `Orbital` orbits as Campbell elements, so the
photocentre size is DR4's `semi_major_axis` instead of being computed from A, B, F, G. That is the same
quantity and is not a setting.

**Effects.** The DR3 dry run is unchanged: its rows are all `Orbital+M1`, which the measured rule does
not touch. Gaia BH1 in DR4 is judged a neutron star or black hole (partner lower bound 4.75 solar masses
from Gaia; 10.4 solar masses at Gaia's M1 from SDP's mass function). The new settings hash is
`c3ba98aca3b1d75131ff44b964228819bcc7da5f41574f2bfb3206100b02794a`. A test shows that putting v1's
orbit settings back gives v1's hash, so nothing else moved.

**Reported as an amendment.** The Part B write-up will state that the verdict uses amendment 1, give
this table, and also report the count under the narrower reading (`ORBITAL_M1` only, the closest
literal match to v1) beside it.

## Outputs and timeline

1. Lock: this file at 1.0.0, frozen settings files, git tag `uc06-prereg-v1`, Zenodo deposit for a DOI (Leigh's account). Done 18 November 2026: [doi:10.5281/zenodo.24354087](https://doi.org/10.5281/zenodo.24354087).
2. Part A report: by mid December 2026.
3. Part B verdict: as a Research Note of the AAS by end of January 2027, citing the deposit.

## History

- 0.1.0, 17 November 2026: first draft.
- 0.2.0, 17 November 2026: Leigh accepted the 1 kpc scope, the 3,000-member cap, and epoch astrometry as reported only.
- 1.0.0, 18 November 2026: after code review, H0 needs at least 3 expected dark partners, the release joined the pinned settings, and a verdict counts only on DR4 data, the predeclared cluster list and a flagged Gaia BH1. Earlier the same day: after the DR3 dry run already gave a wobble excess, Leigh chose dark partners to decide; the wobble excess is reported only. Cluster list hash added.
- After the lock, 18 November 2026: the tag and Zenodo DOI were added to this file. This is a record of the lock, not an amendment; no hypothesis, setting, threshold or hash changed.
- 1.1.0, 11 December 2026: **Amendment 1** (above), after DR4's release and before any cluster was screened. DR4's binary-mass vocabulary was added to the orbit settings; nothing was removed. `UC06_FROZEN_SHA256` changed; v1's hash is kept as `UC06_V1_FROZEN_SHA256`.
- 11 December 2026: Leigh merged amendment 1 (PR #217); it was adopted then. This entry only records that; nothing else changed.
