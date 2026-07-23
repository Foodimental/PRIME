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

`CATALOGO_INICIAL` is derived from a real-world "14 Sol Meal Plan" reference
document (70 named dishes — crepes, red-curry chicken, cheese burger, tuna
makis...). The source document's own data actually runs through a 15th day
(75 meals), one more than its own filename claims — the 5 dishes on that
extra day are dropped to match the document's stated 14-sol scope. Only the
remaining dishes' "Hybrid" components (fungal base + Earth-supplied
additives, actually 3D-printed) are included; "Earth supplied" components
(sauces, jams, condiments, rehydrated separately, never printed) are
deliberately left out. Per dish, `biotinta` is the sum of that meal's
Hybrid-component grams, scaled ×15 (crew size, since the source document
gives per-person portions) and converted to kg; `calorias` is our own
estimate (the document has no kcal figures) at a flat ~1.8 kcal per gram of
printed mass; `ticks` derives from that mass; and `viscosidad_min`/
`complejidad`/`fidelidad_minima` don't exist in the source document at all —
they're our own heuristics by dish type (creams/soups/purees → low
viscosity; meats/fish → high; baked goods → medium-high; complexity scales
with the dish's number of printed components). See the comment above
`CATALOGO_INICIAL` in the source for the exact rule. `MENU_14_SOLES` is a
14-sol × 5-meal rotating menu (70 slots — breakfast, snack, lunch, snack,
dinner — matching the source document's real serving order).
`transmision_tierra()` lets new recipes be added to the catalog mid-mission
(an "Earth transmission" action).

### Dish selection & patience

If the scheduled dish isn't viable (insufficient biotinta, or viscosity
below its minimum), the printer waits up to `PATIENCE_TICKS` (8) retrying
the same candidate — letting `Biotinta_Final_Store` accumulate — before
degrading to the simplest available fallback (`FALLBACK_ORDER`: the two
smallest, single-component real dishes in the catalog — the first,
`pear_compote_with_cinnamon`, has its `viscosidad_min` deliberately lowered
to 0.15, the catalog's floor, so there's always something viable as a last
resort). This patience value was swept empirically against an earlier,
generic 5-dish catalog (0/3/8/15/30/60 ticks): with **no** patience, the
buffer never exceeds ~2.5 kg because the printer eats whatever's available
the instant it arrives, and the largest/most complex dishes almost never
become viable — menu diversity stuck at 2, acceptability ~0.59 over 3000
ticks. 8 ticks already captures nearly all the improvement (diversity 4,
acceptability 0.83, total food output even *rising* slightly — big dishes
waste less nozzle per calorie than many small ones) without runaway
buffering (6.1 kg average); past ~30 ticks the buffer balloons uncontrolled
(289 kg average at 60 ticks) and total output falls because the printer
sits idle too long waiting. Not re-measured against the real 70-dish
catalog, but the underlying logic (large dishes vs. patience) doesn't
depend on how many distinct dishes exist, only on their size spread, which
is comparable (now ~0.1–6.3 kg instead of 3–15 kg).

### Fidelity

`fidelidad = factor_viscosidad × factor_complejidad × factor_boquilla ×
factor_temperatura` — a Gaussian curve centered on `VISCOSITY_OPTIMAL`
(0.70), a complexity penalty that amplifies viscosity error for harder
dishes, nozzle efficiency, and a temperature-range penalty. A dish is
accepted only if final fidelity clears its own `fidelidad_minima`; rejected
dishes waste their biotinta and force an immediate retry in the simplest
fallback dish (`FALLBACK_ORDER[0]`).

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

**`ticks_desde_mantenimiento` must advance every tick, not just while
printing** — found live: a `--nozzle-jam` run showed `food_prod` frozen at
0 for 2500+ ticks after the jam despite `auto_mantenimiento=True`. Root
cause: the counter used to be incremented only inside the normal-printing
branch of `apply()`; once `contingencia_activa` becomes `True`, that branch
never runs again, so the counter froze at whatever value it had when the
jam hit and `needs_mantenimiento()` could never become `True` again — the
printer got stuck in contingency forever, contradicting the very premise of
`auto_mantenimiento`. Fixed by moving the increment to run unconditionally,
once per `apply()` call, right after computing `contingencia_activa` —
confirmed live afterward: `food_prod` recovers and tracks the no-fault
mission almost exactly once `ticks_desde_mantenimiento` reaches
`max_ticks_without_mantenimiento`.

## Fault: nozzle jam

```python
impresora.trigger_nozzle_jam(target_efficiency=0.12, duration=None)
```

An **instantaneous** drop in nozzle efficiency (unlike the gradual
per-dish wear above) — models a mechanical jam rather than accumulated use.
The default (0.12) sits just below `CONTINGENCY_EFFICIENCY_THRESHOLD`
(0.15), so it forces contingency mode immediately.

**Routine `auto_mantenimiento` is suspended for the whole duration of a
jam** (`self._nozzle_jammed`, gating the automatic check in `apply()`) —
found live, after fixing the freeze bug above: with the counter now
advancing correctly, routine maintenance (`max_ticks_without_mantenimiento`,
20 ticks by default) would repair *any* jam almost immediately regardless
of `duration`, making that parameter nearly meaningless (at best it could
shave a few ticks off an already-short routine window). Suspending the
routine trigger while jammed makes nozzle jam behave like the rest of the
fault catalog: no `duration` given means it never repairs on its own at
all (same as a store leak/capacity loss with no duration), and a given
`duration` repairs it at exactly that tick, neither earlier (routine
suspended) nor later:

