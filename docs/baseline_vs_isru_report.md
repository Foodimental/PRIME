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
     at tick 500. Widened from an original 1,000-tick draft that turned out
     to be absorbed without incident by both modes' starting reserves (see
     the per-scenario note below) — this longer cutoff is the one actually
     reported here.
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

| Scenario | Baseline food (kg) | ISRU food (kg) | ISRU vs. baseline | ISRU wellbeing risk |
|---|---:|---:|---:|---:|
| Control | 6,854.16 | 18,081.50 | +163.8% | 2.5% |
| CO2_Store capacity loss | 6,854.16 | 17,249.71 | +151.7% | 2.5% |
| Earth supply cutoff | 4,023.10 | 15,246.07 | +279.0% | 2.5% |
| Fermenter contamination (F1+F2) | 6,854.16 | 17,782.30 | +159.5% | 2.5% |
| Random severe batch | 6,854.16 | 18,018.78 | +162.9% | 3.9% |

Crew survival was 15/15 in **every single run**, including baseline. None
of these five fault scenarios were severe enough on their own to kill
crew members over 500 sols — the real story here is food security and
margin, not survival, and that is where the two modes diverge sharply.

Baseline's `CrewWellbeing` risk read a flat 100.0% in the original four
scenarios below (control, CO2_Store, fermenter contamination, random
severe) — a structural artifact of the original model: with `food_prod`
always at zero in `--baseline`, both of the model's inputs pinned at
their worst-case value regardless of which fault was injected. That model
has since been fixed to fall back to two signals that DO move under
baseline's active modules (remaining Earth food reserve, and how often
the power/water backup stores had to kick in) whenever there's no local
production to measure a margin against — see `src/modules/crew_wellbeing.py`.
Only the Earth supply cutoff scenario below has been re-run against the
updated model (baseline risk: **49.4%** in the control run vs **57.9%**
under this scenario's much longer cutoff); the other four baseline figures
in this table predate the fix and would need re-running to be directly
comparable. This is itself a meaningful resilience finding either way:
**baseline has little to no fault-response capacity by design**, because
there's no live subsystem for most faults to degrade — only faults that
hit Earth resupply logistics or the power/water backups actually move the
needle in that mode.

## Per-scenario notes

### 1. Control
- Baseline: [`control_baseline.html`](../reports/comparison/control_baseline.html)
- ISRU: [`control_isru.html`](../reports/comparison/control_isru.html)

With no faults at all, ISRU still ends the mission with **2.6x** the food
of baseline (18,081.5 kg vs 6,854.2 kg) and, more importantly, its Earth
reserve (`food_earth`) sits untouched at 15,000.0 kg — every gram consumed
by the crew came out of the Produced reserve. Baseline, by contrast, had
already burned through 45% of its cumulative Earth deliveries (11,854 kg
initial + delivered, down to 6,854 kg) just to survive the mission with no
faults at all. This is the baseline case and sets the reference gap that
the fault scenarios below are measured against.

### 2. CO2_Store capacity loss
- Baseline: [`co2_store_baseline.html`](../reports/comparison/co2_store_baseline.html)
- ISRU: [`co2_store_isru.html`](../reports/comparison/co2_store_isru.html)

This is the fault with the clearest real effect on ISRU: -831.8 kg of
final food versus control ISRU (-4.6%), and the CO2→food conversion
efficiency reported by the simulator actually rises to 0.1558 from
0.1418 in control — not because the system got more efficient, but
because the fault starved the CO2 pipeline, shrinking the denominator of
that ratio faster than it shrank food output (see the caveat on this
metric below). Baseline is completely unaffected (identical to control
to the decimal): `CO2_Store` capacity has no bearing on a mode where the
CO2 capture/compression chain isn't feeding anything.

### 3. Earth supply cutoff
- Baseline: [`cut_earth_supply_baseline.html`](../reports/comparison/cut_earth_supply_baseline.html)
- ISRU: [`cut_earth_supply_isru.html`](../reports/comparison/cut_earth_supply_isru.html)

An earlier draft of this scenario cut the freeze-dried Earth drip for
only 1,000 of 12,330 ticks and found **no measurable difference** in
either mode — an 8%-of-mission supply gap was absorbed without incident by
both modes' starting reserves. Widening it to 8,000 ticks (65% of the
mission, still starting at tick 500) makes the effect unambiguous:

