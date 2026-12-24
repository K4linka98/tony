"""Blocos do Minecraft 1.12 e anteriores: número + "meta" -> nome moderno do bloco (só consulta).

Até o 1.12 cada bloco era guardado como um NÚMERO (1 = pedra, 98 = tijolo de pedra...) e um
"meta" de 0 a 15 com a variação (98 com meta 2 = tijolo de pedra RACHADO). Mundos antigos que
nunca foram reabertos num jogo novo ainda têm chunks assim. legacy_state traduz cada par para o
texto que o jogo atual usa, ex.: "minecraft:cracked_stone_bricks".
"""

from __future__ import annotations

COLORS = ("white", "orange", "magenta", "light_blue", "yellow", "lime", "pink", "gray",
          "light_gray", "cyan", "purple", "blue", "brown", "green", "red", "black")
WOODS = ("oak", "spruce", "birch", "jungle", "acacia", "dark_oak")
OLD_WOODS = ("oak", "spruce", "birch", "jungle")  # troncos/folhas número 17 e 18
NEW_WOODS = ("acacia", "dark_oak")                # troncos/folhas número 162 e 161
TALL_PLANTS = ("sunflower", "lilac", "tall_grass", "large_fern", "rose_bush", "peony")
# Escadas: os 2 bits de baixo do meta dizem para onde ela sobe; o bit de valor 4 = de cabeça para baixo.
STAIR_FACING = ("east", "west", "south", "north")
FACING_BITS = 3
UPSIDE_DOWN_BIT = 4
# Lajes: os 3 bits de baixo dizem o material; o bit de valor 8 = laje encostada em cima.
SLAB_KIND_BITS = 7
TOP_SLAB_BIT = 8
# Troncos: bits 2-3 dizem o eixo (0 em pé, 1 deitado em x, 2 deitado em z, 3 = casca nos 6 lados).
LOG_AXIS_SHIFT = 2
LOG_ALL_BARK = 3
LOG_AXES = ("y", "x", "z")
SHULKER_FIRST, GLAZED_FIRST = 219, 235  # 16 cores seguidas a partir destes números
# Tochas: meta 1 a 4 = presa na parede (virada para leste, oeste, sul, norte); outro = em pé no chão.
TORCH_FACING = {1: "east", 2: "west", 3: "south", 4: "north"}
TORCHES = {50: ("torch", "wall_torch", ""), 75: ("redstone_torch", "redstone_wall_torch", "false"),
           76: ("redstone_torch", "redstone_wall_torch", "true")}  # 75 = apagada, 76 = acesa

