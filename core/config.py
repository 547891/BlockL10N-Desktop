"""配置与术语表存储。"""
from __future__ import annotations

import copy
from .util import GLOSSARY_FILE, SETTINGS_FILE, read_json, write_json

DEFAULT_SETTINGS = {
    "base_url": "https://api.openai.com/v1",
    "api_key": "",
    "model": "gpt-4o-mini",
    "temperature": 0.2,
    "max_tokens": 8192,
    "timeout": 300,
    "concurrency": 3,
    "batch_chars": 2400,
    "review_pass": True,
    "auto_glossary": True,
    "json_mode": True,
    "target_lang": "zh_CN",
    "extra_prompt": "",
}

# 我的世界官方中文译名（常用高频），会注入提示词，保证术语统一。
BUILTIN_GLOSSARY: list[dict] = [
    {"en": "Minecraft", "zh": "我的世界"},
    {"en": "Creeper", "zh": "苦力怕"},
    {"en": "Enderman", "zh": "末影人"},
    {"en": "Ender Dragon", "zh": "末影龙"},
    {"en": "Nether", "zh": "下界"},
    {"en": "The End", "zh": "末地"},
    {"en": "Overworld", "zh": "主世界"},
    {"en": "Wither", "zh": "凋灵"},
    {"en": "Redstone", "zh": "红石"},
    {"en": "Enchantment", "zh": "附魔"},
    {"en": "Experience", "zh": "经验"},
    {"en": "Crafting Table", "zh": "工作台"},
    {"en": "Furnace", "zh": "熔炉"},
    {"en": "Blast Furnace", "zh": "高炉"},
    {"en": "Smoker", "zh": "烟熏炉"},
    {"en": "Chest", "zh": "箱子"},
    {"en": "Barrel", "zh": "木桶"},
    {"en": "Shulker Box", "zh": "潜影盒"},
    {"en": "Hopper", "zh": "漏斗"},
    {"en": "Dispenser", "zh": "发射器"},
    {"en": "Dropper", "zh": "投掷器"},
    {"en": "Piston", "zh": "活塞"},
    {"en": "Observer", "zh": "侦测器"},
    {"en": "Repeater", "zh": "红石中继器"},
    {"en": "Comparator", "zh": "红石比较器"},
    {"en": "Beacon", "zh": "信标"},
    {"en": "Anvil", "zh": "铁砧"},
    {"en": "Brewing Stand", "zh": "酿造台"},
    {"en": "Campfire", "zh": "营火"},
    {"en": "Jukebox", "zh": "唱片机"},
    {"en": "Note Block", "zh": "音符盒"},
    {"en": "Sword", "zh": "剑"},
    {"en": "Pickaxe", "zh": "镐"},
    {"en": "Axe", "zh": "斧"},
    {"en": "Shovel", "zh": "锹"},
    {"en": "Hoe", "zh": "锄"},
    {"en": "Helmet", "zh": "头盔"},
    {"en": "Chestplate", "zh": "胸甲"},
    {"en": "Leggings", "zh": "护腿"},
    {"en": "Boots", "zh": "靴子"},
    {"en": "Bow", "zh": "弓"},
    {"en": "Crossbow", "zh": "弩"},
    {"en": "Trident", "zh": "三叉戟"},
    {"en": "Shield", "zh": "盾牌"},
    {"en": "Arrow", "zh": "箭"},
    {"en": "Elytra", "zh": "鞘翅"},
    {"en": "Totem of Undying", "zh": "不死图腾"},
    {"en": "Potion", "zh": "药水"},
    {"en": "Splash Potion", "zh": "喷溅药水"},
    {"en": "Lingering Potion", "zh": "滞留药水"},
    {"en": "Bucket", "zh": "桶"},
    {"en": "Boat", "zh": "船"},
    {"en": "Minecart", "zh": "矿车"},
    {"en": "Sign", "zh": "告示牌"},
    {"en": "Written Book", "zh": "成书"},
    {"en": "Writable Book", "zh": "书与笔"},
    {"en": "Compass", "zh": "指南针"},
    {"en": "Clock", "zh": "时钟"},
    {"en": "Bed", "zh": "床"},
    {"en": "Torch", "zh": "火把"},
    {"en": "Lantern", "zh": "灯笼"},
    {"en": "Glass", "zh": "玻璃"},
    {"en": "Wool", "zh": "羊毛"},
    {"en": "Planks", "zh": "木板"},
    {"en": "Log", "zh": "原木"},
    {"en": "Leaves", "zh": "树叶"},
    {"en": "Dirt", "zh": "泥土"},
    {"en": "Stone", "zh": "石头"},
    {"en": "Cobblestone", "zh": "圆石"},
    {"en": "Sand", "zh": "沙子"},
    {"en": "Gravel", "zh": "沙砾"},
    {"en": "Lava", "zh": "岩浆"},
    {"en": "Obsidian", "zh": "黑曜石"},
    {"en": "Bedrock", "zh": "基岩"},
    {"en": "Copper", "zh": "铜"},
    {"en": "Iron", "zh": "铁"},
    {"en": "Gold", "zh": "金"},
    {"en": "Diamond", "zh": "钻石"},
    {"en": "Emerald", "zh": "绿宝石"},
    {"en": "Netherite", "zh": "下界合金"},
    {"en": "Quartz", "zh": "石英"},
    {"en": "Amethyst", "zh": "紫水晶"},
    {"en": "Sculk", "zh": "幽匿"},
    {"en": "Allay", "zh": "悦灵"},
    {"en": "Axolotl", "zh": "美西螈"},
    {"en": "Villager", "zh": "村民"},
    {"en": "Pillager", "zh": "掠夺者"},
    {"en": "Raid", "zh": "袭击"},
    {"en": "Piglin", "zh": "猪灵"},
    {"en": "Hoglin", "zh": "疣猪兽"},
    {"en": "Strider", "zh": "炽足兽"},
    {"en": "Blaze", "zh": "烈焰人"},
    {"en": "Ghast", "zh": "恶魂"},
    {"en": "Guardian", "zh": "守卫者"},
    {"en": "Warden", "zh": "监守者"},
    {"en": "Shulker", "zh": "潜影贝"},
    {"en": "Biome", "zh": "生物群系"},
    {"en": "Dimension", "zh": "维度"},
    {"en": "Structure", "zh": "结构"},
    {"en": "Advancement", "zh": "进度"},
    {"en": "Recipe", "zh": "配方"},
    {"en": "Loot Table", "zh": "战利品表"},
    {"en": "Data Pack", "zh": "数据包"},
    {"en": "Resource Pack", "zh": "资源包"},
    {"en": "Mod", "zh": "模组"},
    {"en": "Spawn Egg", "zh": "刷怪蛋"},
    {"en": "Health", "zh": "生命值"},
    {"en": "Mana", "zh": "法力"},
    {"en": "Stamina", "zh": "耐力"},
    {"en": "Cooldown", "zh": "冷却"},
    {"en": "Durability", "zh": "耐久度"},
]

