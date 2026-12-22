#!/usr/bin/env python3
"""Inspect & analyze a WoW: Forever character from ForeverSnapshot.lua (preferred) or Syndicator.lua.

Data sources (all read-only, account & realm auto-discovered):
  - _forever_/WTF/Account/<ACCOUNT>/SavedVariables/ForeverSnapshot.lua  (preferred: full raw live snapshot)
  - _forever_/WTF/Account/<ACCOUNT>/SavedVariables/Syndicator.lua       (fallback: gear/bags/bank/gold)
  - _forever_/WTF/Account/<ACCOUNT>/<REALM>/<Char>/SavedVariables/GearQuestForever.lua
  - _forever_/Interface/AddOns/GearQuestForever_ItemStats/Data.ItemStats.generated.lua
  - _forever_/Interface/AddOns/GearQuestForever/_generated/ScoringWeights.generated.lua

Usage:
  python inspect_character.py [character_substring] [--section index | stats | gear | buffs | ...] [--json]
  python inspect_character.py --from-json path/to/snap.json
  python inspect_character.py --list
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# WoW InventorySlotId (0-based) -> Slot label
WOW_SLOT_NAMES = {
    0: "Ammo",
    1: "Head",
    2: "Neck",
    3: "Shoulder",
    4: "Shirt",
    5: "Chest",
    6: "Waist",
    7: "Legs",
    8: "Feet",
    9: "Wrist",
    10: "Hands",
    11: "Finger1",
    12: "Finger2",
    13: "Trinket1",
    14: "Trinket2",
    15: "Back",
    16: "MainHand",
    17: "OffHand",
    18: "Ranged",
    19: "Tabard",
}

# Slots that can normally hold an enchant or Armor Kit in WoW: Forever
ENCHANTABLE_SLOTS = {2, 5, 7, 8, 9, 10, 15, 16, 17}  # Neck, Chest, Legs, Feet, Wrist, Hands, Back, MH, OH

STANDING_NAMES = {
    1: "Hated",
    2: "Hostile",
    3: "Unfriendly",
    4: "Neutral",
    5: "Friendly",
    6: "Honored",
    7: "Revered",
    8: "Exalted",
}

# Verified WoW: Forever & Classic enchant IDs (Field 2 of WoW itemLink)
ENCHANT_NAMES: Dict[int, str] = {
    15: "Light Armor Kit (+1 Sta, +8 Arm)",
    16: "Medium Armor Kit (+2 Sta, +16 Arm)",
    17: "Heavy Armor Kit (+3 Sta, +24 Arm)",
    18: "Thick Armor Kit (Legacy)",
    34: "Iron Counterweight (+3% Haste)",
    803: "Fiery Weapon",
    849: "Cloak - Lesser Agility (+3 Agi)",
    856: "Bracer - Greater Strength (+7 Str)",
    884: "Cloak - Greater Defense (+60 Arm)",
    904: "Gloves - Agility (+7 Agi)",
    908: "Boots - Greater Stamina (+7 Sta)",
    911: "Boots - Minor Speed",
    924: "Bracer - Minor Deflection",
    925: "Bracer - Deflection (+7 Def)",
    927: "Gloves - Strength (+7 Str)",
    928: "Chest - Stats (+3 All)",
    929: "Bracer - Greater Stamina (+7 Sta)",
    1883: "Bracer - Greater Intellect (+7 Int)",
    1884: "Bracer - Superior Spirit (+9 Spi)",
    1885: "Bracer - Superior Strength (+9 Str)",
    1886: "Bracer - Superior Stamina (+9 Sta)",
    1887: "Gloves - Greater Agility (+10 Agi)",
    1888: "Cloak - Superior Defense (+70 Arm)",
    1889: "Boots - Greater Agility (+7 Agi)",
    1891: "Chest - Greater Stats (+4 All)",
    1898: "Lifestealing",
    1900: "Crusader",
    2563: "Weapon - Strength (+15 Str)",
    2564: "Weapon - Agility (+15 Agi)",
    2622: "Cloak - Dodge (+1% Dodge)",
    2646: "2H Weapon - Agility (+25 Agi)",
    8481: "Thick Armor Kit (+4 Sta, +32 Arm)",
    8490: "Rugged Armor Kit (+5 Sta, +40 Arm)",
}

# Forever key consumable / camp aura IDs for quick audit
WELL_FED_AURAS = {
    1248406: "Well Fed (Stamina +5% XP)",
    1319310: "Well Fed (Armor +5% XP)",
    1248420: "Well Fed (Agility +5% XP)",
    1225779: "Well Fed (Agility L55 +5% XP)",
    1248422: "Well Fed (Strength +5% XP)",
    1249519: "Well Fed (Attack Power +5% XP)",
    1249523: "Well Fed (Crit +5% XP)",
    1248421: "Well Fed (Intellect +5% XP)",
    1249520: "Well Fed (Spell Damage +5% XP)",
    1249927: "Well Fed (Healing +5% XP)",
    1249926: "Well Fed (Spirit +5% XP)",
    19705: "Well Fed (Sta+Spi)",
    19708: "Well Fed (Sta+Spi)",
    19710: "Well Fed (Sta+Spi)",
}
CAMP_AURAS = {
    1229741: "Camp Benefits",
    1328375: "Violet Flames (2h Camp)",
    429959: "Well-Rested (Sleeping Bag)",
}


def find_wow_root(explicit_root: Optional[str]) -> Path:
    candidates: List[Path] = []
    if explicit_root:
        candidates.append(Path(explicit_root).resolve())
    env_root = os.environ.get("WOW_FOREVER_ROOT")
    if env_root:
        candidates.append(Path(env_root).resolve())
    here = Path(__file__).resolve()
    candidates.extend([here, *here.parents, Path.cwd().resolve()])
    for p in candidates:
        if (p / "_forever_").is_dir():
            return p
        if p.name == "_forever_" and (p / "WTF").is_dir():
            return p.parent
    return Path.cwd().resolve()


def find_account_dir(root: Path, explicit_account: Optional[str] = None) -> Path:
    acc_root = root / "_forever_" / "WTF" / "Account"
    if explicit_account:
        return acc_root / explicit_account
    if not acc_root.is_dir():
        return acc_root / "UNKNOWN"
    dirs = [d for d in acc_root.iterdir() if d.is_dir() and d.name.lower() != "savedvariables"]
    if not dirs:
        return acc_root / "UNKNOWN"
    def freshness(d: Path) -> float:
        best = 0.0
        for fname in ("ForeverSnapshot.lua", "Syndicator.lua"):
            fp = d / "SavedVariables" / fname
            if fp.is_file():
                best = max(best, fp.stat().st_mtime)
        return best
    dirs.sort(key=freshness, reverse=True)
    return dirs[0]


def fmt_copper(copper: int) -> str:
    sign = "-" if copper < 0 else ""
    c = abs(int(copper))
    g, rem = divmod(c, 10000)
    s, cp = divmod(rem, 100)
    return f"{sign}{g}g {s:02d}s {cp:02d}c"


def fmt_duration(sec: int) -> str:
    if sec <= 0:
        return "passive/inf"
    h, rem = divmod(int(sec), 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h}h {m:02d}m"
    if m > 0:
        return f"{m}m {s:02d}s"
    return f"{s}s"


# ---------------------------------------------------------------------------
# Lightweight recursive Lua table parser (for ForeverSnapshot.lua)
# ---------------------------------------------------------------------------

class LuaParser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.n = len(text)
        self.i = 0

    def skip_ws(self) -> None:
        text, n = self.text, self.n
        while self.i < n:
            ch = text[self.i]
            if ch in " \t\r\n":
                self.i += 1
            elif ch == "-" and self.i + 1 < n and text[self.i + 1] == "-":
                nl = text.find("\n", self.i + 2)
                self.i = n if nl < 0 else nl + 1
            else:
                break

    def parse_string(self) -> str:
        quote = self.text[self.i]
        self.i += 1
        out: List[str] = []
        while self.i < self.n:
            ch = self.text[self.i]
            self.i += 1
            if ch == "\\":
                if self.i < self.n:
                    nxt = self.text[self.i]
                    self.i += 1
                    if nxt == "n":
                        out.append("\n")
                    elif nxt == "r":
                        out.append("\r")
                    elif nxt == "t":
                        out.append("\t")
                    else:
                        out.append(nxt)
            elif ch == quote:
                break
            else:
                out.append(ch)
        return "".join(out)

    def parse_number(self) -> Any:
        m = re.match(r"-?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?", self.text[self.i :])
        if not m:
            raise ValueError(f"Expected number at {self.i}")
        raw = m.group(0)
        self.i += len(raw)
        if "." in raw or "e" in raw or "E" in raw:
            return float(raw)
        return int(raw)

    def parse_value(self) -> Any:
        self.skip_ws()
        if self.i >= self.n:
            return None
        ch = self.text[self.i]
        if ch == "{":
            return self.parse_table()
        if ch in ('"', "'"):
            return self.parse_string()
        if ch in "-0123456789.":
            return self.parse_number()
        if self.text.startswith("true", self.i):
            self.i += 4
            return True
        if self.text.startswith("false", self.i):
            self.i += 5
            return False
        if self.text.startswith("nil", self.i):
            self.i += 3
            return None
        raise ValueError(f"Unexpected token at {self.i}: {self.text[self.i:self.i+20]!r}")

    def parse_table(self) -> Any:
        self.i += 1  # skip '{'
        entries: Dict[Any, Any] = {}
        seq_idx = 1
        while True:
            self.skip_ws()
            if self.i >= self.n:
                break
            if self.text[self.i] == "}":
                self.i += 1
                break
            if self.text[self.i] == "[":
                self.i += 1
                key = self.parse_value()
                self.skip_ws()
                if self.i < self.n and self.text[self.i] == "]":
                    self.i += 1
                self.skip_ws()
                if self.i < self.n and self.text[self.i] == "=":
                    self.i += 1
                val = self.parse_value()
                entries[key] = val
            else:
                # Check identifier = val vs positional array element
                m = re.match(r"([A-Za-z_][A-Za-z0-9_]*)\s*=", self.text[self.i :])
                if m:
                    key = m.group(1)
                    self.i += m.end()
                    entries[key] = self.parse_value()
                else:
                    entries[seq_idx] = self.parse_value()
                    seq_idx += 1
            self.skip_ws()
            if self.i < self.n and self.text[self.i] in ",;":
                self.i += 1
        # Convert pure 1..N integer-keyed dicts to Python lists
        if entries and all(isinstance(k, int) for k in entries):
            keys = sorted(entries.keys())
            if keys == list(range(1, len(keys) + 1)):
                return [entries[k] for k in keys]
        return entries


def parse_saved_variable(path: Path, var_name: str) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(rf"{re.escape(var_name)}\s*=\s*\{{", text)
    if not m:
        return None
    p = LuaParser(text)
    p.i = m.end() - 1
    val = p.parse_table()
    return val if isinstance(val, dict) else None


# ---------------------------------------------------------------------------
# Syndicator fallback helpers (kept fast & reliable when ForeverSnapshot hasn't run yet)
# ---------------------------------------------------------------------------

def extract_brace_block(text: str, open_brace_idx: int) -> Tuple[str, int]:
    depth = 0
    in_str = False
    esc = False
    n = len(text)
    i = open_brace_idx
    while i < n:
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        else:
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[open_brace_idx : i + 1], i + 1
        i += 1
    raise ValueError(f"Unclosed brace starting at {open_brace_idx}")


def parse_syndicator_characters(syn_text: str) -> Dict[str, str]:
    m = re.search(r'\["Characters"\]\s*=\s*\{', syn_text)
    if not m:
        return {}
    chars_block, _ = extract_brace_block(syn_text, m.end() - 1)
    chars: Dict[str, str] = {}
    i, n, depth, in_str, esc = 1, len(chars_block), 0, False, False
    while i < n - 1:
        ch = chars_block[i]
        if in_str:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_str = False
            i += 1
            continue
        if ch == '"': in_str = True; i += 1; continue
        if ch == "{": depth += 1; i += 1; continue
        if ch == "}": depth -= 1; i += 1; continue
        if depth == 0 and ch == "[":
            km = re.match(r'\["([^"]+)"\]\s*=\s*\{', chars_block[i:])
            if km:
                cblock, next_i = extract_brace_block(chars_block, i + km.end() - 1)
                chars[km.group(1)] = cblock
                i = next_i
                continue
        i += 1
    return chars


def extract_top_level_field(block: str, field_name: str, start_after: int = 0) -> Optional[str]:
    target = f'["{field_name}"]'
    i, n, depth, in_str, esc = 1, len(block), 0, False, False
    while i < n - 1:
        ch = block[i]
        if in_str:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_str = False
            i += 1
            continue
        if ch == '"': in_str = True; i += 1; continue
        if ch == "{": depth += 1; i += 1; continue
        if ch == "}": depth -= 1; i += 1; continue
        if depth == 0 and i >= start_after and block.startswith(target, i):
            m = re.match(r'\s*=\s*\{', block[i + len(target) :])
            if m:
                sub, _ = extract_brace_block(block, i + len(target) + m.end() - 1)
                return sub
        i += 1
    return None


def parse_item_link(link: str) -> Dict[str, Any]:
    m = re.search(r"Hitem:([^|]+)\|h\[([^\]]+)\]", link)
    if not m:
        return {"itemID": 0, "enchantID": 0, "suffixID": 0, "charLevel": 0, "name": link, "link": link}
    parts = m.group(1).split(":")
    def to_int(idx: int) -> int:
        return int(parts[idx]) if idx < len(parts) and parts[idx].lstrip("-").isdigit() else 0
    return {
        "itemID": to_int(0),
        "enchantID": to_int(1),
        "suffixID": to_int(6),
        "charLevel": to_int(8),
        "name": m.group(2),
        "link": link,
    }


def syndicator_char_to_snapshot(char_key: str, cblock: str) -> Dict[str, Any]:
    det_block = extract_top_level_field(cblock, "details") or ""
    def grab_str(k: str) -> str:
        m = re.search(rf'\["{k}"\]\s*=\s*"([^"]*)"', det_block)
        return m.group(1) if m else ""
    def grab_int(k: str) -> int:
        m = re.search(rf'\["{k}"\]\s*=\s*(\d+)', cblock)
        return int(m.group(1)) if m else 0

    eq_block = extract_top_level_field(cblock, "equipped") or ""
    equipped: Dict[int, Dict[str, Any]] = {}
    idx, i, n, in_str, esc = 0, 1, len(eq_block), False, False
    lvl = 0
    while i < n - 1:
        ch = eq_block[i]
        if in_str:
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == '"': in_str = False
            i += 1
            continue
        if ch == '"': in_str = True; i += 1; continue
        if ch == "{":
            idx += 1
            entry, next_i = extract_brace_block(eq_block, i)
            lm = re.search(r'\["itemLink"\]\s*=\s*"([^"]+)"', entry)
            if lm:
                info = parse_item_link(lm.group(1))
                lvl = max(lvl, int(info["charLevel"]))
                slot0 = idx - 1  # Syndicator 1-based -> WoW 0-based
                info["slot"] = slot0
                equipped[slot0] = info
            i = next_i
            continue
        i += 1

    def parse_cont(sec: str) -> List[Dict[str, Any]]:
        det_pos = cblock.find('["details"]')
        sblock = extract_top_level_field(cblock, sec, start_after=max(0, det_pos)) or ""
        out: List[Dict[str, Any]] = []
        for m in re.finditer(r'\{[^{}]*\["itemLink"\]\s*=\s*"([^"]+)"[^{}]*\}', sblock):
            info = parse_item_link(m.group(1))
            cm = re.search(r'\["itemCount"\]\s*=\s*(\d+)', m.group(0))
            info["count"] = int(cm.group(1)) if cm else 1
            out.append(info)
        return out

    return {
        "_source": "Syndicator.lua",
        "meta": {
            "fullKey": char_key,
            "name": char_key.rsplit("-", 1)[0],
            "realm": grab_str("realmNormalized"),
            "class": grab_str("className"),
            "classFile": grab_str("className").upper(),
            "race": grab_str("race"),
            "faction": grab_str("faction"),
            "level": lvl,
        },
        "money": grab_int("money"),
        "equipped": equipped,
        "bags": {"slots": parse_cont("bags")},
        "bank": {"slots": parse_cont("bank")},
    }


# ---------------------------------------------------------------------------
# GearQuestForever Databases
# ---------------------------------------------------------------------------

def load_item_stats(root: Path) -> Dict[int, Dict[str, Any]]:
    path = root / "_forever_" / "Interface" / "AddOns" / "GearQuestForever_ItemStats" / "Data.ItemStats.generated.lua"
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8", errors="replace")
    start = text.find("GQ.Data.itemStats")
    if start < 0:
        return {}
    open_b = text.find("{", start)
    end_m = re.search(r"\r?\n\}\r?\n", text[open_b:])
    section = text[open_b : open_b + end_m.start()] if end_m else text[open_b:]

    stats: Dict[int, Dict[str, Any]] = {}
    for m in re.finditer(r"\[(\d+)\]\s*=\s*\{([^}]*)\}", section):
        iid = int(m.group(1))
        d: Dict[str, Any] = {}
        for km in re.finditer(r'([A-Za-z0-9_]+)\s*=\s*("([^"]*)"|-?\d+(?:\.\d+)?)', m.group(2)):
            k = km.group(1)
            if km.group(3) is not None:
                d[k] = km.group(3)
            else:
                v = km.group(2)
                d[k] = float(v) if "." in v else int(v)
        stats[iid] = d
    return stats


def load_scoring_weights(root: Path) -> Dict[str, Dict[str, Dict[str, float]]]:
    path = root / "_forever_" / "Interface" / "AddOns" / "GearQuestForever" / "_generated" / "ScoringWeights.generated.lua"
    if not path.is_file():
        return {}
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"GQ\.ScoringWeights\s*=\s*\{", text)
    if not m:
        return {}
    sw_block, _ = extract_brace_block(text, m.end() - 1)
    result: Dict[str, Dict[str, Dict[str, float]]] = {}
    for cm in re.finditer(r"\n    ([A-Z]+)\s*=\s*\{", sw_block):
        cls = cm.group(1)
        cblock, _ = extract_brace_block(sw_block, cm.end() - 1)
        specs: Dict[str, Dict[str, float]] = {}
        for sm in re.finditer(r"\n        ([a-z0-9_]+)\s*=\s*\{", cblock):
            spec = sm.group(1)
            sblock, _ = extract_brace_block(cblock, sm.end() - 1)
            wm = re.search(r"weights\s*=\s*\{([^}]*)\}", sblock)
            if not wm:
                continue
            w: Dict[str, float] = {}
            for pair in re.finditer(r"([A-Za-z0-9_]+)\s*=\s*(-?\d+(?:\.\d+)?)", wm.group(1)):
                w[pair.group(1)] = float(pair.group(2))
            dm = re.search(r"dpsWeight\s*=\s*(-?\d+(?:\.\d+)?)", sblock)
            if dm:
                w["_dpsWeight"] = float(dm.group(1))
            specs[spec] = w
        result[cls] = specs
    return result


def detect_saved_spec(account_dir: Path, char_key: str, cls_upper: str = "") -> Optional[str]:
    char_base = char_key.rsplit("-", 1)[0]
    folder_candidates = {char_base.replace(" ", "-").lower(), char_base.lower()}
    if not account_dir.is_dir():
        return None
    gq_path: Optional[Path] = None
    for realm_dir in account_dir.iterdir():
        if not realm_dir.is_dir() or realm_dir.name.lower() == "savedvariables":
            continue
        for cdir in realm_dir.iterdir():
            if cdir.is_dir() and cdir.name.lower() in folder_candidates:
                cand = cdir / "SavedVariables" / "GearQuestForever.lua"
                if cand.is_file():
                    gq_path = cand
                    break
        if gq_path:
            break
    if not gq_path:
        return None
    text = gq_path.read_text(encoding="utf-8", errors="replace")
    pm = re.search(r'\["specPick"\]\s*=\s*\{([^}]*)\}', text)
    if pm:
        body = pm.group(1)
        if cls_upper:
            cm = re.search(rf'\["{re.escape(cls_upper)}"\]\s*=\s*"([^"]+)"', body)
            if cm:
                return cm.group(1)
        any_m = re.search(r'\["[A-Z]+"\]\s*=\s*"([^"]+)"', body)
        if any_m:
            return any_m.group(1)
    m = re.search(r'\["spec"\]\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else None


def score_item(item_stats: Dict[str, Any], weights: Dict[str, float]) -> float:
    if not item_stats or not weights:
        return 0.0
    total = 0.0
    for k, v in item_stats.items():
        if isinstance(v, (int, float)):
            if k in weights:
                total += float(v) * weights[k]
            elif k == "dps" and "_dpsWeight" in weights:
                total += float(v) * weights["_dpsWeight"]
    return total


def fmt_stats(d: Dict[str, Any]) -> str:
    if not d:
        return "(no base stats)"
    skip = {"ilvl", "kind", "slot", "reqLevel", "minLevel", "quality"}
    parts = []
    if "kind" in d:
        parts.append(str(d["kind"]))
    if "ilvl" in d:
        parts.append(f"ilvl {d['ilvl']}")
    if "armor" in d:
        parts.append(f"{d['armor']} Arm")
    order = ["sta", "agi", "str", "int", "spi", "defense", "dodge", "crit", "hit", "haste", "ap", "feralAp", "sp", "heal", "mp5", "hp5", "dps"]
    seen = {"armor", *skip}
    for k in order:
        if k in d and k not in seen:
            parts.append(f"+{d[k]} {k}")
            seen.add(k)
    for k, v in d.items():
        if k not in seen and isinstance(v, (int, float)):
            parts.append(f"+{v} {k}")
    return ", ".join(parts)


# ---------------------------------------------------------------------------
# Rich Live Snapshot Analysis (when ForeverSnapshot data is available)
# ---------------------------------------------------------------------------

def armor_dr(armor: float, attacker_level: int) -> float:
    denom = armor + 400.0 + 85.0 * attacker_level
    return min(0.75, armor / denom) if denom > 0 else 0.0


def print_live_analysis(snap: Dict[str, Any], spec: Optional[str]) -> None:
    meta = snap.get("meta") or {}
    stats = snap.get("stats")
    lvl = int(meta.get("level") or 1)

    if meta.get("zone"):
        coords = f" ({meta['x']:.1f}, {meta['y']:.1f})" if meta.get("x") is not None else ""
        xp_str = ""
        if meta.get("xpMax"):
            pct = 100.0 * float(meta.get("xp", 0)) / float(meta["xpMax"])
            rested = int(meta.get("xpRested") or 0)
            xp_str = f" | XP: {meta.get('xp', 0)}/{meta['xpMax']} ({pct:.1f}%, rested {rested})"
        print(f"Location: {meta.get('zone', '')}" + (f" - {meta['subZone']}" if meta.get("subZone") else "") + coords + xp_str)

    if stats:
        form = stats.get("formName") or meta.get("formName") or "Humanoid"
        hp = int(stats.get("hpMax") or 0)
        arm = stats.get("armor") or {}
        eff_arm = float(arm.get("effective") or 0)
        dr_same = armor_dr(eff_arm, lvl)
        dr_boss = armor_dr(eff_arm, lvl + 3)
        ehp_same = hp / (1.0 - dr_same) if dr_same < 1.0 else hp
        ehp_boss = hp / (1.0 - dr_boss) if dr_boss < 1.0 else hp

        attrs = stats.get("attributes") or {}
        def_t = stats.get("defense") or {}
        ap_t = stats.get("attackPower") or {}
        dodge = float(stats.get("dodge") or 0)
        parry = float(stats.get("parry") or 0)
        block = float(stats.get("block") or 0)
        crit = float(stats.get("meleeCrit") or 0)
        hit = float(stats.get("hitModifier") or 0)
        avoid = dodge + parry + block

        print(f"\n--- Live Combat Stats ({form}) ---")
        print(
            f"  HP: {hp:,} | Power ({stats.get('powerType', '')}): {stats.get('powerMax', 0):,} "
            f"| Armor: {int(eff_arm):,} (DR vs L{lvl}: {dr_same*100:.1f}%, vs L{lvl+3}: {dr_boss*100:.1f}%)"
        )
        print(
            f"  Physical EHP: {int(ehp_same):,} (vs L{lvl}) | {int(ehp_boss):,} (vs L{lvl+3}) "
            f"| Defense: {def_t.get('total', 0)} ({def_t.get('base', 0)}+{def_t.get('modifier', 0)})"
        )
        print(
            f"  Avoidance: {avoid:.2f}% (Dodge {dodge:.2f}%, Parry {parry:.2f}%, Block {block:.2f}%) "
            f"| Melee Crit: {crit:.2f}% | Hit: +{hit:.1f}% | AP: {ap_t.get('total', 0)}"
        )
        a_parts = []
        for k, label in [("str", "Str"), ("agi", "Agi"), ("sta", "Sta"), ("int", "Int"), ("spi", "Spi")]:
            if k in attrs:
                a = attrs[k]
                buff = int(a.get("posBuff", 0)) + int(a.get("negBuff", 0))
                b_txt = f" ({buff:+d})" if buff else ""
                a_parts.append(f"{label} {int(a.get('effective', 0))}{b_txt}")
        if a_parts:
            print("  Attributes: " + " | ".join(a_parts))
        if (stats.get("spellBonusDmg") or 0) > 0 or (stats.get("spellBonusHeal") or 0) > 0:
            print(
                f"  Spell: +{stats.get('spellBonusDmg', 0)} Dmg | +{stats.get('spellBonusHeal', 0)} Heal "
                f"| Spell Crit: {float(stats.get('spellCrit') or 0):.2f}% | MP5: {float(stats.get('mp5Base') or 0):.1f} ({float(stats.get('mp5Casting') or 0):.1f} cast)"
            )

    # Buffs & Consumable Audit
    buffs = snap.get("buffs")
    if buffs:
        helpful = buffs.get("helpful") or []
        if isinstance(helpful, dict):
            helpful = list(helpful.values())
        print(f"\n--- Active Buffs & Consumables ({len(helpful)}) ---")
        has_well_fed = False
        has_camp = False
        for b in helpful:
            sid = int(b.get("spellId") or 0)
            nm = str(b.get("name") or "")
            rem = fmt_duration(int(b.get("remaining") or 0))
            tag = ""
            if sid in WELL_FED_AURAS:
                has_well_fed = True
                tag = f"  <-- {WELL_FED_AURAS[sid]}"
            elif sid in CAMP_AURAS:
                has_camp = True
                tag = f"  <-- {CAMP_AURAS[sid]}"
            print(f"  [{sid:>7}] {nm:<32} ({rem}){tag}")
        if lvl < 60:
            reminders = []
            if not has_well_fed:
                reminders.append("Missing Well Fed (+5% Kill XP + stat)")
            if not has_camp:
                reminders.append("Missing Camp Benefits (1h / 2h w/ Violet Dust)")
            if reminders:
                print("  Forever Buff Audit: " + " | ".join(reminders))

    # Currencies & Professions
    currencies = snap.get("currencies") or {}
    if currencies:
        c_list = currencies.values() if isinstance(currencies, dict) else currencies
        c_parts = [f"{c.get('name', '?')}: {c.get('quantity', 0)}" for c in c_list if int(c.get("quantity") or 0) > 0 or int(c.get("id") or 0) == 3402]
        if c_parts:
            print("\n--- Currencies ---")
            print("  " + " | ".join(c_parts))

    skills = snap.get("skills") or []
    if skills:
        profs = [s for s in skills if s.get("category") in ("Professions", "Secondary Skills")]
        if profs:
            print("\n--- Professions ---")
            print("  " + " | ".join(f"{s['name']} {s['rank']}/{s['maxRank']}" for s in profs))

    # Talents summary
    talents = snap.get("talents") or {}
    tabs = talents.get("tabs") or []
    if tabs:
        summary = " / ".join(f"{t.get('name', '?')}: {t.get('points', 0)}" for t in tabs)
        print(f"\n--- Talents (Group {talents.get('activeGroup', 1)}) ---")
        print(f"  {summary}")
        for t in tabs:
            tlist = t.get("talents") or []
            if tlist:
                picks = ", ".join(f"{x['name']} ({x['rank']}/{x['maxRank']})" for x in tlist)
                print(f"    {t.get('name')}: {picks}")
    tnodes = talents.get("traitNodes") or []
    if tnodes:
        print(f"\n--- Forever Trait Nodes ({len(tnodes)}) ---")
        print("  " + ", ".join(f"{n.get('name') or n.get('nodeId')} ({n.get('rank')}/{n.get('maxRank')})" for n in tnodes[:25]))


# ---------------------------------------------------------------------------
# Main CLI
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect & analyze a WoW: Forever character.")
    parser.add_argument("character", nargs="?", default=None, help="Character name substring (default: most recently updated)")
    parser.add_argument("--list", action="store_true", help="List all characters and exit")
    parser.add_argument("--account", default=None, help="Explicit WTF/Account folder name (auto-detected by default)")
    parser.add_argument("--spec", default=None, help="Override GearQuestForever scoring spec (e.g., bear, feral)")
    parser.add_argument("--bags", action="store_true", help="Print full bag contents")
    parser.add_argument("--bank", action="store_true", help="Print full bank contents")
    parser.add_argument("--quests", action="store_true", help="Print active Quest Log (ForeverSnapshot)")
    parser.add_argument("--reps", action="store_true", help="Print reputations (ForeverSnapshot)")
    parser.add_argument("--all-slots", action="store_true", help="Show empty equipment slots as well")
    parser.add_argument(
        "--section",
        nargs="+",
        choices=["index", "meta", "stats", "gear", "buffs", "skills", "talents", "quests", "currencies", "reps", "bags", "bank", "mail", "collections", "forever", "all"],
        default=None,
        help="Read only specific section(s) to keep output compact (e.g. --section index, --section stats buffs)",
    )
    parser.add_argument("--json", action="store_true", help="Output raw data (or selected --section) as JSON")
    parser.add_argument("--from-json", default=None, help="Analyze a raw JSON file pasted from /snap copy")
    parser.add_argument("--prefer-syndicator", action="store_true", help="Force reading from Syndicator.lua")
    parser.add_argument("--root", default=None, help="Explicit WoW installation root directory (or set WOW_FOREVER_ROOT)")
    args = parser.parse_args()

    root = find_wow_root(args.root)
    account_dir = find_account_dir(root, args.account)
    sv_dir = account_dir / "SavedVariables"
    fs_path = sv_dir / "ForeverSnapshot.lua"
    syn_path = sv_dir / "Syndicator.lua"

    # Load from explicit /snap copy JSON file if provided
    if args.from_json:
        snap = json.loads(Path(args.from_json).read_text(encoding="utf-8"))
        snap["_source"] = args.from_json
        char_key = (snap.get("meta") or {}).get("fullKey") or "Snapshot"
        return render_character(root, account_dir, char_key, snap, args)

    fs_db = None if args.prefer_syndicator else parse_saved_variable(fs_path, "ForeverSnapshotDB")
    fs_chars: Dict[str, Any] = (fs_db.get("characters") or {}) if fs_db else {}
    fs_mtime = dt.datetime.fromtimestamp(fs_path.stat().st_mtime) if fs_path.is_file() else None

    syn_text = syn_path.read_text(encoding="utf-8", errors="replace") if syn_path.is_file() else ""
    syn_chars = parse_syndicator_characters(syn_text) if syn_text else {}
    syn_mtime = dt.datetime.fromtimestamp(syn_path.stat().st_mtime) if syn_path.is_file() else None

    if args.list:
        print(f"Account folder: {account_dir.name}")
        if fs_mtime:
            print(f"ForeverSnapshot.lua last modified: {fs_mtime.strftime('%Y-%m-%d %H:%M:%S')} ({len(fs_chars)} char(s))")
        if syn_mtime:
            print(f"Syndicator.lua      last modified: {syn_mtime.strftime('%Y-%m-%d %H:%M:%S')} ({len(syn_chars)} char(s))")
        print("\n=== Characters ===")
        seen_names = set()
        for cname, cdata in fs_chars.items():
            m = cdata.get("meta") or {}
            cls = str(m.get("classFile") or m.get("class") or "").upper()
            spec = detect_saved_spec(account_dir, cname, cls) or "-"
            print(
                f"  [SNAP] {cname:<28} | lvl {int(m.get('level') or 0):>2} | {m.get('faction',''):<8} "
                f"{m.get('race',''):<10} {cls:<8} | spec={spec:<12} | {fmt_copper(int(cdata.get('money') or 0))}"
            )
            seen_names.add(cname.rsplit("-", 1)[0].lower())
        for cname, cblock in syn_chars.items():
            if cname.rsplit("-", 1)[0].lower() in seen_names:
                continue
            s = syndicator_char_to_snapshot(cname, cblock)
            m = s["meta"]
            cls = str(m.get("classFile") or "").upper()
            spec = detect_saved_spec(account_dir, cname, cls) or "-"
            print(
                f"  [SYNC] {cname:<28} | lvl {int(m.get('level') or 0):>2} | {m.get('faction',''):<8} "
                f"{m.get('race',''):<10} {cls:<8} | spec={spec:<12} | {fmt_copper(int(s.get('money') or 0))}"
            )
        return 0

    # Pick character: prefer ForeverSnapshot if present and matching; auto-pick most recent when omitted
    char_key: Optional[str] = None
    snap: Optional[Dict[str, Any]] = None
    if args.character:
        fs_matches = [k for k in fs_chars if args.character.lower() in k.lower()]
        syn_matches = [k for k in syn_chars if args.character.lower() in k.lower()]
    else:
        fs_matches = sorted(
            fs_chars.keys(),
            key=lambda k: int((fs_chars[k].get("meta") or {}).get("updatedAt") or 0),
            reverse=True,
        )
        syn_matches = list(syn_chars.keys())

    if fs_matches:
        char_key = fs_matches[0]
        snap = fs_chars[char_key]
        snap["_source"] = f"ForeverSnapshot.lua (mtime {fs_mtime.strftime('%Y-%m-%d %H:%M:%S')})"  # type: ignore[union-attr]
    elif syn_matches:
        char_key = syn_matches[0]
        snap = syndicator_char_to_snapshot(char_key, syn_chars[char_key])
        snap["_source"] = f"Syndicator.lua (mtime {syn_mtime.strftime('%Y-%m-%d %H:%M:%S')})"  # type: ignore[union-attr]
    else:
        avail = sorted(set(fs_chars.keys()) | set(syn_chars.keys()))
        print(f"ERROR: No character matching '{args.character}'. Available: {', '.join(avail)}", file=sys.stderr)
        return 1

    return render_character(root, account_dir, char_key, snap, args)


def render_character(root: Path, account_dir: Path, char_key: str, snap: Dict[str, Any], args: argparse.Namespace) -> int:
    section_key_map = {
        "meta": "meta",
        "stats": "stats",
        "gear": "equipped",
        "buffs": "buffs",
        "skills": "skills",
        "talents": "talents",
        "quests": "quests",
        "currencies": "currencies",
        "reps": "reputations",
        "bags": "bags",
        "bank": "bank",
        "mail": "mail",
        "collections": "collections",
        "forever": "forever",
    }

    if args.json:
        if args.section and "all" not in args.section:
            if "index" in args.section:
                idx = {
                    "_source": snap.get("_source"),
                    "meta": snap.get("meta"),
                    "sections": {
                        k: (len(snap[v]) if isinstance(snap.get(v), (list, dict)) else (1 if snap.get(v) is not None else 0))
                        for k, v in section_key_map.items()
                    },
                }
                print(json.dumps(idx, indent=2, ensure_ascii=False))
                return 0
            subset = {"_source": snap.get("_source"), "meta": snap.get("meta")}
            for s in args.section:
                rk = section_key_map.get(s)
                if rk and rk in snap:
                    subset[rk] = snap[rk]
            print(json.dumps(subset, indent=2, ensure_ascii=False))
            return 0
        print(json.dumps(snap, indent=2, ensure_ascii=False))
        return 0

    meta = snap.get("meta") or {}
    cls_upper = str(meta.get("classFile") or meta.get("class") or "").upper()
    lvl = int(meta.get("level") or 0)
    money = int(snap.get("money") or 0)

    print(f"Source: {snap.get('_source', 'unknown')}")
    if "Syndicator.lua" in str(snap.get("_source", "")):
        print("Tip: Run /snap reload in-game (ForeverSnapshot addon) for live stats, buffs, quests, currencies & 1-reload enchants.")

    if args.section and "index" in args.section:
        print(f"\n=== Snapshot Section Index: {char_key} (L{lvl} {cls_upper}, {fmt_copper(money)}) ===")
        for label, rk in section_key_map.items():
            val = snap.get(rk)
            if val is None:
                status = "not present"
            elif isinstance(val, dict) and "slots" in val:
                slots = val.get("slots") or []
                status = f"{len(slots)} item slot(s)"
            elif isinstance(val, (list, dict)):
                status = f"{len(val)} entr(y/ies)"
            else:
                status = "present"
            print(f"  --section {label:<11} -> {status}")
        return 0

    want_all = not args.section or "all" in args.section
    want = set(args.section or [])

    item_stats = load_item_stats(root)
    all_weights = load_scoring_weights(root)
    saved_spec = detect_saved_spec(account_dir, char_key, cls_upper)
    spec = args.spec or saved_spec
    if not spec and cls_upper in all_weights:
        spec = next(iter(all_weights[cls_upper].keys()), None)
    weights = all_weights.get(cls_upper, {}).get(spec or "", {})

    print(
        f"\n=== {char_key} | Level {lvl} {meta.get('faction', '')} {meta.get('race', '')} {cls_upper} "
        f"| Spec: {spec or 'n/a'} | Gold: {fmt_copper(money)} ==="
    )

    if (want_all or bool(want & {"meta", "stats", "buffs", "currencies", "skills", "talents"})) and (snap.get("stats") or snap.get("buffs")):
        # Filter snap temporarily if specific live sub-sections were requested
        if not want_all:
            filtered = {"meta": snap.get("meta")}
            if "stats" in want: filtered["stats"] = snap.get("stats")
            if "buffs" in want: filtered["buffs"] = snap.get("buffs")
            if "currencies" in want: filtered["currencies"] = snap.get("currencies")
            if "skills" in want: filtered["skills"] = snap.get("skills")
            if "talents" in want: filtered["talents"] = snap.get("talents")
            print_live_analysis(filtered, spec)
        else:
            print_live_analysis(snap, spec)

    # Equipped gear table
    eq_raw = snap.get("equipped") or {}
    eq_map: Dict[int, Dict[str, Any]] = {}
    if isinstance(eq_raw, dict):
        for k, v in eq_raw.items():
            if isinstance(v, dict):
                eq_map[int(k)] = v
    elif isinstance(eq_raw, list):
        for v in eq_raw:
            if isinstance(v, dict) and "slot" in v:
                eq_map[int(v["slot"])] = v

    if want_all or "gear" in want:
        print("\n--- Equipped Gear ---")
        total_score = 0.0
        unenchanted_slots: List[str] = []
        low_dur: List[str] = []
        for slot0 in range(0, 20):
            slot_name = WOW_SLOT_NAMES.get(slot0, f"Slot{slot0}")
            item = eq_map.get(slot0)
            if not item:
                if args.all_slots:
                    print(f"  {slot_name:<9} | (empty)")
                continue
            iid = int(item.get("itemID") or 0)
            eid = int(item.get("enchantID") or 0)
            sid = int(item.get("suffixID") or 0)
            ename = ENCHANT_NAMES.get(eid, f"Enchant#{eid}") if eid else "-"
            if not eid and slot0 in ENCHANTABLE_SLOTS:
                unenchanted_slots.append(f"{slot_name} ({item.get('name', iid)})")
            dur, dur_max = item.get("dur"), item.get("durMax")
            if dur is not None and dur_max and float(dur) / float(dur_max) < 0.30:
                low_dur.append(f"{slot_name} {dur}/{dur_max}")

            st = item_stats.get(iid, {})
            sc = score_item(st, weights) if weights else 0.0
            total_score += sc
            suffix_note = f" [suffix:{sid}]" if sid else ""
            sc_str = f"{sc:6.1f}" if weights else "   n/a"
            print(
                f"  {slot_name:<9} | id={iid:>6} | score={sc_str} | {str(item.get('name', '')) + suffix_note:<34} "
                f"| ench: {ename:<34} | {fmt_stats(st)}"
            )

        if weights:
            print(f"  Total base-stat GearQuestForever ({spec}) score (excluding random suffixes & enchants): {total_score:.1f}")
        if unenchanted_slots:
            print("  Unenchanted enchantable slots: " + ", ".join(unenchanted_slots))
        if low_dur:
            print("  LOW DURABILITY WARNING: " + ", ".join(low_dur))

    # Bag & Bank equippable gear highlights
    bags_slots = (snap.get("bags") or {}).get("slots") or []
    bank_slots = (snap.get("bank") or {}).get("slots") or []
    if isinstance(bags_slots, dict): bags_slots = list(bags_slots.values())
    if isinstance(bank_slots, dict): bank_slots = list(bank_slots.values())

    def show_gear(label: str, items: List[Dict[str, Any]]) -> None:
        gear = [it for it in items if int(it.get("itemID") or 0) in item_stats]
        if not gear:
            return
        print(f"\n--- Equippable Gear in {label} ({len(gear)}) ---")
        for it in gear:
            iid = int(it["itemID"])
            st = item_stats[iid]
            sc = score_item(st, weights) if weights else 0.0
            suffix_note = f" [suffix:{it.get('suffixID')}]" if it.get("suffixID") else ""
            bt = str(it.get("bindType") or "").upper()
            bound_note = " [Soulbound]" if it.get("isBound") else (f" [{bt}]" if bt and bt != "NONE" else "")
            sc_str = f"{sc:6.1f}" if weights else "   n/a"
            print(f"  id={iid:>6} | score={sc_str} | {str(it.get('name', '')) + suffix_note + bound_note:<44} | {fmt_stats(st)}")

    if want_all or "gear" in want:
        show_gear("Bags", bags_slots)
        show_gear("Bank", bank_slots)

    def dump_container(label: str, items: List[Dict[str, Any]]) -> None:
        grouped: Dict[Tuple[int, str], int] = defaultdict(int)
        for it in items:
            grouped[(int(it.get("itemID") or 0), str(it.get("name") or ""))] += int(it.get("count") or 1)
        print(f"\n--- Full {label} ({len(grouped)} unique items) ---")
        for (iid, name), qty in sorted(grouped.items(), key=lambda x: x[0][1].lower()):
            print(f"  {qty:>4}x [{iid:>6}] {name}")

    if args.bags or "bags" in want:
        dump_container("Bags", bags_slots)
    if args.bank or "bank" in want:
        dump_container("Bank", bank_slots)

    if (args.quests or "quests" in want) and snap.get("quests"):
        qlist = snap["quests"]
        print(f"\n--- Active Quest Log ({len(qlist)}) ---")
        for q in qlist:
            done_tag = " [COMPLETE]" if q.get("isComplete") == 1 else (" [FAILED]" if q.get("isComplete") == -1 else "")
            tag = f" ({q['tag']})" if q.get("tag") else ""
            print(f"  [{q.get('header', '')}] L{q.get('level', 0)} {q.get('title', '')}{tag} (#{q.get('questId', 0)}){done_tag}")
            for o in q.get("objectives") or []:
                mark = "x" if o.get("finished") else " "
                print(f"      [{mark}] {o.get('text', '')}")

    if (args.reps or "reps" in want) and snap.get("reputations"):
        rlist = snap["reputations"]
        print(f"\n--- Reputations ({len(rlist)}) ---")
        for r in rlist:
            st_name = STANDING_NAMES.get(int(r.get("standingId") or 0), str(r.get("standingId")))
            cur = int(r.get("barValue") or 0) - int(r.get("barMin") or 0)
            mx = int(r.get("barMax") or 0) - int(r.get("barMin") or 0)
            print(f"  {str(r.get('name', '')):<34} | {st_name:<10} | {cur:>5}/{mx:<5}")

    if (want_all or "collections" in want) and snap.get("collections"):
        col = snap["collections"]
        mounts = col.get("mounts") or []
        comps = col.get("companions") or []
        pet = col.get("activePet")
        print(f"\n--- Collections (Mounts: {len(mounts)}, Companions: {len(comps)}) ---")
        if mounts:
            print("  Mounts: " + ", ".join(str(m.get("name", "")) for m in mounts[:30]))
        if comps:
            print("  Companions: " + ", ".join(str(p.get("name", "")) for p in comps[:30]))
        if pet:
            print(f"  Active Pet: {pet.get('name')} (L{pet.get('level')} {pet.get('family')}, HP {pet.get('hpMax')})")

    if (want_all or "forever" in want) and snap.get("forever"):
        fv = snap["forever"]
        lt = fv.get("legacyTalents") or {}
        active_lt = [k for k, v in lt.items() if v]
        lnodes = fv.get("legacyNodes") or []
        print("\n--- WoW: Forever Specifics ---")
        print(
            f"  Dual Spec: {'Unlocked' if fv.get('dualSpecUnlocked') else 'Locked'} "
            f"| Merchant's Favor: {fv.get('merchantsFavor', 0)} "
            f"| Legacy Points: {fv.get('legacySpent', 0)} spent / {fv.get('legacyAvailable', 0)} avail (total {fv.get('legacyPoints', 0)})"
        )
        if lnodes:
            print(
                "  Legacy Talents: "
                + ", ".join(f"{n.get('name') or n.get('nodeId')} ({n.get('rank')}/{n.get('maxRank')})" for n in lnodes)
            )
        else:
            print("  Known Key Legacy Talents: " + (", ".join(active_lt) if active_lt else "none detected"))
        locks = fv.get("lockouts") or []
        if locks:
            print("  Saved Instances/Lockouts:")
            for lk in locks:
                print(f"    - {lk.get('name')} ({lk.get('difficulty')}, {lk.get('progress')}, resets in {fmt_duration(int(lk.get('resetSec') or 0))})")

    if (want_all or "mail" in want) and snap.get("mail"):
        ml = snap["mail"]
        inbox = ml.get("inbox") or []
        print(f"\n--- Mailbox ({len(inbox)} message(s)) ---")
        for msg in inbox[:25]:
            m_str = f" +{fmt_copper(int(msg.get('money') or 0))}" if msg.get("money") else ""
            its = ", ".join(f"{it.get('count', 1)}x {it.get('name', '')}" for it in (msg.get("items") or []))
            it_str = f" [{its}]" if its else ""
            print(f"  From {msg.get('sender', '?')}: {msg.get('subject', '')}{m_str}{it_str}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
