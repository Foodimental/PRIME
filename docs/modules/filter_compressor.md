# `filter_compressor` — CO2 Filtering & Compression

Source: [`src/modules/filter_compressor.py`](../../src/modules/filter_compressor.py)
XML module: `FilterCompressor_Injector` (a plain BioSim **Injector**)

## Role in the chain

Second stage of the CO2 supply line (after [`co2_capturer`](co2_capturer.md)):
pulls raw CO2 from `CO2_Compressed_Store`, filters out dust/N2/Ar impurities,
compresses the clean gas, and pushes it into the final `CO2_Store` that F1
(Cupriavidus) consumes.

## Why this class drives all three connectors itself

Unlike `martian_CO2_capturer` (a VCCR), `FilterCompressor_Injector` is a
plain Injector (`ResourceMover`) — BioSim does **not** automatically link
power to CO2 throughput the way `VCCRLinear` does for a VCCR. This class
therefore computes the entire gas-processing physics itself and drives
`consumers/Power`, `consumers/CO2`, and `producers/CO2` every tick. The
intake/output gap it sets between those two CO2 connectors **is** the loss
mechanism — BioSim silently drops whatever isn't forwarded, so no separate
waste store is needed to model impurities or compressor losses; they're
tracked purely as Python-side metrics (`total_co2_lost`).

## Control strategy

Demand-based on the buffer level of `CO2_Compressed_Store`, **inverted**
relative to `co2_capturer`: the fuller the raw-gas buffer, the harder the
compressor runs to keep up and avoid backing the capturer up.

- Above `max_threshold` (60000): full power.
- Below `min_threshold` (2000): 0.
- **Emergency mode** (buffer above `critical_threshold`, 90000): full power,
  bypassing filter clogging and compressor wear/heat derating entirely —
  push raw gas through as fast as possible.

Effective output = `raw_intake × filter_efficiency × compressor_efficiency ×
temperature_derate` (all three multiplied, unless in emergency mode).

## Two independent wear subsystems

1. **Filter** clogs with Martian dust (`filter_efficiency`, same
   degradation/cleaning pattern as `co2_capturer`: manual `clean_filter()`,
   rule-based `needs_filter_cleaning()`, or `auto_filter_cleaning=True`).
2. **Compressor** wears out mechanically and heats up under load
   (`compressor_efficiency` decays; `temperature` rises while active,
   cools passively otherwise). Above `MAX_SAFE_TEMPERATURE` (60°C), output
   is further derated (`OVERHEAT_PENALTY_PER_DEGREE`). Servicing
   (`service_compressor()`) restores efficiency and cools back to nominal —
   manual, rule-based (`needs_maintenance()`), or automatic
   (`auto_maintenance=True`).

## Dust storms (`trigger_storm`)

Martian dust storms are modeled **here**, not on the atmospheric intake — a
clogged filter is a better physical fit than the capture stage itself.
`FilterCompressor_Injector` is a plain Injector, so any malfunction intensity
zeroes **all** of its flows at once (no graded severity like the VCCR-based
`co2_capturer`) until explicitly cleared.

- `trigger_storm(sim_id, duration=None, intensity=...)`: forces a storm now,
  independent of the random roll below. `duration=None` picks a random
  value in `STORM_DURATION_TICKS` (10–40).
- `auto_storms=True` (constructor flag, **default**): each tick with no
  storm active, there's a `STORM_START_PROBABILITY` (1%) chance one starts
  spontaneously, via Python's **global, unseeded** `random` module.
  **This bypasses any seeded RNG the caller might be using** —
  `simulation.py` explicitly disables it (`auto_storms=False`) to keep
  `--random-faults-seed` runs reproducible; see
  [`malfunctions.md`](malfunctions.md) and the project README's
  reproducibility note.

**Critical discipline while a storm is active**: `apply()` must not call
`set_flow` at all. BioSim's `ResourceMover.performMalfunctions()` zeroes
`maxFlowRates`/`desiredFlowRates`/`actualFlowRates` for every connector on
this module and keeps re-zeroing them every tick. Calling `set_flow` during
that window sends the server a `maxFlowRates` of 0 (whatever it reads back),
which the server re-stores as the connector's new "initial" value — this
**permanently corrupts** the baseline that `repair_module()`'s `reset()`
restores to, breaking the module even after the storm ends. This was
discovered and fixed live this session; the same discipline had to be
copied into [`fusarium_fermenter`](fusarium_fermenter.md) when its own
shutdown fault was added, for the identical reason.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `co2_comp` | total CO2 compressed into `CO2_Store` |
| `co2_lost` | total CO2 lost in the intake/output gap |
| `impur` | total impurities filtered out |
| `filt_eff` | filter efficiency (0–1) |
| `cmp_eff` | compressor efficiency (0–1) |
| `temp` | compressor temperature (°C) |
| `press` | output pressure |
| `storm` | dust storm currently active |
| `emerg` | emergency mode active |