- **`duration` given**: a `FaultTimer` (`_nozzle_jam_fault`) self-clears the
  jam after that many ticks, calling `mantenimiento_boquilla()` — CLI:
  `--nozzle-jam --nozzle-jam-duration N`.
- **`duration=None`** (default, and what plain `--nozzle-jam` does): never
  repairs on its own.
- **Manual escape hatch, either way**: calling `mantenimiento_boquilla()`
  directly (not through `apply()`'s automatic check) always clears an
  active jam too — represents a genuine crew intervention, as opposed to
  the suspended routine check.

`columns()`'s `jam` key exposes `_nozzle_jammed` (true for the whole jam,
not just while a `duration` timer happens to be running), same pattern as
`procesado_biotinta`'s `steril` key.

`simulation.py`'s `maintenance_counts["boquilla"]` display counter had a
matching bug: it used to count "threshold reached" as "serviced", which
broke once routine maintenance could be suspended (the threshold stays
reached on every tick of a jam without anything actually happening). Fixed
to instead check whether `ticks_desde_mantenimiento` actually dropped
within that tick — catches all three repair paths (routine, `duration`
expiry, manual) and none of the suspended-but-not-repaired ticks.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `plato` | dishes accepted since the last report, broken down by short name and count (`"CrePea x5, CheBur x2"` — see `SHORT_NAMES` below), `"(ninguno)"` if none — **not** an instantaneous snapshot, see below |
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
| `jam` | nozzle jam currently active (`True` for the whole jam, with or without a `duration`) |

**`plato` used to be `self.plato_en_curso` (an instantaneous snapshot)** —
found live: with dishes taking only 1–3 ticks and a spaced-out
`--print-every`, most samples simply landed in a gap between dishes (`-`),
and separate samples could coincidentally show the same dish repeatedly
purely by chance, even though `divers`/`prod_tot` proved dozens of
different dishes were really being produced in between. `resumen_platos_
ventana()` already existed as a separate console-only print line for
exactly this — folded into `columns()`'s `plato` key instead, so it also
reaches the HTML report (which had no per-window production view at all
before this). Must be read *before* `reset_ventana()` clears the window —
`simulation.py` populates `module_series` (the HTML report's source) before
calling `reset_ventana()` for exactly this reason; getting that order wrong
once already caused `prod`/`rechaz`/`plato` to read back as empty/zero in
every HTML report regardless of what actually happened that window.

**`SHORT_NAMES`** maps every catalog key to a short display name (e.g.
`cheese_burger` → `CheBur`) used only in `resumen_platos_ventana()`/`plato`
— full slugs stayed unreadable once several dishes show up in the same
window. Rule: first 3 letters of the first 2 meaningful words (skipping
"with"/"and"/"the"/"in"/"of"/"a"/"style"), capitalized; the one real
collision (all three `fruit_mix_...` dishes reduce to `FruMix`) is resolved
by hand with an extra letter from the 3rd word. Fixed as a literal in the
source next to `CATALOGO_INICIAL`, not regenerated at runtime — see it
there for the full mapping. The console table also caps any long text
value at `MAX_TEXT_WIDTH` (`src/reporting.py`, generic, not printer-specific)
as a second line of defense — with short names this rarely triggers, but a
window with dozens of *different* dishes can still hit it.

**`dish_name_legend()`** decodes every short name back to a readable dish
name (`SHORT_NAMES` inverted, slug → `"Cheese burger"` — derived from the
slug at call time, not the source document's literal wording, but close
enough to identify the dish unambiguously). Not printed automatically —
`simulation.py` prints it once as its own "LEYENDA DE PLATOS" section right
after the column legend, but only when `impresora_3d` is one of the
`--modules` selected for console output (the mission-summary view never
shows per-module columns at all, so there's nothing to decode there). The
HTML report always includes it in the "Impresora 3D" section instead, via
`render_report`'s generic `extra_legends={module_name: {key: description}}`
parameter — `html_report.py` deliberately doesn't import or know anything
about `impresora_3d` (see that file's own docstring), so this stays a
plain dict handed in from `simulation.py`, not a special case inside
`html_report.py` itself.

`aceptabilidad_crew()` = `(0.5 × (diversity / catalog size) + 0.5 × fidelidad_acumulada) × (1 −
ticks_contingencia / ticks_totales)` — a simple proxy connected to real
literature on dietary monotony in long-duration missions, read directly by
[`bienestar_tripulacion`](bienestar_tripulacion.md).

**The contingency scale factor exists because diversity/fidelity freeze
during contingency** — found live, testing a long `--nozzle-jam`: neither
`fidelidad_plato_actual` nor `_finalizar_plato()` (which updates
`fidelidad_acumulada`/`divers`) ever run while `plato_en_curso` is `None`
(the whole time contingency is active — there's no in-progress dish to
score), so without this factor `acept` would keep reporting its last
pre-jam value indefinitely, even after thousands of ticks with the printer
producing nothing but raw contingency biotinta. `ticks_totales`/
`ticks_contingencia` count real elapsed `apply()` calls (all of them, and
the contingency-only subset respectively), so the scale factor tracks
actual downtime regardless of how long it lasts — a jam spanning the whole
mission drives `acept` all the way to 0, not just to its last frozen good
value.
