# src/modules/potable_water_backup.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "Water_Backup_Transfer"
REGEN_MODULE = "Water_Backup_Regen"

# Potable water backup: same separate-store + transfer-below-threshold
# pattern as power_backup.py. Two real differences from that original
# version (see docs/modules/potable_water_backup.md for the full why,
# discovered live testing a permanent SEVERE capacity-loss on
# Grey_Water_Store that killed the crew at tick ~9970):
#
# 1. METERED, not dumped all at once. The first version transferred
#    min(max_transfer, backup_level) with max_transfer = the backup's
#    entire capacity (15000) - the first time the main level crossed the
#    threshold, it spent the whole reserve in a single tick. Against a
#    sustained drain over several thousand ticks that doesn't change the
#    total ticks of margin the reserve buys (15000 units buy 15000/drain
#    ticks, however it's split up), but it DOES waste the reserve on the
#    first emergency if that one self-corrects, leaving nothing for a
#    second. TRANSFER_RATE is now a modest per-tick cap (60, the same
#    order as the crew's maximum direct consumption), not the entire
#    capacity.
#
# 2. REGENERATION from Grey_Water_Store (same chemistry as the WRS, grey
#    water -> potable water, on a dedicated line - Water_Backup_Regen in
#    the XML), instead of staying empty forever once used. It stops if
#    Grey_Water_Store itself falls below REGEN_SOURCE_FLOOR - there's no
#    point draining a store that's already in crisis further just to top
#    off this backup.
#
# Real LIMITATION that neither metering nor regeneration fixes: if
# Grey_Water_Store fails PERMANENTLY (the source this backup regenerates
# from), regeneration also stops, and this goes back to being a finite,
# never-replenished reserve - exactly the scenario that motivated this
# module. There's no honest way to avoid that without a regeneration
# source decoupled from all the mission's water, which would stop being
# physically real (water "from nowhere", unlike power_backup's solar
# power, which really is an independent real source). Documented, not
# fixed - see docs/modules/potable_water_backup.md.
ACTIVATION_THRESHOLD = 30000.0   # Potable_Water_Store level below which the transfer activates
TRANSFER_RATE = 60.0             # transfer cap PER TICK (metered, not the backup's whole capacity)
REGEN_RATE = 20.0                # regeneration cap PER TICK, from Grey_Water_Store
REGEN_SOURCE_FLOOR = 20000.0     # don't regenerate if Grey_Water_Store itself is below this

MAIN_STORE = "Potable_Water_Store"
BACKUP_STORE = "Backup_Potable_Water_Store"
REGEN_SOURCE_STORE = "Grey_Water_Store"


class PotableWaterBackup:
    """Controls Water_Backup_Transfer and Water_Backup_Regen: watches
    Potable_Water_Store's level and, if it drops below
    activation_threshold, meters out a transfer from
    Backup_Potable_Water_Store (up to transfer_rate/tick); separately,
    regenerates that backup at a small rate from Grey_Water_Store whenever
    there's room and the latter has plenty of margin to spare."""

    NAME = "potable_water_backup"

    def __init__(self, activation_threshold=ACTIVATION_THRESHOLD, transfer_rate=TRANSFER_RATE,
                 regen_rate=REGEN_RATE, regen_source_floor=REGEN_SOURCE_FLOOR):
        self.activation_threshold = activation_threshold
        self.transfer_rate = transfer_rate
        self.regen_rate = regen_rate
        self.regen_source_floor = regen_source_floor

        self.backup_active = False
        self.total_water_transferred = 0.0
        self.total_water_regenerated = 0.0

        # CURRENT levels (not accumulated) - same reason as in
        # power_backup.py/hygiene_grey_water.py.
        self.main_level = 0.0
        self.backup_level = 0.0
        self.backup_capacity = 0.0

    def apply(self, sim_id, state):
        """Decides this tick's transfer and regeneration from the current
        level of the stores involved, sends them to BioSim. Call BEFORE
        advance_tick. Returns the requested transfer."""
        m = state["modules"]
        self.main_level = m[MAIN_STORE]["properties"]["currentLevel"]
        self.backup_level = m[BACKUP_STORE]["properties"]["currentLevel"]
        self.backup_capacity = m[BACKUP_STORE]["properties"]["currentCapacity"]
        regen_source_level = m[REGEN_SOURCE_STORE]["properties"]["currentLevel"]

        self.backup_active = self.main_level < self.activation_threshold
        transfer = min(self.transfer_rate, self.backup_level) if self.backup_active else 0.0
        set_flow(sim_id, MODULE, "consumers/PotableWater", transfer)
        set_flow(sim_id, MODULE, "producers/PotableWater", transfer)

        room = max(0.0, self.backup_capacity - self.backup_level)
        available_to_draw = max(0.0, regen_source_level - self.regen_source_floor)
        regen = min(self.regen_rate, room, available_to_draw)
        set_flow(sim_id, REGEN_MODULE, "consumers/GreyWater", regen)
        # consumers/PotableWater is a dummy (see PotableWater_Backup_Regen_Input_Store
        # in the XML) - ResourceMover only lets producers/PotableWater flow if
        # it has a consumer of the SAME type on the same module (verified
        # live: without this pair, the producer's actualFlowRate stayed at 0
        # despite correctly requesting the flow). The greyWaterConsumer above
        # is the real one, unpaired, controlled separately - same pattern as
        # hygiene_grey_water.py.
        set_flow(sim_id, REGEN_MODULE, "consumers/PotableWater", regen)
        set_flow(sim_id, REGEN_MODULE, "producers/PotableWater", regen)

        return transfer

    def record_result(self, state):
        """Updates production metrics from the state read AFTER
        advance_tick. Returns the water actually transferred to the main
        store."""
        transferred = read_actual_flow(state, MODULE, "producers", "PotableWater")
        regenerated = read_actual_flow(state, REGEN_MODULE, "producers", "PotableWater")
        self.total_water_transferred += transferred
        self.total_water_regenerated += regenerated
        return transferred

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side."""
        return {
            "main_lvl": self.main_level,
            "backup_lvl": self.backup_level,
            "active": self.backup_active,
            "transferred": self.total_water_transferred,
            "regen": self.total_water_regenerated,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
