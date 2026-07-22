# `cupriavidus_fermenter` — F1, the First Fermenter

Source: [`src/modulos/cupriavidus_fermenter.py`](../../src/modulos/cupriavidus_fermenter.py)
XML modules: `Fermentador_Cupriavidus` (Injector), `Fermentador_Cupriavidus_Climate`
(Injector), `Fermentador_Cupriavidus_H2` (a native BioSim **CRS**)

## Role in the chain

First link of the ISRU food chain: `Mars atmosphere/CO2 → F1 → F2 →
biotinta → 3D printer → plate`. *Cupriavidus necator* (formerly *Ralstonia
eutropha*) is a chemolithoautotrophic "Knallgas" bacterium — it fixes CO2
via the Calvin-Benson-Bassham cycle using H2 as electron donor and O2 as
terminal electron acceptor. Under nutrient limitation it diverts carbon flux
into polyhydroxybutyrate (PHB, a storage bioplastic used downstream as a
biotinta binder/viscosity agent) and excretes some acetate as an overflow
byproduct that [F2 consumes](fusarium_fermenter.md) as a secondary carbon
source.

## H2: a real, direct growth gate, drawn through a separate "tap" module

**H2 is one of `scale`'s five hard constraints** (alongside CO2/O2/water/
power, see "Culture growth" below) — `H2_Store`'s level is read directly
from `state`, no connector needed for that part, exactly like the other
four. If H2 is scarce, `scale` drops and **all** of F1's real consumption
and growth is throttled that tick, not just the H2 side-reaction. This
wasn't always true — see "History" below.

The H2 itself still can't be drawn by F1's own Injector: a plain Injector
cannot have an `H2Consumer` — verified against the live server
(`ClassCastException`: `Injector`/`ResourceMover` doesn't implement that
Java interface; only `OGS` and `CRS` do). So the *physical* withdrawal from
`H2_Store` still happens through a dedicated CRS module,
`Fermentador_Cupriavidus_H2`, controlled the same way as a VCCR: only via
`consumers/Power`. CRS internally computes `CO2Needed = power/36` and
`H2Needed = CO2Needed × 4` (a fixed Sabatier reaction,
`CO2 + 4H2 → CH4 + 2H2O`) and self-balances by refunding whichever reagent
isn't limiting — which means its own `CO2Consumer`/`H2Consumer`
`actualFlowRates` get overwritten by that refund and can't be trusted for
metrics. The reliable ground truth is its **Methane output** (1 mol CH4 per
mol of CO2 that actually reacted): `record_result()` derives
`total_h2_consumed_by_h2_tap` from it. This still ties the *physical* H2
draw to CRS's fixed 1:4 CO2:H2 ratio — not the 6:1 biological Knallgas
ratio (`H2_PER_CO2`) — so the two remain separate CO2 sinks
(`total_co2_consumed` vs `total_co2_consumed_by_h2_tap`), never
force-reconciled at the flow-rate level. What *is* now reconciled is the
**request**: `h2_actual = h2_target × scale` sizes the power sent to the
CRS, so a tick where F1 is already throttled for any other reason (not just
H2) makes a proportionally smaller ask instead of always requesting at
full, unconstrained rate.

### History: this used to be a dead end

Until this session, `h2_target = co2_target × H2_PER_CO2` was computed but
**never read by `scale`** — it only sized the CRS power request, using the
un-throttled `co2_target` (not `co2_actual`). Live testing (a
`--capacity-loss-store H2_Store SEVERE` run) showed the real consequence:
`H2_Store` hitting 0 measurably slowed the CRS's own Methane output
(self-balancing kicking in, ~60% rate drop) but left `culture`/`biomass`
completely untouched — H2 scarcity was real and visible in `co2_marc`
(and hence `energia_marciana`/`ciclo_co2`, see below) but never actually
threatened F1's growth or the mission's food supply, unlike every other
resource this fermenter depends on. Folding H2 into `scale` and switching
the CRS's power sizing to the post-scale `h2_actual` closed that gap: F1's
real biology now has the H2 dependency the docstring always claimed it
should.

## Culture growth

Logistic growth (`GROWTH_RATE`, carrying capacity `culture_capacity`, 100 kg)
gated by:

