# `potable_water_backup` — Emergency Potable Water Reserve

Source: [`src/modules/potable_water_backup.py`](../../src/modules/potable_water_backup.py)
XML modules: `Backup_Potable_Water_Store` (`PotableWaterStore`),
`Water_Backup_Transfer` (Injector), `Water_Backup_Regen` (Injector),
`PotableWater_Backup_Regen_Input_Store` (dummy `PotableWaterStore`, see below)

## Why this exists

Discovered live while testing `--capacity-loss-store Potable_Water_Store
SEVERE`: the crew drinks **directly** from `Potable_Water_Store` (a native,
Python-uncontrolled `potableWaterConsumer` on `CrewGroup` itself,
`desiredFlowRates="45" maxFlowRates="60"` — separate from OGS's own draw).
With capacity forced to 0, that tap cut instantly — no buffer in between —
and the crew died of dehydration in ~40 ticks. Far faster and more lethal
than the equivalent `O2_Store`/`General_Power_Store` faults, which both have
real margin before turning critical.

## Design v1 (superseded) — why a straight copy of `power_backup` wasn't enough

The first version copied [`power_backup`](power_backup.md) exactly: a
separate 15000-unit reserve, transferring `min(max_transfer, backup_level)`
— the whole reserve at once — the first tick the main store dropped below
`ACTIVATION_THRESHOLD`.

Tested against a **permanent** (no `--capacity-loss-duration`) SEVERE
capacity-loss on `Grey_Water_Store` — a different store, but one that starves
`Potable_Water_Store`'s own replenishment indirectly (see below) — the crew
still died, at tick ~9970 instead of immediately. Tracing the backup's own
columns showed why: the entire 15000-unit reserve dumped itself into
`Potable_Water_Store` in a single tick around tick ~5200 (the first crossing
of the threshold), then sat at `backup_lvl=0` for the remaining ~4700 ticks
while `main_lvl` drained steadily at ~9/tick with nothing left to offset it.

Two real problems, addressed separately below:

1. **A one-shot dump doesn't actually buy more total survival time than a
   dosed trickle** covering the same drain — 15000 units divided by a ~9/tick
   drain is ~1666 ticks of margin, spent in one burst or spread out, unless
   the dump overflows the destination's capacity (it didn't, here). What a
   dump *does* waste is **resilience against a second event**: if the first
   dip had self-corrected on its own, dumping the whole reserve into it
   leaves nothing for a real emergency later.
2. **A finite reserve with no regeneration always eventually runs out**
   against a *permanent* drain, no matter how it's paced. The only real fix
   is giving it a way to refill.

## Design v2 (current)

- **`Backup_Potable_Water_Store`** (`PotableWaterStore`, capacity 15000) —
  unchanged, independent of `Potable_Water_Store`.
- **`Water_Backup_Transfer`** now **doses** instead of dumping:
  `maxFlowRates="60"` (was `15000`, the whole backup capacity in one shot).
  `TRANSFER_RATE = 60.0` — the same order of magnitude as the crew's own
  direct maximum draw (60/tick) — so once active, it can fully offset
  ordinary sustained demand instead of blowing through the reserve
  instantly.
- **`Water_Backup_Regen`** (new Injector, `GreyWater → PotableWater`) trickles
  water from `Grey_Water_Store` into `Backup_Potable_Water_Store` — same
  underlying chemistry as `WaterRS` (grey water recycled into potable),
  just a small dedicated line feeding the emergency reserve instead of the
  main circuit. `REGEN_RATE = 20.0`/tick, capped by remaining room in the
  backup and by how much `Grey_Water_Store` can spare.
- **`REGEN_SOURCE_FLOOR = 20000.0`**: regeneration stops if `Grey_Water_Store`
  itself drops below this — draining an already-struggling store to top up
  an unrelated backup would just spread the crisis, not solve it.

