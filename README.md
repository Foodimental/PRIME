# Mars to Table

A Python driver for [BioSim](https://github.com/scottbell/biosim/tree/main) — NASA
Ames' Java life-support simulation engine — that models an **in-situ food
production chain** for a 15-person Mars habitat: Martian atmosphere → CO2
capture → two bacterial/fungal fermenters → bioink (bio-ink) processing →
a 3D food printer → real meals. It can also inject a batch of random faults
into a mission (`--random-faults`) to compare this ISRU (In-Situ Resource
Utilization) system against a `--baseline` mission that relies only on a
pre-positioned, non-renewable food reserve shipped from Earth.

BioSim itself is not part of this repository — it runs as a separate Java
REST server (see [Requirements](#requirements)). This repository only
contains the Python side: the control logic for every custom module, the
fault-injection catalog, and the reporting/analysis layer.

## What this actually simulates

```
Mars atmosphere ──▶ CO2 capture ──▶ filter/compress ──▶ CO2_Store
                                                             │
                                                             ▼
                                          F1 (Cupriavidus necator) ──▶ Biomass, PHB, acetate
                                                             │
                                                             ▼
                                          F2 (Fusarium venenatum) ──▶ mycoprotein
                                                             │
                                                             ▼
                                    bioink processing (centrifuge + blend with Earth stock)
                                                             │
                                                             ▼
                                             3D food printer ──▶ Food_Store ──▶ crew
```

*Cupriavidus necator* ("F1") is a hydrogen-oxidizing bacterium that fixes
CO2 into biomass and PHB (a bioplastic used downstream as a binder).
*Fusarium venenatum* ("F2") is the fungus behind Quorn-style mycoprotein; it
consumes F1's output as its main carbon source. The two are concentrated,
blended with an imported Earth supplement, and printed into actual dishes
(70 real named meals — crepes, red-curry chicken, cheese burger, tuna
makis... — derived from a real-world "14 Sol Meal Plan" reference document)
by a simulated 3D food printer that models nozzle wear, print fidelity, and
a rotating 14-sol menu.

Every stage is a **stateful Python controller** (`src/modules/`) that reads
BioSim's state each tick, decides flow rates, and pushes them back via
BioSim's REST API — BioSim itself only executes the physics of whatever
flow rates it's told, tick by tick.

Full breakdown of every module's biology/physics and design rationale:
**[`docs/modules/`](docs/modules/)**. Full breakdown of the BioSim XML
configuration this runs against: **[`docs/xml_configuration.md`](docs/xml_configuration.md)**.

## What it's for

**`simulation.py`** — run one mission (or a single module in isolation)
from the CLI, optionally injecting one or more faults at chosen ticks (by
hand, or a random batch via `--random-faults`), and get a detailed HTML
report at the end, including exactly which faults were applied.

## Baseline vs. ISRU: fault resilience comparison

[`docs/baseline_vs_isru_report.md`](docs/baseline_vs_isru_report.md) runs
five fault scenarios (control, CO2_Store capacity loss, Earth supply
cutoff, fermenter contamination, a random severe batch) once with
`--baseline` and once with the full ISRU chain, everything else held
identical, and compares final food, `CrewWellbeing` risk, and how much of
the Earth-imported reserve each mode actually had to spend.

Headline result: full ISRU produced **150–279%** more food than baseline
across every scenario tested, and — because local production covered
consumption throughout — **never consumed a single gram** of its
Earth-imported reserve, even under fault. Baseline, with no other food
source, draws down its reserve continuously by construction and has
essentially no fault-response capacity outside faults that hit Earth
resupply logistics or the power/water backups directly. See the report
for full methodology, per-scenario numbers, and known caveats on specific
metrics (denominator sensitivity on the CO2→food ratio, run-to-run
variance in one compressor metric).

## Repository structure

```
mars-to-table-2/
├── simulation.py              # CLI driver: one mission (or one module), optional fault injection
├── requirements.txt
├── configuration/
│   └── prime_simulation.biosim  # BioSim init XML — see docs/xml_configuration.md
├── docs/
│   ├── xml_configuration.md   # how the BioSim XML is structured, and why
│   ├── baseline_vs_isru_report.md  # --baseline vs. full ISRU under 5 fault scenarios
│   └── modules/                # one doc per Python control module
│       ├── co2_capturer.md
│       ├── filter_compressor.md
│       ├── cupriavidus_fermenter.md   # F1
│       ├── fusarium_fermenter.md      # F2
│       ├── bioink_processing.md      # bioink stage 1/2
│       ├── bioink_blend.md         # bioink stage 2/2
│       ├── printer_3d.md            # the printer
│       ├── hygiene_grey_water.md
│       ├── crew_wellbeing.md
│       ├── power_backup.md            # solar backup power
│       ├── potable_water_backup.md    # emergency potable water reserve
│       └── malfunctions.md            # the shared fault catalog
├── src/
│   ├── biosim_client.py       # thin REST wrapper around the BioSim server (the only network boundary)
│   ├── reporting.py           # shared per-tick metrics, self-sufficiency stats, console tables
│   ├── html_report.py         # single-mission HTML report (charts + tables)
│   └── modules/                # one class per control module — see docs/modules/
└── tests/                      # pytest; unit tests are mocked, a few integration tests need a live server
```

## Requirements

- Python 3, plus `pip install -r requirements.txt` (`requests`,
  `matplotlib`, `pytest`).
- A running BioSim server, reachable at `http://localhost:8009` — this
  lives in a separate repository/container (`docker compose up` there).
  Without it, `simulation.py` cannot run, but the unit test suite still
  works (see [Testing](#testing)).

## Usage

### One mission, full report

```bash
python3 simulation.py
```

Runs 12330 ticks (1 tick = 1 hour, ~500 Martian sols) of the full ISRU
system by default, prints a console mission summary, and writes
`reports/mission_report.html` (the
folder is created automatically if it doesn't exist). Both the console
summary and the report include three ISRU "success" ratios (`0` in
`--baseline`, since none of these modules ever tick there — shown as `n/a`,
not a misleading `0`), derived in
[`src/reporting.py`'s `success_metrics()`](src/reporting.py):

| Metric | Formula | What it says |
|---|---|---|
| CO2→food conversion efficiency | bioink produced / total CO2 entering `CO2_Store` (all 4 sources: life-support VCCR + ISRU compressor + F2 respiration + incinerator) | overall CO2-to-food efficiency of the whole chain |
| Energy autonomy | Martian CO2 processed by F1 (direct + H2 tap) / total fermentation energy (F1+F2, incl. climate + H2 tap) | how much CO2 gets fixed per watt spent fermenting |
| CO2 cycle closure | CO2 F2 returns (respiration) / CO2 F1 consumes | how much of F1↔F2's CO2 loop closes — F2's real respiration output is throttled on its way into `CO2_Store` (see [`docs/modules/fusarium_fermenter.md`](docs/modules/fusarium_fermenter.md)), so this now typically lands near or below 100% rather than well above it |

`CO2→food conversion efficiency`'s denominator deliberately sums all 4 sources, not just the ISRU path
(`co2_capturer`/`filter_compressor`) — an earlier version used only that one, and it produced a misleading
ratio: the life-support VCCR alone already covers F1's tiny CO2 demand, so suppressing only the ISRU path with
`--co2-fault` doesn't change food production at all, but it does shrink that one denominator — the ratio could
swing ~60× between two runs with identical food output, just from how long the fault lasted. See
[`docs/modules/malfunctions.md`](docs/modules/malfunctions.md) for the 4 CO2 sources.

Even summing all 4 sources, a fault that suppresses just one of them can still make the ratio *rise* while
absolute food output *falls*, if the denominator shrinks faster than the numerator. `success_metrics()` also
computes this same ratio over just the last `SELF_SUFFICIENCY_WINDOW` ticks and flags
`co2_efficiency_diverging` when the recent ratio is higher than the whole-mission ratio while the recent bioink
production rate is lower than the whole-mission rate — `simulation.py` and the HTML report print a warning when
that happens, instead of relying on someone noticing it across scenario tables (see
[`docs/baseline_vs_isru_report.md`](docs/baseline_vs_isru_report.md) for a worked example).

Common flags:

```bash
# a longer mission, print progress every 500 ticks
python3 simulation.py --ticks 12000 --print-every 500

# baseline comparison: disable the ISRU chain, keep only the Earth reserve
python3 simulation.py --ticks 12000 --baseline --report reports/baseline_report.html

# inspect one or more modules' own detailed columns instead of the mission summary
python3 simulation.py --modules co2_capturer,filter_compressor --ticks 200
```

### Injecting a fault

Every fault follows the same three-flag pattern: `--<fault>` to enable it,
`--<fault>-tick` for when it fires, `--<fault>-duration`/`-intensity` for
how it behaves while active. Example — a dust storm on the CO2
filter/compressor:

```bash
python3 simulation.py --ticks 500 \
  --dust-storm --storm-tick 30 --storm-duration 100
```

A forced capacity loss on `CO2_Store` (the reliable way to starve F1 of
CO2 — see [`docs/modules/malfunctions.md`](docs/modules/malfunctions.md)
for why the other CO2 faults alone rarely do anything observable):

```bash
python3 simulation.py --ticks 500 \
  --capacity-loss-store CO2_Store --capacity-loss-intensity SEVERE \
  --capacity-loss-tick 30 --capacity-loss-duration 25
```

Culture contamination on a fermenter, and a printer nozzle jam:

```bash
python3 simulation.py --ticks 500 --contaminate f1,f2 --contaminate-tick 30
python3 simulation.py --ticks 500 --nozzle-jam --nozzle-jam-tick 30
```

Run `python3 simulation.py --help` for the full, grouped list — every fault
group's help text explains what the fault actually does and any gotchas
(e.g. which faults need to be combined to be observable at all). See
[`docs/modules/malfunctions.md`](docs/modules/malfunctions.md) for the
underlying mechanics.

### Random fault batches

Instead of picking faults by hand, `--random-faults` draws a batch of 3–6
distinct fault types (weighted so the one fault that actually affects
`--baseline`'s food supply, `earth_supply_cutoff`, shows up often enough to
matter) and applies them over the course of the mission:

```bash
python3 simulation.py --ticks 12000 --random-faults --random-faults-seed 0 \
  --random-faults-severity SEVERE
```

`--random-faults-severity` (`LOW`/`MEDIUM`/`SEVERE`) scales both the
duration and the intensity of the drawn faults together. Works the same in
`--baseline`. The HTML report always includes a "Faults Applied" table
listing exactly what was triggered, when, and for how long — whether it
came from `--random-faults` or a manual flag.

## Testing

```bash
pytest
```

Most tests are unit tests against mocked BioSim responses and need no
server. A handful of integration tests exercise real server round-trips and
auto-`skip` if `localhost:8009` isn't reachable (see
[`tests/conftest.py`](tests/conftest.py)) — run BioSim first to include
them.

## Reproducibility note

`--random-faults-seed` uses a seeded `random.Random(seed)` for its fault
schedules. One thing to be aware of if you touch `src/modules/filter_compressor.py`:
`FilterCompressor` can also roll spontaneous dust storms on its own via
Python's **global, unseeded** `random` module (`auto_storms=True`, the
class default). `simulation.py` explicitly disables this (`auto_storms=False`)
so runs are reproducible and every dust storm comes only from an explicit
`--dust-storm`/scripted fault — confirmed live after finding two
`simulation.py` runs with identical flags disagree by a few kg of final
food (17448 vs 17450) purely from this uncontrolled randomness, before the
fix. Note this only covers `--dust-storm`/`--random-faults`: the rest of
`simulation.py`'s own execution (BioSim's physics) isn't seeded, so this
doesn't give full determinism end-to-end.

## Note on the use of Generative AI

During the development of this project, generative AI tools were used as assistants in programming, debugging, and documentation tasks. Their use was limited to technical implementation support; system design, architectural decisions, and validation of results remained the exclusive responsibility of the team. All AI-assisted code was reviewed, adapted, and experimentally verified before integration into the project.
