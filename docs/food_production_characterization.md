# Food Production Characterization — Consumables & Production Variables

Working draft, extracted from the current BioSim-backed simulation
(`configuration/prime_simulation.biosim`, `src/modulos/*.py`), for whatever
submission format the challenge portal ends up requiring. Detailed
submission guidelines aren't published yet — this is a reusable inventory
of our model's real rates, not a final answer to a format we don't have.

## Units — confirmed, not assumed

Verified directly against BioSim's Java source (not inferred from
behavior):

| Resource class | Real unit | Source |
|---|---|---|
| Gases (CO2, O2, H2, methane, nitrogen) | **moles** | `VCCRLinear.java`, `CRS.java`, `OGS.java` |
| Water (potable, grey, dirty) | **liters** | BioSim `*WaterStore` convention |
| Food / Biomass / Dry waste | **kg** | consistent throughout this project |
| Power | **watts (W)**, a flow rate | `powerConsumer`/`powerProducer` |
| Time | `tickLength="1"` → **1 tick = 1 hour** | `Globals` in the XML |

So every "per tick" rate below is already "per hour" — no time conversion
needed. All rates below are reported in these real units.

## How to read "Rate" below

Two different kinds of number appear, labeled explicitly:

- **Design constant**: a fixed coefficient from the code (e.g. `CO2_PER_KG`)
  — the model's actual behavior is dynamic (depends on culture size,
  viability, temperature, resource scarcity that tick), so this is the
  per-unit-mass or per-unit-time rate the dynamic formula is built from, not
  a promise of a constant flow.
- **Measured average**: an empirical mean rate observed over a live
  12000-tick (500-day) mission this session, no faults. Where both exist,
  the measured average is the more honest "what actually happens" number.

---

## CO2

| Module | Direction | Rate | Kind | Notes |
|---|---|---|---|---|
| `captador_CO2_marciano` + `CompresorFiltro_Injector` (real Martian ISRU capture) | produce | ~44 mol/tick | measured avg | the only source of genuinely new, Mars-sourced carbon; demand-driven, ramps up when needed |
| `VCCR` (life-support cabin recycling) | produce | ~15 mol/tick (uncapped) | measured avg | recycles crew-exhaled CO2, not ISRU; currently capped to 1 mol/tick into the shared pool by design (see `docs/xml_configuration.md`) |
| `Fermentador_Fusarium` (F2 respiration) | produce | 15.0 mol CO2 / kg substrate consumed (uncapped rate) | design constant | continuous, real aerobic respiration byproduct; currently capped to 1 mol/tick into the shared pool by design, same reason as VCCR above |
| `Incinerador_Residuos` | produce | ~0.02 mol/tick | measured avg | negligible, waste-incineration byproduct |
| `Fermentador_Cupriavidus` (F1, biological fixation) | consume | 0.05 mol CO2 / kg culture / tick | design constant | Calvin-Benson-Bassham cycle, Knallgas metabolism |
| `Fermentador_Cupriavidus_H2` (Sabatier side-reaction) | consume | 1:4 CO2:H2 (CRS-fixed ratio) | design constant | separate from F1's biological uptake, tracked apart |

## O2

| Module | Direction | Rate | Kind | Notes |
|---|---|---|---|---|
| `OGS` (electrolysis) | produce | 1000 mol/tick (desired), 2000 max | design constant | water electrolysis, real byproduct is H2 too |
| `Oxygen_Injector` (cabin delivery) | consume (from `O2_Store`) | 23.5 mol/tick (desired), 28.5 max | design constant | empirically tuned to hold cabin O2% flat over 12000 ticks |
| `Fermentador_Cupriavidus` (F1) | consume | 2.0 mol O2 / mol CO2 fixed | design constant | terminal electron acceptor, aerobic hydrogenase |
| `Fermentador_Fusarium` (F2) | consume | 1.0 mol O2 / kg substrate (+ acetate/PHB paths) | design constant | aerobic respiration |
| `Incinerador_Residuos` | consume | 0.02 mol/tick (desired), 0.05 max | design constant | combustion |

## H2

| Module | Direction | Rate | Kind | Notes |
|---|---|---|---|---|
| `OGS` (electrolysis byproduct) | produce | 5000 mol/tick (desired/max) | design constant | same reaction as O2 production |
| `Fermentador_Cupriavidus_H2` (CRS/Sabatier tap) | consume | 200 mol/tick (desired/max), internally 4:1 vs its own CO2 draw | design constant | not the true 6:1 biological Knallgas ratio — a fixed native-module reaction |

## Potable water

| Module | Direction | Rate | Kind | Notes |
|---|---|---|---|---|
| `WaterRS` ×8 (reclamation) | produce | ~2.77 L/tick each, native-fixed | design constant | replicated 8× to cover real demand; rate not adjustable via XML |
| `OGS` | consume | 150 L/tick (desired), 300 max | design constant | electrolysis feedstock |
| `Crew_Quarters_Group` (drinking, direct) | consume | 45 L/tick (desired), 60 max | design constant | native crew connector, whole crew (15 people) |
| `Fermentador_Cupriavidus_H2` (Sabatier byproduct) | produce | 50 L/tick (desired/max) | design constant | real water byproduct of CO2+4H2→CH4+2H2O |
| `Higiene_GreyWater_Injector` | consume | 5 L/tick | design constant | small symbolic draw, decoupled from grey-water production (engine-limitation workaround) |

