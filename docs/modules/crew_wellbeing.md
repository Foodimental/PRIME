# `crew_wellbeing` — Crew Wellbeing (derived)

Source: [`src/modules/crew_wellbeing.py`](../../src/modules/crew_wellbeing.py)
No XML module — purely derived, calls no BioSim connector.

## What it is

A pure aggregation/derivation layer: it re-exposes
[`printer_3d`](printer_3d.md)'s diet fidelity/diversity/acceptability
under its own name, and derives one new number — `risk` (0–100%) —
that is **not** something BioSim simulates. It keeps the same
`apply()`/`record_result()`/`columns()` shape as every other module purely
to fit `simulation.py`'s loop without a special case, even though
`apply()` does nothing (no connectors to set).

## Why `risk` doesn't use any native CrewPerson signal

Verified this session: `CrewProductivitySensor` and each `CrewPerson`'s
`caloriesConsumed`/`potableWaterConsumed` fields are fixed formulas tied to
the crew's *scheduled* activity (sleep/mission/exercise/leisure) —
completely disconnected from whether `Food_Store`/`Potable_Water_Store`
actually have anything to offer. Confirmed by running both a baseline
(no ISRU chain) and the full system with very different food levels and
comparing those fields: identical in both cases. So `risk` is built only
from two signals that **do** genuinely respond to what this project's own
system does:

- How much local production covers real crew consumption (self-sufficiency
  ratio: `printer.total_food_produced / food_consumed_total`).
- How varied/faithful the printed diet is (`printer.crew_acceptability()`,
  already connected to real literature on dietary monotony in long-duration
  missions).

```
if printer.total_food_produced:
    reserve_risk = max(0, 1 - self_sufficiency_ratio)
else:
    # no local production yet to measure a margin against - fall back to
    # signals that DO move under --baseline's active modules instead of
    # pinning at the worst case regardless of what's actually happening
    reserve_depletion = max(0, 1 - current_food_level / initial_food_level)
    backup_stress = ticks_with_backup_active / ticks_elapsed
    reserve_risk = 0.5 × min(1, reserve_depletion) + 0.5 × backup_stress
diet_risk = 1 - crew_acceptability()
risk = 100 × (0.6 × reserve_risk + 0.4 × diet_risk)
```

`power_backup`/`water_backup` are optional constructor arguments
(`CrewWellbeing(printer, power_backup, water_backup)`) supplying the
`backup_stress` term above; without them `backup_stress` is always 0 and
`reserve_risk` falls back to reserve depletion alone. `simulation.py`
passes both.

## Comparing `--baseline` vs. full ISRU

`risk` used to read `printer.total_food_produced` and
`printer.crew_acceptability()` only — both of which sit at their
zero/default initial values **forever** in `--baseline` mode, because
`printer` is instantiated but never ticked there. That made `reserve_risk`
and `diet_risk` provably constant at 1 in baseline, so `risk` used to be a
**provable constant 100%** regardless of which fault was applied — not a
real signal, just a fixed ceiling (see
[`docs/baseline_vs_isru_report.md`](../baseline_vs_isru_report.md) for
where this was first found to be a problem).

The fallback above fixes that: whenever `total_food_produced` is still
zero, `reserve_risk` is derived from the Earth food reserve's depletion
and how often the power/water backups had to activate — both real signals
in `--baseline`, where the ISRU/printer chain never runs but capturer,
compressor, and the two backup modules still do. So `risk` now
discriminates between baseline fault scenarios that hit those modules
(e.g. a long Earth supply cutoff) — but it still reads close to the
control value for faults that only affect the ISRU chain (CO2_Store,
fermenter contamination), since those genuinely have nothing to act on
when that chain isn't running. That's a real result, not a modeling gap:
baseline has no fault-response capacity for faults outside what it
actually runs.

`diet_risk` is still always at its maximum (1) in `--baseline`, since
`crew_acceptability()` depends entirely on the printer. It only
contributes to `risk` (via `DIET_WEIGHT = 0.4`) once local production
starts.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `fidel_med` | re-exposed from `printer_3d` (mission-average fidelity) |
| `divers` | re-exposed from `printer_3d` (distinct dishes served) |
| `accept` | re-exposed from `printer_3d` (diversity + fidelity) |
| `selfsuf` | self-sufficiency ratio, produced/consumed (%) |
| `risk` | derived risk index, 0–100% (see "Comparing `--baseline` vs. full ISRU" above) |
