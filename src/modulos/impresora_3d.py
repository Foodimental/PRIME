# src/modulos/impresora_3d.py
import math
from collections import namedtuple

from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import FaultTimer

MODULE = "Impresora3D_Injector"

# Ultima etapa de la cadena de comida: imprime la biotinta homogeneizada
# (Biotinta_Final_Store, ver src/modulos/mezcla_biotinta.py) en platos reales
# sobre Food_Store, la despensa de la tripulacion. Un unico Injector (a
# diferencia de los fermentadores/procesado de biotinta, no hay Injector de
# climatizacion aparte - la temperatura es estado Python puro).
#
# Recibe una referencia a ProcesadoBiotinta (no a MezclaBiotinta) porque
# `.viscosidad` se calcula en la etapa de centrifugado a partir del ratio
# PHB/proteina realmente incorporado - MezclaBiotinta ya sigue el mismo
# patron para su propia calidad_biotinta, ver ese modulo.

Plato = namedtuple("Plato", ["ticks", "biotinta", "calorias", "viscosidad_min", "complejidad", "fidelidad_minima"])

# Catalogo derivado de un plan de comidas real de referencia (documento
# "14 Sol Meal Plan" - su propio nombre dice 14 soles, aunque sus datos
# llegan hasta el Sol 15; nos quedamos solo con el Sol 1-14, 70 platos,
# 14 soles x 5 comidas/sol: desayuno, snack, comida, snack, cena - las 5
# comidas del Sol 15 del documento se descartan para que coincida con el
# nombre real del documento), quedandonos ademas solo con los componentes
# marcados como "Hybrid" (base fungica + aditivos de la Tierra, impresos) -
# los componentes "Earth supplied" del mismo documento (salsas, mermeladas,
# condimentos) no se imprimen, se sirven aparte, y no entran en este
# catalogo. Por cada plato: biotinta = suma de gramos de sus componentes
# Hybrid, multiplicada x15 (tripulacion) y convertida a kg - el documento da
# porciones por persona, no por lote de tripulacion. calorias es una
# estimacion nuestra (el documento no da kcal), ~1.8 kcal/g de masa impresa,
# un promedio razonable para comida preparada mixta. ticks deriva de la masa
# (kg/2.2, tope 8). viscosidad_min/complejidad/fidelidad_minima no existen
# en el documento - son heuristicas nuestras por tipo de plato
# (cremas/sopas/pures -> viscosidad baja; carnes/pescados -> alta; horneados
# -> media-alta; complejidad segun numero de componentes impresos).
CATALOGO_INICIAL = {
    "crepes_with_peanut_butter_and_strawberry_jam": Plato(ticks=1, biotinta=3.08, calorias=5535.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Crepes with peanut butter and strawberry jam (sol 1, Breakfast)
    "granola_energy_bar": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Granola energy bar (sol 1, Snack)
    "red_curry_chicken_with_rice": Plato(ticks=2, biotinta=5.10, calorias=9180.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # Red-curry chicken with rice (sol 1, Lunch)
    "lemon_mousse": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Lemon mousse (sol 1, Snack)
    "teriyaki_noodles_with_beef_and_mushrooms": Plato(ticks=3, biotinta=5.55, calorias=9990.0, viscosidad_min=0.65, complejidad=0.51, fidelidad_minima=0.53),  # Teriyaki noodles with beef and mushrooms (sol 1, Dinner)
    "oatmeal_with_pineapple_walnuts_and_maple_syrup": Plato(ticks=2, biotinta=3.90, calorias=7020.0, viscosidad_min=0.25, complejidad=0.38, fidelidad_minima=0.48),  # Oatmeal with pineapple, walnuts and maple syrup (sol 2, Breakfast)
    "gingerbread_cookies": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Gingerbread cookies (sol 2, Snack)
    "cod_with_leek_cream_soup": Plato(ticks=3, biotinta=6.30, calorias=11340.0, viscosidad_min=0.25, complejidad=0.38, fidelidad_minima=0.48),  # Cod with leek cream soup (sol 2, Lunch)
    "cannoli": Plato(ticks=1, biotinta=0.60, calorias=1080.0, viscosidad_min=0.45, complejidad=0.25, fidelidad_minima=0.44),  # Cannoli (sol 2, Snack)
    "nuggets_with_tomato_salad": Plato(ticks=3, biotinta=5.70, calorias=10260.0, viscosidad_min=0.65, complejidad=0.51, fidelidad_minima=0.53),  # Nuggets with tomato salad (sol 2, Dinner)
    "banana_pudding": Plato(ticks=2, biotinta=4.80, calorias=8640.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Banana pudding (sol 3, Breakfast)
    "cottage_cheese_with_honey": Plato(ticks=1, biotinta=1.12, calorias=2025.0, viscosidad_min=0.45, complejidad=0.25, fidelidad_minima=0.44),  # Cottage cheese with honey (sol 3, Snack)
    "carbonara_style_farfalle": Plato(ticks=1, biotinta=3.12, calorias=5616.0, viscosidad_min=0.45, complejidad=0.38, fidelidad_minima=0.48),  # Carbonara-style farfalle (sol 3, Lunch)
    "red_velvet_muffin": Plato(ticks=1, biotinta=1.12, calorias=2025.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Red velvet muffin (sol 3, Snack)
    "chicken_burrito_with_beans_and_guacamole": Plato(ticks=2, biotinta=5.40, calorias=9720.0, viscosidad_min=0.65, complejidad=0.51, fidelidad_minima=0.53),  # Chicken burrito with beans and guacamole (sol 3, Dinner)
    "brownie": Plato(ticks=2, biotinta=4.65, calorias=8370.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Brownie (sol 4, Breakfast)
    "parmesan_style_crackers": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Parmesan-style crackers (sol 4, Snack)
    "beef_with_mashed_sweet_potato_and_green_beans": Plato(ticks=3, biotinta=6.30, calorias=11340.0, viscosidad_min=0.25, complejidad=0.51, fidelidad_minima=0.53),  # Beef with mashed sweet potato and green beans (sol 4, Lunch)
    "fruit_mix_strawberries_watermelon_banana": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.45, complejidad=0.51, fidelidad_minima=0.53),  # Fruit mix (strawberries, watermelon, banana) (sol 4, Snack)
    "spicy_chicken_with_carrot_cream": Plato(ticks=3, biotinta=5.78, calorias=10395.0, viscosidad_min=0.25, complejidad=0.38, fidelidad_minima=0.48),  # Spicy chicken with carrot cream (sol 4, Dinner)
    "bacon_with_fried_eggs": Plato(ticks=2, biotinta=4.80, calorias=8640.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # Bacon with fried eggs (sol 5, Breakfast)
    "hummus_with_carrot_sticks": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.25, complejidad=0.38, fidelidad_minima=0.48),  # Hummus with carrot sticks (sol 5, Snack)
    "ramen_bowl_with_shrimps": Plato(ticks=1, biotinta=3.00, calorias=5400.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # Ramen bowl with shrimps (sol 5, Lunch)
    "banana_energy_bar_with_peanut_butter": Plato(ticks=1, biotinta=0.90, calorias=1620.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Banana energy bar with peanut butter (sol 5, Snack)
    "tuna_makis_with_wasabi_and_soy_sauce": Plato(ticks=2, biotinta=5.40, calorias=9720.0, viscosidad_min=0.25, complejidad=0.51, fidelidad_minima=0.53),  # Tuna makis with wasabi and soy sauce (sol 5, Dinner)
    "porridge_with_berry_gel": Plato(ticks=2, biotinta=4.05, calorias=7290.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Porridge with berry gel (sol 6, Breakfast)
    "white_chocolate_bar": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # White chocolate bar (sol 6, Snack)
    "spanish_style_omelette": Plato(ticks=3, biotinta=6.30, calorias=11340.0, viscosidad_min=0.45, complejidad=0.25, fidelidad_minima=0.44),  # Spanish-style omelette (sol 6, Lunch)
    "falafel_with_yogurt_sauce": Plato(ticks=1, biotinta=0.97, calorias=1755.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Falafel with yogurt sauce (sol 6, Snack)
    "eggplant_risotto": Plato(ticks=2, biotinta=4.05, calorias=7290.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # Eggplant risotto (sol 6, Dinner)
    "french_toast_with_iberian_ham": Plato(ticks=2, biotinta=4.80, calorias=8640.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # French toast with Iberian ham (sol 7, Breakfast)
    "rice_crackers_with_apricot_jam": Plato(ticks=1, biotinta=0.97, calorias=1755.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Rice crackers with apricot jam (sol 7, Snack)
    "bbq_ribs_with_mashed_potatoes": Plato(ticks=1, biotinta=2.55, calorias=4590.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # BBQ ribs with mashed potatoes (sol 7, Lunch)
    "yogurt_bowl_with_granola": Plato(ticks=1, biotinta=0.38, calorias=675.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Yogurt bowl with granola (sol 7, Snack)
    "cod_with_american_sauce_and_cabbage_salad": Plato(ticks=2, biotinta=4.65, calorias=8370.0, viscosidad_min=0.25, complejidad=0.38, fidelidad_minima=0.48),  # Cod with american sauce and cabbage salad (sol 7, Dinner)
    "sandwich_club": Plato(ticks=2, biotinta=4.80, calorias=8640.0, viscosidad_min=0.65, complejidad=0.51, fidelidad_minima=0.53),  # Sandwich club (sol 8, Breakfast)
    "cinnamon_roll": Plato(ticks=1, biotinta=1.12, calorias=2025.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Cinnamon roll (sol 8, Snack)
    "eggplant_lasagna_with_bechamel_sauce": Plato(ticks=1, biotinta=3.00, calorias=5400.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Eggplant lasagna with bechamel sauce (sol 8, Lunch)
    "apple_sticks_with_peanut_butter": Plato(ticks=1, biotinta=0.90, calorias=1620.0, viscosidad_min=0.45, complejidad=0.25, fidelidad_minima=0.44),  # Apple sticks with peanut butter (sol 8, Snack)
    "swordfish_with_asparagus": Plato(ticks=3, biotinta=5.85, calorias=10530.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # Swordfish with asparagus (sol 8, Dinner)
    "bagel_with_salmon_and_cream_cheese": Plato(ticks=2, biotinta=4.05, calorias=7290.0, viscosidad_min=0.25, complejidad=0.38, fidelidad_minima=0.48),  # Bagel with salmon and cream cheese (sol 9, Breakfast)
    "carrot_cake": Plato(ticks=1, biotinta=1.12, calorias=2025.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Carrot cake (sol 9, Snack)
    "mac_and_cheese": Plato(ticks=2, biotinta=3.90, calorias=7020.0, viscosidad_min=0.45, complejidad=0.25, fidelidad_minima=0.44),  # Mac and cheese (sol 9, Lunch)
    "grilled_pineapple_with_cinnamon_and_syrup": Plato(ticks=1, biotinta=1.12, calorias=2025.0, viscosidad_min=0.45, complejidad=0.25, fidelidad_minima=0.44),  # Grilled pineapple with cinnamon and syrup (sol 9, Snack)
    "squid_rings_with_cucumber_salad": Plato(ticks=3, biotinta=5.78, calorias=10395.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # Squid rings with cucumber salad (sol 9, Dinner)
    "waffle_with_honey": Plato(ticks=2, biotinta=3.90, calorias=7020.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Waffle with honey (sol 10, Breakfast)
    "pear_compote_with_cinnamon": Plato(ticks=1, biotinta=0.12, calorias=216.0, viscosidad_min=0.15, complejidad=0.25, fidelidad_minima=0.44),  # Pear compote with cinnamon (sol 10, Snack)
    "beef_with_carrot_and_peas": Plato(ticks=3, biotinta=6.00, calorias=10800.0, viscosidad_min=0.65, complejidad=0.51, fidelidad_minima=0.53),  # Beef with carrot and peas (sol 10, Lunch)
    "glace_donut": Plato(ticks=1, biotinta=1.12, calorias=2025.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Glace donut (sol 10, Snack)
    "salmon_nigiri_with_wasabi_and_soy_sauce": Plato(ticks=3, biotinta=5.55, calorias=9990.0, viscosidad_min=0.25, complejidad=0.38, fidelidad_minima=0.48),  # Salmon nigiri with wasabi and soy sauce (sol 10, Dinner)
    "sausages_and_baked_beans": Plato(ticks=2, biotinta=4.05, calorias=7290.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # Sausages and baked beans (sol 11, Breakfast)
    "apple_pie": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Apple pie (sol 11, Snack)
    "tagliatelle_with_cheese_sauce": Plato(ticks=2, biotinta=3.60, calorias=6480.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Tagliatelle with cheese sauce (sol 11, Lunch)
    "pretzle": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Pretzle (sol 11, Snack)
    "green_curry_chickpeas": Plato(ticks=2, biotinta=3.90, calorias=7020.0, viscosidad_min=0.45, complejidad=0.25, fidelidad_minima=0.44),  # Green-curry chickpeas (sol 11, Dinner)
    "cheesecake_with_raspberry_jam": Plato(ticks=2, biotinta=4.05, calorias=7290.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Cheesecake with raspberry jam (sol 12, Breakfast)
    "fruit_mix_pineapple_peach_kiwi": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.45, complejidad=0.51, fidelidad_minima=0.53),  # Fruit mix (pineapple, peach, kiwi) (sol 12, Snack)
    "squids_with_black_ink_sauce": Plato(ticks=2, biotinta=5.10, calorias=9180.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Squids with black ink sauce (sol 12, Lunch)
    "chocolate_mousse": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Chocolate mousse (sol 12, Snack)
    "pepperoni_pizza": Plato(ticks=2, biotinta=4.80, calorias=8640.0, viscosidad_min=0.45, complejidad=0.51, fidelidad_minima=0.53),  # Pepperoni pizza (sol 12, Dinner)
    "crepes_with_maple_syrup": Plato(ticks=2, biotinta=3.60, calorias=6480.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Crepes with maple syrup (sol 13, Breakfast)
    "croissant": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Croissant (sol 13, Snack)
    "gnocchi_with_pesto": Plato(ticks=2, biotinta=4.20, calorias=7560.0, viscosidad_min=0.45, complejidad=0.25, fidelidad_minima=0.44),  # Gnocchi with pesto (sol 13, Lunch)
    "oat_cookies": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.60, complejidad=0.25, fidelidad_minima=0.44),  # Oat cookies (sol 13, Snack)
    "hake_wih_brocoli_and_mushroom_sauce": Plato(ticks=2, biotinta=3.60, calorias=6480.0, viscosidad_min=0.25, complejidad=0.38, fidelidad_minima=0.48),  # Hake wih brocoli and mushroom sauce (sol 13, Dinner)
    "natural_yogurt_with_oat_and_applesauce": Plato(ticks=1, biotinta=0.97, calorias=1755.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # Natural yogurt with oat and applesauce (sol 14, Breakfast)
    "ny_roll_with_chocolate_sauce": Plato(ticks=1, biotinta=1.12, calorias=2025.0, viscosidad_min=0.25, complejidad=0.25, fidelidad_minima=0.44),  # NY roll with chocolate sauce (sol 14, Snack)
    "tikka_masala_shrimps_with_rice": Plato(ticks=2, biotinta=5.10, calorias=9180.0, viscosidad_min=0.65, complejidad=0.38, fidelidad_minima=0.48),  # Tikka-masala shrimps with rice (sol 14, Lunch)
    "fruit_mix_mango_grapes_orange": Plato(ticks=1, biotinta=1.35, calorias=2430.0, viscosidad_min=0.45, complejidad=0.51, fidelidad_minima=0.53),  # Fruit mix (mango, grapes, orange) (sol 14, Snack)
    "cheese_burger": Plato(ticks=2, biotinta=5.03, calorias=9045.0, viscosidad_min=0.65, complejidad=0.64, fidelidad_minima=0.57),  # Cheese burger (sol 14, Dinner)
}

# Nombres cortos para mostrar en resumen_platos_ventana() (columna "plato" -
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
    decodifica lo que aparece en resumen_platos_ventana()/columns()["plato"]
    (p.ej. "CheBur" -> "Cheese burger"). El nombre legible se DERIVA del
    slug (guiones bajos -> espacios, primera letra mayuscula) - no es el
    texto literal del documento de origen (que no se guarda en runtime),
    pero es suficiente para identificar el plato sin ambiguedad."""
    return {short: slug.replace("_", " ").capitalize() for slug, short in SHORT_NAMES.items()}


# Plato mas simple primero: es el orden de degradacion cuando el candidato
# programado en el menu no es viable (biotinta insuficiente o viscosidad por
# debajo de su minimo). Los dos platos reales mas pequenos/sencillos del
# catalogo (un unico componente impreso cada uno) - pear_compote_with_cinnamon
# tiene ademas viscosidad_min rebajado a 0.15 (el minimo de todo el catalogo)
# a proposito, para garantizar que SIEMPRE hay algo viable como ultimo recurso,
# igual que el "pure" original.
FALLBACK_ORDER = ("pear_compote_with_cinnamon", "yogurt_bowl_with_granola")

# Cuantos ticks espera la impresora reintentando el plato programado antes
# de rendirse y degradar a FALLBACK_ORDER. Medido empiricamente contra el
# catalogo generico anterior (5 platos, no el real de 75): sin paciencia (0),
# Biotinta_Final_Store nunca supera ~2.5kg de media porque la impresora se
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
# la impresora pasa demasiado tiempo parada esperando. 8 ticks es el punto
# dulce de ese barrido - no se ha re-medido contra el catalogo real de 70
# platos, pero la logica (platos grandes vs paciencia) no depende de cuantos
# platos distintos haya, solo de su rango de tamanos, que es similar.
PATIENCE_TICKS = 8

# Menu rotativo real: 14 soles x 5 comidas/sol (desayuno, snack, comida,
# snack, cena) = 70 huecos, en el mismo orden de servicio que el documento
# de referencia (ver comentario de CATALOGO_INICIAL - el Sol 15 del
# documento se descarta para que coincida con su propio nombre, "14 soles").
MENU_14_SOLES = (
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
MENU = tuple(plato for sol in MENU_14_SOLES for plato in sol)

TEMP_SETPOINT = 60.0
TEMP_TOLERANCE = 20.0        # grados de margen antes de que factor_temperatura llegue a 0
TEMP_HEATING_POWER = 100.0   # W minimos disponibles para que el calentador mantenga el objetivo
TEMP_APPROACH_RATE = 0.08    # calentamiento hacia el objetivo mientras hay potencia (precalentado tipo cabezal real)
TEMP_COOLING_RATE = 0.05     # enfriamiento hacia la temperatura de cabina si falta potencia

VISCOSITY_OPTIMAL = 0.70
VISCOSITY_SIGMA = 0.20
COMPLEXITY_AMPLIFICATION = 2.0   # cuanto amplifican los platos complejos el error de viscosidad

NOZZLE_DEGRADATION_BASE = 0.02    # perdida de eficiencia por plato impreso a complejidad=0
MIN_EFICIENCIA_BOQUILLA = 0.10
NOZZLE_WASTE_BASE = 0.05          # perdida minima de boquilla incluso con boquilla nueva
NOZZLE_WASTE_DEGRADED_FACTOR = 0.25

CONTINGENCY_EFFICIENCY_THRESHOLD = 0.15  # boquilla practicamente inutilizable -> impresora fuera de servicio
CONTINGENCY_RATE = 5.0    # kg/tick de biotinta cruda que la tripulacion consume directamente
CONTINGENCY_YIELD = 0.6   # fraccion de esa biotinta cruda que cuenta como alimento aprovechable

POWER_ACTIVE = 300.0
POWER_IDLE = 100.0  # mantiene el calentador precalentando/sosteniendo el objetivo entre impresiones


class Impresora3D:
    """Controla Impresora3D_Injector: sigue un menu rotativo de 14 soles,
    imprime cada plato a lo largo de varios ticks consumiendo Biotinta_Final
    de forma continua y liberando el plato completo a Food_Store solo al
    terminar, calcula fidelidad geometrica tick a tick (viscosidad x
    complejidad x boquilla x temperatura), rechaza y reintenta en el plato
    de emergencia mas simple (FALLBACK_ORDER[0]) si la fidelidad no llega al
    minimo del plato, degrada la boquilla con cada plato impreso, y entra en
    modo contingencia (la tripulacion consume biotinta cruda directamente)
    si la boquilla esta demasiado degradada."""

    NAME = "impresora_3d"

    def __init__(self, procesado_biotinta, auto_mantenimiento=False, max_ticks_without_mantenimiento=None,
                 patience_ticks=PATIENCE_TICKS):
        self.procesado_biotinta = procesado_biotinta
        self.catalogo = dict(CATALOGO_INICIAL)
        self.patience_ticks = patience_ticks
        self._ticks_esperando = 0

        # --- Impresora ---
        self.eficiencia_boquilla = 1.0
        self.temperatura = TEMP_SETPOINT
        self.ticks_desde_mantenimiento = 0
        self.impresora_activa = False
        # reusable maintenance rule, same pattern as CO2Capturer/FilterCompressor:
        # if auto_mantenimiento=True, apply() runs it on its own; otherwise the
        # orchestrator can query needs_mantenimiento() and decide when. Without
        # either, eficiencia_boquilla only ever degrades and the printer is
        # permanently stuck in contingencia once it crosses the threshold.
        self.max_ticks_without_mantenimiento = max_ticks_without_mantenimiento
        self.auto_mantenimiento = auto_mantenimiento
        # Fallo con duracion propia (ver trigger_nozzle_jam). self._nozzle_jammed
        # suspende el disparo AUTOMATICO por umbral rutinario
        # (max_ticks_without_mantenimiento) mientras este activo - sin esto, el
        # mantenimiento rutinario (cada <=20 ticks por defecto) repararia
        # cualquier atasco casi de inmediato sin importar `duration`, dejando
        # ese parametro sin efecto real (encontrado probando en vivo). Con
        # duration=None (por defecto) el atasco no se repara solo NUNCA -
        # mismo comportamiento que un store leak/capacity loss sin duracion.
        # Con duration dado, se autorrepara exactamente cuando expira ese
        # temporizador, ni antes (rutina suspendida) ni despues. La via manual
        # (llamar a mantenimiento_boquilla() directamente, sin pasar por el
        # chequeo automatico) siempre sigue disponible y tambien la desatasca.
        self._nozzle_jammed = False
        self._nozzle_jam_fault = FaultTimer()

        # --- plato actual ---
        self.plato_en_curso = None
        self.ticks_restantes_plato = 0
        self.fidelidad_plato_actual = 0.0

        # --- metricas acumuladas (desde el inicio de la mision) ---
        self.platos_producidos = 0
        self.platos_rechazados = 0
        self.calorias_totales = 0.0
        self.fidelidad_acumulada = 0.0
        self.biotinta_desperdiciada = 0.0
        self.total_food_producido = 0.0

        # --- ventana (desde el ultimo print_this_tick, ver reset_ventana) ---
        # platos_producidos/platos_rechazados de arriba son necesarios como
        # acumulado real (fidelidad_acumulada los usa para el promedio
        # incremental, ver _finalizar_plato) - con --print-every grande, ver
        # "platos totales: 340" en cada fila dice poco sobre el ritmo actual;
        # estos dos SI se reinician cada vez que simulation.py imprime una
        # fila (mismo patron que maintenance_counts para los eventos de
        # mantenimiento), y son los que aparecen en columns() como "prod"/
        # "rechaz" - cuantos platos, no cuantos en total desde el inicio.
        self.platos_producidos_ventana = 0
        self.platos_rechazados_ventana = 0
        # Desglose por tipo de plato de la ventana (cuantos de cada nombre
        # de plato) - platos_producidos_ventana solo dice CUANTOS, esto
        # dice CUALES; ver resumen_platos_ventana() para el texto que
        # imprime simulation.py.
        self._menu_servido_ventana = {}

        self.contingencia_activa = False
        self.total_biotinta_contingencia = 0.0
        # Cuentan ticks reales (no solo platos completados) - fidel_med/divers/
        # acept se congelan durante contingencia (no hay plato en curso que
        # evaluar), asi que sin esto aceptabilidad_crew() podria seguir
        # marcando un valor alto aunque la impresora lleve la mision entera
        # rota - ver ticks_ratio_contingencia() y su uso en aceptabilidad_crew.
        self.ticks_totales = 0
        self.ticks_contingencia = 0

        self.menu_index = 0
        self._menu_servido = {}
        self._plato_forzado_siguiente = None
        self._acumulado_produccion_plato = 0.0

    # --- catalogo / menu ---

    def transmision_tierra(self, nombre, ticks, biotinta, calorias, viscosidad_min, complejidad, fidelidad_minima):
        """Accion externa: incorpora una receta transmitida desde la Tierra
        al catalogo local, disponible para futuros huecos del menu."""
        self.catalogo[nombre] = Plato(ticks=ticks, biotinta=biotinta, calorias=calorias,
                                       viscosidad_min=viscosidad_min, complejidad=complejidad,
                                       fidelidad_minima=fidelidad_minima)

    def _plato_apto(self, nombre, biotinta_available, viscosidad):
        plato = self.catalogo[nombre]
        return biotinta_available >= plato.biotinta and viscosidad >= plato.viscosidad_min

    def _seleccionar_plato(self, candidato_nombre, biotinta_available, viscosidad):
        """Devuelve el nombre del plato a imprimir. Si el candidato (del
        menu o una reimpresion forzada) no es viable por biotinta
        insuficiente o viscosidad por debajo de su minimo, espera hasta
        patience_ticks reintentando el mismo candidato (dejando que
        Biotinta_Final_Store acumule en vez de degradar de inmediato, ver
        PATIENCE_TICKS) antes de rendirse y degradar al plato mas simple
        disponible (ver FALLBACK_ORDER); si tampoco hay nada viable,
        devuelve None (se queda en pausa, sin gastar paciencia)."""
        if candidato_nombre in self.catalogo and self._plato_apto(candidato_nombre, biotinta_available, viscosidad):
            self._ticks_esperando = 0
            return candidato_nombre

        for fallback in FALLBACK_ORDER:
            if fallback != candidato_nombre and self._plato_apto(fallback, biotinta_available, viscosidad):
                if self._ticks_esperando < self.patience_ticks:
                    self._ticks_esperando += 1
                    return None
                self._ticks_esperando = 0
                return fallback

        return None

    # --- fidelidad / boquilla / temperatura ---

    def _calcular_fidelidad(self, plato, viscosidad):
        """Fidelidad geometrica = 4 factores multiplicados: curva gaussiana
        de viscosidad centrada en el optimo, penalizacion de complejidad que
        amplifica el error de viscosidad, degradacion de boquilla, y
        penalizacion de temperatura fuera de rango."""
        viscosity_error = abs(viscosidad - VISCOSITY_OPTIMAL)
        factor_viscosidad = math.exp(-(viscosity_error ** 2) / (2 * VISCOSITY_SIGMA ** 2))
        factor_complejidad = max(0.0, 1 - plato.complejidad * viscosity_error * COMPLEXITY_AMPLIFICATION)
        factor_boquilla = self.eficiencia_boquilla
        factor_temperatura = max(0.0, 1 - abs(self.temperatura - TEMP_SETPOINT) / TEMP_TOLERANCE)

        fidelidad = factor_viscosidad * factor_complejidad * factor_boquilla * factor_temperatura
        return max(0.0, min(1.0, fidelidad))

    def _degradar_boquilla(self, plato):
        self.eficiencia_boquilla = max(MIN_EFICIENCIA_BOQUILLA,
                                        self.eficiencia_boquilla - NOZZLE_DEGRADATION_BASE * (1 + plato.complejidad))

    def mantenimiento_boquilla(self):
        """Accion de tripulacion: restaura la boquilla al 100%. Via manual
        (llamada directamente, sin pasar por el chequeo automatico de
        apply()) - siempre desatasca tambien un atasco activo, con o sin
        duration, igual que en la vida real una intervencion de la
        tripulacion arreglaria un atasco mecanico, no solo el desgaste
        rutinario."""
        self.eficiencia_boquilla = 1.0
        self.ticks_desde_mantenimiento = 0
        self._nozzle_jammed = False
        self._nozzle_jam_fault.active = False

    def trigger_nozzle_jam(self, target_efficiency=0.12, duration=None):
        """Fuerza un atasco de boquilla: caida INSTANTANEA de eficiencia
        (a diferencia del desgaste gradual por plato de _degradar_boquilla)
        - simula un atasco mecanico puntual en vez de desgaste acumulado.
        0.12 por defecto queda justo por debajo de
        CONTINGENCY_EFFICIENCY_THRESHOLD (0.15), asi que fuerza el modo
        contingencia inmediatamente.

        Mientras `_nozzle_jammed` este activo, apply() suspende el disparo
        AUTOMATICO por umbral rutinario (needs_mantenimiento()) - sin esto,
        el mantenimiento rutinario (cada <=20 ticks por defecto) repararia
        el atasco casi de inmediato sin importar `duration`, dejando ese
        parametro sin efecto real:

        - `duration` (ticks): el atasco se autorrepara solo al expirar esa
          ventana (ver apply()), igual que el resto de fallos con duracion
          del catalogo (under_sterilization, co2 faults...) - ni antes
          (rutina suspendida) ni despues.
        - Sin `duration` (None, por defecto): no se repara solo NUNCA -
          mismo comportamiento que un store leak/capacity loss sin
          duracion. Solo se recupera via mantenimiento_boquilla() llamada
          directamente (accion manual de tripulacion, fuera del chequeo
          automatico)."""
        self.eficiencia_boquilla = max(MIN_EFICIENCIA_BOQUILLA, target_efficiency)
        self._nozzle_jammed = True
        if duration is not None:
            self._nozzle_jam_fault.start(duration)

    def needs_mantenimiento(self):
        """True if, per max_ticks_without_mantenimiento, la boquilla deberia
        mantenerse ahora. Usable both with auto_mantenimiento=True (apply()
        lo consulta solo) and querying it yourself to decide cuando
        mantenerla (p.ej. solo si hay tripulacion libre ese tick)."""
        return (self.max_ticks_without_mantenimiento is not None
                and self.ticks_desde_mantenimiento >= self.max_ticks_without_mantenimiento)

    def _update_temperature(self, cabin_temp, power_available):
        """El calentador se mantiene precalentado de forma continua (como en
        un cabezal de impresora real) mientras haya potencia disponible,
        independientemente de si se esta imprimiendo o no ese tick - a este
        ritmo de produccion los platos duran 1-2 ticks y estan muy
        espaciados, asi que atar el calentamiento a impresora_activa nunca
        le daria tiempo a alcanzar el objetivo."""
        if power_available >= TEMP_HEATING_POWER:
            self.temperatura += (TEMP_SETPOINT - self.temperatura) * TEMP_APPROACH_RATE
        else:
            self.temperatura += (cabin_temp - self.temperatura) * TEMP_COOLING_RATE

    # --- ciclo de vida del plato ---

    def _finalizar_plato(self, plato):
        """Se llama cuando ticks_restantes_plato llega a 0: evalua fidelidad
        final, acepta o rechaza el plato, actualiza metricas y deja la
        impresora lista para el siguiente. Devuelve la masa a enviar a
        Food_Store (0 si se rechaza)."""
        fidelidad = self.fidelidad_plato_actual
        n = self.platos_producidos + self.platos_rechazados
        self.fidelidad_acumulada = (self.fidelidad_acumulada * n + fidelidad) / (n + 1)

        if fidelidad >= plato.fidelidad_minima:
            self.platos_producidos += 1
            self.platos_producidos_ventana += 1
            self.calorias_totales += plato.calorias
            self._menu_servido[self.plato_en_curso] = self._menu_servido.get(self.plato_en_curso, 0) + 1
            self._menu_servido_ventana[self.plato_en_curso] = self._menu_servido_ventana.get(self.plato_en_curso, 0) + 1
            output = self._acumulado_produccion_plato
        else:
            # Rechazado: la masa ya "impresa" de este intento se pierde, y se
            # reintenta inmediatamente en el plato de emergencia mas simple
            # (FALLBACK_ORDER[0]) la siguiente vez que la impresora este
            # libre (sin consumir un hueco nuevo del menu).
            self.platos_rechazados += 1
            self.platos_rechazados_ventana += 1
            self.biotinta_desperdiciada += self._acumulado_produccion_plato
            output = 0.0
            self._plato_forzado_siguiente = FALLBACK_ORDER[0]

        self._degradar_boquilla(plato)

        self.plato_en_curso = None
        self.ticks_restantes_plato = 0
        self._acumulado_produccion_plato = 0.0

        return output

    def apply(self, sim_id, state):
        """Decide el flujo de este tick a partir del estado actual, lo envia
        a BioSim y avanza la maquina de estados de impresion. Call BEFORE
        advance_tick (y despues de ProcesadoBiotinta.apply() en el mismo
        tick, para leer .viscosidad ya actualizada)."""
        # suspendido mientras _nozzle_jammed - ver trigger_nozzle_jam()
        if self.auto_mantenimiento and not self._nozzle_jammed and self.needs_mantenimiento():
            self.mantenimiento_boquilla()

        if self._nozzle_jam_fault.tick():
            self.mantenimiento_boquilla()

        biotinta_available = state["modules"]["Biotinta_Final_Store"]["properties"]["currentLevel"]
        power_available = state["modules"]["General_Power_Store"]["properties"]["currentLevel"]
        cabin_temp = state["modules"]["Crew_Quarters_Environment"]["properties"]["temperature"]
        viscosidad = self.procesado_biotinta.viscosidad

        self._update_temperature(cabin_temp, power_available)

        self.contingencia_activa = self.eficiencia_boquilla <= CONTINGENCY_EFFICIENCY_THRESHOLD
        self.ticks_totales += 1
        if self.contingencia_activa:
            self.ticks_contingencia += 1
        # Cuenta ticks reales transcurridos, no solo ticks activamente
        # imprimiendo - si viviera dentro de la rama de impresion normal (mas
        # abajo), se congelaria en cuanto contingencia_activa fuera True (esa
        # rama nunca se ejecuta en contingencia) y needs_mantenimiento() no
        # podria volver a activarse nunca, dejando la impresora atascada en
        # contingencia para siempre pese a auto_mantenimiento=True.
        self.ticks_desde_mantenimiento += 1

        biotinta_actual = 0.0
        food_output = 0.0

        if self.contingencia_activa:
            self.impresora_activa = False
            self.plato_en_curso = None
            self.ticks_restantes_plato = 0
            biotinta_actual = min(biotinta_available, CONTINGENCY_RATE)
            food_output = biotinta_actual * CONTINGENCY_YIELD
            self.total_biotinta_contingencia += biotinta_actual
        else:
            if self.plato_en_curso is None:
                if self._plato_forzado_siguiente is not None:
                    candidato_nombre = self._plato_forzado_siguiente
                    self._plato_forzado_siguiente = None
                    avanzar_menu = False
                else:
                    candidato_nombre = MENU[self.menu_index % len(MENU)]
                    avanzar_menu = True

                nombre = self._seleccionar_plato(candidato_nombre, biotinta_available, viscosidad)
                if nombre is not None:
                    self.plato_en_curso = nombre
                    self.ticks_restantes_plato = self.catalogo[nombre].ticks
                    self._acumulado_produccion_plato = 0.0
                    if avanzar_menu:
                        self.menu_index += 1

            self.impresora_activa = self.plato_en_curso is not None

            if self.plato_en_curso is not None:
                plato = self.catalogo[self.plato_en_curso]
                biotinta_actual = min(plato.biotinta / plato.ticks, biotinta_available)

                self.fidelidad_plato_actual = self._calcular_fidelidad(plato, viscosidad)

                waste_fraction = NOZZLE_WASTE_BASE + (1 - self.eficiencia_boquilla) * NOZZLE_WASTE_DEGRADED_FACTOR
                produced_this_tick = biotinta_actual * (1 - waste_fraction)
                self.biotinta_desperdiciada += biotinta_actual * waste_fraction
                self._acumulado_produccion_plato += produced_this_tick

                self.ticks_restantes_plato -= 1

                if self.ticks_restantes_plato <= 0:
                    food_output = self._finalizar_plato(plato)

        power_actual = POWER_ACTIVE if self.impresora_activa else POWER_IDLE

        set_flow(sim_id, MODULE, "consumers/Power", power_actual)
        set_flow(sim_id, MODULE, "consumers/Biomass", biotinta_actual)
        # Biotinta_Final_Store es Biomass (ver mezcla_biotinta.py), pero este
        # modulo convierte esa masa en Food real - conversion de tipo que
        # ResourceMover no puede hacer en un solo paso (ver comentario en el
        # XML). El foodProducer real (Food_Store) empareja con este
        # foodConsumer dummy (Impresora3D_Output_Input_Store, near-infinito)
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
        self.total_food_producido += food_out
        return food_out

    # --- metricas derivadas para el resumen de mision ---

    def diversidad_menu(self):
        return len(self._menu_servido)

    def aceptabilidad_crew(self):
        """0.5 diversidad + 0.5 fidelidad, escalado por (1 - fraccion de
        ticks en contingencia) - sin este ultimo factor, un atasco largo
        dejaria diversidad/fidelidad literalmente congeladas (no hay plato
        en curso que evaluar en contingencia, ver apply()), asi que
        aceptabilidad seguiria marcando su ultimo valor "bueno" indefinidamente
        aunque la impresora lleve la mision entera sin producir un plato
        real - encontrado probando en vivo con --nozzle-jam de larga
        duracion."""
        diversidad_norm = self.diversidad_menu() / len(self.catalogo) if self.catalogo else 0.0
        calidad = 0.5 * diversidad_norm + 0.5 * self.fidelidad_acumulada
        fraccion_contingencia = self.ticks_contingencia / self.ticks_totales if self.ticks_totales else 0.0
        return calidad * (1 - fraccion_contingencia)

    def reset_ventana(self):
        """Reinicia platos_producidos_ventana/platos_rechazados_ventana/
        _menu_servido_ventana - llamar justo despues de imprimir una fila
        (mismo patron que maintenance_counts en simulation.py), para que la
        siguiente fila muestre solo lo ocurrido desde ese punto, no el
        acumulado desde el inicio de la mision."""
        self.platos_producidos_ventana = 0
        self.platos_rechazados_ventana = 0
        self._menu_servido_ventana = {}

    def resumen_platos_ventana(self):
        """Texto legible de que platos (y cuantos de cada uno) se han
        servido con exito desde el ultimo reset_ventana() - p.ej.
        'CheBur x3, PeaCom x12'. Usa SHORT_NAMES (nombres completos serian
        ilegibles en una tabla con hasta 70 platos distintos) - ver
        SHORT_NAMES mas arriba para la tabla nombre corto -> nombre
        completo. Cadena vacia si no se ha completado ningun plato en la
        ventana. Para simulation.py: platos_producidos_ventana en columns()
        ya dice CUANTOS platos en total, pero no CUALES - este desglose es
        lo que se pidio ver en vez de/ademas de eso."""
        return ", ".join(f"{SHORT_NAMES.get(nombre, nombre)} x{cuenta}"
                          for nombre, cuenta in self._menu_servido_ventana.items())

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side. prod/rechaz son
        la ventana desde el ultimo reporte (ver reset_ventana), no el
        acumulado de toda la mision - con --print-every grande, "340 platos
        en total" dice poco sobre el ritmo actual (util en consola). prod_tot/
        rechaz_tot SI son el acumulado real desde el inicio - pensados para
        el reporte HTML, donde con el muestreo espaciado la version ventana
        parece "casi nada" en vez de una tendencia creciente real.

        "plato" solia ser una foto instantanea (self.plato_en_curso) - con
        platos de 1-3 ticks y --print-every grande, casi siempre cae en un
        hueco entre platos ("-") o coincide por pura casualidad con el mismo
        plato varias veces (encontrado probando en vivo: un muestreo cada
        200 ticks parecia mostrar SIEMPRE el mismo plato, cuando en
        realidad se habian producido decenas distintos - divers/prod_tot lo
        demuestran, plato simplemente no es la columna donde se ve). Ahora
        es el mismo desglose que resumen_platos_ventana() - lo que
        realmente se ha producido desde el ultimo reporte, no un instante
        aislado. Debe llamarse ANTES de reset_ventana() (ver simulation.py)."""
        return {
            "plato": self.resumen_platos_ventana() or "(ninguno)",
            "fidel": self.fidelidad_plato_actual,
            "boquilla": self.eficiencia_boquilla,
            "temp": self.temperatura,
            "prod": self.platos_producidos_ventana,
            "rechaz": self.platos_rechazados_ventana,
            "prod_tot": self.platos_producidos,
            "rechaz_tot": self.platos_rechazados,
            "fidel_med": self.fidelidad_acumulada,
            "cal": self.calorias_totales,
            "divers": self.diversidad_menu(),
            "acept": self.aceptabilidad_crew(),
            "contin": self.contingencia_activa,
            "jam": self._nozzle_jammed,
        }

    def __repr__(self):
        return format_repr(self, self.columns())
