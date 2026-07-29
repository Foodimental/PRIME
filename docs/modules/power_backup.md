# `power_backup` — Solar Backup Power

Source: [`src/modules/power_backup.py`](../../src/modules/power_backup.py)
XML modules: `Backup_Power_Store` (PowerStore), `Backup_Solar_Source` (a native
BioSim **PowerPS**, `generationType="SOLAR"`), `Power_Backup_Transfer` (Injector)

## Why this exists

Until this module was added, `Nuclear_Source` was the **only** power source
in the whole system — every other resource has real redundancy
(`WaterRS` ×8 for water, 4 independent inflows into `CO2_Store`), but energy
had none. A single fault on `General_Power_Store` (leak or capacity loss)
had no backstop at all.

## Why not just add a second `Nuclear_Source`

The faults that exist for energy (`--leak-store`/`--capacity-loss-store
General_Power_Store`, see [`malfunctions.md`](malfunctions.md)) attack the
**store**, not the producer. A second producer pouring into the *same*
`General_Power_Store` would be purely cosmetic redundancy — a leak or
capacity cut on that store drains/caps the total regardless of how many
producers feed it. Real protection needs a genuinely **separate** store.

## Design

- **`Backup_Power_Store`** (`PowerStore`, capacity 20000) — a store
  completely independent of `General_Power_Store`.
- **`Backup_Solar_Source`** (`PowerPS`, `generationType="SOLAR"`) feeds it.
  This is real BioSim physics, not a disguised copy of the nuclear source:
  `SolarPowerPS.calculatePowerProduced()` scales output by the light
  intensity of its linked environment (`Mars_Atmosphere`, via `lightConsumer`),
  which follows a genuine day/night `sin²` cycle
  (`SimEnvironment.calculateLightIntensity()`, driven by `dayLength`/
  `hourOfDayStart` — Mars_Atmosphere uses the schema defaults, 24-tick
  cycle matching `tickLength=1h`). Output is 0 at "night" and peaks at
  "midday" — a genuinely different, intermittent failure profile from the
  steady nuclear source, not just a duplicate.
- **`Power_Backup_Transfer`** (a plain Injector, `Power → Power`
  pass-through, no dummy pairing store needed — same type on both sides,
  same pattern as `BioinkProcessing_Blend_Insitu`/`_Earth`) moves
  energy from `Backup_Power_Store` into `General_Power_Store`, under this
  module's control.

## Control: threshold-gated, not continuous

```python
self.backup_active = self.main_level < self.activation_threshold   # 40000 by default
transfer = min(self.max_transfer, self.backup_level) if self.backup_active else 0.0
```

Same `emergency_mode`-style pattern already used by
[`co2_capturer`](co2_capturer.md)/[`filter_compressor`](filter_compressor.md)/
[`bioink_blend`](bioink_blend.md): the backup stays idle
(`transfer = 0`) as long as `General_Power_Store` is healthy, and activates
once its level drops below `activation_threshold`.

**`activation_threshold` is calibrated from live measurement, not a round
number picked upfront.** The first surprise: `General_Power_Store` is
**never** actually full in practice — with zero faults, it settles on its
own around ~73000/100000 (`Nuclear_Source` covers real consumption with
margin, but the store doesn't saturate). A `--leak-store General_Power_Store
SEVERE` barely moves that: measured equilibria of ~57600–74400 across
separate runs (the spread itself is real noise from other modules'
independent randomness, e.g. `FilterCompressor`'s spontaneous dust storms) —
the reactor simply refills faster than a leak can drain. A threshold above
that whole range would never be crossed by a leak at all (the original
20000 was actually *below* every leak equilibrium observed, so the backup
could never have activated for one). The scenario that genuinely endangers
this store is a **non-SEVERE capacity cut**:
`--capacity-loss-store General_Power_Store LOW` leaves it at
capacity=50000/level=45000; `MEDIUM` crashes it to
capacity=25000/**level=1000** (4% full) — a real emergency, and one the
backup can actually help with (see below). `40000` sits below the normal
floor and below `LOW`'s result (so ordinary fluctuation and a mild fault
don't trigger it) but well above `MEDIUM`'s crash (so it does trigger where
it matters).

## Known limitation: helps against leaks and partial capacity loss, not against a full wipeout

This backup genuinely helps against a **sustained leak**, and — the case
that actually matters in practice, see above — against a **non-SEVERE
capacity cut** (`LOW`/`MEDIUM`): there's still real capacity to refill, and
the transfer does so.

It does **not** help against a **SEVERE capacity-loss** fault on
`General_Power_Store` itself: that cuts capacity to exactly 0
(`--capacity-loss-store General_Power_Store SEVERE`), and no amount of
transfer can fill a store that structurally can't hold anything — the
problem is in the destination's capacity, not in energy availability. This
is a real, documented gap, not an oversight: fixing it would require
consumers to be able to draw directly from `Backup_Power_Store` as a
fallback, which BioSim doesn't support natively (each `powerConsumer`
connector is wired to exactly one input store in the XML) and would need
dual-store failover logic added to every power-consuming module in the
project — a much larger change, not implemented here.

`Backup_Power_Store` was verified live to respond correctly to both fault
types itself (leak: level dropped over 10 ticks; capacity loss: level and
capacity both hit 0) and is included in
[`malfunctions.md`](malfunctions.md)'s `REAL_STORES` — so the backup's own
reserve can independently be attacked too.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `main_lvl` | current level of `General_Power_Store` |
| `backup_lvl` | current level of `Backup_Power_Store` |
| `active` | backup transfer active this tick |
| `transferred` | total energy transferred from backup to main store |

`backup_active` (the underlying attribute behind `active`) is also read
directly by [`crew_wellbeing`](crew_wellbeing.md), passed in at
construction — it's one of the two signals `reserve_risk` falls back to
whenever there's no local food production to measure a margin against
(chiefly `--baseline`), alongside [`potable_water_backup`](potable_water_backup.md)'s
own `backup_active`.
