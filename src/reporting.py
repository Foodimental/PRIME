# src/reporting.py
"""Tabular console reporting for simulation.py: a mission-wide overview
(the stores the mission survival depends on, plus crew status) and a
per-module view that combines any subset of the active modules' own
columns() into one table, grouped by module with '||' separators (mirrors
mars-to-table's tests/test_integration.py column style) instead of long
module-name-prefixed headers.

Every control module exposes columns() -> an ordered dict of {short_key:
value} describing what it wants shown in a table; this file only knows how
to align and print whatever columns it's handed, it doesn't know about any
specific module.
"""
from .biosim_client import read_metrics, read_actual_flow

MISSION_COLUMNS = ["tick", "food", "food_liof", "food_impr", "food_consumido", "food_tierra", "food_prod",
                    "water", "power", "dry_waste", "dirty_water", "o2_pct", "co2_pct", "crew"]

# Agrupa MISSION_COLUMNS (sin "tick", que va aparte como etiqueta de fila -
# ver print_header/print_row) en bloques con '||' separadores, mismo estilo
# que print_module_header ya usa para la vista por modulos - una tabla de 13
# columnas en una sola tira plana es dificil de escanear; agrupada por tema
# (comida / recursos / aire / tripulacion) se lee de un vistazo.
MISSION_COLUMN_GROUPS = [
    ("food", ["food", "food_liof", "food_impr", "food_consumido", "food_tierra", "food_prod"]),
    ("resources", ["water", "power", "dry_waste", "dirty_water"]),
    ("air", ["o2_pct", "co2_pct"]),
    ("crew", ["crew"]),
]

# Ventana (en ticks) para las tasas "recientes" de autosuficiencia_stats() -
# el ratio acumulado desde el inicio de la mision esconde si la brecha entre
# produccion y consumo se esta cerrando o abriendo AHORA; 1000 ticks (~41.6
# dias) es lo bastante largo para promediar el ciclo de impresion de platos
# sin ser tan largo como para diluir una tendencia reciente real.
SELF_SUFFICIENCY_WINDOW = 1000

# food_liof/food_impr se muestran como ACUMULADO desde el inicio de la mision
# (no el flujo instantaneo de ese tick) - con --print-every grande, ver "0.50"
# o "0.00" en una fila suelta cada 500 ticks apenas dice nada; el acumulado
# muestra la contribucion real de cada via hasta ese punto. simulation.py es
# quien lleva la cuenta (suma el flujo instantaneo que devuelve mission_row()
# tick a tick) y sobreescribe estas dos claves antes de guardar la fila en
# `rows` - por eso print_mission_summary lee el TOTAL del ultimo row en vez
# de sumar todos los rows (ya vienen acumulados).
CUMULATIVE_COLUMNS = ["food_liof", "food_impr"]