# Blocos sem variação (o meta não muda o nome).
SIMPLE = {
    0: "air", 2: "grass_block", 4: "cobblestone", 7: "bedrock", 8: "water", 9: "water",
    10: "lava", 11: "lava", 13: "gravel", 14: "gold_ore", 15: "iron_ore", 16: "coal_ore",
    19: "sponge", 20: "glass", 21: "lapis_ore", 22: "lapis_block", 23: "dispenser",
    25: "note_block", 26: "red_bed", 27: "powered_rail", 28: "detector_rail",
    29: "sticky_piston", 30: "cobweb", 32: "dead_bush", 33: "piston", 34: "piston_head",
    36: "moving_piston", 37: "dandelion", 39: "brown_mushroom", 40: "red_mushroom",
    41: "gold_block", 42: "iron_block", 45: "bricks", 46: "tnt", 47: "bookshelf",
    48: "mossy_cobblestone", 49: "obsidian", 51: "fire", 52: "spawner",
    54: "chest", 55: "redstone_wire", 56: "diamond_ore", 57: "diamond_block",
    58: "crafting_table", 59: "wheat", 60: "farmland", 61: "furnace", 62: "furnace",
    63: "oak_sign", 64: "oak_door", 65: "ladder", 66: "rail", 68: "oak_wall_sign",
    69: "lever", 70: "stone_pressure_plate", 71: "iron_door", 72: "oak_pressure_plate",
    73: "redstone_ore", 74: "redstone_ore",
    77: "stone_button", 78: "snow", 79: "ice", 80: "snow_block", 81: "cactus", 82: "clay",
    83: "sugar_cane", 84: "jukebox", 85: "oak_fence", 86: "carved_pumpkin",
    87: "netherrack", 88: "soul_sand", 89: "glowstone", 90: "nether_portal",
    91: "jack_o_lantern", 92: "cake", 93: "repeater", 94: "repeater", 96: "oak_trapdoor",
    99: "brown_mushroom_block", 100: "red_mushroom_block", 101: "iron_bars",
    102: "glass_pane", 103: "melon", 104: "pumpkin_stem", 105: "melon_stem", 106: "vine",
    107: "oak_fence_gate", 110: "mycelium", 111: "lily_pad", 112: "nether_bricks",
    113: "nether_brick_fence", 115: "nether_wart", 116: "enchanting_table",
    117: "brewing_stand", 118: "cauldron", 119: "end_portal", 120: "end_portal_frame",
    121: "end_stone", 122: "dragon_egg", 123: "redstone_lamp", 124: "redstone_lamp",
    127: "cocoa", 129: "emerald_ore", 130: "ender_chest", 131: "tripwire_hook",
    132: "tripwire", 133: "emerald_block", 137: "command_block", 138: "beacon",
    140: "flower_pot", 141: "carrots", 142: "potatoes", 143: "oak_button",
    144: "skeleton_skull", 145: "anvil", 146: "trapped_chest",
    147: "light_weighted_pressure_plate", 148: "heavy_weighted_pressure_plate",
    149: "comparator", 150: "comparator", 151: "daylight_detector", 152: "redstone_block",
    153: "nether_quartz_ore", 154: "hopper", 157: "activator_rail", 158: "dropper",
    165: "slime_block", 166: "barrier", 167: "iron_trapdoor", 169: "sea_lantern",
    170: "hay_block", 172: "terracotta", 173: "coal_block", 174: "packed_ice",
    176: "white_banner", 177: "white_wall_banner", 178: "daylight_detector",
    183: "spruce_fence_gate", 184: "birch_fence_gate", 185: "jungle_fence_gate",
    186: "dark_oak_fence_gate", 187: "acacia_fence_gate", 188: "spruce_fence",
    189: "birch_fence", 190: "jungle_fence", 191: "dark_oak_fence", 192: "acacia_fence",
    193: "spruce_door", 194: "birch_door", 195: "jungle_door", 196: "acacia_door",
    197: "dark_oak_door", 198: "end_rod", 199: "chorus_plant", 200: "chorus_flower",
    201: "purpur_block", 202: "purpur_pillar", 206: "end_stone_bricks", 207: "beetroots",
    208: "dirt_path", 209: "end_gateway", 210: "repeating_command_block",
    211: "chain_command_block", 212: "frosted_ice", 213: "magma_block",
    214: "nether_wart_block", 215: "red_nether_bricks", 216: "bone_block",
    217: "structure_void", 218: "observer", 255: "structure_block",
}

# Blocos em que o meta escolhe a variação (posição na tupla = meta).
BY_META = {
    1: ("stone", "granite", "polished_granite", "diorite", "polished_diorite", "andesite",
        "polished_andesite"),
    3: ("dirt", "coarse_dirt", "podzol"),
    5: tuple(f"{w}_planks" for w in WOODS),
    12: ("sand", "red_sand"),
    24: ("sandstone", "chiseled_sandstone", "cut_sandstone"),
    31: ("dead_bush", "short_grass", "fern"),
    35: tuple(f"{c}_wool" for c in COLORS),
    38: ("poppy", "blue_orchid", "allium", "azure_bluet", "red_tulip", "orange_tulip",
         "white_tulip", "pink_tulip", "oxeye_daisy"),
    95: tuple(f"{c}_stained_glass" for c in COLORS),
    97: ("infested_stone", "infested_cobblestone", "infested_stone_bricks",
         "infested_mossy_stone_bricks", "infested_cracked_stone_bricks",
         "infested_chiseled_stone_bricks"),
    98: ("stone_bricks", "mossy_stone_bricks", "cracked_stone_bricks", "chiseled_stone_bricks"),
    139: ("cobblestone_wall", "mossy_cobblestone_wall"),
    155: ("quartz_block", "chiseled_quartz_block", "quartz_pillar", "quartz_pillar", "quartz_pillar"),
    159: tuple(f"{c}_terracotta" for c in COLORS),
    160: tuple(f"{c}_stained_glass_pane" for c in COLORS),
    168: ("prismarine", "prismarine_bricks", "dark_prismarine"),
    171: tuple(f"{c}_carpet" for c in COLORS),
    179: ("red_sandstone", "chiseled_red_sandstone", "cut_red_sandstone"),
    251: tuple(f"{c}_concrete" for c in COLORS),
    252: tuple(f"{c}_concrete_powder" for c in COLORS),
}

