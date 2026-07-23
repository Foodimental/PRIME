# src/modules/printer_3d.py
import math
from collections import namedtuple

from ..biosim_client import set_flow, read_actual_flow
from ..reporting import format_repr
from .malfunctions import FaultTimer

MODULE = "Printer3D_Injector"

# Final stage of the food chain: prints the homogenized bioink
# (Final_Bioink_Store, see src/modules/bioink_blend.py) into real dishes
# onto Food_Store, the crew's pantry. A single Injector (unlike the
# fermenters/bioink processing, there's no separate climate-control
# Injector - temperature is pure Python state).
#
# Holds a reference to BioinkProcessing (not BioinkBlend) because
# `.viscosity` is computed at the centrifuging stage from the actual
# PHB/protein ratio incorporated - BioinkBlend already follows the same
# pattern for its own bioink quality, see that module.

Dish = namedtuple("Dish", ["ticks", "bioink", "calories", "viscosity_min", "complexity", "fidelity_min"])

# Catalog derived from a real-world reference meal plan (the "14 Sol Meal
# Plan" document - its own name says 14 sols, though its data actually runs
# through Sol 15; only Sol 1-14 is kept, 70 dishes, 14 sols x 5 meals/sol:
# breakfast, snack, lunch, snack, dinner - the document's 5 Sol-15 meals
# are dropped to match the document's own stated name), keeping only the
# components marked "Hybrid" (fungal base + Earth-supplied additives,
# printed) - the same document's "Earth supplied" components (sauces,
# jams, condiments) aren't printed, they're served separately, and don't
# enter this catalog. Per dish: bioink = sum of grams of its Hybrid
# components, scaled x15 (crew) and converted to kg - the document gives
# per-person portions, not per-crew-batch. calories is our own estimate
# (the document gives no kcal), ~1.8 kcal/g of printed mass, a reasonable
# average for mixed prepared food. ticks derives from the mass (kg/2.2,
# capped at 8). viscosity_min/complexity/fidelity_min don't exist in the
# document - they're our own heuristics by dish type (creams/soups/purees
# -> low viscosity; meats/fish -> high; baked goods -> medium-high;
# complexity by number of printed components).
INITIAL_CATALOG = {
    "crepes_with_peanut_butter_and_strawberry_jam": Dish(ticks=1, bioink=3.08, calories=5535.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Crepes with peanut butter and strawberry jam (sol 1, Breakfast)
    "granola_energy_bar": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Granola energy bar (sol 1, Snack)
    "red_curry_chicken_with_rice": Dish(ticks=2, bioink=5.10, calories=9180.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Red-curry chicken with rice (sol 1, Lunch)
    "lemon_mousse": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Lemon mousse (sol 1, Snack)
    "teriyaki_noodles_with_beef_and_mushrooms": Dish(ticks=3, bioink=5.55, calories=9990.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Teriyaki noodles with beef and mushrooms (sol 1, Dinner)
    "oatmeal_with_pineapple_walnuts_and_maple_syrup": Dish(ticks=2, bioink=3.90, calories=7020.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Oatmeal with pineapple, walnuts and maple syrup (sol 2, Breakfast)
    "gingerbread_cookies": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Gingerbread cookies (sol 2, Snack)
    "cod_with_leek_cream_soup": Dish(ticks=3, bioink=6.30, calories=11340.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Cod with leek cream soup (sol 2, Lunch)
    "cannoli": Dish(ticks=1, bioink=0.60, calories=1080.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Cannoli (sol 2, Snack)
    "nuggets_with_tomato_salad": Dish(ticks=3, bioink=5.70, calories=10260.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Nuggets with tomato salad (sol 2, Dinner)
    "banana_pudding": Dish(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Banana pudding (sol 3, Breakfast)
    "cottage_cheese_with_honey": Dish(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Cottage cheese with honey (sol 3, Snack)
    "carbonara_style_farfalle": Dish(ticks=1, bioink=3.12, calories=5616.0, viscosity_min=0.45, complexity=0.38, fidelity_min=0.48),  # Carbonara-style farfalle (sol 3, Lunch)
    "red_velvet_muffin": Dish(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Red velvet muffin (sol 3, Snack)
    "chicken_burrito_with_beans_and_guacamole": Dish(ticks=2, bioink=5.40, calories=9720.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Chicken burrito with beans and guacamole (sol 3, Dinner)
    "brownie": Dish(ticks=2, bioink=4.65, calories=8370.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Brownie (sol 4, Breakfast)
    "parmesan_style_crackers": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Parmesan-style crackers (sol 4, Snack)
    "beef_with_mashed_sweet_potato_and_green_beans": Dish(ticks=3, bioink=6.30, calories=11340.0, viscosity_min=0.25, complexity=0.51, fidelity_min=0.53),  # Beef with mashed sweet potato and green beans (sol 4, Lunch)
    "fruit_mix_strawberries_watermelon_banana": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.45, complexity=0.51, fidelity_min=0.53),  # Fruit mix (strawberries, watermelon, banana) (sol 4, Snack)
    "spicy_chicken_with_carrot_cream": Dish(ticks=3, bioink=5.78, calories=10395.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Spicy chicken with carrot cream (sol 4, Dinner)
    "bacon_with_fried_eggs": Dish(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Bacon with fried eggs (sol 5, Breakfast)
    "hummus_with_carrot_sticks": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Hummus with carrot sticks (sol 5, Snack)
    "ramen_bowl_with_shrimps": Dish(ticks=1, bioink=3.00, calories=5400.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Ramen bowl with shrimps (sol 5, Lunch)
    "banana_energy_bar_with_peanut_butter": Dish(ticks=1, bioink=0.90, calories=1620.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Banana energy bar with peanut butter (sol 5, Snack)
    "tuna_makis_with_wasabi_and_soy_sauce": Dish(ticks=2, bioink=5.40, calories=9720.0, viscosity_min=0.25, complexity=0.51, fidelity_min=0.53),  # Tuna makis with wasabi and soy sauce (sol 5, Dinner)
    "porridge_with_berry_gel": Dish(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Porridge with berry gel (sol 6, Breakfast)
    "white_chocolate_bar": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # White chocolate bar (sol 6, Snack)
    "spanish_style_omelette": Dish(ticks=3, bioink=6.30, calories=11340.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Spanish-style omelette (sol 6, Lunch)
    "falafel_with_yogurt_sauce": Dish(ticks=1, bioink=0.97, calories=1755.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Falafel with yogurt sauce (sol 6, Snack)
    "eggplant_risotto": Dish(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Eggplant risotto (sol 6, Dinner)
    "french_toast_with_iberian_ham": Dish(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # French toast with Iberian ham (sol 7, Breakfast)
    "rice_crackers_with_apricot_jam": Dish(ticks=1, bioink=0.97, calories=1755.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Rice crackers with apricot jam (sol 7, Snack)
    "bbq_ribs_with_mashed_potatoes": Dish(ticks=1, bioink=2.55, calories=4590.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # BBQ ribs with mashed potatoes (sol 7, Lunch)
    "yogurt_bowl_with_granola": Dish(ticks=1, bioink=0.38, calories=675.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Yogurt bowl with granola (sol 7, Snack)
    "cod_with_american_sauce_and_cabbage_salad": Dish(ticks=2, bioink=4.65, calories=8370.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Cod with american sauce and cabbage salad (sol 7, Dinner)
    "sandwich_club": Dish(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Sandwich club (sol 8, Breakfast)
    "cinnamon_roll": Dish(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Cinnamon roll (sol 8, Snack)
    "eggplant_lasagna_with_bechamel_sauce": Dish(ticks=1, bioink=3.00, calories=5400.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Eggplant lasagna with bechamel sauce (sol 8, Lunch)
    "apple_sticks_with_peanut_butter": Dish(ticks=1, bioink=0.90, calories=1620.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Apple sticks with peanut butter (sol 8, Snack)
    "swordfish_with_asparagus": Dish(ticks=3, bioink=5.85, calories=10530.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Swordfish with asparagus (sol 8, Dinner)
    "bagel_with_salmon_and_cream_cheese": Dish(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Bagel with salmon and cream cheese (sol 9, Breakfast)
    "carrot_cake": Dish(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Carrot cake (sol 9, Snack)
    "mac_and_cheese": Dish(ticks=2, bioink=3.90, calories=7020.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Mac and cheese (sol 9, Lunch)
    "grilled_pineapple_with_cinnamon_and_syrup": Dish(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Grilled pineapple with cinnamon and syrup (sol 9, Snack)
    "squid_rings_with_cucumber_salad": Dish(ticks=3, bioink=5.78, calories=10395.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Squid rings with cucumber salad (sol 9, Dinner)
    "waffle_with_honey": Dish(ticks=2, bioink=3.90, calories=7020.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Waffle with honey (sol 10, Breakfast)
    "pear_compote_with_cinnamon": Dish(ticks=1, bioink=0.12, calories=216.0, viscosity_min=0.15, complexity=0.25, fidelity_min=0.44),  # Pear compote with cinnamon (sol 10, Snack)
    "beef_with_carrot_and_peas": Dish(ticks=3, bioink=6.00, calories=10800.0, viscosity_min=0.65, complexity=0.51, fidelity_min=0.53),  # Beef with carrot and peas (sol 10, Lunch)
    "glace_donut": Dish(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Glace donut (sol 10, Snack)
    "salmon_nigiri_with_wasabi_and_soy_sauce": Dish(ticks=3, bioink=5.55, calories=9990.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Salmon nigiri with wasabi and soy sauce (sol 10, Dinner)
    "sausages_and_baked_beans": Dish(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Sausages and baked beans (sol 11, Breakfast)
    "apple_pie": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Apple pie (sol 11, Snack)
    "tagliatelle_with_cheese_sauce": Dish(ticks=2, bioink=3.60, calories=6480.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Tagliatelle with cheese sauce (sol 11, Lunch)
    "pretzle": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Pretzle (sol 11, Snack)
    "green_curry_chickpeas": Dish(ticks=2, bioink=3.90, calories=7020.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Green-curry chickpeas (sol 11, Dinner)
    "cheesecake_with_raspberry_jam": Dish(ticks=2, bioink=4.05, calories=7290.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Cheesecake with raspberry jam (sol 12, Breakfast)
    "fruit_mix_pineapple_peach_kiwi": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.45, complexity=0.51, fidelity_min=0.53),  # Fruit mix (pineapple, peach, kiwi) (sol 12, Snack)
    "squids_with_black_ink_sauce": Dish(ticks=2, bioink=5.10, calories=9180.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Squids with black ink sauce (sol 12, Lunch)
    "chocolate_mousse": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Chocolate mousse (sol 12, Snack)
    "pepperoni_pizza": Dish(ticks=2, bioink=4.80, calories=8640.0, viscosity_min=0.45, complexity=0.51, fidelity_min=0.53),  # Pepperoni pizza (sol 12, Dinner)
    "crepes_with_maple_syrup": Dish(ticks=2, bioink=3.60, calories=6480.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Crepes with maple syrup (sol 13, Breakfast)
    "croissant": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Croissant (sol 13, Snack)
    "gnocchi_with_pesto": Dish(ticks=2, bioink=4.20, calories=7560.0, viscosity_min=0.45, complexity=0.25, fidelity_min=0.44),  # Gnocchi with pesto (sol 13, Lunch)
    "oat_cookies": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.60, complexity=0.25, fidelity_min=0.44),  # Oat cookies (sol 13, Snack)
    "hake_wih_brocoli_and_mushroom_sauce": Dish(ticks=2, bioink=3.60, calories=6480.0, viscosity_min=0.25, complexity=0.38, fidelity_min=0.48),  # Hake wih brocoli and mushroom sauce (sol 13, Dinner)
    "natural_yogurt_with_oat_and_applesauce": Dish(ticks=1, bioink=0.97, calories=1755.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # Natural yogurt with oat and applesauce (sol 14, Breakfast)
    "ny_roll_with_chocolate_sauce": Dish(ticks=1, bioink=1.12, calories=2025.0, viscosity_min=0.25, complexity=0.25, fidelity_min=0.44),  # NY roll with chocolate sauce (sol 14, Snack)
    "tikka_masala_shrimps_with_rice": Dish(ticks=2, bioink=5.10, calories=9180.0, viscosity_min=0.65, complexity=0.38, fidelity_min=0.48),  # Tikka-masala shrimps with rice (sol 14, Lunch)
    "fruit_mix_mango_grapes_orange": Dish(ticks=1, bioink=1.35, calories=2430.0, viscosity_min=0.45, complexity=0.51, fidelity_min=0.53),  # Fruit mix (mango, grapes, orange) (sol 14, Snack)
    "cheese_burger": Dish(ticks=2, bioink=5.03, calories=9045.0, viscosity_min=0.65, complexity=0.64, fidelity_min=0.57),  # Cheese burger (sol 14, Dinner)
}

# Short display names for window_dish_summary() (the "dish" column - see
# columns()) so a breakdown of up to 70 distinct dishes stays readable.
# Rule: first 2 meaningful words (skipping "with", "and", "the", "in", "of",
# "a", "style"), 3 letters from each, capitalized. The one real collision
# (the 3 "fruit_mix_..." dishes) is resolved by hand with an extra letter
# from the 3rd word. The FULL names (catalog keys) remain the real identity
# everywhere else in the code - this is only display text, generated once
# and fixed here as a literal (not at runtime) so the collision resolution
# doesn't depend on live logic.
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
    """{short_name: readable_name} to show alongside the reports - decodes
    what shows up in window_dish_summary()/columns()["dish"] (e.g. "CheBur"
    -> "Cheese burger"). The readable name is DERIVED from the slug
    (underscores -> spaces, first letter capitalized) - it's not the
    source document's literal wording (which isn't kept at runtime), but
    it's enough to identify the dish unambiguously."""
    return {short: slug.replace("_", " ").capitalize() for slug, short in SHORT_NAMES.items()}


# Simplest dish first: this is the degradation order when the menu's
# scheduled candidate isn't viable (insufficient bioink or viscosity below
# its minimum). The two smallest/simplest real dishes in the catalog (a
# single printed component each) - pear_compote_with_cinnamon also has its
# viscosity_min lowered to 0.15 (the whole catalog's floor) on purpose, to
# guarantee there's ALWAYS something viable as a last resort, same as the
# original "puree" fallback.
FALLBACK_ORDER = ("pear_compote_with_cinnamon", "yogurt_bowl_with_granola")

# How many ticks the printer waits retrying the scheduled dish before
# giving up and degrading to FALLBACK_ORDER. Measured empirically against
# the earlier generic catalog (5 dishes, not the real 75): with no patience
# (0), Final_Bioink_Store never exceeds ~2.5kg on average because the
# printer eats whatever's available the instant it arrives - the
# larger/more complex dishes almost never become viable, and the menu gets
# stuck serving only the two FALLBACK_ORDER dishes (divers=2, acceptability
# ~0.59 measured over a 3000-tick run). Sweeping patience 0/3/8/15/30/60
# ticks in that same run: 8 ticks already captures nearly all the
# improvement (divers=4, acceptability 0.83, food_total even *rises*
# slightly versus patience=0 because large dishes waste less nozzle per
# calorie than many small ones) without the buffer spiking (6.1kg average);
# past ~30 ticks the buffer starts accumulating out of control (289kg
# average at 60 ticks) and food_total falls because the printer sits idle
# too long waiting. 8 ticks is the sweet spot of that sweep - not
# re-measured against the real 70-dish catalog, but the logic (large dishes
# vs. patience) doesn't depend on how many distinct dishes exist, only on
# their size spread, which is similar.
PATIENCE_TICKS = 8

# Real rotating menu: 14 sols x 5 meals/sol (breakfast, snack, lunch,
# snack, dinner) = 70 slots, in the same serving order as the reference
# document (see INITIAL_CATALOG's comment - the document's Sol 15 is
# dropped to match its own name, "14 sols").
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
MENU = tuple(dish for sol in MENU_14_SOLS for dish in sol)

TEMP_SETPOINT = 60.0
TEMP_TOLERANCE = 20.0        # degrees of margin before temperature_factor reaches 0
TEMP_HEATING_POWER = 100.0   # minimum W available for the heater to hold the setpoint
TEMP_APPROACH_RATE = 0.08    # heating toward the setpoint while power is available (real-head-style preheat)
TEMP_COOLING_RATE = 0.05     # cooling toward cabin temperature if power is missing

VISCOSITY_OPTIMAL = 0.70
VISCOSITY_SIGMA = 0.20
COMPLEXITY_AMPLIFICATION = 2.0   # how much complex dishes amplify the viscosity error

NOZZLE_DEGRADATION_BASE = 0.02    # efficiency lost per dish printed at complexity=0
MIN_NOZZLE_EFFICIENCY = 0.10
NOZZLE_WASTE_BASE = 0.05          # minimum nozzle waste even with a brand-new nozzle
NOZZLE_WASTE_DEGRADED_FACTOR = 0.25

CONTINGENCY_EFFICIENCY_THRESHOLD = 0.15  # nozzle practically unusable -> printer out of service
CONTINGENCY_RATE = 5.0    # kg/tick of raw bioink the crew consumes directly
CONTINGENCY_YIELD = 0.6   # fraction of that raw bioink counted as usable food

POWER_ACTIVE = 300.0
POWER_IDLE = 100.0  # keeps the heater preheating/holding the setpoint between prints


class Printer3D:
    """Controls Printer3D_Injector: follows a rotating 14-sol menu, prints
    each dish over several ticks by continuously consuming Final_Bioink,
    releasing the completed dish to Food_Store only once it's done,
    computes geometric fidelity tick by tick (viscosity x complexity x
    nozzle x temperature), rejects and retries on the simplest emergency
    dish (FALLBACK_ORDER[0]) if fidelity doesn't reach the dish's own
    minimum, degrades the nozzle with every dish printed, and enters
    contingency mode (the crew consumes raw bioink directly) if the nozzle
    is too degraded."""

    NAME = "printer_3d"

    def __init__(self, bioink_processing, auto_maintenance=False, max_ticks_without_maintenance=None,
                 patience_ticks=PATIENCE_TICKS):
        self.bioink_processing = bioink_processing
        self.catalog = dict(INITIAL_CATALOG)
        self.patience_ticks = patience_ticks
        self._ticks_waiting = 0

        # --- Printer ---
        self.nozzle_efficiency = 1.0
        self.temperature = TEMP_SETPOINT
        self.ticks_since_maintenance = 0
        self.printer_active = False
        # reusable maintenance rule, same pattern as CO2Capturer/FilterCompressor:
        # if auto_maintenance=True, apply() runs it on its own; otherwise the
        # orchestrator can query needs_maintenance() and decide when. Without
        # either, nozzle_efficiency only ever degrades and the printer is
        # permanently stuck in contingency once it crosses the threshold.
        self.max_ticks_without_maintenance = max_ticks_without_maintenance
        self.auto_maintenance = auto_maintenance
        # Fault with its own optional duration (see trigger_nozzle_jam).
        # self._nozzle_jammed suspends the AUTOMATIC routine-threshold
        # trigger (max_ticks_without_maintenance) while it's active -
        # without this, routine maintenance (every <=20 ticks by default)
        # would repair any jam almost immediately regardless of `duration`,
        # leaving that parameter with no real effect (found live). With
        # duration=None (default) the jam NEVER self-repairs - same
        # behavior as a store leak/capacity loss with no duration. With a
        # given duration, it self-repairs exactly when that timer expires,
        # neither earlier (routine suspended) nor later. The manual path
        # (calling maintain_nozzle() directly, bypassing the automatic
        # check) is always still available and also clears the jam.
        self._nozzle_jammed = False
        self._nozzle_jam_fault = FaultTimer()

        # --- current dish ---
        self.current_dish = None
        self.ticks_remaining_dish = 0
        self.current_dish_fidelity = 0.0

        # --- accumulated metrics (since mission start) ---
        self.dishes_produced = 0
        self.dishes_rejected = 0
        self.total_calories = 0.0
        self.accumulated_fidelity = 0.0
        self.bioink_wasted = 0.0
        self.total_food_produced = 0.0

        # --- window (since the last print_this_tick, see reset_window) ---
        # dishes_produced/dishes_rejected above are needed as the real
        # running total (accumulated_fidelity uses them for the incremental
        # average, see _finalize_dish) - with a large --print-every, seeing
        # "340 total dishes" on every row says little about the current
        # pace; these two DO reset every time simulation.py prints a row
        # (same pattern as maintenance_counts for maintenance events), and
        # are what show up in columns() as "prod"/"reject" - how many
        # dishes, not the running total since mission start.
        self.dishes_produced_window = 0
        self.dishes_rejected_window = 0
        # Per-dish-type breakdown of the window (how many of each dish
        # name) - dishes_produced_window only says HOW MANY, this says
        # WHICH ONES; see window_dish_summary() for the text
        # simulation.py prints.
        self._menu_served_window = {}

        self.contingency_active = False
        self.total_contingency_bioink = 0.0
        # Count real elapsed ticks (not just completed dishes) - fidel_med/
        # divers/accept freeze during contingency (there's no in-progress
        # dish to evaluate), so without this crew_acceptability() could
        # keep reporting a high value even after the printer has spent the
        # whole rest of the mission broken - see their use in
        # crew_acceptability below.
        self.total_ticks = 0
        self.contingency_ticks = 0

        self.menu_index = 0
        self._menu_served = {}
        self._forced_next_dish = None
        self._accumulated_dish_production = 0.0

    # --- catalog / menu ---

    def earth_transmission(self, name, ticks, bioink, calories, viscosity_min, complexity, fidelity_min):
        """External action: adds a recipe transmitted from Earth to the
        local catalog, available for future menu slots."""
        self.catalog[name] = Dish(ticks=ticks, bioink=bioink, calories=calories,
                                       viscosity_min=viscosity_min, complexity=complexity,
                                       fidelity_min=fidelity_min)

    def _dish_eligible(self, name, bioink_available, viscosity):
        dish = self.catalog[name]
        return bioink_available >= dish.bioink and viscosity >= dish.viscosity_min

    def _select_dish(self, candidate_name, bioink_available, viscosity):
        """Returns the name of the dish to print. If the candidate (from the
        menu or a forced reprint) isn't viable due to insufficient bioink or
        viscosity below its minimum, waits up to patience_ticks retrying the
        same candidate (letting Final_Bioink_Store accumulate instead of
        degrading immediately, see PATIENCE_TICKS) before giving up and
        degrading to the simplest available dish (see FALLBACK_ORDER); if
        nothing is viable either, returns None (stays paused, without
        spending patience)."""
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

    # --- fidelity / nozzle / temperature ---

    def _calculate_fidelity(self, dish, viscosity):
        """Geometric fidelity = 4 factors multiplied together: a Gaussian
        viscosity curve centered on the optimum, a complexity penalty that
        amplifies the viscosity error, nozzle degradation, and a penalty
        for temperature outside its range."""
        viscosity_error = abs(viscosity - VISCOSITY_OPTIMAL)
        viscosity_factor = math.exp(-(viscosity_error ** 2) / (2 * VISCOSITY_SIGMA ** 2))
        complexity_factor = max(0.0, 1 - dish.complexity * viscosity_error * COMPLEXITY_AMPLIFICATION)
        nozzle_factor = self.nozzle_efficiency
        temperature_factor = max(0.0, 1 - abs(self.temperature - TEMP_SETPOINT) / TEMP_TOLERANCE)

        fidelity = viscosity_factor * complexity_factor * nozzle_factor * temperature_factor
        return max(0.0, min(1.0, fidelity))

    def _degrade_nozzle(self, dish):
        self.nozzle_efficiency = max(MIN_NOZZLE_EFFICIENCY,
                                        self.nozzle_efficiency - NOZZLE_DEGRADATION_BASE * (1 + dish.complexity))

    def maintain_nozzle(self):
        """Crew action: restores the nozzle to 100%. Manual path (called
        directly, bypassing apply()'s automatic check) - also always
        clears an active jam, with or without a duration, same as in real
        life a crew intervention would fix a mechanical jam, not just
        routine wear."""
        self.nozzle_efficiency = 1.0
        self.ticks_since_maintenance = 0
        self._nozzle_jammed = False
        self._nozzle_jam_fault.active = False

    def trigger_nozzle_jam(self, target_efficiency=0.12, duration=None):
        """Forces a nozzle jam: an INSTANTANEOUS efficiency drop (unlike the
        gradual per-dish wear in _degrade_nozzle) - simulates a one-off
        mechanical jam rather than accumulated use. The default (0.12) sits
        just below CONTINGENCY_EFFICIENCY_THRESHOLD (0.15), so it forces
        contingency mode immediately.

        While `_nozzle_jammed` is active, apply() suspends the AUTOMATIC
        routine-threshold trigger (needs_maintenance()) - without this,
        routine maintenance (every <=20 ticks by default) would repair the
        jam almost immediately regardless of `duration`, leaving that
        parameter with no real effect:

        - `duration` given (ticks): the jam self-repairs once that window
          expires (see apply()), same as the rest of the fault catalog's
          duration-based faults (under_sterilization, co2 faults...) -
          neither earlier (routine suspended) nor later.
        - `duration=None` (default): never repairs on its own - same
          behavior as a store leak/capacity loss with no duration. Only
          recovers via maintain_nozzle() called directly (a manual crew
          action, outside the automatic check)."""
        self.nozzle_efficiency = max(MIN_NOZZLE_EFFICIENCY, target_efficiency)
        self._nozzle_jammed = True
        if duration is not None:
            self._nozzle_jam_fault.start(duration)

    def needs_maintenance(self):
        """True if, per max_ticks_without_maintenance, the nozzle should
        be serviced now. Usable both with auto_maintenance=True (apply()
        checks it on its own) and by querying it yourself to decide when
        to service it (e.g. only if crew is free that tick)."""
        return (self.max_ticks_without_maintenance is not None
                and self.ticks_since_maintenance >= self.max_ticks_without_maintenance)

    def _update_temperature(self, cabin_temp, power_available):
        """The heater stays continuously preheated (like a real printer
        head) whenever power is available, regardless of whether it's
        printing that tick or not - at this production pace dishes take
        1-2 ticks and are widely spaced, so tying the heating to
        printer_active would never give it time to reach the setpoint."""
        if power_available >= TEMP_HEATING_POWER:
            self.temperature += (TEMP_SETPOINT - self.temperature) * TEMP_APPROACH_RATE
        else:
            self.temperature += (cabin_temp - self.temperature) * TEMP_COOLING_RATE

    # --- dish lifecycle ---

    def _finalize_dish(self, dish):
        """Called when ticks_remaining_dish reaches 0: evaluates final
        fidelity, accepts or rejects the dish, updates metrics and leaves
        the printer ready for the next one. Returns the mass to send to
        Food_Store (0 if rejected)."""
        fidelity = self.current_dish_fidelity
        n = self.dishes_produced + self.dishes_rejected
        self.accumulated_fidelity = (self.accumulated_fidelity * n + fidelity) / (n + 1)

        if fidelity >= dish.fidelity_min:
            self.dishes_produced += 1
            self.dishes_produced_window += 1
            self.total_calories += dish.calories
            self._menu_served[self.current_dish] = self._menu_served.get(self.current_dish, 0) + 1
            self._menu_served_window[self.current_dish] = self._menu_served_window.get(self.current_dish, 0) + 1
            output = self._accumulated_dish_production
        else:
            # Rejected: this attempt's already-"printed" mass is lost, and
            # it's retried immediately on the simplest emergency dish
            # (FALLBACK_ORDER[0]) the next time the printer is free
            # (without consuming a new menu slot).
            self.dishes_rejected += 1
            self.dishes_rejected_window += 1
            self.bioink_wasted += self._accumulated_dish_production
            output = 0.0
            self._forced_next_dish = FALLBACK_ORDER[0]

        self._degrade_nozzle(dish)

        self.current_dish = None
        self.ticks_remaining_dish = 0
        self._accumulated_dish_production = 0.0

        return output

    def apply(self, sim_id, state):
        """Decides this tick's flow from the current state, sends it to
        BioSim, and advances the printing state machine. Call BEFORE
        advance_tick (and after BioinkProcessing.apply() in the same tick,
        so .viscosity is already up to date)."""
        # suspended while _nozzle_jammed - see trigger_nozzle_jam()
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
        # Counts real elapsed ticks, not just ticks actively printing - if
        # it lived inside the normal-printing branch below, it would freeze
        # as soon as contingency_active became True (that branch never runs
        # in contingency) and needs_maintenance() could never trigger
        # again, leaving the printer stuck in contingency forever despite
        # auto_maintenance=True.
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
                    advance_menu = False
                else:
                    candidate_name = MENU[self.menu_index % len(MENU)]
                    advance_menu = True

                name = self._select_dish(candidate_name, bioink_available, viscosity)
                if name is not None:
                    self.current_dish = name
                    self.ticks_remaining_dish = self.catalog[name].ticks
                    self._accumulated_dish_production = 0.0
                    if advance_menu:
                        self.menu_index += 1

            self.printer_active = self.current_dish is not None

            if self.current_dish is not None:
                dish = self.catalog[self.current_dish]
                bioink_actual = min(dish.bioink / dish.ticks, bioink_available)

                self.current_dish_fidelity = self._calculate_fidelity(dish, viscosity)

                waste_fraction = NOZZLE_WASTE_BASE + (1 - self.nozzle_efficiency) * NOZZLE_WASTE_DEGRADED_FACTOR
                produced_this_tick = bioink_actual * (1 - waste_fraction)
                self.bioink_wasted += bioink_actual * waste_fraction
                self._accumulated_dish_production += produced_this_tick

                self.ticks_remaining_dish -= 1

                if self.ticks_remaining_dish <= 0:
                    food_output = self._finalize_dish(dish)

        power_actual = POWER_ACTIVE if self.printer_active else POWER_IDLE

        set_flow(sim_id, MODULE, "consumers/Power", power_actual)
        set_flow(sim_id, MODULE, "consumers/Biomass", bioink_actual)
        # Final_Bioink_Store is Biomass (see bioink_blend.py), but this
        # module converts that mass into real Food - a type conversion
        # ResourceMover can't do in a single step (see the comment in the
        # XML). The real foodProducer (Food_Store) is paired with this
        # dummy foodConsumer (Printer3D_Output_Input_Store, near-infinite)
        # set to the same food_output, so BioSim pushes exactly what the
        # printing logic computed.
        set_flow(sim_id, MODULE, "consumers/Food", food_output)
        set_flow(sim_id, MODULE, "producers/Food", food_output)

        return power_actual

    def record_result(self, state):
        """Updates production metrics from the state read AFTER
        advance_tick. Returns the mass of food actually delivered to
        Food_Store."""
        food_out = read_actual_flow(state, MODULE, "producers", "Food")
        self.total_food_produced += food_out
        return food_out

    # --- metrics derived for the mission summary ---

    def menu_diversity(self):
        return len(self._menu_served)

    def crew_acceptability(self):
        """0.5 diversity + 0.5 fidelity, scaled by (1 - fraction of ticks in
        contingency) - without this last factor, a long jam would leave
        diversity/fidelity literally frozen (there's no in-progress dish to
        evaluate in contingency, see apply()), so acceptability would keep
        reporting its last "good" value indefinitely even after the printer
        spent the whole rest of the mission without producing a real dish -
        found live testing a long-duration --nozzle-jam."""
        diversity_norm = self.menu_diversity() / len(self.catalog) if self.catalog else 0.0
        quality = 0.5 * diversity_norm + 0.5 * self.accumulated_fidelity
        contingency_fraction = self.contingency_ticks / self.total_ticks if self.total_ticks else 0.0
        return quality * (1 - contingency_fraction)

    def reset_window(self):
        """Resets dishes_produced_window/dishes_rejected_window/
        _menu_served_window - call right after printing a row (same pattern
        as maintenance_counts in simulation.py), so the next row shows only
        what happened since that point, not the accumulated total since
        mission start."""
        self.dishes_produced_window = 0
        self.dishes_rejected_window = 0
        self._menu_served_window = {}

    def window_dish_summary(self):
        """Readable text of which dishes (and how many of each) have been
        served successfully since the last reset_window() - e.g.
        'CheBur x3, PeaCom x12'. Uses SHORT_NAMES (full names would be
        unreadable in a table with up to 70 distinct dishes) - see
        SHORT_NAMES above for the short-name -> full-name table. Empty
        string if no dish has been completed in the window. For
        simulation.py: dishes_produced_window in columns() already says HOW
        MANY dishes in total, but not WHICH ONES - this breakdown is what
        was asked to see instead of/in addition to that."""
        return ", ".join(f"{SHORT_NAMES.get(name, name)} x{count}"
                          for name, count in self._menu_served_window.items())

    def columns(self):
        """Named metrics for tabular reporting (see src/reporting.py). Short
        keys on purpose: printed as column headers, kept readable when
        several modules' columns are combined side by side. prod/reject are
        the window since the last report (see reset_window), not the whole
        mission's accumulated total - with a large --print-every, "340
        dishes total" says little about the current pace (useful on the
        console). prod_tot/reject_tot ARE the real accumulated total since
        the start - meant for the HTML report, where with spaced-out
        sampling the window version looks like "almost nothing" instead of
        a real growing trend.

        "dish" used to be an instantaneous snapshot (self.current_dish) -
        with 1-3 tick dishes and a large --print-every, it almost always
        landed in a gap between dishes ("-") or coincided by pure chance
        with the same dish several times (found live testing: sampling
        every 200 ticks seemed to ALWAYS show the same dish, when in
        reality dozens of different ones had been produced - divers/
        prod_tot prove it, dish simply wasn't the column where it showed).
        Now it's the same breakdown as window_dish_summary() - what was
        actually produced since the last report, not an isolated instant.
        Must be called BEFORE reset_window() (see simulation.py)."""
        return {
            "dish": self.window_dish_summary() or "(none)",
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
