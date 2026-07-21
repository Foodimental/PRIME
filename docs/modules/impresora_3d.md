# `impresora_3d` — the 3D Food Printer

Source: [`src/modulos/impresora_3d.py`](../../src/modulos/impresora_3d.py)
XML module: `Impresora3D_Injector` (Injector)

## Role in the chain

Final link of the ISRU food chain: prints homogenized biotinta
(`Biotinta_Final_Store`, from [`mezcla_biotinta`](mezcla_biotinta.md)) into
real dishes on `Food_Store` — the crew's actual pantry, also fed by the
Earth-imported freeze-dried food (`Comida_Liofilizada_Injector`, no Python
module of its own).

It holds a reference to `procesado_biotinta` (not `mezcla_biotinta`) because
`.viscosidad` is computed at the centrifuging stage — `mezcla_biotinta`
follows the same pattern for its own `calidad_biotinta`, see that module.

## Why the Biomass→Food conversion needs a dummy store

This is the one module in the chain that does a **real type conversion**
(Biomass "raw biotinta" → Food "finished dish") — something `ResourceMover`
cannot do in a single Injector (each resource type is an independent
channel; a `foodProducer` only pushes what its own `foodConsumer` collected,
never what a `biomassConsumer` on the same module collected — the same
limitation documented in [`mezcla_biotinta`](mezcla_biotinta.md)). The real
`biomassConsumer` (draining `Biotinta_Final_Store`) is paired with a dummy,
near-infinite `foodConsumer` (`Impresora3D_Output_Input_Store`); this class
sets the *same* value on both `consumers/Food` and `producers/Food` each
tick, so the real `foodProducer` (`Food_Store`) pushes exactly what the
printing logic (menu, fidelity, nozzle) computed — not whatever was drained
from the biomass side.

## Menu & dish catalog

`CATALOGO_INICIAL` defines five dishes (`filete`, `hamburguesa`, `nuggets`,
`pure`, `barra_proteica`), each with a print duration (ticks), biotinta
cost, calories, a **minimum viscosity** and **minimum fidelity** to be
accepted. `MENU_14_SOLES` is a 14-sol × 3-meal rotating menu (42 slots).
`transmision_tierra()` lets new recipes be added to the catalog mid-mission
(an "Earth transmission" action).

### Dish selection & patience

If the scheduled dish isn't viable (insufficient biotinta, or viscosity
below its minimum), the printer waits up to `PATIENCE_TICKS` (8) retrying
the same candidate — letting `Biotinta_Final_Store` accumulate — before
degrading to the simplest available fallback (`pure`, then
`barra_proteica`). This patience value was swept empirically (0/3/8/15/30/60
ticks): with **no** patience, the buffer never exceeds ~2.5 kg because the
printer eats whatever's available the instant it arrives, and complex dishes
(5–15 kg) almost never become viable — menu diversity stuck at 2,
acceptability ~0.59 over 3000 ticks. 8 ticks already captures nearly all the
improvement (diversity 4, acceptability 0.83, total food output even
*rising* slightly — big dishes waste less nozzle per calorie than many small
ones) without runaway buffering (6.1 kg average); past ~30 ticks the buffer
balloons uncontrolled (289 kg average at 60 ticks) and total output falls
because the printer sits idle too long waiting.

### Fidelity

`fidelidad = factor_viscosidad × factor_complejidad × factor_boquilla ×
factor_temperatura` — a Gaussian curve centered on `VISCOSITY_OPTIMAL`
(0.70), a complexity penalty that amplifies viscosity error for harder
dishes, nozzle efficiency, and a temperature-range penalty. A dish is
accepted only if final fidelity clears its own `fidelidad_minima`; rejected
dishes waste their biotinta and force an immediate retry in `pure`.

### Nozzle wear & contingency

Each printed dish degrades `eficiencia_boquilla` (more for complex dishes).
Maintenance (`mantenimiento_boquilla()`) restores it fully — manual,
rule-based (`needs_mantenimiento()`), or automatic
(`auto_mantenimiento=True`, required for `--nozzle-jam` to ever recover
within a mission window, see below). Below
`CONTINGENCY_EFFICIENCY_THRESHOLD` (0.15), the printer stops printing dishes
altogether and enters **contingency**: crew consumes raw biotinta directly
(`CONTINGENCY_RATE` kg/tick, only `CONTINGENCY_YIELD` — 60% — counted as
usable food).

## Fault: nozzle jam

```python
impresora.trigger_nozzle_jam(target_efficiency=0.12)
```

An **instantaneous** drop in nozzle efficiency (unlike the gradual
per-dish wear above) — models a mechanical jam rather than accumulated use.
The default (0.12) sits just below `CONTINGENCY_EFFICIENCY_THRESHOLD`
(0.15), so it forces contingency mode immediately. It only recovers via
`mantenimiento_boquilla()` — there is no timer/window that expires on its
own, so `auto_mantenimiento=True` (which `simulation.py`/`monte_carlo.py`
both enable) is what actually lets the mission recover from it.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `plato` | dish currently in progress (`-` if idle/paused) |
| `fidel` | fidelity of the in-progress dish (0–1) |
| `boquilla` | nozzle efficiency (0–1) |
| `temp` | printer head temperature |
| `prod` | dishes accepted since the last report window |
| `rechaz` | dishes rejected (fidelity below minimum) since the last window |
| `prod_tot` | dishes accepted, cumulative since mission start |
| `rechaz_tot` | dishes rejected, cumulative since mission start |
| `fidel_med` | mission-average fidelity |
| `cal` | total calories produced |
| `divers` | distinct dishes successfully served |
| `acept` | crew acceptability (diversity + fidelity, see below) |
| `contin` | contingency mode active |

`aceptabilidad_crew()` = `0.5 × (diversity / catalog size) + 0.5 × fidelidad_acumulada`
— a simple proxy connected to real literature on dietary monotony in
long-duration missions, read directly by
[`bienestar_tripulacion`](bienestar_tripulacion.md).
