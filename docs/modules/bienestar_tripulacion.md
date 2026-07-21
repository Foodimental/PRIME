# `bienestar_tripulacion` — Crew Wellbeing (derived)

Source: [`src/modulos/bienestar_tripulacion.py`](../../src/modulos/bienestar_tripulacion.py)
No XML module — purely derived, calls no BioSim connector.

## What it is

A pure aggregation/derivation layer: it re-exposes
[`impresora_3d`](impresora_3d.md)'s diet fidelity/diversity/acceptability
under its own name, and derives one new number — `riesgo` (risk, 0–100%) —
that is **not** something BioSim simulates. It keeps the same
`apply()`/`record_result()`/`columns()` shape as every other module purely
to fit `simulation.py`'s loop without a special case, even though
`apply()` does nothing (no connectors to set).

## Why `riesgo` doesn't use any native CrewPerson signal

Verified this session: `CrewProductivitySensor` and each `CrewPerson`'s
`caloriesConsumed`/`potableWaterConsumed` fields are fixed formulas tied to
the crew's *scheduled* activity (sleep/mission/exercise/leisure) —
completely disconnected from whether `Food_Store`/`Potable_Water_Store`
actually have anything to offer. Confirmed by running both a baseline
(no ISRU chain) and the full system with very different food levels and
comparing those fields: identical in both cases. So `riesgo` is built only
from two signals that **do** genuinely respond to what this project's own
system does:

- How much local production covers real crew consumption (self-sufficiency
  ratio: `impresora.total_food_producido / food_consumido_total`).
- How varied/faithful the printed diet is (`impresora.aceptabilidad_crew()`,
  already connected to real literature on dietary monotony in long-duration
  missions).

```
reserva_risk = max(0, 1 - ratio_autosuficiencia)
dieta_risk   = 1 - aceptabilidad_crew()
riesgo = 100 × (0.6 × reserva_risk + 0.4 × dieta_risk)
```

## Known limitation: not comparable across `--baseline` vs. full ISRU

`riesgo` reads `impresora.total_food_producido` and
`impresora.aceptabilidad_crew()` — both of which sit at their zero/default
initial values **forever** in `--baseline` mode, because `impresora` is
instantiated but never ticked there. This makes `reserva_risk` and
`dieta_risk` provably constant at 1 in baseline, so `riesgo` is a
**provable constant 100%** whenever baseline is compared against the full
system — it isn't a real signal in that comparison, just a fixed ceiling.

This is exactly why the Monte Carlo harness
([`monte_carlo.py`](../../monte_carlo.py), see the root README) does
**not** use `riesgo` for its baseline-vs-ISRU comparison — it uses
`buffer_ticks`, minimum food level, and `reserva_protegida_pct` instead
(all computed identically in both scenarios, none depending on the
printer). `riesgo` remains useful within a single ISRU run (e.g. via
`simulation.py`'s per-module report), just not as a cross-scenario score.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `fidel_med` | re-exposed from `impresora_3d` (mission-average fidelity) |
| `divers` | re-exposed from `impresora_3d` (distinct dishes served) |
| `acept` | re-exposed from `impresora_3d` (diversity + fidelity) |
| `autosuf` | self-sufficiency ratio, produced/consumed (%) |
| `riesgo` | derived risk index, 0–100% (see limitation above) |