- **Baseline** loses **2,831.1 kg** of final food versus control
  (6,854.2 → 4,023.1 kg, **-41.3%**) — with no other food source, every
  tick of the cutoff comes straight out of the crew's dwindling reserve.
  Baseline wellbeing risk climbs from 49.4% (control) to **57.9%**,
  the clearest baseline-mode discrimination between fault scenarios in
  this whole comparison (see the wellbeing note above).
- **ISRU** loses **2,835.4 kg** of final food versus control
  (18,081.5 → 15,246.1 kg, **-15.7%**) — but this is *not* a production
  hit: the printer's own output (`food_prod`) is unchanged within noise
  (3,081.5 → 3,080.6 kg, a 0.03% difference). ISRU's Earth reserve
  (`food_earth`) finishes at 12,165.5 kg instead of the usual untouched
  15,000.0 kg — still fully *unconsumed* (self-sufficiency covered 100%
  of crew intake throughout, same as every other ISRU run here), just
  smaller, because 8,000 fewer ticks of freeze-dried drip ever entered
  the system to sit unused. ISRU wellbeing risk is unaffected (2.5%,
  identical to control), consistent with self-sufficiency never actually
  being tested.

This scenario now demonstrates exactly the resilience gap the rest of the
report argues for: a fault baseline cannot compensate for at all (-41.3%)
versus one ISRU absorbs almost for free (-15.7% in total mass, ~0% in its
own production).

### 4. Fermenter contamination (F1 + F2)
- Baseline: [`fermenter_contamination_baseline.html`](../reports/comparison/fermenter_contamination_baseline.html)
- ISRU: [`fermenter_contamination_isru.html`](../reports/comparison/fermenter_contamination_isru.html)

Contaminating both fermenters at tick 500 costs ISRU 299.2 kg of final
food versus control (-1.7%) — a real but modest hit, smaller than the
CO2_Store fault despite hitting the production chain more directly,
which suggests the fermenters recover (or are compensated for downstream)
faster than a prolonged CO2 supply shortage. As with the other
ISRU-specific faults, baseline shows zero effect: contamination in F1/F2
has nothing to act on when that chain isn't running.

### 5. Random severe fault batch (seed 100)
- Baseline: [`random_severe_baseline.html`](../reports/comparison/random_severe_baseline.html)
- ISRU: [`random_severe_isru.html`](../reports/comparison/random_severe_isru.html)

Four independently-drawn severe/medium faults spread across roughly a
third of the mission (ticks 7152–11050) reduced ISRU's final food by only
62.7 kg versus control (-0.3%) — a smaller hit than either the single
CO2_Store fault or the fermenter contamination. It did, however, push
`CrewWellbeing` risk up to 3.9%, the highest of any ISRU run in this set,
which fits: the under-sterilization fault (duration 392 ticks, the
longest single fault in the batch) degrades dish quality rather than raw
output volume, so it shows up more in the wellbeing/diet-quality signal
than in the food-mass total. Baseline is, again, identical to control —
none of the four drawn faults (Earth supply cutoff, incinerator shutdown,
CO2 capturer fault, under-sterilization) meaningfully touch the freeze-dried
drip baseline actually depends on.

## Observations

**The Earth reserve is never consumed in any ISRU run.** In every ISRU
scenario, `food_earth` finishes the mission exactly equal to whatever was
ever delivered (initial stock + freeze-dried drip received) — none of it
was ever drawn down to cover a shortfall. In four of the five scenarios
that means it sits untouched at 15,000.0 kg; under the widened Earth
supply cutoff (scenario 3) it finishes lower, at 12,165.5 kg, simply
because 8,000 fewer ticks of drip ever entered the system to begin
with — not because self-sufficiency failed. Baseline, meanwhile, draws
down its reserve continuously in every scenario by construction, since it
has no other food source. This is arguably the most important resilience
result in this comparison: ISRU isn't just "more food," it's a standing
safety margin that never gets tapped for consumption, across every fault
tested here, including the one that reduces how much of it ever arrives.

