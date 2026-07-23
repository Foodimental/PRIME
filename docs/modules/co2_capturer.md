# `co2_capturer` — Martian CO2 Capture (VCCR)

Source: [`src/modulos/co2_capturer.py`](../../src/modulos/co2_capturer.py)
XML module: `captador_CO2_marciano` (a native BioSim **VCCR**)

## Role in the chain

First stage of the CO2 supply line that feeds F1 (Cupriavidus fermenter). It
draws Martian atmosphere from `Mars_Atmosphere`, extracts CO2, and pushes it
into `CO2_Comprimido_Store` — a raw, uncompressed buffer. The next stage,
[`filter_compressor`](filter_compressor.md), filters and compresses that raw
gas into the final `CO2_Store` that F1 actually consumes.

This two-stage split (capture → buffer → filter/compress) mirrors the same
pattern used for biotinta processing: an intermediate store lets two Injectors
each stay within BioSim's one-`biomassConsumer`/one-`biomassProducer` limit.

## Why only `consumers/Power` is controlled

`captador_CO2_marciano` is a BioSim **VCCR**, not a plain Injector. Its
`airConsumer`/`airProducer`/`CO2Producer` connectors are `EnvironmentFlowRateControllable`
(not `Store`-backed), and BioSim's REST API cannot reconfigure those live —
any attempt throws a server-side error. They are left permanently open at
their XML-declared maximum. The VCCR's own physics
(`VCCRLinear.gatherCO2` in BioSim's Java source) derives processed air and
captured CO2 purely from power consumed, so the entire class reduces to one
decision per tick: how much power to request.

## Control strategy

Demand-based control on the **buffer level of `CO2_Comprimido_Store`** (the
store this module feeds directly, not the final `CO2_Store` two stages down):

- Below `min_threshold` (5000): request full power (`max_power`, 1000 W).
- Above `max_threshold` (80000): request 0 — back off before the buffer
  overflows, letting `filter_compressor` catch up.
- In between: linearly scaled.
- **Emergency mode** (buffer below `critical_threshold`, 1000): request full
  power unconditionally, ignoring filter efficiency entirely.

Requested power is scaled by `filter_efficiency` (dust degrades it over time;
see below) before being sent — except in emergency mode.

## Filter degradation and cleaning

Every tick the capturer is actively drawing power, `filter_efficiency` drops
by `DEGRADATION_PER_ACTIVE_TICK` (0.01), floored at `MIN_EFFICIENCY` (0.3).
Cleaning (`clean_filter()`) resets it to 1.0. This can be:

- **Manual**: call `clean_filter()` yourself from your own loop.
- **Rule-based**: `needs_cleaning()` returns `True` per a configured
  threshold (`filter_cleaning_threshold`) and/or age (`max_ticks_without_cleaning`)
  — query it and decide when to act (e.g. only when crew is free).
- **Automatic**: construct with `auto_cleaning=True` and `apply()` cleans on
  its own once `needs_cleaning()` is true.

There is no usable BioSim crew activity for filter cleaning — the engine's
`RepairActivity`/`CrewGroup.scheduleRepair` exist but are dead code (nothing
invokes them, not declarable from the XML), so this is modeled as plain
Python state instead.

## Fault: VCCR degradation (`trigger_fault`)

`trigger_fault(sim_id, duration, intensity)` calls
[`trigger_co2_capturer_fault`](malfunctions.md) and starts an internal
`FaultTimer`. Because a VCCR malfunction only scales an internal
`operationalEfficiency` (0.75/0.25/0.0 for LOW/MEDIUM/SEVERE) — verified
against `VCCRLinear.performMalfunctions()`/`gatherPower()` in BioSim's Java
source — it **never zeroes connector flow rates** the way a plain Injector
does. `apply()` therefore keeps calling `set_flow` normally the whole time
the fault is active; this is the opposite discipline from
[`filter_compressor`](filter_compressor.md)'s dust storm, where touching
`set_flow` while a malfunction is active would corrupt the module.

The fault auto-clears (`end_co2_capturer_fault`) when the internal timer
expires — no external tracking needed by the caller.

**Practical note**: this module's CO2 is one of four independent inflows
into `CO2_Store` (the others are the life-support VCCR, F2's own
respiration, and the incinerator). The other three are deliberately
throttled to a small fraction of what they could otherwise push (see
[`malfunctions.md`](malfunctions.md)), specifically so this path — the only
one carrying genuinely new, Martian-sourced carbon — is a real, necessary
contributor rather than a symbolic one. Verified live: a sustained SEVERE
fault here now measurably costs F1 real biomass and viability, not zero
effect. See [`malfunctions.md`](malfunctions.md) for the full history and
numbers.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `co2_cap` | total CO2 captured, accumulated since mission start |
| `filt_eff` | current filter efficiency (0–1) |
| `emerg` | emergency mode active |
| `fault` | VCCR fault currently active |
