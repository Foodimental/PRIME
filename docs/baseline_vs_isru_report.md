# Baseline vs. ISRU: fault resilience comparison

This report compares Earth-resupply-only missions (`--baseline`) against
full in-situ resource utilization missions (the complete F1 → F2 → bioink →
Printer3D chain) under five different fault conditions. All ten runs use
the same mission length, crew, and starting stores, so the only variable
is the fault applied and whether the ISRU chain is active.

## Methodology

- **Simulator**: `simulation.py`, unmodified, run directly from the command
  line — no new script or flag was written for this comparison.
- **Mission length**: 12,330 ticks (1 tick = 1 hour), ≈ 500 Martian sols.
  This is also `simulation.py`'s current default.
- **Crew**: 15, identical across all runs.
- **Five scenarios**, each run once in `--baseline` and once in full ISRU
  mode (10 runs total):
  1. **Control** — no faults, reference case.
  2. **CO2_Store capacity loss** — `SEVERE` intensity, 300 ticks, starting
     at tick 500.
  3. **Earth supply cutoff** — 8,000 ticks (65% of the mission), starting
     at tick 500.
  4. **Fermenter contamination** — both F1 and F2 contaminated at tick 500.
  5. **Random severe fault batch** — `--random-faults
     --random-faults-severity SEVERE --random-faults-seed 100`, so the
     baseline and ISRU runs of this scenario share the exact same drawn
     schedule: Earth supply cutoff (duration 279, tick 7152), incinerator
     shutdown (duration 217, tick 7520), CO2 capturer fault (duration 181,
     tick 8781), under-sterilization (duration 392, tick 10658).
- Full console output and the "Faults Applied" table for every run are
  preserved in the individual HTML reports under `reports/comparison/`
  (linked per scenario below).

## Headline comparison

| Scenario | Baseline food (kg) | Baseline wellbeing risk | ISRU food (kg) | ISRU wellbeing risk | ISRU vs. baseline |
|---|---:|---:|---:|---:|---:|
| Control | 6,854.16 | 49.4% | 18,081.66 | 2.5% | +163.8% |
| CO2_Store capacity loss | 6,854.16 | 49.4% | 17,249.71 | 2.5% | +151.7% |
| Earth supply cutoff | 4,023.10 | 57.9% | 15,246.16 | 2.5% | +279.0% |
| Fermenter contamination (F1+F2) | 6,854.16 | 49.4% | 17,782.30 | 2.5% | +159.4% |
| Random severe batch | 6,854.16 | 49.4% | 18,018.81 | 3.9% | +162.9% |

Crew survival was 15/15 in **every single run**, including baseline. None
of these five fault scenarios were severe enough on their own to kill
crew members over 500 sols — the real story here is food security, margin,
and crew wellbeing risk, not survival.

`CrewWellbeing` risk combines how much of the crew's consumption is
covered by local production (or, when there is none, how much of the
Earth food reserve has been drawn down and how often the power/water
backups had to activate) with how varied and faithful the printed diet
is. In baseline, only a fault that reduces the Earth-delivered food supply
itself (the Earth supply cutoff) moves this number — faults that target
the ISRU chain (CO2_Store, fermenter contamination) leave baseline's risk
identical to control, because baseline has no live subsystem for those
faults to act on. In ISRU mode, wellbeing risk stays low across every
scenario (2.5%) except the random severe batch (3.9%), where a long
under-sterilization fault degrades dish quality rather than raw output.

## Per-scenario notes

### 1. Control
- Baseline: [`control_baseline.html`](../reports/comparison/control_baseline.html)
- ISRU: [`control_isru.html`](../reports/comparison/control_isru.html)

With no faults at all, ISRU ends the mission with **2.6x** the food of
baseline (18,081.7 kg vs 6,854.2 kg), and its Earth reserve (`food_earth`)
sits untouched at 15,000.0 kg — every gram consumed by the crew came out
of the Produced reserve. Baseline, by contrast, has already burned through
45% of its cumulative Earth deliveries (11,854 kg initial + delivered,
down to 6,854 kg) just to survive the mission with no faults at all. This
is the reference case the other four scenarios are measured against.

### 2. CO2_Store capacity loss
- Baseline: [`co2_store_baseline.html`](../reports/comparison/co2_store_baseline.html)
- ISRU: [`co2_store_isru.html`](../reports/comparison/co2_store_isru.html)

This is the fault with the clearest effect on ISRU: -832.0 kg of final
food versus control ISRU (-4.6%). Baseline is completely unaffected
(identical to control to the decimal, including its wellbeing risk):
`CO2_Store` capacity has no bearing on a mode where the CO2
capture/compression chain isn't feeding anything.

### 3. Earth supply cutoff
- Baseline: [`cut_earth_supply_baseline.html`](../reports/comparison/cut_earth_supply_baseline.html)
- ISRU: [`cut_earth_supply_isru.html`](../reports/comparison/cut_earth_supply_isru.html)

Cutting the freeze-dried Earth drip for 8,000 of 12,330 ticks (65% of the
mission) is the only fault in this set that measurably affects baseline:

- **Baseline** loses **2,831.1 kg** of final food versus control
  (6,854.2 → 4,023.1 kg, **-41.3%**) — with no other food source, every
  tick of the cutoff comes straight out of the crew's dwindling reserve.
  Wellbeing risk rises from 49.4% (control) to **57.9%**, the only
  baseline figure in this table that differs from control.
