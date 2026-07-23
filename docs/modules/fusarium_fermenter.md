# `fusarium_fermenter` — F2, the Second Fermenter

Source: [`src/modulos/fusarium_fermenter.py`](../../src/modulos/fusarium_fermenter.py)
XML modules: `Fermentador_Fusarium` (Injector), `Fermentador_Fusarium_Climate` (Injector)

## Role in the chain

Second link of the ISRU food chain (after [F1](cupriavidus_fermenter.md)):
`F1 → F2 → biotinta → 3D printer → plate`. *Fusarium venenatum* is the
filamentous fungus behind Quorn-style mycoprotein — it respires an organic
substrate aerobically (no CO2 fixation, unlike F1) and grows as fibrous
hyphae whose texture mimics meat. Its main substrate is the Biomass
harvested by F1 (`Biomasa_Cupriavidus_Store`); its own respiration CO2 is
returned to `CO2_Store`, closing the loop back into F1's own `CO2Consumer`.

## Continuous, not batched

Unlike F1's periodic batch harvest, F2 exports mycoprotein and respiration
CO2 **every tick** — closer to a chemostat than a fed-batch reactor, which
better matches real continuous mycoprotein fermentation.

## Three carbon sources

- **Primary**: `Biomasa_Cupriavidus_Store` (F1's harvested Biomass),
  `SUBSTRATE_PER_KG` per kg of culture per tick.
- **Secondary**: `Acetato_Store` (F1's overflow byproduct), via the
  glyoxylate cycle — real biology for filamentous fungi, though less
  efficient than the primary route (`YIELD_BIOMASS_ACETATE` 0.3 vs
  `YIELD_BIOMASS` 0.5 kg product/kg substrate; `CO2_PER_KG_ACETATE` 8.0 vs
  `CO2_PER_KG_SUBSTRATE` 15.0 mol CO2/kg). This gives F1's acetate — which
  used to just pile up unused — a real consumer.
- **Tertiary**: `PHB_Store` (F1's other output — the same polyhydroxybutyrate
  [`cupriavidus_fermenter`](cupriavidus_fermenter.md) produces). Some
  filamentous fungi can depolymerize and assimilate PHB, less efficiently
  still than acetate (`YIELD_BIOMASS_PHB` 0.2, `CO2_PER_KG_PHB` 10.0 —
  worse on both counts than acetate's own numbers). `PHB_PER_KG` (0.01) is
  deliberately smaller than `ACETATE_PER_KG` (0.02): `PHB_Store` isn't
  F2's alone to drain — [`procesado_biotinta`](procesado_biotinta.md)
  needs it as the biotinta binder, so this path is tuned to take only a
  small, non-competing slice.

All three sources are scaled **independently**: neither the acetate nor the
PHB path's own scale ever throttles the primary substrate path (or each
other). `Acetato_Store`/`PHB_Store` both start empty or low and only fill
from F1's harvests, so folding either into the main `scale` calculation
would strangle *all* of F2's production for lack of a merely-secondary/
tertiary resource — a bug caught while writing this module's original
integration test (for acetate; the same fix was applied to PHB by
construction).

## Culture growth

Same shape as [F1](cupriavidus_fermenter.md): logistic growth gated by
temperature efficiency (trapezoid over 15/25/30/37 °C) and viability, a
climate Injector holding `TEMP_SETPOINT` (27.5 °C), starvation shrinkage
below `STARVATION_THRESHOLD`, and backup-culture reinoculation below
`REINOCULATION_THRESHOLD` (0.30).

**One real difference from F1**: F2's `viability_backup` **regenerates on
its own** over time (`BACKUP_REGEN_PER_TICK`) when not actively rescuing the
culture, instead of being single-use. This was a deliberate fix, not the
original design — see the "why" below.

## Why F2's viability tuning matters (history)

F1 delivers Biomass in batch spikes every 72 ticks, not continuously. A
substrate demand rate high enough for F2 to actually consume those spikes
(rather than leave them stranded in the buffer) necessarily means F2 goes
hungry between batches. Lowering `SUBSTRATE_PER_KG` to avoid the hunger was
tried and reverted — it just moved the bottleneck: F2 stopped exploiting
the spikes and `Biomasa_Cupriavidus_Store` piled up unused instead, for
**less** total production, not more.

The periodic hunger itself wasn't the real problem. It was that
`VIABILITY_DECAY_PER_TICK` (previously 0.01) was 10× `VIABILITY_GROWTH_PER_TICK`
(previously 0.001), and the backup never regenerated — a few hunger cycles
exhausted the backup and left recovery crawling at +0.001/tick for hundreds
of ticks (viability measured hitting 0.0 around tick 864, taking 600+ ticks
to climb back to 0.4). The fix was in the decay/growth asymmetry and backup
regeneration (`BACKUP_REGEN_PER_TICK`), **not** in rate-limiting F2 — it can
still attack F1's spikes at full strength without risking a prolonged
collapse from an unlucky hunger stretch.

That first fix (4:3, `0.003`/`0.004`) stopped the collapse but left `viab`
oscillating around ~0.45 in steady state — noticeably lower than F1's own
~1.0 (F1 doesn't depend on another module's batch deliveries, so it never
goes hungry the way F2 does). Measured live: F2 spends 71% of ticks with
zero substrate available (`scale=0`) and only 29% fed (at `scale≈0.98` when
it is), so `viab`'s steady state is really a repeated decline-then-rescue
sawtooth around the `REINOCULATION_THRESHOLD` (0.30), not a stable value —
the ~0.45 average was several ticks' worth of drift away from that rescue
floor, not evidence of a healthy margin. Retuned to `0.006`/`0.003` (2:1,
growth favored instead of decay) so the steady state sits around ~0.83–0.90
instead — closer to F1's, and the reinoculation rescue becomes a rare
safety net again rather than the mechanism actually holding `viab` up.

## Fault: shutdown (`trigger_shutdown`)

`Fermentador_Fusarium` is a plain Injector (same type as
`CompresorFiltro_Injector`), so any malfunction zeroes **all** of its flows
at once — not just its CO2 respiration. This stops fermentation entirely,
not a CO2-only fault (there is no native way to target only the CO2 side of
one module).

```python
fusarium.trigger_shutdown(sim_id, duration, intensity="SEVERE_MALF")
```

**Critical discipline**: `apply()` must skip *every* `set_flow` call while
the internal `FaultTimer` (`_shutdown_fault`) is active — not even
`producers/Biomass` or `producers/CO2` (BioSim already zeroes those on its
own; touching them is what corrupts the module, see
[`filter_compressor`](filter_compressor.md) for the mechanism and the live
verification). Only climate control keeps running (a separate XML module,
unaffected by this fault). The fault self-clears when the timer expires —
no external tracking needed.

This fault matters most **combined** with the other three CO2-supply
faults (`co2_capturer`'s VCCR fault, the life-support VCCR fault, and the
incinerator shutdown) — F2's own respiration (~10–40/tick) alone keeps
`CO2_Store` topped up regardless of the other three sources, so cutting
this is the only way to actually remove it from the equation. See
[`malfunctions.md`](malfunctions.md).

## Power total (for mission-level success metrics)

`total_power_consumed` sums this stage's real power draw: the main
Injector's `consumers/Power` plus its climate Injector's — including while
`_shutdown_fault` is active (F2 itself draws nothing then, but climate
keeps running and its power still counts). `columns()` exposes it as
`power_tot`. Combined with [F1's own `power_tot`](cupriavidus_fermenter.md),
it's the denominator of `energia_marciana` in
[`src/reporting.py`'s `success_metrics()`](../../src/reporting.py) — see
[`README.md`](../../README.md) for the formula.

`co2_ret` (CO2 returned to `CO2_Store`) is also the numerator of
`ciclo_co2` there. **Reading this now needs one more piece of context than
it used to**: F2's real respiration rate (`CO2_PER_KG_SUBSTRATE = 15.0` mol
CO2/kg substrate — much higher than F1's own biological fixation,
`CO2_PER_KG = 0.05`) is real, but as of this session `co2_ret` no longer
reflects it directly — F2's `CO2Producer` connector into `CO2_Store` is
deliberately capped at 1 mol/tick (see [`malfunctions.md`](malfunctions.md)
for why: it used to make F2's respiration alone able to keep `CO2_Store`
topped up regardless of the real Martian-capture path, masking ISRU faults
entirely). So `co2_ret`'s accumulated total is now a *throttled* number,
not F2's true respiration output — expect `ciclo_co2` to land much closer
to (or below) 100% rather than the multiples-above-100% it used to show.
That's expected model behavior,
not a bug.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `culture` | standing culture biomass (kg) |
| `viab` | main culture viability (0–1) |
| `viab_bk` | backup culture viability (0–1) |
| `temp` | bioreactor temperature (°C) |
| `biomass` | total mycoprotein exported to `Biomasa_Fusarium_Store` |
| `protein` | estimated protein content (45% of biomass, reporting only) |
| `co2_ret` | total CO2 returned to `CO2_Store` (respiration) |
| `acetate_in` | total acetate consumed from F1's overflow |
| `phb_in` | total PHB consumed (tertiary source, shares `PHB_Store` with `procesado_biotinta`) |
| `power_tot` | total power consumed by this stage (main + climate) |
| `shutdown` | shutdown fault currently active |