# Glosario plano de columnas (mismo espiritu que la LEYENDA DE COLUMNAS del
# proyecto anterior, mars-to-table/tests/test_integration.py, pero generico:
# no depende de que combinacion de modulos este activa cada vez, asi que
# print_legend() solo imprime lo que realmente aparece en la tabla de ese
# run. Claves con el mismo nombre en varios modulos (temp, emerg, viab...)
# comparten descripcion generica - el contexto lo da el agrupado '||' de
# print_module_header.
COLUMN_LEGEND = {
    "tick": "tick de simulacion (1 = 1 hora de mision)",
    "food": "nivel actual de Food_Store",
    "food_liof": "comida liofilizada -> Food_Store, acumulado desde el inicio",
    "food_impr": "comida impresa (Impresora3D) -> Food_Store, acumulado desde el inicio",
    "food_consumido": "consumo real de la tripulacion, acumulado desde el inicio",
    "food_tierra": "reserva Tierra restante (inicial+liof, ver split_reserve)",
    "food_prod": "reserva Producido restante (impresora, ver split_reserve)",
    "water": "nivel actual de Potable_Water_Store",
    "power": "nivel actual de General_Power_Store",
    "dry_waste": "nivel actual de Dry_Waste_Store (residuo solido)",
    "dirty_water": "nivel actual de Dirty_Water_Store (agua sucia)",
    "o2_pct": "O2 en cabina (%)",
    "co2_pct": "CO2 en cabina (%)",
    "crew": "tripulacion viva/total",
    "co2_cap": "CO2 total capturado (captador_CO2_marciano)",
    "filt_eff": "eficiencia del filtro (0-1)",
    "emerg": "modo emergencia activo",
    "co2_comp": "CO2 total comprimido hacia CO2_Store",
    "co2_lost": "CO2 perdido en el filtro-compresor",
    "impur": "impurezas filtradas",
    "cmp_eff": "eficiencia del compresor (0-1)",
    "temp": "temperatura del modulo (C)",
    "press": "presion de salida",
    "storm": "tormenta de polvo activa",
    "culture": "biomasa del cultivo en el biorreactor",
    "viab": "viabilidad del cultivo (0-1)",
    "viab_bk": "viabilidad del cultivo de respaldo (0-1)",
    "batches": "lotes cosechados",
    "biomass": "biomasa total producida",
    "phb": "PHB total producido (Cupriavidus)",
    "acetate": "acetato total producido (Cupriavidus)",
    "protein": "proteina estimada (Fusarium, 45% de la biomasa)",
    "co2_ret": "CO2 devuelto a CO2_Store (respiracion Fusarium)",
    "acetate_in": "acetato de Cupriavidus consumido por Fusarium (fuente de carbono secundaria)",
    "visc": "viscosidad de la biotinta (0-1, optimo 0.70)",
    "paused": "centrifugado pausado (Biomasa_F2 insuficiente)",
    "insitu_out": "biotinta in-situ producida (centrifugado)",
    "agua_rec": "agua gris recuperada en el centrifugado",
    "insitu": "fraccion in-situ real de la mezcla (objetivo 0.60)",
    "tierra": "fraccion terrestre real de la mezcla (objetivo 0.40)",
    "calidad": "calidad de la biotinta (viscosidad + ratio nutricional)",
    "biotinta": "biotinta final total producida",
    "plato": "plato en curso de impresion (- si esta libre/pausada)",
    "fidel": "fidelidad geometrica del plato en curso (0-1)",
    "boquilla": "eficiencia de la boquilla (0-1)",
    "prod": "platos producidos (aceptados) desde el ultimo reporte",
    "rechaz": "platos rechazados (fidelidad < minima) desde el ultimo reporte",
    "fidel_med": "fidelidad media de la mision",
    "cal": "calorias totales producidas",
    "divers": "platos distintos servidos con exito",
    "acept": "aceptabilidad de la tripulacion (diversidad + fidelidad)",
    "contin": "modo contingencia activo (tripulacion come biotinta cruda)",
    "grey_prod": "agua gris de higiene producida",
    "potable_used": "agua potable consumida para higiene",
    "autosuf": "ratio de autosuficiencia acumulado (producido/consumido, %)",
    "riesgo": "indice de riesgo derivado 0-100% (BienestarTripulacion, ver ese modulo - modelo propio, no simulado por BioSim)",
}


def split_reserve(initial_level, tierra_delivered_total, producido_total, food_now):
    """"Reserva protegida": divide el nivel actual de Food_Store en dos
    origenes contables - Tierra (nivel inicial de Food_Store + comida
    liofilizada entregada) y Producido (comida impresa) - asumiendo que el
    consumo de la tripulacion se resta primero de lo Producido, y solo toca
    la reserva Tierra si lo producido no alcanza para cubrir el consumo
    acumulado.

    BioSim mezcla toda la masa en un unico Food_Store sin lotes ni FIFO real,
    asi que no hay forma de medir fisicamente que unidad de masa concreta se
    ha comido la tripulacion - esto es una convencion contable derivada por
    balance de masa exacto (consumido_total se despeja, no se mide
    directamente), no una medida fisica. Es internamente consistente por
    construccion: tierra_restante + producido_restante == food_now siempre.

    Devuelve (tierra_restante, producido_restante)."""
    tierra_total = initial_level + tierra_delivered_total
    consumed_total = tierra_total + producido_total - food_now
    if consumed_total <= producido_total:
        return tierra_total, producido_total - consumed_total
    return tierra_total - (consumed_total - producido_total), 0.0