- **Temperature efficiency**: a trapezoid over `[TEMP_MIN, TEMP_OPT_MIN,
  TEMP_OPT_MAX, TEMP_MAX]` (16/28/33/38 °C) — 0 outside range, 1.0 in the
  optimal band, linear ramps between. `_update_climate` drives a dedicated
  climate Injector toward `TEMP_SETPOINT` (30 °C) when power allows, or lets
  it drift toward cabin temperature otherwise.
- **Viability** (0–1): grows slowly while fed (`scale > 0`), decays when
  starved. Below `REINOCULATION_THRESHOLD` (0.30), a **backup culture**
  (`viability_backup`) rescues it, spending `REINOCULATION_COST` (0.10) of
  the backup per rescue and also reseeding `culture_biomass` to a minimum
  of `CULTURE_INOCULUM` if the main culture has collapsed near zero (see
  "Why extinction needed a fix" below). The backup regenerates slowly on
  its own (`BACKUP_REGEN_PER_TICK`) whenever it isn't actively rescuing —
  originally single-use with no regeneration, until live testing showed
  that left F1 with zero safety net for the rest of the mission after one
  bad stretch drained it; aligned with F2's design this session.
- **`scale`**: the tightest of CO2/O2/water/power/**H2** availability vs.
  target demand that tick (0–1) — the same demand/availability scaling
  pattern used by every module in this project. H2 joined this list this
  session — see "H2: a real, direct growth gate" above for why it wasn't
  there from the start.

Below `STARVATION_THRESHOLD` (`scale < 0.3`), biomass shrinks by
`STARVATION_MORTALITY` (1%) that tick.

## Batch harvest (not continuous)

Unlike [F2](fusarium_fermenter.md), F1 harvests **periodically**
(`ticks_per_batch`, default 72 ≈ 3 days), mirroring a real fed-batch PHB
fermentation: gases are consumed continuously, but Biomass/PHB/Acetate are
only pushed to their output stores once per batch (`HARVEST_FRACTION`, 50%
of standing culture; the rest stays as inoculum for the next batch).

This periodicity is why [F2's substrate demand](fusarium_fermenter.md) had
to be tuned high enough to consume F1's batch spikes rather than leave them
stranded in the buffer — see that module's doc for the full story.

## Fault: culture contamination

No native BioSim connector maps onto "culture health", so
[`trigger_culture_contamination`](malfunctions.md) mutates this object's
`culture_biomass`/`viability` directly rather than going through BioSim's
malfunction API. It deliberately does **not** touch `viability_backup` —
even now that the backup regenerates (see above), draining it on top of the
contamination would still stack two hits into one and mask what each fault
does on its own; the fermenter's existing recovery machinery reacting to
the contamination alone is the point of the fault, not a bespoke rescue
script here.

## Power and CO2 totals (for mission-level success metrics)

`total_power_consumed` sums **every** real power draw of this stage: the
main Injector (`consumers/Power`), its climate Injector, and the H2 tap
(CRS) — all three are computed in `apply()` anyway, this just accumulates
them instead of letting the values be discarded after each `set_flow`.
`columns()` exposes it as `power_tot`, and a combined Martian-CO2 figure as
`co2_marc` (`total_co2_consumed` + `total_co2_consumed_by_h2_tap` — both
real consumption paths, see "Why H2 needs a separate tap module" above).

These two exist specifically for
[`src/reporting.py`'s `success_metrics()`](../../src/reporting.py), which
derives mission-wide ISRU "success" ratios (CO2→food conversion
efficiency, energy autonomy, F1↔F2 CO2 cycle closure) from
`filter_compressor`, `mezcla_biotinta`, F1 and F2's cumulative totals (plus
the life-support VCCR's and the incinerator's own CO2 output, tracked at
the mission level in `mission_row()` since neither has a Python module of
its own) — see [`README.md`](../../README.md) for the formulas. Neither field is used by
anything else inside this module.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `culture` | standing culture biomass (kg) |
| `viab` | main culture viability (0–1) |
| `viab_bk` | backup culture viability (0–1) |
| `temp` | bioreactor temperature (°C) |
| `batches` | batches harvested so far |
| `biomass` | total Biomass exported to `Biomasa_Cupriavidus_Store` |
| `phb` | total PHB produced |
| `acetate` | total acetate produced |
| `power_tot` | total power consumed by this stage (main + climate + H2 tap) |
| `co2_marc` | total Martian CO2 consumed by F1 (direct + via the H2 tap) |
| `h2_lvl` | current level of `H2_Store` (a `scale` constraint, see above) |
