# src/modulos/power_backup.py
from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr

MODULE = "Power_Backup_Transfer"

# Backup de energia: hasta ahora Nuclear_Source era la UNICA fuente de
# energia del sistema, un punto unico de fallo real (a diferencia del agua,
# WaterRS x8, o del CO2, 4 fuentes independientes hacia CO2_Store). Un
# segundo Nuclear_Source vertiendo directamente en General_Power_Store NO
# protegeria de nada: los fallos de energia existentes atacan el STORE
# (leak_store/capacity_loss_store sobre General_Power_Store), no el
# productor, y un store no distingue cuantos productores lo alimentan.
#
# Por eso el backup es un store SEPARADO (Backup_Power_Store), alimentado
# por una fuente SOLAR independiente (Backup_Solar_Source, ver el XML -
# fisica real de BioSim, varia con el ciclo dia/noche del entorno, no es una
# copia disfrazada del nuclear), y este modulo transfiere energia de ahi
# hacia General_Power_Store SOLO cuando este cae por debajo de un umbral -
# mismo patron de emergency_mode que ya usan co2_capturer/filter_compressor/
# mezcla_biotinta.
#
# LIMITACION real (ver docs/modules/power_backup.md): esto protege contra
# una FUGA sostenida en General_Power_Store (repone lo que se drena tick a
# tick), pero NO contra una PERDIDA DE CAPACIDAD en General_Power_Store - si
# ese store queda con capacidad ~0, ninguna transferencia puede llenarlo,
# el hueco esta en el store destino, no en la disponibilidad de energia.

# Calibrado en vivo (no un numero arbitrario) tras descubrir que
# General_Power_Store NUNCA esta realmente lleno: en operacion normal, SIN
# ningun fallo, se estabiliza solo en ~73000/100000 (Nuclear_Source cubre el
# consumo real con margen, pero no lo satura) - muy lejos de los 100000
# iniciales. Una fuga SEVERE apenas lo mueve (~57600-74400 en ticks
# distintos, con ruido real de otros modulos - p.ej. tormentas de polvo
# aleatorias de FilterCompressor - de una corrida a otra): el reactor
# reabastece mas rapido de lo que la fuga drena, asi que un umbral por
# encima de ese rango (p.ej. los 20000 originales, muy por debajo de todo lo
# observado) nunca llegaria a cruzarse. El escenario que SI hunde el store
# de verdad es una perdida de capacidad NO severa (--capacity-loss-store
# General_Power_Store LOW/MEDIUM): LOW deja capacidad=50000/nivel=45000,
# MEDIUM deja capacidad=25000/nivel=1000 (4% de llenado) - un fallo real
# donde el backup si puede ayudar (queda capacidad de sobra que rellenar).
# 40000 esta por debajo del suelo normal (~73000) y de LOW (45000) - no se
# activa por fluctuaciones normales ni por un fallo leve - pero muy por
# encima de MEDIUM (1000), asi que si se activa donde de verdad hace falta.
ACTIVATION_THRESHOLD = 40000.0
MAX_TRANSFER = 20000.0          # tope de transferencia por tick (= capacidad de Backup_Power_Store)


class PowerBackup:
    """Controla Power_Backup_Transfer: vigila el nivel de
    General_Power_Store y, si cae por debajo de activation_threshold,
    transfiere energia desde Backup_Power_Store (fuente solar
    independiente) para compensar - hasta max_transfer/tick o hasta lo que
    haya disponible en el backup, lo que sea menor."""

    NAME = "power_backup"

    def __init__(self, activation_threshold=ACTIVATION_THRESHOLD, max_transfer=MAX_TRANSFER):
        self.activation_threshold = activation_threshold
        self.max_transfer = max_transfer

        self.backup_active = False
        self.total_energy_transferred = 0.0

        # Niveles ACTUALES (no acumulados) de los dos stores implicados -
        # para que la grafica del reporte muestre el reciclado/respaldo real,
        # mismo motivo que grey_lvl/potable_lvl en higiene_grey_water.py.
        self.main_level = 0.0
        self.backup_level = 0.0

    def apply(self, sim_id, state):
        """Decide la transferencia de este tick a partir del nivel actual
        de los dos stores, la envia a BioSim. Call BEFORE advance_tick.
        Devuelve la transferencia solicitada."""
        self.main_level = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]
        self.backup_level = state["modules"]["Backup_Power_Store"]["properties"]["currentLevel"]

        self.backup_active = self.main_level < self.activation_threshold
        transfer = min(self.max_transfer, self.backup_level) if self.backup_active else 0.0

        set_flow(sim_id, MODULE, "consumers/Power", transfer)
        set_flow(sim_id, MODULE, "producers/Power", transfer)

        return transfer

    def record_result(self, state):
        """Actualiza metricas de produccion a partir del estado leido
        DESPUES de advance_tick. Devuelve la energia realmente transferida."""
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