Both flows are computed and requested explicitly every tick in `apply()` —
same as `power_backup`. Unlike `hygiene_grey_water`'s decoupled
`potableWaterConsumer`/`greyWaterProducer`, this regen flow is kept
mass-conservative — both connectors are always set to the same requested
amount, capped up front by real availability, not a compensation hack.

### Why `Water_Backup_Regen` needs a dummy pairing store

Per [the connector-pairing rule](../xml_configuration.md), **a producer
only pushes anything if it has a same-type consumer in the same
module** — normally satisfied by a real matched pair (`WaterRS`-style), or
by a dummy pairing store when the module only produces one type and
consumes another (`hygiene_grey_water`'s pattern). `Water_Backup_Regen`
produces `PotableWater` (to the backup) but consumes `GreyWater` (from the
real source) — different types, so its `potableWaterProducer` needs its
own same-type consumer to fire at all.

That's what `PotableWater_Backup_Regen_Input_Store` is for: a
near-infinite dummy `PotableWaterStore`, same pattern as
`GreyWater_Hygiene_Input_Store`, paired with a dummy `potableWaterConsumer`
on `Water_Backup_Regen` alongside the real `potableWaterProducer`. The
real, unpaired connector is the `greyWaterConsumer` — same shape as
`hygiene_grey_water`'s real `potableWaterConsumer`, just the resource
types swapped. `regen` climbs at a steady 20/tick once the backup has room
and `Grey_Water_Store` is healthy.

## Known limitation: still doesn't survive a *permanent* failure of the regeneration source itself

Verified directly: reproducing the exact scenario that motivated this
design (`--capacity-loss-store Grey_Water_Store SEVERE`, no duration) also
drives `Grey_Water_Store`'s own level to 0 — which is below
`REGEN_SOURCE_FLOOR`, so `Water_Backup_Regen` correctly refuses to draw from
it. **In that specific scenario, regeneration never kicks in at all**, and
the backup is back to being a finite, non-replenishing reserve — the dosing
change alone doesn't add total survival time against a drain that outlasts
it (see "Design v1" above: pacing doesn't change the total ticks a fixed
reserve can cover, only how that time is distributed).

This is not a gap in the implementation — it's the honest physical
consequence of sourcing regeneration from a real, shared resource instead of
an independent one. `power_backup`'s solar source works because energy
genuinely arrives free from the sun; there is no equivalent free source of
water. Decoupling the regen source from the rest of the mission's water
supply would mean generating water from nothing, which this project
deliberately avoids everywhere else (see the mass-conservation discussion
in [`hygiene_grey_water`](hygiene_grey_water.md) for the one place a
compensation hack was accepted, and why the tradeoff was different there).

So, concretely: this backup **does** meaningfully help against a leak, a
non-SEVERE capacity cut, or a *temporary* `Grey_Water_Store` failure (regen
resumes once it's repaired) — real, common scenarios. It still cannot save
the crew from a **permanent** `Grey_Water_Store` collapse, nor from a SEVERE
capacity-loss directly on `Potable_Water_Store` itself (capacity 0 —
nowhere for any transfer to go, same limitation as
[`power_backup`](power_backup.md)). Both remain genuine, documented single
points of failure in this architecture.

## Metrics (`columns()`)

| key | meaning |
|---|---|
| `main_lvl` | current level of `Potable_Water_Store` |
| `backup_lvl` | current level of `Backup_Potable_Water_Store` |
| `active` | backup transfer active this tick |
| `transferred` | total water transferred from backup to main store |
| `regen` | total water regenerated into the backup from `Grey_Water_Store` |

`backup_active` (the underlying attribute behind `active`) is also read
directly by [`crew_wellbeing`](crew_wellbeing.md), passed in at
construction — alongside [`power_backup`](power_backup.md)'s own
`backup_active`, it's one of the two signals `reserve_risk` falls back to
whenever there's no local food production to measure a margin against
(chiefly `--baseline`).
