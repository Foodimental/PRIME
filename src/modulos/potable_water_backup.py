# src/modulos/potable_water_backup.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "Water_Backup_Transfer"
REGEN_MODULE = "Water_Backup_Regen"

# Backup de agua potable: mismo patron store-separado + transferencia-bajo-
# umbral que power_backup.py. Dos diferencias reales frente a esa version
# original (ver docs/modules/potable_water_backup.md para el porque
# completo, descubierto en vivo probando un capacity-loss SEVERE permanente
# sobre Grey_Water_Store que mataba a la tripulacion en el tick ~9970):
#
# 1. DOSIFICADO, no volcado de golpe. La primera version transfería
#    min(max_transfer, backup_level) con max_transfer = toda la capacidad
#    del backup (15000) - la primera vez que el nivel principal cruzaba el
#    umbral, se gastaba la reserva entera en un solo tick. Contra un
#    drenaje sostenido de varios miles de ticks eso no cambia el total de
#    ticks de margen que compra la reserva (15000 unidades compran 15000/
#    drenaje ticks, se reparta como se reparta), pero SI desperdicia la
#    reserva en la primera emergencia si esta se autocorrige sola, dejando
#    nada para una segunda. TRANSFER_RATE ahora es un tope por tick
#    modesto (60, el mismo orden que el consumo directo maximo de la
#    tripulacion), no la capacidad entera.
#
# 2. REGENERACION desde Grey_Water_Store (misma quimica que WRS, agua gris
#    -> agua potable, en una linea dedicada - Water_Backup_Regen en el
#    XML), en vez de quedarse vacio para siempre tras usarse. Se detiene si
#    Grey_Water_Store esta el mismo por debajo de REGEN_SOURCE_FLOOR - no
#    tiene sentido drenar mas un store que ya esta en crisis para rellenar
#    este backup.
#
# LIMITACION real que ni el dosificado ni la regeneracion arreglan: si
# Grey_Water_Store falla de forma PERMANENTE (la fuente de la que regenera
# este backup), la regeneracion tambien se para, y entonces esto vuelve a
# ser una reserva finita sin reponer - exactamente el escenario que motivo
# este modulo. No hay forma honesta de evitarlo sin una fuente de
# regeneracion desacoplada de toda el agua de la mision, lo que dejaria de
# ser fisicamente real (agua "de la nada", a diferencia de la energia solar
# de power_backup, que si es una fuente real independiente). Documentado,
# no arreglado - ver docs/modules/potable_water_backup.md.
ACTIVATION_THRESHOLD = 30000.0   # nivel de Potable_Water_Store por debajo del cual se activa la transferencia
TRANSFER_RATE = 60.0             # tope de transferencia POR TICK (dosificado, no toda la capacidad del backup)
REGEN_RATE = 20.0                # tope de regeneracion POR TICK, desde Grey_Water_Store
REGEN_SOURCE_FLOOR = 20000.0     # no regenerar si Grey_Water_Store esta el mismo por debajo de esto

MAIN_STORE = "Potable_Water_Store"
BACKUP_STORE = "Backup_Potable_Water_Store"
REGEN_SOURCE_STORE = "Grey_Water_Store"


class PotableWaterBackup:
    """Controla Water_Backup_Transfer y Water_Backup_Regen: vigila el nivel
    de Potable_Water_Store y, si cae por debajo de activation_threshold,
    dosifica una transferencia desde Backup_Potable_Water_Store (hasta
    transfer_rate/tick); por separado, regenera ese backup a caudal
    pequeno desde Grey_Water_Store siempre que haya hueco y esta ultima
    tenga margen de sobra."""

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

        # Niveles ACTUALES (no acumulados) - mismo motivo que en
        # power_backup.py/hygiene_grey_water.py.
        self.main_level = 0.0
        self.backup_level = 0.0
        self.backup_capacity = 0.0

    def apply(self, sim_id, state):
        """Decide la transferencia y la regeneracion de este tick a partir
        del nivel actual de los stores implicados, las envia a BioSim. Call
        BEFORE advance_tick. Devuelve la transferencia solicitada."""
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
        # consumers/PotableWater es un dummy (ver PotableWater_Backup_Regen_Input_Store
        # en el XML) - ResourceMover solo deja fluir producers/PotableWater si
        # tiene un consumer del MISMO tipo en el mismo modulo (verificado en
        # vivo: sin este par, actualFlowRate del producer se quedaba en 0 pese
        # a pedir el flujo correctamente). El greyWaterConsumer de arriba es
        # el real, sin pareja, controlado aparte - mismo patron que
        # hygiene_grey_water.py.
        set_flow(sim_id, REGEN_MODULE, "consumers/PotableWater", regen)
        set_flow(sim_id, REGEN_MODULE, "producers/PotableWater", regen)

        return transfer

    def record_result(self, state):
        """Actualiza metricas de produccion a partir del estado leido
        DESPUES de advance_tick. Devuelve el agua realmente transferida al
        store principal."""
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
