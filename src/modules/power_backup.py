# src/modules/power_backup.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "Power_Backup_Transfer"

# Power backup: until now Nuclear_Source was the ONLY power source in the
# system, a genuine single point of failure (unlike water, WaterRS x8, or
# CO2, 4 independent sources into CO2_Store). A second Nuclear_Source
# pouring directly into General_Power_Store would protect against nothing:
# the existing power faults attack the STORE (leak_store/capacity_loss_store
# on General_Power_Store), not the producer, and a store doesn't care how
# many producers feed it.
#
# So the backup is a SEPARATE store (Backup_Power_Store), fed by an
# independent SOLAR source (Backup_Solar_Source, see the XML - real BioSim
# physics, varies with the environment's day/night cycle, not a disguised
# copy of the nuclear source), and this module transfers energy from there
# into General_Power_Store ONLY when it drops below a threshold - same
# emergency_mode pattern already used by co2_capturer/filter_compressor/
# bioink_blend.

# ACTUAL LIMITATION (see docs/modules/power_backup.md): this protects against
# a sustained LEAK on General_Power_Store (replenishes what drains tick by
# tick), but NOT against a CAPACITY LOSS on General_Power_Store - if that
# store's capacity drops to ~0, no transfer can fill it, the gap is in the
# destination store's capacity, not in power availability.

# Calibrated live (not an arbitrary number) after discovering that
# General_Power_Store is NEVER actually full: under normal operation, with
# NO fault active, it settles on its own around ~73000/100000 (Nuclear_Source
# covers real consumption with margin, but doesn't saturate the store) - far
# below the initial 100000. A SEVERE leak barely moves it (~57600-74400
# across different ticks, with real noise from other modules - e.g.
# FilterCompressor's random dust storms - run to run): the reactor
# replenishes faster than the leak drains, so a threshold above that range
# (e.g. the original 20000, well below everything observed) would never
# actually get crossed. The scenario that DOES genuinely sink the store is a
# non-severe capacity loss (--capacity-loss-store General_Power_Store
# LOW/MEDIUM): LOW leaves capacity=50000/level=45000, MEDIUM leaves
# capacity=25000/level=1000 (4% full) - a real fault where the backup can
# actually help (there's real headroom left to refill). 40000 sits below the
# normal floor (~73000) and below LOW (45000) - it doesn't trigger on normal
# fluctuation or a mild fault - but well above MEDIUM (1000), so it does
# trigger exactly where it's actually needed.
ACTIVATION_THRESHOLD = 40000.0
MAX_TRANSFER = 20000.0          # transfer cap per tick (= Backup_Power_Store's capacity)


class PowerBackup:
    """Controls Power_Backup_Transfer: watches General_Power_Store's level
    and, if it drops below activation_threshold, transfers energy from
    Backup_Power_Store (an independent solar source) to compensate - up to
    max_transfer/tick or whatever's available in the backup, whichever is
    smaller."""

    NAME = "power_backup"

    def __init__(self, activation_threshold=ACTIVATION_THRESHOLD, max_transfer=MAX_TRANSFER):
        self.activation_threshold = activation_threshold
        self.max_transfer = max_transfer

        self.backup_active = False
        self.total_energy_transferred = 0.0

        # CURRENT (not cumulative) levels of the two stores involved - so
        # the report's chart shows the real recycling/backup activity, same
        # reason as grey_lvl/potable_lvl in hygiene_grey_water.py.
        self.main_level = 0.0
        self.backup_level = 0.0

    def apply(self, sim_id, state):
        """Decides this tick's transfer from the two stores' current level
        and sends it to BioSim. Call BEFORE advance_tick. Returns the
        requested transfer."""
        self.main_level = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]
        self.backup_level = state["modules"]["Backup_Power_Store"]["properties"]["currentLevel"]

        self.backup_active = self.main_level < self.activation_threshold
        transfer = min(self.max_transfer, self.backup_level) if self.backup_active else 0.0

        set_flow(sim_id, MODULE, "consumers/Power", transfer)
        set_flow(sim_id, MODULE, "producers/Power", transfer)

        return transfer

    def record_result(self, state):
        """Updates production metrics from the state read AFTER
        advance_tick. Returns the energy actually transferred."""
        transferred = read_actual_flow(state, MODULE, "producers", "Power")
        self.total_energy_transferred += transferred
        return transferred

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "main_lvl": self.main_level,
            "backup_lvl": self.backup_level,
            "active": self.backup_active,
            "transferred": self.total_energy_transferred,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
