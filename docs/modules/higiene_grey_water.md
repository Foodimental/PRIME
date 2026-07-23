# `higiene_grey_water` — Hygiene Grey Water

Source: [`src/modulos/higiene_grey_water.py`](../../src/modulos/higiene_grey_water.py)
XML module: `Hygiene_GreyWater_Injector` (Injector)

## Why this module exists

Not part of the ISRU food chain — it compensates a real limitation in
BioSim's own engine. Verified directly against `CrewPerson.java`:
`calculateGreyWaterProduced()` derives each crew member's grey water
**only** from `calculateCleanWaterNeeded()` — a fixed 0.1667 L/tick/person,
independent of activity — scaled by 0.5375 (~0.09 L/tick/person, ~1.34
L/tick for 15 crew). This completely ignores real hygiene water (showering,
handwashing, laundry), which in a real habitat is the *largest* source of
grey water. The result is a structural deficit of roughly **-27 L/tick**
against what `WaterRS` ×8 + the fermenters actually consume — a deficit that
already existed before this session added any food module (confirmed by
comparing against a reference simulation with only `co2_capturer` +
`filter_compressor` + F1 active).

## Why potable consumption and grey-water production are decoupled

Potable water has its **own** version of the same engine limitation:
`WaterRS` ×8 only produces ~22 L/tick in total (its flow is fixed
internally) against crew+OGS demand of ~5 L/tick — a real potable surplus
of only ~17 L/tick, not the ~50–95 L/tick the XML's declared rates would
suggest. An earlier version of this module drew hygiene grey water entirely
from potable (35 L/tick — larger than that entire surplus), which fixed
`Grey_Water_Store` but dumped the deficit onto `Potable_Water_Store`
instead. So here, potable consumption and grey-water production are
**deliberately decoupled**: only a small, safely-within-surplus fraction of
potable is consumed (`POTABLE_WATER_TARGET`, 5 L/tick), while grey water is
produced above the measured hygiene deficit (`HYGIENE_GREY_WATER_TARGET`,
30 L/tick) regardless. This isn't strictly mass-conservative — but neither
is `WaterRS` itself in this same project (its own `potableWaterProducer`
isn't tied 1:1 to what it actually extracts from its consumers), so this
follows the same already-accepted compensation precedent for this class of
engine limitation.

## Control

Scales potable consumption by availability
(`min(1.0, potable_available / potable_target)`); grey-water production is
fixed at `grey_target` regardless of that scale — the
`greyWaterConsumer` connector is purely a dummy pairing store
(`GreyWater_Hygiene_Input_Store`, near-infinite) needed only to satisfy
`ResourceMover`'s same-type-consumer requirement for a producer to push
anything; it isn't tied to the potable side.

## Store levels (for the report's recycling chart)

`grey_lvl`/`potable_lvl` are the **current** levels of `Grey_Water_Store`/
`Potable_Water_Store`, read fresh in `apply()` — unlike `grey_prod`/
`potable_used` below (cumulative flow totals), these two go up and down.
Added specifically so the mission report's per-module chart shows the
actual recycling loop (grey water accumulating while potable stays
roughly flat), not just "how much has been produced in total". Neither
store is exclusive to this module — both also see traffic from `WaterRS`
×8, the fermenters, and `Crew_Quarters_Group` — so these levels reflect
the whole system's water balance, not only this module's own contribution.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `grey_prod` | total grey water produced |
| `potable_used` | total potable water consumed |
| `grey_lvl` | current level of `Grey_Water_Store` |
| `potable_lvl` | current level of `Potable_Water_Store` |