def autosuficiencia_stats(rows, window=SELF_SUFFICIENCY_WINDOW):
    """Deriva metricas de autosuficiencia alimentaria a partir de `rows`
    (una fila por tick, con food_impr/food_consumido ya acumulados desde el
    inicio - ver CUMULATIVE_COLUMNS/mission_row - y food_tierra ya calculado
    por split_reserve). Pura funcion de rows -> dict, sin tocar BioSim, para
    poder reusarla tanto en el resumen final como en la linea "ritmo
    reciente" que se imprime cada --print-every ticks durante la mision
    (con window = ticks desde el ultimo print, en vez de SELF_SUFFICIENCY_WINDOW).

    - ratio_total: % de todo lo consumido en la mision que ha cubierto la
      impresora (acumulado desde el inicio) - esconde la tendencia reciente,
      solo dice "donde estamos en conjunto".
    - produced_rate/consumed_rate/ratio_window: lo mismo pero solo en la
      ultima `window` de ticks - la tendencia ACTUAL, que es lo que importa
      para saber si la brecha se esta cerrando o abriendo.
    - ticks_to_self_sufficiency: ticks estimados (extrapolando el ritmo
      reciente) hasta que el producido acumulado alcance al consumido
      acumulado; 0 si ya se ha alcanzado; None si al ritmo reciente nunca se
      alcanza (superavit reciente <= 0).
    - buffer_ticks: cuantos ticks aguantaria la reserva Tierra restante
      (food_tierra) si la produccion se parara hoy y el consumo siguiera al
      ritmo reciente; None si el consumo reciente es 0."""
    last = rows[-1]
    produced_total = last["food_impr"]
    consumed_total = last["food_consumido"]
    ratio_total = produced_total / consumed_total * 100 if consumed_total else 0.0

    base = rows[max(0, len(rows) - 1 - window)]
    ticks_window = last["tick"] - base["tick"]
    produced_window = last["food_impr"] - base["food_impr"]
    consumed_window = last["food_consumido"] - base["food_consumido"]
    produced_rate = produced_window / ticks_window if ticks_window else 0.0
    consumed_rate = consumed_window / ticks_window if ticks_window else 0.0
    ratio_window = produced_window / consumed_window * 100 if consumed_window else 0.0

    deficit = consumed_total - produced_total
    surplus_rate = produced_rate - consumed_rate
    if deficit <= 0:
        ticks_to_self_sufficiency = 0
    elif surplus_rate > 0:
        ticks_to_self_sufficiency = deficit / surplus_rate
    else:
        ticks_to_self_sufficiency = None

    buffer_ticks = last["food_tierra"] / consumed_rate if consumed_rate > 0 else None

    return {
        "produced_total": produced_total,
        "consumed_total": consumed_total,
        "ratio_total": ratio_total,
        "produced_rate": produced_rate,
        "consumed_rate": consumed_rate,
        "ratio_window": ratio_window,
        "ticks_to_self_sufficiency": ticks_to_self_sufficiency,
        "buffer_ticks": buffer_ticks,
    }


def format_ritmo_reciente(stats, window_ticks):
    """One-line summary of autosuficiencia_stats() for the periodic
    "since last report" style output during the mission loop (see
    simulation.py) - mirrors the maintenance-events line, same spirit."""
    return (f"      >>> ritmo (ultimos {window_ticks} ticks): "
            f"producido {stats['produced_rate']:.2f}/tick, "
            f"consumido {stats['consumed_rate']:.2f}/tick "
            f"(autosuf. intervalo {stats['ratio_window']:.1f}%)")


def print_section_title(title):
    """Shared header style for every top-level block of the report (legend,
    mission summary) - a blank line, the title, and a rule under it sized to
    the title, so every section of the output reads the same way instead of
    each block inventing its own spacing."""
    print()
    print(title)
    print("-" * len(title))


def print_legend(columns, title="LEYENDA DE COLUMNAS"):
    """Prints a flat glossary for whichever columns actually appear in this
    run's table (mission columns, or the selected modules' combined
    columns) - unknown keys just show the key itself, so this never breaks
    for a module that hasn't been added to COLUMN_LEGEND yet."""
    print_section_title(title)
    for key in columns:
        if key == "tick":
            continue
        print(f"  {key:<14} {COLUMN_LEGEND.get(key, key)}")
    print("-" * len(title))


def format_repr(obj, columns):
    """Formats {class_name}(k=v, k2=v2, ...) from a columns() dict - the
    shared __repr__ body for every control module."""
    body = ", ".join(
        f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}"
        for k, v in columns.items()
    )
    return f"{type(obj).__name__}({body})"


def _format_value(value):
    if isinstance(value, bool):
        return "yes" if value else ""
    if isinstance(value, float):
        return f"{value:.2f}"
    return "" if value is None else str(value)


def column_widths(columns):
    return {c: max(len(c), 8) for c in columns}


def print_header(columns, widths=None, groups=None):
    """groups: optional list of (label, [column_keys]) - e.g.
    MISSION_COLUMN_GROUPS - to print with '||' separators between blocks
    (mirrors print_module_header's style) instead of one long flat row.
    "tick" is expected to lead `columns` but is never part of a group - it
    prints on its own to the left of the first '||', same as
    print_module_header's tick_label."""
    widths = widths or column_widths(columns)
    if groups is None:
        print("  ".join(f"{c:>{widths[c]}}" for c in columns))
    else:
        sections = ["  ".join(f"{c:>{widths[c]}}" for c in keys) for _, keys in groups]
        print(f"{'tick':>{widths.get('tick', 8)}} || " + " || ".join(sections))
    return widths