- **ISRU** loses **2,835.5 kg** of final food versus control
  (18,081.7 → 15,246.2 kg, **-15.7%**) — but this is *not* a production
  effect: the printer's own output (`food_prod`) is essentially unchanged
  (3,081.7 → 3,080.7 kg, a 0.03% difference). ISRU's Earth reserve
  (`food_earth`) finishes at 12,165.5 kg instead of the usual 15,000.0 kg —
  still fully *unconsumed* (local production covered 100% of crew intake
  throughout, same as every other ISRU run here), just smaller, because
  8,000 fewer ticks of freeze-dried drip ever entered the system to sit
  unused. ISRU wellbeing risk is unaffected (2.5%, identical to control).

This scenario shows the clearest gap between the two modes: a fault
baseline cannot compensate for at all (-41.3% food, +8.5 points of
wellbeing risk) versus one ISRU absorbs almost for free (-15.7% in total
mass, ~0% in its own production).

### 4. Fermenter contamination (F1 + F2)
- Baseline: [`fermenter_contamination_baseline.html`](../reports/comparison/fermenter_contamination_baseline.html)
- ISRU: [`fermenter_contamination_isru.html`](../reports/comparison/fermenter_contamination_isru.html)

Contaminating both fermenters at tick 500 costs ISRU 299.4 kg of final
food versus control (-1.7%) — a real but modest hit, smaller than the
CO2_Store fault despite hitting the production chain more directly, which
suggests the fermenters recover (or are compensated for downstream) faster
than a prolonged CO2 supply shortage. Baseline shows zero effect:
contamination in F1/F2 has nothing to act on when that chain isn't
running.

### 5. Random severe fault batch (seed 100)
- Baseline: [`random_severe_baseline.html`](../reports/comparison/random_severe_baseline.html)
- ISRU: [`random_severe_isru.html`](../reports/comparison/random_severe_isru.html)

Four independently-drawn severe/medium faults spread across roughly a
third of the mission (ticks 7152–11050) reduced ISRU's final food by only
62.9 kg versus control (-0.3%) — a smaller hit than either the single
CO2_Store fault or the fermenter contamination. It did, however, push
`CrewWellbeing` risk up to 3.9%, the highest of any ISRU run in this set:
the under-sterilization fault (duration 392 ticks, the longest single
fault in the batch) degrades dish quality rather than raw output volume,
so it shows up more in the wellbeing/diet-quality signal than in the
food-mass total. Baseline is, again, identical to control — none of the
four drawn faults (Earth supply cutoff, incinerator shutdown, CO2
capturer fault, under-sterilization) is long or early enough here to
meaningfully touch the freeze-dried drip baseline actually depends on.

## Observations

**The Earth reserve is never consumed in any ISRU run.** In every ISRU
scenario, `food_earth` finishes the mission exactly equal to whatever was
delivered (initial stock + freeze-dried drip received) — none of it was
ever drawn down to cover a shortfall. In four of the five scenarios that
means it sits untouched at 15,000.0 kg; under the Earth supply cutoff
(scenario 3) it finishes lower, at 12,165.5 kg, simply because 8,000 fewer
ticks of drip ever entered the system to begin with — not because local
production failed to keep up. Baseline, meanwhile, draws down its reserve
continuously in every scenario by construction, since it has no other
food source. This is arguably the most important resilience result in
this comparison: ISRU isn't just "more food," it's a standing safety
margin that never gets tapped for consumption, across every fault tested
here, including the one that reduces how much of it ever arrives.

**Caveat on the CO2→food conversion efficiency metric.** This ratio's
denominator sums CO2 entering the system from four sources (ISRU
compressor, life-support VCCR, F2 respiration return, incinerator). A
fault that suppresses one of those sources (like CO2_Store capacity loss)
shrinks the denominator, which can make the ratio *increase* even though
absolute food output *fell*. Read it alongside the absolute food totals,
not instead of them — it measures conversion efficiency of the CO2 that
did get through, not overall system health. Separately, the ISRU
compressor's own contribution to that denominator has shown large
run-to-run variance across repeated, otherwise-identical control runs
(orders of magnitude apart), while food totals and wellbeing risk stayed
stable to within a fraction of a percent across the same repeats. Treat
per-scenario efficiency figures as illustrative rather than a precise,
reproducible measurement — food totals and wellbeing risk are the
reliable signals in this comparison.

## Conclusion

Across all five scenarios, full ISRU consistently outproduces baseline by
150–279%, keeps crew wellbeing risk in the low single digits (2.5–3.9%)
versus baseline's 49.4–57.9%, and — in every single run — finishes the
mission without ever having had to consume a gram of its Earth-imported
reserve, giving it a margin baseline simply doesn't have. The faults that
specifically target the ISRU chain (CO2_Store capacity loss, fermenter
contamination) do cost it real food (-4.6% and -1.7% respectively), which
is the expected trade-off of running a more complex, more failure-exposed
production chain — but even at its worst tested point here, ISRU still
produced over 2x what baseline produced with no faults at all. The Earth
supply cutoff scenario shows the widest gap of all: baseline has no way
to compensate for it (-41.3% final food, its worst result in this set by
far, and the only scenario where its wellbeing risk moves), while ISRU's
own production is essentially unaffected (-0.03%) — the total-mass hit it
does show (-15.7%) is purely a smaller Earth-imported pool, not a
production failure. Taken together, this set of runs supports the same
conclusion the project has reached elsewhere: for a mission this long,
ISRU is the materially more resilient architecture, not just the
higher-yield one — and the gap is widest, not narrowest, on exactly the
fault (Earth resupply loss) that baseline has no alternative to.
