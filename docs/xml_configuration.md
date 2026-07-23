# The BioSim Configuration XML

Source: [`configuration/prime_simulation.biosim`](../configuration/prime_simulation.biosim)

This file is BioSim's native init format (an XML validated against
`BiosimInitSchema.xsd`) — it declares every store, native module, and crew
member that exists in a simulation. `simulation.py`/`monte_carlo.py` POST
its raw bytes to `/simulation/start` and get back a `simId`; from then on,
Python only *reads* state and *sets flow rates* on top of what this file
declared. Nothing in this file changes at runtime except via
`set_flow`/`trigger_immediate_malfunction`/`repair_module`.

## Top-level structure

```xml
<biosim>
  <Globals .../>
  <SimBioModules>
    <environment>...</environment>
    <air>...</air>
    <water>...</water>
    <power>...</power>
    <food>...</food>
    <waste>...</waste>
    <crew>...</crew>
    <framework>...</framework>   <!-- generic Injectors, see below -->
  </SimBioModules>
</biosim>
```

`<Globals>` sets mission-wide parameters: `tickLength="1"` (1 tick = 1
hour), `runTillCrewDeath="true"`, `crewsToWatch="Crew_Quarters_Group"`,
`startPaused="true"` (the driver calls `advance_tick` explicitly — nothing
auto-advances).

## BioSim's connector model, in brief

Every module has typed **connectors**: `xConsumer`/`xProducer` for each
resource type `x` (`Power`, `CO2`, `O2`, `Food`, `Biomass`, `GreyWater`,
`PotableWater`, `DryWaste`, `H2`, ...), each pointing at an `inputs=`/
`outputs=` store and carrying `desiredFlowRates`/`maxFlowRates`. Three facts
about this model shape almost every design decision in this project's
Python and XML alike (all verified against BioSim's real Java source, not
just inferred):

1. **A producer only pushes what its own same-type consumer collected that
   tick.** A `biomassProducer` never pushes what a `foodConsumer` on the
   same module collected — resource types don't mix inside one Injector.
   This is why converting Biomass→Food (see
   [`impresora_3d`](modules/impresora_3d.md)) or combining two input
   fractions into one output (see
   [`mezcla_biotinta`](modules/mezcla_biotinta.md)) each need a workaround
   below.
2. **A producer needs a same-type consumer present on the same module to
   push anything at all**, even when that consumer's store is otherwise
   irrelevant. This is solved throughout the XML with **dummy pairing
   stores** — near-infinite stores that exist only to satisfy this
   requirement (e.g. `CO2_Fusarium_Input_Store`,
   `Biomasa_Cupriavidus_Input_Store`, `GreyWater_Higiene_Input_Store`,
   `Impresora3D_Output_Input_Store`, `PotableWater_Backup_Regen_Input_Store`).
   Look for the `*_Input_Store` naming convention — every one of them exists
   for this reason alone. Found the hard way with the last one: without it,
   `Water_Backup_Regen`'s real `potableWaterProducer` requested its flow
   correctly (`desiredFlowRates` showed the right number) but
   `actualFlowRates` stayed at 0 forever — a producer with no same-type
   consumer in the same module silently never produces anything, no error,
   no warning. See [`potable_water_backup`](modules/potable_water_backup.md).
3. **A consumer does *not* need a matching producer to drain its store** —
   this pairing rule only applies to the producer side. F2's real
   `dryWasteConsumer` on `Acetato_Store` (see
   [`fusarium_fermenter`](modules/fusarium_fermenter.md)) has no matching
   `dryWasteProducer` because F2 only consumes acetate, never produces any.

