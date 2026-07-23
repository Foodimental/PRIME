# src/modulos/printer_3d.py
import math
from collections import namedtuple

from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import FaultTimer

MODULE = "Printer3D_Injector"

# Ultima etapa de la cadena de comida: imprime la bioink homogeneizada
# (Final_Bioink_Store, ver src/modulos/bioink_blend.py) en platos reales
# sobre Food_Store, la despensa de la tripulacion. Un unico Injector (a
# diferencia de los fermentadores/procesado de bioink, no hay Injector de
# climatizacion aparte - la temperatura es estado Python puro).
#
# Recibe una referencia a BioinkProcessing (no a BioinkBlend) porque
# `.viscosity` se calcula en la etapa de centrifugado a partir del ratio
# PHB/proteina realmente incorporado - BioinkBlend ya sigue el mismo
# patron para su propia calidad_biotinta, ver ese modulo.

Plato = namedtuple("Plato", ["ticks", "bioink", "calories", "viscosity_min", "complexity", "fidelity_min"])

# Catalogo derivado de un plan de comidas real de referencia (documento
# "14 Sol Meal Plan" - su propio nombre dice 14 soles, aunque sus datos
# llegan hasta el Sol 15; nos quedamos solo con el Sol 1-14, 70 platos,
# 14 soles x 5 comidas/sol: desayuno, snack, comida, snack, cena - las 5
# comidas del Sol 15 del documento se descartan para que coincida con el
# nombre real del documento), quedandonos ademas solo con los componentes
# marcados como "Hybrid" (base fungica + aditivos de la Tierra, impresos) -
# los componentes "Earth supplied" del mismo documento (salsas, mermeladas,
# condimentos) no se imprimen, se sirven aparte, y no entran en este
# catalogo. Por cada plato: bioink = suma de gramos de sus componentes
# Hybrid, multiplicada x15 (tripulacion) y convertida a kg - el documento da
# porciones por persona, no por lote de tripulacion. calories es una
# estimacion nuestra (el documento no da kcal), ~1.8 kcal/g de masa impresa,
# un promedio razonable para comida preparada mixta. ticks deriva de la masa
# (kg/2.2, tope 8). viscosity_min/complexity/fidelity_min no existen
# en el documento - son heuristicas nuestras por tipo de plato
# (cremas/sopas/pures -> viscosity baja; carnes/pescados -> alta; horneados
# -> media-alta; complexity segun numero de componentes impresos).
INITIAL_CATALOG = {
    "crepes_with_peanut_butter_and_strawberry_jam": Plato(ticks=1, bioink=3.08, calories=5535.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Crepes with peanut butter and strawberry jam (sol 1, Breakfast)
    "granola_energy_bar": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Granola energy bar (sol 1, Snack)
    "red_curry_chicken_with_rice": Plato(ticks=2, bioink=5.10, calories=9180.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Red-curry chicken with rice (sol 1, Lunch)
    "lemon_mousse": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Lemon mousse (sol 1, Snack)
    "teriyaki_noodles_with_beef_and_mushrooms": Plato(ticks=3, bioink=5.55, calories=9990.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Teriyaki noodles with beef and mushrooms (sol 1, Dinner)
    "oatmeal_with_pineapple_walnuts_and_maple_syrup": Plato(ticks=2, bioink=3.90, calories=7020.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Oatmeal with pineapple, walnuts and maple syrup (sol 2, Breakfast)
    "gingerbread_cookies": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Gingerbread cookies (sol 2, Snack)
    "cod_with_leek_cream_soup": Plato(ticks=3, bioink=6.30, calories=11340.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Cod with leek cream soup (sol 2, Lunch)
    "cannoli": Plato(ticks=1, bioink=0.60, calories=1080.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Cannoli (sol 2, Snack)
    "nuggets_with_tomato_salad": Plato(ticks=3, bioink=5.70, calories=10260.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Nuggets with tomato salad (sol 2, Dinner)
    "banana_pudding": Plato(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Banana pudding (sol 3, Breakfast)
    "cottage_cheese_with_honey": Plato(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Cottage cheese with honey (sol 3, Snack)
    "carbonara_style_farfalle": Plato(ticks=1, bioink=3.12, calories=5616.0, viscosity_min=0.45, complexity=0.38, fidelity_min=0.48),  # Carbonara-style farfalle (sol 3, Lunch)
    "red_velvet_muffin": Plato(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Red velvet muffin (sol 3, Snack)
    "chicken_burrito_with_beans_and_guacamole": Plato(ticks=2, bioink=5.40, calories=9720.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Chicken burrito with beans and guacamole (sol 3, Dinner)
    "brownie": Plato(ticks=2, bioink=4.65, calories=8370.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Brownie (sol 4, Breakfast)
    "parmesan_style_crackers": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Parmesan-style crackers (sol 4, Snack)
    "beef_with_mashed_sweet_potato_and_green_beans": Plato(ticks=3, bioink=6.30, calories=11340.0, viscosity_min=0.25, complexity=0.51, fidelity_min=0.53),  # Beef with mashed sweet potato and green beans (sol 4, Lunch)
    "fruit_mix_strawberries_watermelon_banana": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.45, complexity=0.51, fidelity_min=0.53),  # Fruit mix (strawberries, watermelon, banana) (sol 4, Snack)
    "spicy_chicken_with_carrot_cream": Plato(ticks=3, bioink=5.78, calories=10395.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Spicy chicken with carrot cream (sol 4, Dinner)
    "bacon_with_fried_eggs": Plato(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Bacon with fried eggs (sol 5, Breakfast)
    "hummus_with_carrot_sticks": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Hummus with carrot sticks (sol 5, Snack)
    "ramen_bowl_with_shrimps": Plato(ticks=1, bioink=3.00, calories=5400.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Ramen bowl with shrimps (sol 5, Lunch)
    "banana_energy_bar_with_peanut_butter": Plato(ticks=1, bioink=0.90, calories=1620.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Banana energy bar with peanut butter (sol 5, Snack)
    "tuna_makis_with_wasabi_and_soy_sauce": Plato(ticks=2, bioink=5.40, calories=9720.0, viscosity_min=0.25, complexity=0.51, fidelity_min=0.53),  # Tuna makis with wasabi and soy sauce (sol 5, Dinner)
    "porridge_with_berry_gel": Plato(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Porridge with berry gel (sol 6, Breakfast)
    "white_chocolate_bar": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # White chocolate bar (sol 6, Snack)
    "spanish_style_omelette": Plato(ticks=3, bioink=6.30, calories=11340.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Spanish-style omelette (sol 6, Lunch)
    "falafel_with_yogurt_sauce": Plato(ticks=1, bioink=0.97, calories=1755.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Falafel with yogurt sauce (sol 6, Snack)
    "eggplant_risotto": Plato(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Eggplant risotto (sol 6, Dinner)
    "french_toast_with_iberian_ham": Plato(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # French toast with Iberian ham (sol 7, Breakfast)
    "rice_crackers_with_apricot_jam": Plato(ticks=1, bioink=0.97, calories=1755.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Rice crackers with apricot jam (sol 7, Snack)
    "bbq_ribs_with_mashed_potatoes": Plato(ticks=1, bioink=2.55, calories=4590.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # BBQ ribs with mashed potatoes (sol 7, Lunch)
    "yogurt_bowl_with_granola": Plato(ticks=1, bioink=0.38, calories=675.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Yogurt bowl with granola (sol 7, Snack)
    "cod_with_american_sauce_and_cabbage_salad": Plato(ticks=2, bioink=4.65, calories=8370.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Cod with american sauce and cabbage salad (sol 7, Dinner)
    "sandwich_club": Plato(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Sandwich club (sol 8, Breakfast)
    "cinnamon_roll": Plato(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Cinnamon roll (sol 8, Snack)
    "eggplant_lasagna_with_bechamel_sauce": Plato(ticks=1, bioink=3.00, calories=5400.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Eggplant lasagna with bechamel sauce (sol 8, Lunch)
    "apple_sticks_with_peanut_butter": Plato(ticks=1, bioink=0.90, calories=1620.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Apple sticks with peanut butter (sol 8, Snack)
    "swordfish_with_asparagus": Plato(ticks=3, bioink=5.85, calories=10530.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Swordfish with asparagus (sol 8, Dinner)
    "bagel_with_salmon_and_cream_cheese": Plato(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Bagel with salmon and cream cheese (sol 9, Breakfast)
    "carrot_cake": Plato(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Carrot cake (sol 9, Snack)
    "mac_and_cheese": Plato(ticks=2, bioink=3.90, calories=7020.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Mac and cheese (sol 9, Lunch)
    "grilled_pineapple_with_cinnamon_and_syrup": Plato(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Grilled pineapple with cinnamon and syrup (sol 9, Snack)
    "squid_rings_with_cucumber_salad": Plato(ticks=3, bioink=5.78, calories=10395.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Squid rings with cucumber salad (sol 9, Dinner)
    "waffle_with_honey": Plato(ticks=2, bioink=3.90, calories=7020.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Waffle with honey (sol 10, Breakfast)
    "pear_compote_with_cinnamon": Plato(ticks=1, bioink=0.12, calories=216.0, viscosity_min=0.15, complexity=0.25, fidelity_min=0.44),  # Pear compote with cinnamon (sol 10, Snack)
    "beef_with_carrot_and_peas": Plato(ticks=3, bioink=6.00, calories=10800.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Beef with carrot and peas (sol 10, Lunch)
    "glace_donut": Plato(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Glace donut (sol 10, Snack)
    "salmon_nigiri_with_wasabi_and_soy_sauce": Plato(ticks=3, bioink=5.55, calories=9990.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Salmon nigiri with wasabi and soy sauce (sol 10, Dinner)
    "sausages_and_baked_beans": Plato(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Sausages and baked beans (sol 11, Breakfast)
    "apple_pie": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Apple pie (sol 11, Snack)
    "tagliatelle_with_cheese_sauce": Plato(ticks=2, bioink=3.60, calories=6480.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Tagliatelle with cheese sauce (sol 11, Lunch)
    "pretzle": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Pretzle (sol 11, Snack)
    "green_curry_chickpeas": Plato(ticks=2, bioink=3.90, calories=7020.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Green-curry chickpeas (sol 11, Dinner)
    "cheesecake_with_raspberry_jam": Plato(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Cheesecake with raspberry jam (sol 12, Breakfast)
    "fruit_mix_pineapple_peach_kiwi": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.45, complexity=0.51, fidelity_min=0.53),  # Fruit mix (pineapple, peach, kiwi) (sol 12, Snack)
    "squids_with_black_ink_sauce": Plato(ticks=2, bioink=5.10, calories=9180.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Squids with black ink sauce (sol 12, Lunch)
    "chocolate_mousse": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Chocolate mousse (sol 12, Snack)
    "pepperoni_pizza": Plato(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.45, complexity=0.51, fidelity_min=0.53),  # Pepperoni pizza (sol 12, Dinner)
    "crepes_with_maple_syrup": Plato(ticks=2, bioink=3.60, calories=6480.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Crepes with maple syrup (sol 13, Breakfast)
    "croissant": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Croissant (sol 13, Snack)
    "gnocchi_with_pesto": Plato(ticks=2, bioink=4.20, calories=7560.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Gnocchi with pesto (sol 13, Lunch)
    "oat_cookies": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Oat cookies (sol 13, Snack)
    "hake_wih_brocoli_and_mushroom_sauce": Plato(ticks=2, bioink=3.60, calories=6480.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Hake wih brocoli and mushroom sauce (sol 13, Dinner)
    "natural_yogurt_with_oat_and_applesauce": Plato(ticks=1, bioink=0.97, calories=1755.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Natural yogurt with oat and applesauce (sol 14, Breakfast)
    "ny_roll_with_chocolate_sauce": Plato(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # NY roll with chocolate sauce (sol 14, Snack)
    "tikka_masala_shrimps_with_rice": Plato(ticks=2, bioink=5.10, calories=9180.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Tikka-masala shrimps with rice (sol 14, Lunch)
    "fruit_mix_mango_grapes_orange": Plato(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.45, complexity=0.51, fidelity_min=0.53),  # Fruit mix (mango, grapes, orange) (sol 14, Snack)
    "cheese_burger": Plato(ticks=2, bioink=5.03, calories=9045.0, viscosity_min=0.65, complexity=0.64, fidelity_min=0.57),  # Cheese burger (sol 14, Dinner)
}

# Nombres cortos para mostrar en window_dish_summary() (columna "dish" -
# ver columns()) sin que el desglose de hasta 70 platos distintos sea
# ilegible. Regla: 2 primeras palabras significativas (se ignoran "with",
# "and", "the", "in", "of", "a", "style"), 3 letras de cada una, capitalizadas.
# Unica colision real (los 3 "fruit_mix_...") resuelta a mano con una letra
# extra de la 3a palabra. Los nombres COMPLETOS (claves del catalogo) siguen
# siendo la identidad real en todo el resto del codigo - esto es solo texto
# de visualizacion, generado una vez y fijado aqui como literal (no en
# runtime) para que la resolucion de la colision no dependa de logica viva.
SHORT_NAMES = {
    "crepes_with_peanut_butter_and_strawberry_jam": "CrePea",
    "granola_energy_bar": "GraEne",
    "red_curry_chicken_with_rice": "RedCur",
    "lemon_mousse": "LemMou",
    "teriyaki_noodles_with_beef_and_mushrooms": "TerNoo",
    "oatmeal_with_pineapple_walnuts_and_maple_syrup": "OatPin",
    "gingerbread_cookies": "GinCoo",
    "cod_with_leek_cream_soup": "CodLee",
    "cannoli": "Can",
    "nuggets_with_tomato_salad": "NugTom",
    "banana_pudding": "BanPud",
    "cottage_cheese_with_honey": "CotChe",
    "carbonara_style_farfalle": "CarFar",
    "red_velvet_muffin": "RedVel",
    "chicken_burrito_with_beans_and_guacamole": "ChiBur",
    "brownie": "Bro",
    "parmesan_style_crackers": "ParCra",
    "beef_with_mashed_sweet_potato_and_green_beans": "BeeMas",
    "fruit_mix_strawberries_watermelon_banana": "FruMixS",
    "spicy_chicken_with_carrot_cream": "SpiChi",
    "bacon_with_fried_eggs": "BacFri",
    "hummus_with_carrot_sticks": "HumCar",
    "ramen_bowl_with_shrimps": "RamBow",
    "banana_energy_bar_with_peanut_butter": "BanEne",
    "tuna_makis_with_wasabi_and_soy_sauce": "TunMak",
    "porridge_with_berry_gel": "PorBer",
    "white_chocolate_bar": "WhiCho",
    "spanish_style_omelette": "SpaOme",
    "falafel_with_yogurt_sauce": "FalYog",
    "eggplant_risotto": "EggRis",
    "french_toast_with_iberian_ham": "FreToa",
    "rice_crackers_with_apricot_jam": "RicCra",
    "bbq_ribs_with_mashed_potatoes": "BbqRib",
    "yogurt_bowl_with_granola": "YogBow",
    "cod_with_american_sauce_and_cabbage_salad": "CodAme",
    "sandwich_club": "SanClu",
    "cinnamon_roll": "CinRol",
    "eggplant_lasagna_with_bechamel_sauce": "EggLas",
    "apple_sticks_with_peanut_butter": "AppSti",
    "swordfish_with_asparagus": "SwoAsp",
    "bagel_with_salmon_and_cream_cheese": "BagSal",
    "carrot_cake": "CarCak",
    "mac_and_cheese": "MacChe",
    "grilled_pineapple_with_cinnamon_and_syrup": "GriPin",
    "squid_rings_with_cucumber_salad": "SquRin",
    "waffle_with_honey": "WafHon",
    "pear_compote_with_cinnamon": "PeaCom",
    "beef_with_carrot_and_peas": "BeeCar",
    "glace_donut": "GlaDon",
    "salmon_nigiri_with_wasabi_and_soy_sauce": "SalNig",
    "sausages_and_baked_beans": "SauBak",
    "apple_pie": "AppPie",
    "tagliatelle_with_cheese_sauce": "TagChe",
    "pretzle": "Pre",
    "green_curry_chickpeas": "GreCur",
    "cheesecake_with_raspberry_jam": "CheRas",
    "fruit_mix_pineapple_peach_kiwi": "FruMixP",
    "squids_with_black_ink_sauce": "SquBla",
    "chocolate_mousse": "ChoMou",
    "pepperoni_pizza": "PepPiz",
    "crepes_with_maple_syrup": "CreMap",
    "croissant": "Cro",
    "gnocchi_with_pesto": "GnoPes",
    "oat_cookies": "OatCoo",
    "hake_wih_brocoli_and_mushroom_sauce": "HakWih",
    "natural_yogurt_with_oat_and_applesauce": "NatYog",
    "ny_roll_with_chocolate_sauce": "NyRol",
    "tikka_masala_shrimps_with_rice": "TikMas",
    "fruit_mix_mango_grapes_orange": "FruMixM",
    "cheese_burger": "CheBur",
}


def dish_name_legend():
    """{nombre_corto: nombre legible} para mostrar junto a los reportes -
    decodifica lo que aparece en window_dish_summary()/columns()["dish"]
    (p.ej. "CheBur" -> "Cheese burger"). El nombre legible se DERIVA del
    slug (guiones bajos -> espacios, primera letra mayuscula) - no es el
    texto literal del documento de origen (que no se guarda en runtime),
    pero es suficiente para identificar el plato sin ambiguedad."""
    return {short: slug.replace("_", " ").capitalize() for slug, short in SHORT_NAMES.items()}


# Plato mas simple primero: es el orden de degradacion cuando el candidato
# programado en el menu no es viable (bioink insuficiente o viscosity por
# debajo de su minimo). Los dos platos reales mas pequenos/sencillos del
# catalogo (un unico componente impreso cada uno) - pear_compote_with_cinnamon
# tiene ademas viscosity_min rebajado a 0.15 (el minimo de todo el catalogo)
# a proposito, para garantizar que SIEMPRE hay algo viable como ultimo recurso,
# igual que el "pure" original.
FALLBACK_ORDER = ("pear_compote_with_cinnamon", "yogurt_bowl_with_granola")

# Cuantos ticks espera la printer reintentando el plato programado antes
# de rendirse y degradar a FALLBACK_ORDER. Medido empiricamente contra el
# catalogo generico anterior (5 platos, no el real de 75): sin paciencia (0),
# Final_Bioink_Store nunca supera ~2.5kg de media porque la printer se
# come cualquier cosa disponible en el mismo tick que llega - los platos mas
# grandes/complejos casi nunca llegan a ser viables, y el menu se queda
# atascado sirviendo solo los dos de FALLBACK_ORDER (divers=2, aceptabilidad
# ~0.59 medido en una tirada de 3000 ticks). Barriendo paciencia
# 0/3/8/15/30/60 ticks en esa misma tirada: 8 ticks ya captura casi toda la
# mejora (divers=4, aceptabilidad 0.83, food_total incluso *sube* levemente
# respecto a paciencia=0 porque los platos grandes desperdician menos
# boquilla por caloria que muchos platos pequenos) sin que el buffer se
# dispare (6.1kg de media); a partir de ~30 ticks el buffer empieza a
# acumularse sin control (289kg de media a 60 ticks) y food_total cae porque
# la printer pasa demasiado tiempo parada esperando. 8 ticks es el punto
# dulce de ese barrido - no se ha re-medido contra el catalogo real de 70
# platos, pero la logica (platos grandes vs paciencia) no depende de cuantos
# platos distintos haya, solo de su rango de tamanos, que es similar.
PATIENCE_TICKS = 8

# Menu rotativo real: 14 soles x 5 comidas/sol (desayuno, snack, comida,
# snack, cena) = 70 huecos, en el mismo orden de servicio que el documento
# de referencia (ver comentario de INITIAL_CATALOG - el Sol 15 del
# documento se descarta para que coincida con su propio nombre, "14 soles").
MENU_14_SOLS = (
    ("crepes_with_peanut_butter_and_strawberry_jam", "granola_energy_bar", "red_curry_chicken_with_rice", "lemon_mousse", "teriyaki_noodles_with_beef_and_mushrooms"),
    ("oatmeal_with_pineapple_walnuts_and_maple_syrup", "gingerbread_cookies", "cod_with_leek_cream_soup", "cannoli", "nuggets_with_tomato_salad"),
    ("banana_pudding", "cottage_cheese_with_honey", "carbonara_style_farfalle", "red_velvet_muffin", "chicken_burrito_with_beans_and_guacamole"),
    ("brownie", "parmesan_style_crackers", "beef_with_mashed_sweet_potato_and_green_beans", "fruit_mix_strawberries_watermelon_banana", "spicy_chicken_with_carrot_cream"),
    ("bacon_with_fried_eggs", "hummus_with_carrot_sticks", "ramen_bowl_with_shrimps", "banana_energy_bar_with_peanut_butter", "tuna_makis_with_wasabi_and_soy_sauce"),
    ("porridge_with_berry_gel", "white_chocolate_bar", "spanish_style_omelette", "falafel_with_yogurt_sauce", "eggplant_risotto"),
    ("french_toast_with_iberian_ham", "rice_crackers_with_apricot_jam", "bbq_ribs_with_mashed_potatoes", "yogurt_bowl_with_granola", "cod_with_american_sauce_and_cabbage_salad"),
    ("sandwich_club", "cinnamon_roll", "eggplant_lasagna_with_bechamel_sauce", "apple_sticks_with_peanut_butter", "swordfish_with_asparagus"),
    ("bagel_with_salmon_and_cream_cheese", "carrot_cake", "mac_and_cheese", "grilled_pineapple_with_cinnamon_and_syrup", "squid_rings_with_cucumber_salad"),
    ("waffle_with_honey", "pear_compote_with_cinnamon", "beef_with_carrot_and_peas", "glace_donut", "salmon_nigiri_with_wasabi_and_soy_sauce"),
    ("sausages_and_baked_beans", "apple_pie", "tagliatelle_with_cheese_sauce", "pretzle", "green_curry_chickpeas"),
    ("cheesecake_with_raspberry_jam", "fruit_mix_pineapple_peach_kiwi", "squids_with_black_ink_sauce", "chocolate_mousse", "pepperoni_pizza"),
    ("crepes_with_maple_syrup", "croissant", "gnocchi_with_pesto", "oat_cookies", "hake_wih_brocoli_and_mushroom_sauce"),
    ("natural_yogurt_with_oat_and_applesauce", "ny_roll_with_chocolate_sauce", "tikka_masala_shrimps_with_rice", "fruit_mix_mango_grapes_orange", "cheese_burger"),
)
MENU = tuple(plato for sol in MENU_14_SOLS for plato in sol)

TEMP_SETPOINT = 60.0
TEMP_TOLERANCE = 20.0        # grados de margen antes de que factor_temperatura llegue a 0
TEMP_HEATING_POWER = 100.0   # W minimos disponibles para que el calentador mantenga el objetivo
TEMP_APPROACH_RATE = 0.08    # calentamiento hacia el objetivo mientras hay potencia (precalentado tipo cabezal real)
TEMP_COOLING_RATE = 0.05     # enfriamiento hacia la temperatura de cabina si falta potencia

VISCOSITY_OPTIMAL = 0.70
VISCOSITY_SIGMA = 0.20
COMPLEXITY_AMPLIFICATION = 2.0   # cuanto amplifican los platos complejos el error de viscosity

NOZZLE_DEGRADATION_BASE = 0.02    # perdida de eficiencia por plato impreso a complexity=0
MIN_NOZZLE_EFFICIENCY = 0.10
NOZZLE_WASTE_BASE = 0.05          # perdida minima de boquilla incluso con boquilla nueva
NOZZLE_WASTE_DEGRADED_FACTOR = 0.25

CONTINGENCY_EFFICIENCY_THRESHOLD = 0.15  # boquilla practicamente inutilizable -> printer fuera de servicio
CONTINGENCY_RATE = 5.0    # kg/tick de bioink cruda que la tripulacion consume directamente
CONTINGENCY_YIELD = 0.6   # fraccion de esa bioink cruda que cuenta como alimento aprovechable

POWER_ACTIVE = 300.0
POWER_IDLE = 100.0  # mantiene el calentador precalentando/sosteniendo el objetivo entre impresiones


class Printer3D:
    """Controla Printer3D_Injector: sigue un menu rotativo de 14 soles,
    imprime cada plato a lo largo de varios ticks consumiendo Biotinta_Final
    de forma continua y liberando el plato completo a Food_Store solo al
    terminar, calcula fidelidad geometrica tick a tick (viscosity x
    complexity x boquilla x temperatura), rechaza y reintenta en el plato
    de emergencia mas simple (FALLBACK_ORDER[0]) si la fidelidad no llega al
    minimo del plato, degrada la boquilla con cada plato impreso, y entra en
    modo contingencia (la tripulacion consume bioink cruda directamente)
    si la boquilla esta demasiado degradada."""

    NAME = "printer_3d"

    def __init__(self, bioink_processing, auto_maintenance=False, max_ticks_without_maintenance=None,
                 patience_ticks=PATIENCE_TICKS):
        self.bioink_processing = bioink_processing
        self.catalog = dict(INITIAL_CATALOG)
        self.patience_ticks = patience_ticks
        self._ticks_waiting = 0

        # --- Impresora ---
        self.nozzle_efficiency = 1.0
        self.temperature = TEMP_SETPOINT
        self.ticks_since_maintenance = 0
        self.printer_active = False
        # reusable maintenance rule, same pattern as CO2Capturer/FilterCompressor:
        # if auto_maintenance=True, apply() runs it on its own; otherwise the
        # orchestrator can query needs_maintenance() and decide when. Without
        # either, eficiencia_boquilla only ever degrades and the printer is
        # permanently stuck in contingencia once it crosses the threshold.
        self.max_ticks_without_maintenance = max_ticks_without_maintenance
        self.auto_maintenance = auto_maintenance
        # Fallo con duracion propia (ver trigger_nozzle_jam). self._nozzle_jammed
        # suspende el disparo AUTOMATICO por umbral rutinario
        # (max_ticks_without_maintenance) mientras este activo - sin esto, el
        # mantenimiento rutinario (cada <=20 ticks por defecto) repararia
        # cualquier atasco casi de inmediato sin importar `duration`, dejando
        # ese parametro sin efecto real (encontrado probando en vivo). Con
        # duration=None (por defecto) el atasco no se repara solo NUNCA -
        # mismo comportamiento que un store leak/capacity loss sin duracion.
        # Con duration dado, se autorrepara exactamente cuando expira ese
        # temporizador, ni antes (rutina suspendida) ni despues. La via manual
        # (llamar a maintain_nozzle() directamente, sin pasar por el
        # chequeo automatico) siempre sigue disponible y tambien la desatasca.
        self._nozzle_jammed = False
        self._nozzle_jam_fault = FaultTimer()

        # --- plato actual ---
        self.current_dish = None
        self.ticks_remaining_dish = 0
        self.current_dish_fidelity = 0.0

        # --- metricas acumuladas (desde el inicio de la mision) ---
        self.dishes_produced = 0
        self.dishes_rejected = 0
        self.total_calories = 0.0
        self.accumulated_fidelity = 0.0
        self.bioink_wasted = 0.0
        self.total_food_produced = 0.0

        # --- ventana (desde el ultimo print_this_tick, ver reset_window) ---
        # platos_producidos/platos_rechazados de arriba son necesarios como
        # acumulado real (fidelidad_acumulada los usa para el promedio
        # incremental, ver _finalize_dish) - con --print-every grande, ver
        # "platos totales: 340" en cada fila dice poco sobre el ritmo actual;
        # estos dos SI se reinician cada vez que simulation.py imprime una
        # fila (mismo patron que maintenance_counts para los eventos de
        # mantenimiento), y son los que aparecen en columns() como "prod"/
        # "reject" - cuantos platos, no cuantos en total desde el inicio.
        self.dishes_produced_window = 0
        self.dishes_rejected_window = 0
        # Desglose por tipo de plato de la ventana (cuantos de cada nombre
        # de plato) - platos_producidos_ventana solo dice CUANTOS, esto
        # dice CUALES; ver window_dish_summary() para el texto que
        # imprime simulation.py.
        self._menu_served_window = {}

        self.contingency_active = False
        self.total_contingency_bioink = 0.0
        # Cuentan ticks reales (no solo platos completados) - fidel_med/divers/
        # acept se congelan durante contingencia (no hay plato en curso que
        # evaluar), asi que sin esto crew_acceptability() podria seguir
        # marcando un valor alto aunque la printer lleve la mision entera
        # rota - ver ticks_ratio_contingencia() y su uso en crew_acceptability.
        self.total_ticks = 0
        self.contingency_ticks = 0

        self.menu_index = 0
        self._menu_served = {}
        self._forced_next_dish = None
        self._accumulated_dish_production = 0.0

    # --- catalogo / menu ---

    def earth_transmission(self, nombre, ticks, bioink, calories, viscosity_min, complexity, fidelity_min):
        """Accion externa: incorpora una receta transmitida desde la Tierra
        al catalogo local, disponible para futuros huecos del menu."""
        self.catalog[nombre] = Plato(ticks=ticks, bioink=bioink, calories=calories,
                                       viscosity_min=viscosity_min, complexity=complexity,
                                       fidelity_min=fidelity_min)

    def _dish_eligible(self, nombre, bioink_available, viscosity):
        plato = self.catalog[nombre]
        return bioink_available >= plato.bioink and viscosity >= plato.viscosity_min

    def _select_dish(self, candidate_name, bioink_available, viscosity):
        """Devuelve el nombre del plato a imprimir. Si el candidato (del
        menu o una reimpresion forzada) no es viable por bioink
        insuficiente o viscosity por debajo de su minimo, espera hasta
        patience_ticks reintentando el mismo candidato (dejando que
        Final_Bioink_Store acumule en vez de degradar de inmediato, ver
        PATIENCE_TICKS) antes de rendirse y degradar al plato mas simple
        disponible (ver FALLBACK_ORDER); si tampoco hay nada viable,
        devuelve None (se queda en pausa, sin gastar paciencia)."""
        if candidate_name in self.catalog and self._dish_eligible(candidate_name, bioink_available, viscosity):
            self._ticks_waiting = 0
            return candidate_name

        for fallback in FALLBACK_ORDER:
            if fallback != candidate_name and self._dish_eligible(fallback, bioink_available, viscosity):
                if self._ticks_waiting < self.patience_ticks:
                    self._ticks_waiting += 1
                    return None
                self._ticks_waiting = 0
                return fallback

        return None

    # --- fidelidad / boquilla / temperatura ---

    def _calculate_fidelity(self, plato, viscosity):
        """Fidelidad geometrica = 4 factores multiplicados: curva gaussiana
        de viscosity centrada en el optimo, penalizacion de complexity que
        amplifica el error de viscosity, degradacion de boquilla, y
        penalizacion de temperatura fuera de rango."""
        viscosity_error = abs(viscosity - VISCOSITY_OPTIMAL)
        factor_viscosidad = math.exp(-(viscosity_error ** 2) / (2 * VISCOSITY_SIGMA ** 2))
        factor_complejidad = max(0.0, 1 - plato.complexity * viscosity_error * COMPLEXITY_AMPLIFICATION)
        factor_boquilla = self.nozzle_efficiency
        factor_temperatura = max(0.0, 1 - abs(self.temperature - TEMP_SETPOINT) / TEMP_TOLERANCE)

        fidelidad = factor_viscosidad * factor_complejidad * factor_boquilla * factor_temperatura
        return max(0.0, min(1.0, fidelidad))

    def _degrade_nozzle(self, plato):
        self.nozzle_efficiency = max(MIN_NOZZLE_EFFICIENCY,
                                        self.nozzle_efficiency - NOZZLE_DEGRADATION_BASE * (1 + plato.complexity))

    def maintain_nozzle(self):
        """Accion de tripulacion: restaura la boquilla al 100%. Via manual
        (llamada directamente, sin pasar por el chequeo automatico de
        apply()) - siempre desatasca tambien un atasco activo, con o sin
        duration, igual que en la vida real una intervencion de la
        tripulacion arreglaria un atasco mecanico, no solo el desgaste
        rutinario."""
        self.nozzle_efficiency = 1.0
        self.ticks_since_maintenance = 0
        self._nozzle_jammed = False
        self._nozzle_jam_fault.active = False

    def trigger_nozzle_jam(self, target_efficiency=0.12, duration=None):
        """Fuerza un atasco de boquilla: caida INSTANTANEA de eficiencia
        (a diferencia del desgaste gradual por plato de _degrade_nozzle)
        - simula un atasco mecanico puntual en vez de desgaste acumulado.
        0.12 por defecto queda justo por debajo de
        CONTINGENCY_EFFICIENCY_THRESHOLD (0.15), asi que fuerza el modo
        contingencia inmediatamente.

        Mientras `_nozzle_jammed` este activo, apply() suspende el disparo
        AUTOMATICO por umbral rutinario (needs_maintenance()) - sin esto,
        el mantenimiento rutinario (cada <=20 ticks por defecto) repararia
        el atasco casi de inmediato sin importar `duration`, dejando ese
        parametro sin efecto real:

        - `duration` (ticks): el atasco se autorrepara solo al expirar esa
          ventana (ver apply()), igual que el resto de fallos con duracion
          del catalogo (under_sterilization, co2 faults...) - ni antes
          (rutina suspendida) ni despues.
        - Sin `duration` (None, por defecto): no se repara solo NUNCA -
          mismo comportamiento que un store leak/capacity loss sin
          duracion. Solo se recupera via maintain_nozzle() llamada
          directamente (accion manual de tripulacion, fuera del chequeo
          automatico)."""
        self.nozzle_efficiency = max(MIN_NOZZLE_EFFICIENCY, target_efficiency)
        self._nozzle_jammed = True
        if duration is not None:
            self._nozzle_jam_fault.start(duration)

    def needs_maintenance(self):
        """True if, per max_ticks_without_maintenance, la boquilla deberia
        mantenerse ahora. Usable both with auto_maintenance=True (apply()
        lo consulta solo) and querying it yourself to decide cuando
        mantenerla (p.ej. solo si hay tripulacion libre ese tick)."""
        return (self.max_ticks_without_maintenance is not None
                and self.ticks_since_maintenance >= self.max_ticks_without_maintenance)

    def _update_temperature(self, cabin_temp, power_available):
        """El calentador se mantiene precalentado de forma continua (como en
        un cabezal de printer real) mientras haya potencia disponible,
        independientemente de si se esta imprimiendo o no ese tick - a este
        ritmo de produccion los platos duran 1-2 ticks y estan muy
        espaciados, asi que atar el calentamiento a impresora_activa nunca
        le daria tiempo a alcanzar el objetivo."""
        if power_available >= TEMP_HEATING_POWER:
            self.temperature += (TEMP_SETPOINT - self.temperature) * TEMP_APPROACH_RATE
        else:
            self.temperature += (cabin_temp - self.temperature) * TEMP_COOLING_RATE

    # --- ciclo de vida del plato ---

    def _finalize_dish(self, plato):
        """Se llama cuando ticks_restantes_plato llega a 0: evalua fidelidad
        final, acepta o rechaza el plato, actualiza metricas y deja la
        printer lista para el siguiente. Devuelve la masa a enviar a
        Food_Store (0 si se rechaza)."""
        fidelidad = self.current_dish_fidelity
        n = self.dishes_produced + self.dishes_rejected
        self.accumulated_fidelity = (self.accumulated_fidelity * n + fidelidad) / (n + 1)

        if fidelidad >= plato.fidelity_min:
            self.dishes_produced += 1
            self.dishes_produced_window += 1
            self.total_calories += plato.calories
            self._menu_served[self.current_dish] = self._menu_served.get(self.current_dish, 0) + 1
            self._menu_served_window[self.current_dish] = self._menu_served_window.get(self.current_dish, 0) + 1
            output = self._accumulated_dish_production
        else:
            # Rechazado: la masa ya "impresa" de este intento se pierde, y se
            # reintenta inmediatamente en el plato de emergencia mas simple
            # (FALLBACK_ORDER[0]) la siguiente vez que la printer este
            # libre (sin consumir un hueco nuevo del menu).
            self.dishes_rejected += 1
            self.dishes_rejected_window += 1
            self.bioink_wasted += self._accumulated_dish_production
            output = 0.0
            self._forced_next_dish = FALLBACK_ORDER[0]

        self._degrade_nozzle(plato)

        self.current_dish = None
        self.ticks_remaining_dish = 0
        self._accumulated_dish_production = 0.0

        return output

    def apply(self, sim_id, state):
        """Decide el flujo de este tick a partir del estado actual, lo envia
        a BioSim y avanza la maquina de estados de impresion. Call BEFORE
        advance_tick (y despues de BioinkProcessing.apply() en el mismo
        tick, para leer .viscosity ya actualizada)."""
        # suspendido mientras _nozzle_jammed - ver trigger_nozzle_jam()
        if self.auto_maintenance and not self._nozzle_jammed and self.needs_maintenance():
            self.maintain_nozzle()

        if self._nozzle_jam_fault.tick():
            self.maintain_nozzle()

        bioink_available = state["modules"]["Final_Bioink_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]
        cabin_temp = state["modules"]["Crew_Quarters_Environment"]["properties"]["temperature"]
        viscosity = self.bioink_processing.viscosity

        self._update_temperature(cabin_temp, power_available)

        self.contingency_active = self.nozzle_efficiency <= CONTINGENCY_EFFICIENCY_THRESHOLD
        self.total_ticks += 1
        if self.contingency_active:
            self.contingency_ticks += 1
        # Cuenta ticks reales transcurridos, no solo ticks activamente
        # imprimiendo - si viviera dentro de la rama de impresion normal (mas
        # abajo), se congelaria en cuanto contingencia_activa fuera True (esa
        # rama nunca se ejecuta en contingencia) y needs_maintenance() no
        # podria volver a activarse nunca, dejando la printer atascada en
        # contingencia para siempre pese a auto_maintenance=True.
        self.ticks_since_maintenance += 1

        bioink_actual = 0.0
        food_output = 0.0

        if self.contingency_active:
            self.printer_active = False
            self.current_dish = None
            self.ticks_remaining_dish = 0
            bioink_actual = min(bioink_available, CONTINGENCY_RATE)
            food_output = bioink_actual * CONTINGENCY_YIELD
            self.total_contingency_bioink += bioink_actual
        else:
            if self.current_dish is None:
                if self._forced_next_dish is not None:
                    candidate_name = self._forced_next_dish
                    self._forced_next_dish = None
                    avanzar_menu = False
                else:
                    candidate_name = MENU[self.menu_index % len(MENU)]
                    avanzar_menu = True

                nombre = self._select_dish(candidate_name, bioink_available, viscosity)
                if nombre is not None:
                    self.current_dish = nombre
                    self.ticks_remaining_dish = self.catalog[nombre].ticks
                    self._accumulated_dish_production = 0.0
                    if avanzar_menu:
                        self.menu_index += 1

            self.printer_active = self.current_dish is not None

            if self.current_dish is not None:
                plato = self.catalog[self.current_dish]
                bioink_actual = min(plato.bioink / plato.ticks, bioink_available)

                self.current_dish_fidelity = self._calculate_fidelity(plato, viscosity)

                waste_fraction = NOZZLE_WASTE_BASE + (1 - self.nozzle_efficiency) * NOZZLE_WASTE_DEGRADED_FACTOR
                produced_this_tick = bioink_actual * (1 - waste_fraction)
                self.bioink_wasted += bioink_actual * waste_fraction
                self._accumulated_dish_production += produced_this_tick

                self.ticks_remaining_dish -= 1

                if self.ticks_remaining_dish <= 0:
                    food_output = self._finalize_dish(plato)

        power_actual = POWER_ACTIVE if self.printer_active else POWER_IDLE

        set_flow(sim_id, MODULE, "consumers/Power", power_actual)
        set_flow(sim_id, MODULE, "consumers/Biomass", bioink_actual)
        # Final_Bioink_Store es Biomass (ver bioink_blend.py), pero este
        # modulo convierte esa masa en Food real - conversion de tipo que
        # ResourceMover no puede hacer en un solo paso (ver comentario en el
        # XML). El foodProducer real (Food_Store) empareja con este
        # foodConsumer dummy (Printer3D_Output_Input_Store, near-infinito)
        # fijado al mismo food_output, para que BioSim empuje exactamente lo
        # que la logica de impresion calculo.
        set_flow(sim_id, MODULE, "consumers/Food", food_output)
        set_flow(sim_id, MODULE, "producers/Food", food_output)

        return power_actual

    def record_result(self, state):
        """Actualiza metricas de produccion a partir del estado leido
        DESPUES de advance_tick. Devuelve la masa de comida realmente
        entregada a Food_Store."""
        food_out = read_actual_flow(state, MODULE, "producers", "Food")
        self.total_food_produced += food_out
        return food_out

    # --- metricas derivadas para el resumen de mision ---

    def menu_diversity(self):
        return len(self._menu_served)

    def crew_acceptability(self):
        """0.5 diversidad + 0.5 fidelidad, escalado por (1 - fraccion de
        ticks en contingencia) - sin este ultimo factor, un atasco largo
        dejaria diversidad/fidelidad literalmente congeladas (no hay plato
        en curso que evaluar en contingencia, ver apply()), asi que
        aceptabilidad seguiria marcando su ultimo valor "bueno" indefinidamente
        aunque la printer lleve la mision entera sin producir un plato
        real - encontrado probando en vivo con --nozzle-jam de larga
        duracion."""
        diversidad_norm = self.menu_diversity() / len(self.catalog) if self.catalog else 0.0
        calidad = 0.5 * diversidad_norm + 0.5 * self.accumulated_fidelity
        fraccion_contingencia = self.contingency_ticks / self.total_ticks if self.total_ticks else 0.0
        return calidad * (1 - fraccion_contingencia)

    def reset_window(self):
        """Reinicia platos_producidos_ventana/platos_rechazados_ventana/
        _menu_servido_ventana - llamar justo despues de imprimir una fila
        (mismo patron que maintenance_counts en simulation.py), para que la
        siguiente fila muestre solo lo ocurrido desde ese punto, no el
        acumulado desde el inicio de la mision."""
        self.dishes_produced_window = 0
        self.dishes_rejected_window = 0
        self._menu_served_window = {}

    def window_dish_summary(self):
        """Texto legible de que platos (y cuantos de cada uno) se han
        servido con exito desde el ultimo reset_window() - p.ej.
        'CheBur x3, PeaCom x12'. Usa SHORT_NAMES (nombres completos serian
        ilegibles en una tabla con hasta 70 platos distintos) - ver
        SHORT_NAMES mas arriba para la tabla nombre corto -> nombre
        completo. Cadena vacia si no se ha completado ningun plato en la
        ventana. Para simulation.py: platos_producidos_ventana en columns()
        ya dice CUANTOS platos en total, pero no CUALES - este desglose es
        lo que se pidio ver en vez de/ademas de eso."""
        return ", ".join(f"{SHORT_NAMES.get(nombre, nombre)} x{cuenta}"
                          for nombre, cuenta in self._menu_served_window.items())

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side. prod/rechaz son
        la ventana desde el ultimo reporte (ver reset_window), no el
        acumulado de toda la mision - con --print-every grande, "340 platos
        en total" dice poco sobre el ritmo actual (util en consola). prod_tot/
        rechaz_tot SI son el acumulado real desde el inicio - pensados para
        el reporte HTML, donde con el muestreo espaciado la version ventana
        parece "casi nada" en vez de una tendencia creciente real.

        "dish" solia ser una foto instantanea (self.current_dish) - con
        platos de 1-3 ticks y --print-every grande, casi siempre cae en un
        hueco entre platos ("-") o coincide por pura casualidad con el mismo
        plato varias veces (encontrado probando en vivo: un muestreo cada
        200 ticks parecia mostrar SIEMPRE el mismo plato, cuando en
        realidad se habian producido decenas distintos - divers/prod_tot lo
        demuestran, plato simplemente no es la columna donde se ve). Ahora
        es el mismo desglose que window_dish_summary() - lo que
        realmente se ha producido desde el ultimo reporte, no un instante
        aislado. Debe llamarse ANTES de reset_window() (ver simulation.py)."""
        return {
            "dish": self.window_dish_summary() or "(ninguno)",
            "fidel": self.current_dish_fidelity,
            "nozzle": self.nozzle_efficiency,
            "temp": self.temperature,
            "prod": self.dishes_produced_window,
            "reject": self.dishes_rejected_window,
            "prod_tot": self.dishes_produced,
            "reject_tot": self.dishes_rejected,
            "fidel_med": self.accumulated_fidelity,
            "cal": self.total_calories,
            "divers": self.menu_diversity(),
            "accept": self.crew_acceptability(),
            "contin": self.contingency_active,
            "jam": self._nozzle_jammed,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
