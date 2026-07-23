# `procesado_biotinta` — Biotinta Processing, Stage 1/2

Source: [`src/modulos/procesado_biotinta.py`](../../src/modulos/procesado_biotinta.py)
XML module: `ProcesadoBiotinta_Centrifugado` (Injector)

## Role in the chain

First of two biotinta-processing stages: concentrates F2's mycoprotein
(`Biomasa_Fusarium_Store`) together with F1's PHB (`PHB_Store`, the
binder/viscosity component) into the in-situ fraction
(`Biotinta_Insitu_Store`), recovering grey water during centrifugation. The
second stage — blending with the Earth-imported fraction and homogenizing —
is a separate class, [`mezcla_biotinta`](mezcla_biotinta.md).

**`PHB_Store` has a second consumer**: [`fusarium_fermenter`](fusarium_fermenter.md)
also draws a small amount as its tertiary carbon source. That path is
deliberately tuned small (`PHB_PER_KG` well below this stage's own
`PHB_RATIO_TARGET` draw) specifically so it doesn't meaningfully compete
with what this stage needs as the biotinta binder — but it does mean
`PHB_Store`'s level now reflects two draws, not one, if you're tracing
where it went.

## Why this is two classes, not one

A BioSim Injector can only have **one** `biomassConsumer` and one
`biomassProducer` (`maxOccurs="1"` in BioSim's schema), and
`Biotinta_Insitu_Store` needs to be simultaneously the *output* of this
stage and the *input* of the next — it doesn't fit in a single module. Same
pattern as `captador_CO2_marciano → CO2_Comprimido_Store →
CompresorFiltro_Injector`.

## Two internal steps

1. **`_centrifugar`**: concentrates F2 biomass + PHB (target ratio
   `PHB_RATIO_TARGET`, 0.35 kg PHB per kg F2 biomass — the binder recipe),
   consuming process water and **recovering** grey water in the same tick
   (`RECOVERY_WATER_FRACTION` > 1: net dehydration, real for a centrifuge).
2. **`_tratar_termicamente`**: inactivates microorganisms and evaporates a
   moisture fraction (`MASS_LOSS_THERMAL`, 5%) from the concentrated mass.
   Note: only the F2-biomass fraction converts to `Biotinta_Insitu_Store`
   output — the PHB consumed is real (drawn from `PHB_Store`, feeds the
   viscosity calculation below) but its mass doesn't carry through to the
   output, since `Biotinta_Insitu_Store`'s producer can only push what its
   same-type consumer (the Biomass side) actually collected.

## Throughput tuning (history)

`MAX_BIOMASS_THROUGHPUT` and `PROCESSING_PAUSE_THRESHOLD` were originally
calibrated without accounting for F2's real, measured production rate
(~0.33 kg/tick in a full-chain run — far below the original 20/tick
throughput, ~60× too fast). At that mismatch, the centrifuge would drain any
accumulation the instant it crossed the pause threshold and immediately
pause again — `processing_paused=True` almost permanently,
`Biotinta_Insitu_Store` stuck at 0. This was **the** real bottleneck of the
whole `F1 → F2 → biotinta → printer` chain. `MAX_BIOMASS_THROUGHPUT` is now
tuned to match F2's actual pace, with enough margin to draw down a modest
reserve without emptying it in one tick.

## Viscosity

Derived each tick from the PHB fraction actually incorporated
(`phb_actual / (f2_actual + phb_actual)`), smoothed exponentially
(`VISCOSITY_SMOOTHING`, 0.2) toward a target of 1.0 when that fraction
matches the recipe target (`PHB_RATIO_TARGET`). This `viscosidad` property
is read directly by [`mezcla_biotinta`](mezcla_biotinta.md) (biotinta
quality) and by [`impresora_3d`](impresora_3d.md) (fidelity/dish
eligibility) — it is the one property that ties the whole downstream chain
to how well this stage centrifuged.

## Fault: under-sterilization

The thermal-treatment step exists to "inactivate microorganisms" — a fault
here (insufficient heater output, short exposure time) leaves a batch
poorly sterilized. Modeled as a **temporary ceiling on viscosity**, not a
change to yield (`INSITU_YIELD`): viscosity is what downstream logic
(`mezcla_biotinta.calidad_biotinta`, `impresora_3d`'s fidelity/eligibility
filter) actually reads, so capping the quantity produced wouldn't move that
logic at all.

```python
procesado_biotinta.trigger_under_sterilization(duration, ceiling=0.30)
```

`0.30` sits below the highest `viscosidad_min` in the catalog (0.65, see
[`impresora_3d`](impresora_3d.md)'s `CATALOGO_INICIAL`), so any dish
requiring that much becomes ineligible while the fault is active. Self-clears
when the internal `FaultTimer` expires — no external call needed.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `visc` | current viscosity (0–1, optimal 0.70 downstream) |
| `paused` | centrifuging paused (F2 biomass below threshold) |
| `insitu_out` | total in-situ biotinta produced |
| `agua_rec` | total grey water recovered |
| `steril` | under-sterilization fault currently active |