_cache: dict = {}


def get_settings() -> dict:
    s = copy.deepcopy(DEFAULT_SETTINGS)
    s.update(read_json(SETTINGS_FILE, {}) or {})
    return s


def save_settings(patch: dict) -> dict:
    s = get_settings()
    for k, v in patch.items():
        if k in DEFAULT_SETTINGS:
            s[k] = v
    write_json(SETTINGS_FILE, s)
    return s


def public_settings() -> dict:
    s = get_settings()
    key = s.get("api_key") or ""
    s["api_key"] = ""
    s["api_key_set"] = bool(key)
    s["api_key_hint"] = (key[:6] + "…" + key[-4:]) if len(key) > 12 else ("已保存" if key else "")
    return s


def get_glossary() -> list[dict]:
    items = read_json(GLOSSARY_FILE, None)
    return items if isinstance(items, list) else []


def save_glossary(items: list[dict]) -> list[dict]:
    clean = []
    for it in items:
        if not isinstance(it, dict):
            continue
        en = str(it.get("en", "")).strip()
        zh = str(it.get("zh", "")).strip()
        if en and zh:
            clean.append({"en": en, "zh": zh, "note": str(it.get("note", "")).strip()})
    write_json(GLOSSARY_FILE, clean)
    return clean


def merged_glossary() -> list[dict]:
    seen = {}
    for item in BUILTIN_GLOSSARY + get_glossary():
        seen[item["en"].lower()] = item
    return list(seen.values())