## Grey water

| Module | Direction | Rate | Kind | Notes |
|---|---|---|---|---|
| Crew (native, drink-derived only) | produce | ~0.09 L/tick/person (~1.34 L/tick for 15 crew) | design constant | BioSim's own formula badly underestimates real hygiene grey water |
| `Higiene_GreyWater_Injector` (hygiene compensation) | produce | 30 L/tick | design constant | showers/handwashing/laundry, compensates the gap above |
| `Fermentador_Cupriavidus` (F1) | consume | 0.02 L / kg culture / tick | design constant | bioreactor process water |
| `ProcesadoBiotinta_Centrifugado` | consume | up to 50 L/tick | design constant | centrifuge process water |
| `ProcesadoBiotinta_Centrifugado` | produce | 1.3 L recovered / kg biomass processed | design constant | net dehydration during centrifuging |

## Power

| Module | Direction | Rate | Kind | Notes |
|---|---|---|---|---|
| `Nuclear_Source` | produce | 100000 W (fixed) | design constant | no fuel depletion, no thermal/startup modeling |
| `Backup_Solar_Source` | produce | up to 20000 W, real day/night sin² cycle | design constant | genuine solar physics, 24-tick (24h) day length |
| `Fermentador_Cupriavidus` (F1, all draws incl. climate + H2 tap) | consume | 2.0 W / kg culture / tick (+ climate 0-500W + H2-tap power) | design constant | |
| `Fermentador_Fusarium` (F2) | consume | up to 1000 W (main) + climate | design constant | |
| `captador_CO2_marciano` | consume | up to 5000 W, demand-driven | design constant | |
| `CompresorFiltro_Injector` | consume | up to 2000 W, demand-driven | design constant | |

## Food-chain masses (Biomass / PHB / Acetate / mycoprotein / biotinta / dishes)

| Module | Direction | Rate | Kind | Notes |
|---|---|---|---|---|
| `Fermentador_Cupriavidus` (F1) | produce (**batch**, not continuous) | harvested every 72 ticks (~3 days), 50% of standing culture | design constant | fed-batch PHB fermentation pattern — real interval-based production, matches the challenge's "or at a regular interval" example directly |
| — of each harvest | split | 25% biomass / 65% PHB / 10% acetate | design constant | product partition, consistent with real Cupriavidus PHB-heavy allocation under nutrient limitation |
| `Fermentador_Fusarium` (F2) | consume (biomass) | 0.08 kg F1-biomass / kg culture / tick | design constant | primary carbon source |
| `Fermentador_Fusarium` (F2) | consume (acetate, secondary) | 0.02 kg / kg culture / tick | design constant | glyoxylate cycle |
| `Fermentador_Fusarium` (F2) | consume (PHB, tertiary) | 0.01 kg / kg culture / tick | design constant | deliberately small, doesn't compete with the biotinta binder need |
| `Fermentador_Fusarium` (F2) | produce (mycoprotein, **continuous**) | 0.5 kg biomass / kg substrate consumed | design constant | chemostat-style, not batched — real difference from F1 |
| `ProcesadoBiotinta_Centrifugado` | throughput | 1.0 kg F2-biomass/tick at max capacity | design constant | tuned to F2's real pace |
| `ProcesadoBiotinta_Centrifugado` | yield | 95% mass retained after thermal treatment (5% moisture loss) | design constant | |
| `Impresora3D_Injector` | consume (biotinta per dish) | 3-15 kg depending on dish (pure 3, barra_proteica 4, nuggets 5, hamburguesa 10, filete 15) | design constant | catalog-based, not a flat rate |
| `Impresora3D_Injector` | throughput | 1-8 ticks per dish depending on complexity | design constant | |

## Dry waste

| Module | Direction | Rate | Kind | Notes |
|---|---|---|---|---|
| Crew (native) | produce | ~0.0145 kg/tick (real, far below the 150 declared in XML) | measured avg | BioSim's own crew formula underdelivers vs the declared connector cap |
| `Incinerador_Residuos` | consume | 0.02 kg/tick (desired), 0.05 max | design constant | tuned just above the real crew rate |

---

## Open questions before this can be finalized

1. **Which numbers they actually want** — design constants (the dynamic
   model's coefficients) or measured steady-state averages (what a live
   12000-tick mission actually produces)? They may want both, or a specific
   one depending on how their 100-scenario benchmark works.
2. **Batch/interval resources** — F1's PHB/acetate/biomass harvest is
   genuinely interval-based (every 72 ticks); does their schema support
   that natively (like the "or at a regular interval" example suggests), or
   does everything need to be flattened to an average rate?
3. **Dynamic dependencies** — none of our real rates are truly constant
   (they scale with culture size, viability, temperature, resource
   availability). If their format only accepts fixed numbers, we lose real
   model behavior (e.g. F1 self-throttling under stress) in translation —
   worth flagging back to them once we can ask.
