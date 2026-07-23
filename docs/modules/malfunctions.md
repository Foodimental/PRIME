# `malfunctions` — the Fault Catalog

Source: [`src/modulos/malfunctions.py`](../../src/modulos/malfunctions.py)

Shared fault infrastructure used by every module and by both drivers
(`simulation.py`'s CLI flags, `monte_carlo.py`'s randomized fault
schedules). Two building blocks:

- **Native BioSim faults**: triggered via
  `trigger_immediate_malfunction`/`repair_module` (`src/biosim_client.py`)
  — the module's own code is never touched, the fault acts "from the
  outside" via BioSim's REST malfunction API.
- **Pure-Python faults**: for things with no BioSim connector to attack
  (a bioreactor's own culture health) — the same "act from the outside"
  convention, just applied by mutating the Python object directly instead
  of via a REST call.

## `FaultTimer`

Generic tick countdown, shared by every timed fault in the project instead
of each one hand-rolling its own `_ticks_remaining` counter (the pattern
[`filter_compressor`](filter_compressor.md)'s dust storm originated).
Deliberately knows nothing about BioSim or `sim_id`. `tick()` returns
`True` exactly once, on the tick the fault expires — callers use that to
run their own cleanup (e.g. `repair_module`).

Two usage shapes appear throughout the codebase:

- **Self-repairing**: the timer lives *inside* a module class (e.g.
  `CO2Capturer._vccr_fault`, `FusariumFermenter._shutdown_fault`) —
  `trigger_X(sim_id, duration, intensity)` is called once, the module's own
  `apply()` calls `tick()` every tick and repairs itself automatically.
- **"Loose" faults**: no dedicated Python class owns the affected module
  (e.g. `Comida_Liofilizada_Injector`, or any of the 9 `REAL_STORES`) — the
  caller (`simulation.py`'s main loop, or `monte_carlo.py`'s
  `_trigger_fault`) owns a `FaultTimer` itself and calls the matching
  `end_*` function when it expires.

## What each native malfunction actually does (by module type)

Verified directly against BioSim's Java source, not just inferred from
behavior — see `trigger_immediate_malfunction`'s docstring in
`src/biosim_client.py` for the full detail. Summary:

| Module type | `TEMPORARY_MALF` | `PERMANENT_MALF` |
|---|---|---|
| Plain `Store` (one of the 9 `REAL_STORES`) | continuous leak (`currentLevel -= currentLevel × rate`, rate 5/10/20% for LOW/MEDIUM/SEVERE), never expires on its own | one-off capacity cut (→ ×0/×0.25/×0.5 for SEVERE/MEDIUM/LOW), level rescaled to preserve fill % |
| VCCR (`captador_CO2_marciano`, `VCCR`) | sustained, **graded** efficiency loss (0.75/0.25/0.0 for LOW/MEDIUM/SEVERE), connector flows never zeroed | same mechanism |
| Plain Injector (fermenters, biotinta stages, printer, `CompresorFiltro_Injector`) | **all-or-nothing** — every connector's flow zeroed each tick while active | same mechanism |

None of these expire on their own — `repair_module()` must be called
explicitly, and it resets the module to its **original XML-declared**
values (not to whatever was accumulated right before the fault).

**FoodStore caveat**: `FoodStore.java` has a complete override that should
instantly zero both level and capacity — but empirically, none of this
project's three FoodStore-typed stores (`Food_Store`,
`Comida_Liofilizada_Store`, `PHB_Store`) ever actually exhibit it. There is
no working wrapper for it here; one was tried and removed after live
testing showed no effect.

## `REAL_STORES` — the 9 stores where a fault actually does something

```python
{"CO2_Store", "CO2_Comprimido_Store", "H2_Store", "O2_Store",
 "Potable_Water_Store", "Grey_Water_Store", "General_Power_Store",
 "Dry_Waste_Store", "Backup_Power_Store"}
```

This is an **empirically validated list**, not a rule derived from reading
source. The original candidate list (18 "real" stores from the XML,
excluding `*_Input_Store` dummies and inert `MethaneStore`/`NitrogenStore`)
was narrowed to 8 by running the full mission twice for each candidate
(with/without a SEVERE `trigger_store_leak`) and comparing results — only
those 8 showed a real, consistent difference. `Backup_Power_Store` was
added later, once it existed (see [`power_backup`](power_backup.md)),
after the same live comparison. The other 10 (including, surprisingly,
`Food_Store` itself) register the malfunction successfully server-side (200
response, appears in the module's `malfunctions` list) but **silently
never fire** — the same root cause as a separate finding this session that
`Store.tick()` is never invoked for passive stores. No clean rule by XML
store type explains the split (e.g. `Biotinta_Final_Store` is a
`BiomassStore` that doesn't work, but `CO2_Comprimido_Store` — also a
simple intermediate store — does) — **don't add a new store here without
repeating the live comparison first.** (`Backup_Potable_Water_Store` has
**not** been through this comparison — don't assume it belongs here.)

**A fault registering here doesn't mean it reaches food.** Two real,
verified-live examples of the fault-testing plan turning up faults that
land somewhere real but don't threaten the mission the way they first
seem to:

- `CO2_Comprimido_Store` — the raw buffer *before* `filter_compressor` —
  **used to** be a dead end: a SEVERE cut genuinely drove it to 0/0
  capacity, but `CO2_Store` downstream never noticed, because VCCR's cabin
  recycling and F2's own respiration alone kept it topped up regardless.
  As of this session that's no longer true (see below) — VCCR and F2 are
  now deliberately throttled on their way into `CO2_Store`, so cutting off
  this buffer (which starves the same `captador_CO2_marciano` →
  `filter_compressor` path `--co2-fault` attacks) should land a real hit on
  F1 too. Verified live for `--co2-fault` specifically; not yet
  independently re-verified for a direct `CO2_Comprimido_Store` cut, but
  the mechanism is the same pathway.
- `H2_Store` **used to** be the same story (its only consumer, F1's H2
  "tap", didn't feed growth at all) — but as of this session it's a real,
  direct threat: H2 is now one of F1's `scale` constraints (see
  [`cupriavidus_fermenter`](cupriavidus_fermenter.md#h2-a-real-direct-growth-gate-drawn-through-a-separate-tap-module)),
  so a SEVERE cut on `H2_Store` halts F1 entirely, same severity class as
  `O2_Store`/`Grey_Water_Store`.

## Fault functions

Each `trigger_*` has a matching `end_*` (except the two one-shot faults,
which have no window to end). All are re-exported and dispatched from both
`simulation.py` (CLI flags) and `monte_carlo.py` (`_trigger_fault`, random
schedules).

| Function | Target | Shape | Notes |
|---|---|---|---|
| `trigger_filter_compressor_dust_storm` | `CompresorFiltro_Injector` | all-or-nothing, timed | see [`filter_compressor`](filter_compressor.md) |
| `trigger_co2_capturer_fault` | `captador_CO2_marciano` (VCCR) | graded, timed | see [`co2_capturer`](co2_capturer.md) |
| `trigger_life_support_vccr_fault` | `VCCR` (cabin CO2 scrubber, native, no Python class) | graded, timed | its `CO2_Store` output is capped low by design now (see below) — degrading it further has little extra effect on F1 |
| `trigger_fusarium_shutdown` | `Fermentador_Fusarium` | all-or-nothing, timed | see [`fusarium_fermenter`](fusarium_fermenter.md) |
| `trigger_incinerator_shutdown` | `Incinerador_Residuos` | all-or-nothing, timed | tiny effect alone (~0.0145–0.02/tick CO2 contribution) |
| `trigger_earth_supply_cutoff` | `Comida_Liofilizada_Injector` | all-or-nothing, timed | the **only** fault that touches `--baseline`'s food supply at all |
| `trigger_store_leak` | any of `REAL_STORES` | continuous drain, timed | never expires without `end_store_fault` |
| `trigger_store_capacity_loss` | any of `REAL_STORES` | one-shot capacity cut | the *reliable* way to force real scarcity (see below) |
| `trigger_culture_contamination` | F1 or F2 (Python object, not BioSim) | one-shot | kills half the standing biomass, craters viability; deliberately doesn't touch `viability_backup` |

## Why CO2 faults used to barely move F1 — and why that changed

`CO2_Store` has **four independent inflows**: the life-support `VCCR`
(cabin CO2 recycling), `captador_CO2_marciano` → `filter_compressor` (the
real Martian ISRU path), F2's own respiration, and the incinerator
(negligible, ~0.02/tick).

Originally, VCCR (up to 15000/tick declared) and F2's respiration
(15.0 mol CO2/kg substrate, uncapped into the store) so vastly outsized
F1's real demand (`co2_target = culture_biomass × 0.05 × efficiency ×
viability`, only ~1.4–2.55 mol/tick for this mission's culture sizes) that
either one *alone* could cover F1 indefinitely. A captador-only outage was
invisible — F1 never noticed, because it was never really depending on the
ISRU path for anything.

**This was fixed deliberately, not discovered as a bug**: measuring the
real per-source contribution with `CO2_Store`'s capacity artificially
removed (see [`docs/food_production_characterization.md`](../food_production_characterization.md))
showed the captador was never weak — with room to actually register, it
captures ~44 mol/tick, more than VCCR (~15) and F2 (~13.4) combined. It
just never had anywhere to prove that, because VCCR+F2 alone already
saturated the tiny shared store on their own. The fix wasn't to grow the
store (that just produces a multi-tonne buffer nobody ever really draws
down) — it was to throttle VCCR's and F2's own `CO2Producer` connectors
into `CO2_Store` down to **1 mol/tick each** (see the connector comments in
`configuration/prime_simulation.biosim`). This doesn't touch either
module's real function (VCCR still scrubs the cabin fully — capping its
*output* connector doesn't reduce how much CO2 it *gathers* from cabin air,
verified against `VCCRLinear.java`'s `gatherCO2()`/`pushCO2()` split; F2's
real respiration is unchanged too) — it only limits how much of that
already-produced CO2 gets routed into the tank shared with F1.

With VCCR+F2 capped at ~2 mol/tick combined — below F1's real demand even
at the low end — the captador chain is now a **necessary** contributor, not
a symbolic one. Verified live: a 2000-tick SEVERE `--co2-fault` now costs
F1 measurably (biomass down ~7.7% for that mission, viability dipping to
0.84, full recovery after repair) — see
[`co2_capturer`](co2_capturer.md) for the number-by-number trace.

**For a genuinely reliable, total cutoff** (no dependence on relative
rates at all), `trigger_store_capacity_loss(sim_id, "CO2_Store",
"SEVERE_MALF")` still works exactly as before — capacity to 0 guarantees
scarcity regardless of any module's output rate.

## Culture contamination — a Python-mutation fault, not a BioSim call

```python
trigger_culture_contamination(fermenter, viability_floor=0.05, biomass_kill_fraction=0.5)
```

Works on either fermenter (both `CupriavidusFermenter` and
`FusariumFermenter` expose the same `culture_biomass`/`viability`
attributes). A single hit, not a timed window: kills half the standing
culture and craters viability immediately, then lets the fermenter's *own*
existing recovery machinery (logistic regrowth, backup-culture
reinoculation) do the rest — that recovery playing out realistically is the
actual point of the fault, not a bespoke recovery script here.
