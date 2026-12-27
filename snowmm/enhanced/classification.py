"""Filename clues are classification evidence, never compatibility certification."""

import re
from pathlib import Path

ALIASES = {
    "Acacia": "安卡希雅",
    "Bubu": "卜卜",
    "Chenxing": "辰星",
    "Cherno": "琴诺",
    "Clarina": "克罗瑞娜",
    "Eatchel": "伊切尔",
    "Enya": "恩雅",
    "Fenny": "芬妮",
    "Fritia": "芙提雅",
    "Haru": "晴",
    "Katya": "凯茜娅",
    "Lyfe": "里芙",
    "Marian": "茉莉安",
    "Mauxir": "猫汐尔",
    "Mia": "米娅",
    "Nerida": "奈莉德",
    "Narida": "奈莉德",
    "Nita": "妮塔",
    "Siris": "瑟瑞斯",
    "Tess": "苔丝",
    "Vidya": "薇蒂雅",
    "Yao": "肴",
    "Caroline": "卡罗琳",
}


def classify(filename, context=(), wedding=False):
    name = Path(filename).name
    low = name.casefold()
    person, code = "待确认对象", ""
    for alias, chinese in ALIASES.items():
        match = re.search(r"(?i)(?<![a-z])" + re.escape(alias) + r"([a-c]?)(?=[^a-z]|$)", name)
        if match:
            person, code = chinese, match[1].upper()
            break
    cos = re.search(r"(?i)cos(?:tume)?[_ ]?(\d+)", name)
    costume = "待确认服装_cos" + cos[1] if cos else "待确认服装"
    context_text = "/".join(context).casefold()
    if low.startswith("logistics"):
        category = ["NPC", "后勤", "待确认对象"]
        person = "待确认对象"
    elif wedding:
        category = ["角色", "安卡希雅", "时之重奏", "婚礼服装_cos2（来源名称）"]
        person = "安卡希雅"
    elif low.startswith("hsr_") or "温泉" in context_text or "spring" in context_text:
        category = ["基地", "温泉", person]
    elif "home video" in context_text or "宿舍影像" in context_text:
        category = ["基地", "宿舍影像", person]
    elif "home" in context_text or "宿舍" in context_text or re.search(r"(?i)(?:^|[_ ])base(?:[_ .]|$)", name):
        category = ["基地", "宿舍", person]
    elif any(t in low for t in ["char sprite", "costume image", "loading", "_ui_"]):
        category = ["插画", "加载画面" if "loading" in low else "角色立绘", person]
    elif "npc" in low or "caroline" in low or "npc" in context_text:
        category = ["NPC", person]
    elif "boss" in low or "enemy" in low or "boss" in context_text:
        category = ["Boss", person]
    elif "place" in context_text or "场景" in context_text:
        category = ["基地", "场景", person]
    elif person != "待确认对象":
        category = ["角色", person, "待确认装甲" + ("_" + code if code else ""), costume]
    else:
        category = ["杂项", "待确认对象"]
    dependency = any(word in low for word in ["module", "texture", "spine", "patch", "amulet", "photography"])
    return {
        "category": category,
        "person": person,
        "armor_code": code,
        "costume_code": cos[1] if cos else "",
        "evidence": "来源目录与原始文件名：" + name,
        "pending_reason": "组件依赖或使用要求需要核对，不能假定独立安装" if dependency else "",
    }