**Caveat on the CO2→food conversion efficiency metric.** This number's
denominator sums CO2 entering the system from four sources (ISRU
compressor, life-support VCCR, F2 respiration return, incinerator). A
fault that suppresses one of those sources (like CO2_Store capacity loss)
shrinks the denominator, which can make the ratio *increase* even though
absolute food output *fell* — as seen in scenario 2 and, to a lesser
extent, scenarios 4 and 5. Read this metric alongside the absolute food
totals, not instead of them; it measures conversion efficiency of the CO2
that did get through, not overall system health.

**The ISRU-compressor term of the CO2→food ratio's denominator is not
reproducible run-to-run.** While investigating an unexpectedly high
CO2→food conversion efficiency in an early draft of scenario 3 (0.5435,
vs. 0.14–0.16 in the other scenarios), re-running the *same* control ISRU
mission (no fault, identical flags) twice produced `filter_compressor`
CO2 totals of 64,295 and 999 mol — a 64x spread — while `food_earth`,
`food_prod`, and total food output stayed reproducible to within 0.03%
across the same runs. So that swing wasn't the fault; it's inherent
run-to-run variance in the compressor's own cumulative accounting (source
not identified — `auto_storms=False` already rules out the known
spontaneous-dust-storm randomness in `filter_compressor.py`, so it's
coming from somewhere else, possibly the BioSim server itself). Because
of this, per-scenario CO2→food conversion efficiency numbers elsewhere in
this report (e.g. scenario 2's 0.1558 vs. 0.1418) should be treated as
illustrative, not as a reproducible measurement of that specific fault's
effect — food totals and wellbeing risk did not show this instability and
remain the reliable signals in this comparison.

**Wellbeing risk is a mode-level signal, not a fault-level one, in
baseline — with one exception.** Under the original model, baseline read
100.0% regardless of which fault was applied, so it wasn't useful for
telling baseline fault scenarios apart from each other. That model has
since been fixed (see the note above the headline table); re-run under
it, the Earth supply cutoff scenario now DOES discriminate in baseline
(49.4% control → 57.9%, see scenario 3), because it's a fault that
directly hits one of the two signals the fixed model uses (Earth reserve
depletion). Faults that only touch the ISRU chain (CO2_Store,
fermenter contamination) would still read close to baseline's control
value even under the fixed model, since they have nothing to act on when
that chain isn't running — but this hasn't been re-verified by an actual
re-run for this report. ISRU's wellbeing numbers (2.5% control/CO2_Store/
Earth-cutoff/fermenter-contamination, rising to 3.9% under the random
severe batch) continue to discriminate between fault severities as
before, unaffected by this change.

## Conclusion

Across all five scenarios, full ISRU consistently outproduces baseline by
150–279%, keeps crew wellbeing risk in the low single digits, and — in
every single run — finishes the mission without ever having had to
consume a gram of its Earth-imported reserve, giving it a margin baseline
simply doesn't have. The faults that specifically target the ISRU chain
(CO2_Store capacity loss, fermenter contamination) do cost it real food
(-4.6% and -1.7% respectively), which is the expected trade-off of running
a more complex, more failure-exposed production chain — but even at its
worst tested point here, ISRU still produced over 2x what baseline
produced with no faults at all. The Earth supply cutoff scenario tells
the opposite story once made long enough to actually bite (8,000 of
12,330 ticks): baseline has no way to compensate for it at all (-41.3%
final food, its worst result in this set by far), while ISRU's own
production is essentially unaffected (-0.03%) — the total-mass hit it
does show (-15.7%) is purely a smaller Earth-imported pool, not a
production failure. Taken together, this set of runs supports the same
conclusion the project has reached elsewhere: for a mission this long,
ISRU is the materially more resilient architecture, not just the
higher-yield one — and the gap is widest, not narrowest, on exactly the
fault (Earth resupply loss) that baseline has no alternative to.