STAIRS = {53: "oak_stairs", 67: "cobblestone_stairs", 108: "brick_stairs",
          109: "stone_brick_stairs", 114: "nether_brick_stairs", 128: "sandstone_stairs",
          134: "spruce_stairs", 135: "birch_stairs", 136: "jungle_stairs",
          156: "quartz_stairs", 163: "acacia_stairs", 164: "dark_oak_stairs",
          180: "red_sandstone_stairs", 203: "purpur_stairs"}
STONE_SLABS = ("smooth_stone_slab", "sandstone_slab", "petrified_oak_slab", "cobblestone_slab",
               "brick_slab", "stone_brick_slab", "nether_brick_slab", "quartz_slab")
# Lajes duplas de pedra que no jogo novo viraram um bloco inteiro.
DOUBLE_STONE_FULL = {8: "smooth_stone", 9: "smooth_sandstone", 15: "smooth_quartz"}
# Outras lajes: número -> (nome, é dupla?).
OTHER_SLABS = {181: ("red_sandstone_slab", True), 182: ("red_sandstone_slab", False),
               204: ("purpur_slab", True), 205: ("purpur_slab", False)}


def _slab(name: str, meta: int, double: bool) -> str:
    kind = "double" if double else ("top" if meta & TOP_SLAB_BIT else "bottom")
    return f"minecraft:{name}[type={kind}]"


def _log(kinds: tuple[str, ...], meta: int) -> str:
    axis = meta >> LOG_AXIS_SHIFT
    kind = kinds[(meta & FACING_BITS) % len(kinds)]
    if axis == LOG_ALL_BARK:
        return f"minecraft:{kind}_wood"
    return f"minecraft:{kind}_log[axis={LOG_AXES[axis]}]"


# Blocos em que bits do meta viram propriedades (lajes, escadas, troncos) ou o tipo (folhas, mudas).
def _shaped(block_id: int, meta: int) -> str | None:
    if block_id in TORCHES:
        floor, wall, lit = TORCHES[block_id]
        props = [f"facing={TORCH_FACING[meta]}"] if meta in TORCH_FACING else []
        props += [f"lit={lit}"] if lit else []
        name = wall if meta in TORCH_FACING else floor
        return f"minecraft:{name}[{','.join(props)}]" if props else f"minecraft:{name}"
    if block_id in STAIRS:
        half = "top" if meta & UPSIDE_DOWN_BIT else "bottom"
        return f"minecraft:{STAIRS[block_id]}[facing={STAIR_FACING[meta & FACING_BITS]},half={half}]"
    if block_id == 44:
        return _slab(STONE_SLABS[meta & SLAB_KIND_BITS], meta, False)
    if block_id == 43:
        full = DOUBLE_STONE_FULL.get(meta)
        return f"minecraft:{full}" if full else _slab(STONE_SLABS[meta & SLAB_KIND_BITS], meta, True)
    if block_id in (125, 126):
        return _slab(f"{WOODS[(meta & SLAB_KIND_BITS) % len(WOODS)]}_slab", meta, block_id == 125)
    if block_id in OTHER_SLABS:
        name, double = OTHER_SLABS[block_id]
        return _slab(name, meta, double)
    if block_id in (17, 162):
        return _log(OLD_WOODS if block_id == 17 else NEW_WOODS, meta)
    if block_id in (18, 161):
        kinds = OLD_WOODS if block_id == 18 else NEW_WOODS
        return f"minecraft:{kinds[(meta & FACING_BITS) % len(kinds)]}_leaves"
    if block_id == 6:
        return f"minecraft:{WOODS[(meta & SLAB_KIND_BITS) % len(WOODS)]}_sapling"
    if block_id == 175:
        return "minecraft:" + TALL_PLANTS[(meta & SLAB_KIND_BITS) % len(TALL_PLANTS)]
    if SHULKER_FIRST <= block_id < SHULKER_FIRST + len(COLORS):
        return f"minecraft:{COLORS[block_id - SHULKER_FIRST]}_shulker_box"
    if GLAZED_FIRST <= block_id < GLAZED_FIRST + len(COLORS):
        return f"minecraft:{COLORS[block_id - GLAZED_FIRST]}_glazed_terracotta"
    return None


def legacy_state(block_id: int, meta: int) -> str:
    """Texto moderno do bloco 1.12 (número, meta); 'legacy:<número>:<meta>' quando não é conhecido."""
    if block_id in SIMPLE:
        return "minecraft:" + SIMPLE[block_id]
    if block_id in BY_META:
        names = BY_META[block_id]
        return "minecraft:" + names[meta] if meta < len(names) else f"legacy:{block_id}:{meta}"
    return _shaped(block_id, meta) or f"legacy:{block_id}:{meta}"