Some connectors are `EnvironmentFlowRateControllable` rather than
`Store`-backed (e.g. a VCCR's `airConsumer`/`airProducer`) — BioSim's REST
API cannot reconfigure those live at all; they're left permanently open at
their XML maximum, and only the `Power` connector (which *is*
`Store`-backed) is actually controlled from Python. See
[`co2_capturer`](modules/co2_capturer.md) for a concrete example.

## Module types used in this project

| XML tag | What it is | Controlled by |
|---|---|---|
| `SimEnvironment` | An atmosphere (`Crew_Quarters_Environment`, `Mars_Atmosphere`) | native only |
| `*Store` (`CO2Store`, `O2Store`, `FoodStore`, `BiomassStore`, `PowerStore`, `PotableWaterStore`, `GreyWaterStore`, `DirtyWaterStore`, `DryWasteStore`) | A simple resource reservoir (`capacity`, `level`) | native (faults via `malfunctions.py`, see [`malfunctions.md`](modules/malfunctions.md)) |
| `VCCR` | CO2 scrubber — power in, air/CO2 out, physics computed internally from power alone | `captador_CO2_marciano` by [`co2_capturer`](modules/co2_capturer.md); `VCCR` (life support) is native-only, only touched via faults |
| `CRS` | Sabatier reactor (`CO2 + 4H2 → CH4 + 2H2O`), power-driven like a VCCR | `Fermentador_Cupriavidus_H2` by [`cupriavidus_fermenter`](modules/cupriavidus_fermenter.md) |
| `OGS` | Oxygen generator (water electrolysis) | native only, fixed rates |
| `WaterRS` (×8) | Water reclamation — BioSim's own rates are fixed internally, don't respond to the XML or `set_flow` at all | native only, replicated 8× to cover real demand (see comment at line ~143 in the XML) |
| `PowerPS` | Power source (`Nuclear_Source`; also `Backup_Solar_Source`, `generationType="SOLAR"`, real day/night physics) | native only |
| `Incinerator` | Waste incineration, produces CO2 | native only, but *does* respect XML-declared rates (unlike `WaterRS`) |
| `CrewGroup` | The 15 crew members and their schedules | native only |
| `Injector` (generic `ResourceMover`) | A fully Python-controlled multi-connector module — **most of this project's custom physics lives here** | one class per Injector, see `docs/modules/` |

## The custom Injector pipelines

Two multi-stage pipelines exist purely because a single Injector can only
have **one** consumer and **one** producer per resource type
(`maxOccurs="1"` in the schema) — an intermediate store is needed whenever
one processing step's output must simultaneously be the next step's input:

- **CO2**: `captador_CO2_marciano` (VCCR) → `CO2_Comprimido_Store` (raw
  buffer) → `CompresorFiltro_Injector` → `CO2_Store` (final). See
  [`co2_capturer`](modules/co2_capturer.md) and
  [`filter_compressor`](modules/filter_compressor.md).
- **Biotinta**: `ProcesadoBiotinta_Centrifugado` → `Biotinta_Insitu_Store`
  (buffer) → `ProcesadoBiotinta_Mezclado_Insitu` +
  `ProcesadoBiotinta_Mezclado_Tierra` (two parallel Injectors, see
  [`mezcla_biotinta`](modules/mezcla_biotinta.md)) → `Biotinta_Final_Store`
  (final) → `Impresora3D_Injector` → `Food_Store`.

## Backup/contingency stores

Two independent reserves exist purely to give a critical store a
threshold-gated emergency supply — same design pattern, different physical
source:

- **Power**: `Backup_Power_Store` (`PowerStore`, 20000), fed by
  `Backup_Solar_Source` (real solar physics — see the `PowerPS` row above),
  transferred into `General_Power_Store` by `Power_Backup_Transfer` under
  [`power_backup`](modules/power_backup.md)'s control.
- **Potable water**: `Backup_Potable_Water_Store` (`PotableWaterStore`,
  15000), a **pre-loaded reserve with no regeneration source of its own** —
  water can't be generated from sunlight the way power can — instead slowly
  refilled from `Grey_Water_Store` by a dedicated `Water_Backup_Regen`
  Injector (same recycling chemistry as `WaterRS`, just a small dedicated
  line), and transferred into `Potable_Water_Store` by `Water_Backup_Transfer`,
  both under [`potable_water_backup`](modules/potable_water_backup.md)'s
  control.

Both share the same real limitation: neither can rescue a SEVERE
capacity-loss fault on the store they protect (capacity forced to 0 — no
transfer can fill a store with nowhere to put anything), verified live for
both. See each module's doc for the full story, including — for the water
backup — the `ResourceMover` dummy-consumer requirement mentioned above.

## Throttled CO2 inflows: making the Martian capture path matter

`CO2_Store` (F1's real CO2 supply) has four independent producers: the
life-support `VCCR` (cabin recycling), `captador_CO2_marciano` →
`filter_compressor` (the real ISRU capture path), F2's own respiration, and
the incinerator. Left at their native/uncapped rates, VCCR and F2 alone
vastly exceed F1's real biological demand (`co2_target`, ~1.4-2.55 mol/tick
for typical culture sizes this mission) — either one alone could feed F1
forever, so a captador-only fault was invisible: F1 never actually depended
on it.

Fixed by capping VCCR's and F2's own `CO2Producer` connectors into
`CO2_Store` to **1 mol/tick each** (down from 15000 and 500 respectively).
This doesn't touch either module's real function — VCCR still fully
scrubs the cabin (its air-scrubbing and its CO2-forwarding are separate
steps in BioSim's own Java source, verified before making this change), and
F2's real respiration rate is unchanged — it only limits how much of that
CO2 is *routed* into the tank shared with F1. With VCCR+F2 capped below
F1's real demand, the captador becomes a necessary contributor rather than
a symbolic one: a sustained SEVERE `--co2-fault` now measurably costs F1
real biomass and viability (see [`malfunctions.md`](modules/malfunctions.md)
for the numbers). See also
[`docs/food_production_characterization.md`](food_production_characterization.md)
for the full rate inventory this was derived from.

## Stores worth knowing by name

| Store | Capacity | Notes |
|---|---|---|
| `Food_Store` | 500000, starts at 10000 | the crew's real pantry — fed by both `Comida_Liofilizada_Injector` and `Impresora3D_Injector` |
| `Comida_Liofilizada_Store` | 5000, starts full | Earth-imported freeze-dried food, **no periodic resupply** (a single pre-positioned stock, drip-fed to `Food_Store` at 0.5/tick) |
| `Biotinta_Tierra_Store` | 20000, starts full | Earth-imported biotinta supplement (incl. MINESA), also no resupply |
| `CO2_Store` | 1000 (deliberately small — see the XML comment at line ~24) | the only store where cutting all 4 CO2 inflows at once is actually observable within a normal mission length |
| the 9 `REAL_STORES` | varies | see [`malfunctions.md`](modules/malfunctions.md) — the only stores where a fault actually has a measurable effect |

**No cropping system** — `BiomassPS`/`FoodProcessor`/`Biomass_Store` were
removed from this mission's design entirely. All food comes from exactly
two sources: the ISRU chain (F1→F2→biotinta→printer) and the
pre-positioned Earth reserve. This is also why `--baseline` mode (disabling
the ISRU chain) still has *something* to compare against — the Earth
reserve alone — rather than nothing at all.

## Crew

15 crew members under `Crew_Quarters_Group`, each with a `<schedule>` of
named activities (`sleep`, `mission`, `exercise`, `leisure`) with a length
(hours) and intensity (0–5) — these schedules drive BioSim's own internal
calorie/water-consumption formulas, which is why
[`bienestar_tripulacion`](modules/bienestar_tripulacion.md) deliberately
avoids reading them for anything ISRU-related (see that module's doc for
why).

## Things that look configurable in the XML but aren't, in practice

A recurring theme across this project's comments, worth stating once
here: several `desiredFlowRates`/`maxFlowRates` values in the XML **cannot
actually be changed live** through the REST API, either because the
connector type is `EnvironmentFlowRateControllable` (not `Store`-backed —
throws server-side errors if you try), or because the native module
(`WaterRS`) ignores the XML value internally and always produces its own
fixed rate. Where this applies, it's called out both in this file's own
XML comments and in the relevant module doc under `docs/modules/`.