def print_row(row, widths, groups=None):
    """groups: see print_header - must match what was passed there."""
    if groups is None:
        print("  ".join(f"{_format_value(row[c]):>{widths[c]}}" for c in widths))
    else:
        sections = ["  ".join(f"{_format_value(row[c]):>{widths[c]}}" for c in keys) for _, keys in groups]
        print(f"{row['tick']:>{widths.get('tick', 8)}} || " + " || ".join(sections))


def crew_alive_count(state):
    """(alive, total) tripulantes en Crew_Quarters_Group. Separado de
    mission_row para que simulation.py pueda comprobarlo TODOS los ticks
    (una muerte es un evento puntual - solo se ve en la fila impresa si
    coincide con --print-every, y mission_row en si solo se llama en modo
    mision, nunca en --modules) y avisar por consola en el momento exacto,
    sin esperar a la siguiente fila."""
    crew = state["modules"]["Crew_Quarters_Group"]["properties"]["crewPeople"]
    alive = sum(1 for p in crew if p["currentActivity"]["name"] != "dead")
    return alive, len(crew)


def mission_row(tick, state):
    """One row of mission-critical numbers: the stores crew survival
    directly depends on (food, water, power, waste, cabin air) plus how many
    crew are still alive. Reuses biosim_client.read_metrics rather than
    re-deriving the same values a second way.

    food_liof/food_impr are the actual INSTANTANEOUS inflow into Food_Store
    THIS tick by source (freeze-dried cargo imported from Earth, no crops/
    BiomassPS/FoodProcessor in this mission's design, see the XML; vs. the
    biotinta/Impresora3D_Injector path) - the caller (simulation.py) turns
    these into running totals before storing/printing the row, see
    CUMULATIVE_COLUMNS.

    food_consumido is different: metrics["food_actual"] (Crew_Quarters_Group's
    Food consumer actualFlowRates[0]) is NOT an instantaneous per-tick flow
    like the Injector connectors above - verified empirically (advance_tick
    a few times, watch actualFlowRates[0] grow by a constant ~0.43/tick from
    tick 1): it's BioSim's OWN running total of food consumed since
    simulation start. So it's already cumulative and must be used as-is;
    accumulating it again in simulation.py (like food_liof/food_impr)
    double-counts it and blows up quadratically (caught via a live sim
    showing food_consumido reaching tens of millions by tick 12000)."""
    metrics = read_metrics(state)
    alive, total = crew_alive_count(state)
    return {
        "tick": tick,
        "food": metrics["food"],
        "food_liof": read_actual_flow(state, "Comida_Liofilizada_Injector", "producers", "Food"),
        "food_impr": read_actual_flow(state, "Impresora3D_Injector", "producers", "Food"),
        "food_consumido": metrics["food_actual"],
        "water": metrics["potable"],
        "power": metrics["power"],
        "dry_waste": metrics["dry_waste"],
        "dirty_water": metrics["dirty_water"],
        "o2_pct": metrics["o2_cab_pct"],
        "co2_pct": metrics["co2_cab_pct"],
        "crew": f"{alive}/{total}",
        # numericas, no se imprimen en la tabla (no estan en MISSION_COLUMNS)
        # pero hacen falta para graficar supervivencia en el reporte HTML.
        "crew_alive": alive,
        "crew_total": total,
    }


def _print_metric_row(label, value_str, widths):
    """One aligned 'label: value' row shared by every sub-block of
    print_mission_summary - value_str is already formatted (number, percent,
    or free text like 'ya alcanzada'), so every row lines up on the same
    column regardless of what kind of value it holds."""
    print(f"  {label:<{widths['metric']}}{value_str:>{widths['min']}}")


