# `mezcla_biotinta` — Biotinta Processing, Stage 2/2

Source: [`src/modulos/mezcla_biotinta.py`](../../src/modulos/mezcla_biotinta.py)
XML modules: `ProcesadoBiotinta_Mezclado_Insitu`, `ProcesadoBiotinta_Mezclado_Tierra`
(two Injectors in parallel)

## Role in the chain

Second of two biotinta-processing stages (after
[`procesado_biotinta`](procesado_biotinta.md)): blends the already-concentrated
in-situ fraction (`Biotinta_Insitu_Store`) with the Earth-imported fraction
(`Biotinta_Tierra_Store`, includes MINESA regolith supplement) at a target
60/40 ratio, homogenizes and degasses the result into `Biotinta_Final_Store`
— the store [`impresora_3d`](impresora_3d.md) prints from.

`Biotinta_Tierra_Store` is a one-time, pre-positioned stock loaded fully at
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
fraction: `Biotinta_Final_Store` only ever received the Tierra fraction
(confirmed live — the measured final/insitu ratio matched exactly what that
bug predicts).

The fix: two real Injectors running in parallel, each with its own
`Biomass → Biomass` pass-through (same type on both sides, no combining
needed), both writing into `Biotinta_Final_Store` — the same pattern
`Food_Store` already uses for its two independent producers
(`Comida_Liofilizada_Injector` + `Impresora3D_Injector`). This is also why
`Biotinta_Tierra_Store`/`Biotinta_Final_Store` are typed `BiomassStore`
rather than `FoodStore` in the XML — it lets both Injectors use
`biomassConsumer`/`biomassProducer` with no dummy pairing store needed on
either side.

## Control strategy

Blends toward `RATIO_INSITU_TARGET` (0.60) / `RATIO_TIERRA_TARGET` (0.40),
scaled by whichever of {in-situ availability, Tierra availability, power} is
tightest. **Emergency mode**: if `Biotinta_Tierra_Store` falls below
`TIERRA_CRITICAL_THRESHOLD` (50), the target shifts to
`EMERGENCY_RATIO_INSITU` (0.90) — prioritize the in-situ fraction over the
scarce, non-replenishing Earth stock. Each Injector applies its own share of
the homogenization/degassing loss (`DEGAS_LOSS_FRACTION`, 3%) on its own
fraction of the blended mass — equivalent to degassing the combined mixture,
without BioSim ever having to combine it (which, per above, it structurally
cannot do).

## Derived quality

`calidad_biotinta = 0.5 × procesado_biotinta.viscosidad + 0.5 × nutritional_score`,
where `nutritional_score = 1 - |ratio_insitu - RATIO_INSITU_TARGET|`. Note
this class reads `.viscosidad` from its upstream
[`procesado_biotinta`](procesado_biotinta.md) instance rather than
recomputing it — viscosity is a property of *how* the in-situ mix was
centrifuged, only known at that earlier stage.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `insitu` | actual in-situ fraction of the blend (target 0.60) |
| `tierra` | actual Earth fraction of the blend (target 0.40) |
| `calidad` | blended biotinta quality (viscosity + nutritional ratio) |
| `biotinta` | total final biotinta produced (sum of both parallel Injectors) |
| `emerg` | emergency mode active (Tierra reserve critical) |
