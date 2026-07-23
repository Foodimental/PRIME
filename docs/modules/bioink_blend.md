# `bioink_blend` — Biotinta Processing, Stage 2/2

Source: [`src/modules/bioink_blend.py`](../../src/modules/bioink_blend.py)
XML modules: `BioinkProcessing_Blend_Insitu`, `BioinkProcessing_Blend_Earth`
(two Injectors in parallel)

## Role in the chain

Second of two bioink-processing stages (after
[`bioink_processing`](bioink_processing.md)): blends the already-concentrated
in-situ fraction (`Insitu_Bioink_Store`) with the Earth-imported fraction
(`Earth_Bioink_Store`, includes MINESA regolith supplement) at a target
60/40 ratio, homogenizes and degasses the result into `Final_Bioink_Store`
— the store [`printer_3d`](printer_3d.md) prints from.

`Earth_Bioink_Store` is a one-time, pre-positioned stock loaded fully at
mission start, with **no periodic resupply**: an Earth–Mars cargo run isn't
a daily/weekly drip (~6–9 month transit, launch windows every ~26 months).

## Why this is two Injectors, not one

Verified against BioSim's real `ResourceMover.getAndPushResources()`
behavior: an Injector **never combines connector types** — each resource
channel is independent, and a `foodProducer`/`biomassProducer` pushes
*exactly* what its own same-type consumer collected that tick, never what a
different-type consumer on the same module collected. An earlier single-
Injector design (one `foodConsumer` for Tierra + one `biomassConsumer` for
Insitu → one `foodProducer` for Final) silently dropped the entire in-situ
fraction: `Final_Bioink_Store` only ever received the Tierra fraction
(confirmed live — the measured final/insitu ratio matched exactly what that
bug predicts).

The fix: two real Injectors running in parallel, each with its own
`Biomass → Biomass` pass-through (same type on both sides, no combining
needed), both writing into `Final_Bioink_Store` — the same pattern
`Food_Store` already uses for its two independent producers
(`FreezeDried_Food_Injector` + `Printer3D_Injector`). This is also why
`Earth_Bioink_Store`/`Final_Bioink_Store` are typed `BiomassStore`
rather than `FoodStore` in the XML — it lets both Injectors use
`biomassConsumer`/`biomassProducer` with no dummy pairing store needed on
either side.

## Control strategy

Blends toward `RATIO_INSITU_TARGET` (0.60) / `RATIO_EARTH_TARGET` (0.40),
scaled by whichever of {in-situ availability, Tierra availability, power} is
tightest. **Emergency mode**: if `Earth_Bioink_Store` falls below
`EARTH_CRITICAL_THRESHOLD` (50), the target shifts to
`EMERGENCY_RATIO_INSITU` (0.90) — prioritize the in-situ fraction over the
scarce, non-replenishing Earth stock. Each Injector applies its own share of
the homogenization/degassing loss (`DEGAS_LOSS_FRACTION`, 3%) on its own
fraction of the blended mass — equivalent to degassing the combined mixture,
without BioSim ever having to combine it (which, per above, it structurally
cannot do).

## Derived quality

`calidad_biotinta = 0.5 × bioink_processing.viscosity + 0.5 × nutritional_score`,
where `nutritional_score = 1 - |ratio_insitu - RATIO_INSITU_TARGET|`. Note
this class reads `.viscosity` from its upstream
[`bioink_processing`](bioink_processing.md) instance rather than
recomputing it — viscosity is a property of *how* the in-situ mix was
centrifuged, only known at that earlier stage.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `insitu` | actual in-situ fraction of the blend (target 0.60) |
| `tierra` | actual Earth fraction of the blend (target 0.40) |
| `calidad` | blended bioink quality (viscosity + nutritional ratio) |
| `bioink` | total final bioink produced (sum of both parallel Injectors) |
| `emerg` | emergency mode active (Tierra reserve critical) |