def print_mission_summary(rows):
    """Final recap: min/max/final for the fluctuating mission metrics (food,
    water, power, cabin air don't just accumulate like a module's totals, so
    the last row alone doesn't show whether they dipped dangerously low at
    some point), crew survival, food provenance and self-sufficiency."""
    numeric_keys = ["food", "water", "power", "dry_waste", "dirty_water", "o2_pct", "co2_pct"]
    widths = {"metric": 20, "min": 12, "max": 12, "final": 12}

    print_section_title("Mission summary")
    print(f"  {'metric':<{widths['metric']}}{'min':>{widths['min']}}{'max':>{widths['max']}}{'final':>{widths['final']}}")
    for key in numeric_keys:
        values = [r[key] for r in rows]
        print(f"  {key:<{widths['metric']}}{min(values):>{widths['min']}.1f}"
              f"{max(values):>{widths['max']}.1f}{values[-1]:>{widths['final']}.1f}")
    _print_metric_row("ticks simulated", str(len(rows)), widths)
    _print_metric_row("crew alive at end", rows[-1]["crew"], widths)

    print()
    print(f"  {'food source':<{widths['metric']}}{'total':>{widths['min']}}")
    # Ya vienen acumulados (ver CUMULATIVE_COLUMNS) - el total de la mision
    # es el valor de la ultima fila, no la suma de todas (eso contaria cada
    # tick varias veces).
    totals = {key: rows[-1][key] for key in CUMULATIVE_COLUMNS}
    combined = sum(totals.values())
    for key in CUMULATIVE_COLUMNS:
        pct = totals[key] / combined * 100 if combined else 0.0
        _print_metric_row(key, f"{totals[key]:.1f}  ({pct:.1f}%)", widths)

    # "cuanto ha entrado en total" (arriba) es una pregunta distinta de
    # "cuanto queda de cada origen ahora mismo" (esto) - food_tierra/food_prod
    # ya vienen calculados por tick via split_reserve() (ver simulation.py),
    # asi que basta con leer la ultima fila, igual que food source arriba.
    print()
    print(f"  {'food reserve':<{widths['metric']}}{'restante':>{widths['min']}}")
    _print_metric_row("tierra", f"{rows[-1]['food_tierra']:.1f}", widths)
    _print_metric_row("producido", f"{rows[-1]['food_prod']:.1f}", widths)

    # Autosuficiencia: "food source"/"food reserve" arriba dicen cuanto ha
    # entrado y cuanto queda ahora mismo por origen; esto dice si la cadena
    # F1->F2->biotinta->impresora esta ganando terreno sobre el consumo de
    # la tripulacion, y que tan lejos/cerca esta de bastar por si sola - la
    # pregunta real de sostenibilidad de la mision. Ver autosuficiencia_stats().
    print()
    stats = autosuficiencia_stats(rows)
    window_shown = min(len(rows) - 1, SELF_SUFFICIENCY_WINDOW)
    print(f"  {'autosuficiencia':<{widths['metric']}}{'valor':>{widths['min']}}   (ultimos {window_shown} ticks)")
    _print_metric_row("ritmo producido", f"{stats['produced_rate']:.2f} /tick", widths)
    _print_metric_row("ritmo consumido", f"{stats['consumed_rate']:.2f} /tick", widths)
    _print_metric_row("ratio acumulado", f"{stats['ratio_total']:.1f}%", widths)
    _print_metric_row("ratio reciente", f"{stats['ratio_window']:.1f}%", widths)

    if stats["ticks_to_self_sufficiency"] == 0:
        cruce = "ya alcanzada"
    elif stats["ticks_to_self_sufficiency"] is None:
        cruce = "no alcanzada al ritmo actual"
    else:
        tick_cruce = rows[-1]["tick"] + stats["ticks_to_self_sufficiency"]
        dias_mas = stats["ticks_to_self_sufficiency"] / 24
        cruce = f"tick {tick_cruce:.0f}  (~{dias_mas:.0f} dias mas)"
    _print_metric_row("cruce autosuf.", cruce, widths)

    if stats["buffer_ticks"] is None:
        buffer_txt = "n/a (consumo reciente = 0)"
    else:
        buffer_txt = f"{stats['buffer_ticks'] / 24:.0f} dias"
    _print_metric_row("reserva emergencia", buffer_txt, widths)


def print_module_header(named_modules, tick_label="tick"):
    """Prints a header for one or more modules' columns() combined into one
    table, grouped module-by-module with '||' separators (instead of long
    "module_name.column" labels) - e.g.:
        tick ||  co2_cap  filt_eff  emerg ||  co2_comp  co2_lost  ...
    Returns {module_name: {column_key: width}} for print_module_row."""
    widths = {}
    sections = []
    for name, module in named_modules:
        section_widths = column_widths(module.columns().keys())
        widths[name] = section_widths
        sections.append("  ".join(f"{key:>{w}}" for key, w in section_widths.items()))
    print(f"{tick_label:>6} || " + " || ".join(sections))
    return widths


def print_module_row(tick, named_modules, widths):
    """Prints one row for print_module_header's table, reading each
    module's columns() fresh (call after record_result() has updated it)."""
    sections = []
    for name, module in named_modules:
        section_widths = widths[name]
        sections.append(
            "  ".join(f"{_format_value(v):>{section_widths[k]}}" for k, v in module.columns().items())
        )
    print(f"{tick:>6} || " + " || ".join(sections))
