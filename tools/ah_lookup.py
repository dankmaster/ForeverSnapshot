#!/usr/bin/env python3
"""Query live WoW: Forever Auction House prices (GoonbergTerminal) and recipe craft costs (ForeverRecipes).

Data sources (all read-only, account & realm auto-discovered):
  - _forever_/WTF/Account/<ACCOUNT>/SavedVariables/GoonbergTerminal.lua
  - _forever_/Interface/AddOns/ForeverRecipes/Data/Recipes.lua
  - _forever_/Interface/AddOns/ForeverRecipes/Data/Sources.lua
  - _forever_/Interface/AddOns/ForeverRecipes/Data/Npcs.lua
  - _forever_/WTF/Account/<ACCOUNT>/SavedVariables/Syndicator.lua (supplemental item names)

Usage:
  python ah_lookup.py --id 15564 11174 11177
  python ah_lookup.py --search "Rugged Armor Kit"
  python ah_lookup.py --recipe "Enchant Bracer - Deflection"
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

PROF_NAMES = {
    40: "Poisons",
    129: "First Aid",
    164: "Blacksmithing",
    165: "Leatherworking",
    171: "Alchemy",
    185: "Cooking",
    186: "Mining",
    197: "Tailoring",
    202: "Engineering",
    333: "Enchanting",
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
        fp = d / "SavedVariables" / "GoonbergTerminal.lua"
        return fp.stat().st_mtime if fp.is_file() else 0.0
    dirs.sort(key=freshness, reverse=True)
    return dirs[0]


def fmt_copper(copper: Optional[int]) -> str:
    if copper is None:
        return "n/a"
    sign = "-" if copper < 0 else ""
    c = abs(int(round(copper)))
    g, rem = divmod(c, 10000)
    s, cp = divmod(rem, 100)
    if g > 0:
        return f"{sign}{g}g {s:02d}s {cp:02d}c"
    if s > 0:
        return f"{sign}{s}s {cp:02d}c"
    return f"{sign}{cp}c"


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


def load_goonberg_items(account_dir: Path, realm: Optional[str]) -> Tuple[Dict[int, Dict[str, object]], Optional[dt.datetime], str]:
    """Parse depth-1 ['items'] inside ['realms'][realm] in GoonbergTerminal.lua (auto-selects realm if omitted)."""
    gt_path = account_dir / "SavedVariables" / "GoonbergTerminal.lua"
    if not gt_path.is_file():
        raise FileNotFoundError(f"GoonbergTerminal.lua not found at {gt_path}")
    mtime = dt.datetime.fromtimestamp(gt_path.stat().st_mtime)
    text = gt_path.read_text(encoding="utf-8", errors="replace")

    rm = re.search(r'\["realms"\]\s*=\s*\{', text)
    if not rm:
        raise RuntimeError("Could not find ['realms'] in GoonbergTerminal.lua")
    realms_block, _ = extract_brace_block(text, rm.end() - 1)

    # Discover all top-level realms in realms_block
    realm_blocks: Dict[str, str] = {}
    i, n, depth, in_str, esc = 1, len(realms_block), 0, False, False
    while i < n - 1:
        ch = realms_block[i]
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
            km = re.match(r'\["([^"]+)"\]\s*=\s*\{', realms_block[i:])
            if km:
                rb, next_i = extract_brace_block(realms_block, i + km.end() - 1)
                realm_blocks[km.group(1)] = rb
                i = next_i
                continue
        i += 1

    if not realm_blocks:
        raise RuntimeError("No realms found in GoonbergTerminal.lua")

    if realm:
        if realm not in realm_blocks:
            raise RuntimeError(f"Realm '{realm}' not found. Available: {', '.join(realm_blocks.keys())}")
        chosen_realm = realm
    else:
        # Prefer the largest non-Neutral realm by block size
        chosen_realm = max(
            realm_blocks.keys(),
            key=lambda r: (0 if "neutral" in r.lower() else 1, len(realm_blocks[r])),
        )
    realm_block = realm_blocks[chosen_realm]

    # Track brace depth inside realm_block to find depth-1 ["items"] = {
    items_block: Optional[str] = None
    i = 1
    n = len(realm_block)
    depth = 0
    in_str = False
    esc = False
    while i < n - 1:
        ch = realm_block[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "{":
            depth += 1
            i += 1
            continue
        if ch == "}":
            depth -= 1
            i += 1
            continue
        if depth == 0 and realm_block.startswith('["items"]', i):
            m = re.match(r'\s*=\s*\{', realm_block[i + 9 :])
            if m:
                items_block, _ = extract_brace_block(realm_block, i + 9 + m.end() - 1)
                break
        i += 1

    if not items_block:
        raise RuntimeError(f"Could not find top-level ['items'] inside realm '{realm}'")

    items: Dict[int, Dict[str, object]] = {}
    i = 1
    n = len(items_block)
    depth = 0
    in_str = False
    esc = False
    while i < n - 1:
        ch = items_block[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            i += 1
            continue
        if ch == "{":
            depth += 1
            i += 1
            continue
        if ch == "}":
            depth -= 1
            i += 1
            continue
        if depth == 0 and ch == "[":
            km = re.match(r"\[(\d+)\]\s*=\s*\{", items_block[i:])
            if km:
                iid = int(km.group(1))
                entry, next_i = extract_brace_block(items_block, i + km.end() - 1)
                rec: Dict[str, object] = {}
                for fld in ("min", "mkt", "qty", "dt", "seen"):
                    fm = re.search(rf'\["{fld}"\]\s*=\s*(\d+)', entry)
                    if fm:
                        rec[fld] = int(fm.group(1))
                dm = re.search(r'\["d"\]\s*=\s*\{([^}]*)\}', entry)
                if dm:
                    nums = [int(x) for x in re.findall(r"\d+", dm.group(1))]
                    rec["d"] = [(nums[j], nums[j + 1]) for j in range(0, len(nums) - 1, 2)]
                items[iid] = rec
                i = next_i
                continue
        i += 1

    return items, mtime, chosen_realm


def load_recipes_and_names(root: Path, account_dir: Path) -> Tuple[Dict[int, Dict[str, object]], Dict[int, str], Dict[int, str]]:
    rec_path = root / "_forever_" / "Interface" / "AddOns" / "ForeverRecipes" / "Data" / "Recipes.lua"
    recipes: Dict[int, Dict[str, object]] = {}
    recipe_names: Dict[int, str] = {}
    item_names: Dict[int, str] = {}

    if rec_path.is_file():
        text = rec_path.read_text(encoding="utf-8", errors="replace")
        sec_rec_end = text.find("ns.RecipeMeta")
        sec_rnames = text.find("ns.RecipeNames")
        sec_inames = text.find("ns.ItemNames")

        if sec_rec_end > 0:
            pat = re.compile(
                r"^\[(\d+)\]=\{(\d+),\{([^}]*)\},\{([^}]*)\},(\{[^}]*\}|false),(\d+|false),(\d+|false)\}",
                re.M,
            )
            for m in pat.finditer(text[:sec_rec_end]):
                sid = int(m.group(1))
                prof_id = int(m.group(2))
                skills = [int(float(x)) for x in m.group(3).split(",") if x.strip()]
                raw_reags = [x.strip() for x in m.group(4).split(",") if x.strip()]
                reags = [
                    (int(float(raw_reags[j])), int(float(raw_reags[j + 1])))
                    for j in range(0, len(raw_reags) - 1, 2)
                ]
                out_raw = m.group(5)
                out_item, out_qty = None, 1
                if out_raw != "false":
                    op = [x.strip() for x in out_raw.strip("{}").split(",") if x.strip()]
                    if len(op) >= 2:
                        out_item = int(float(op[0]))
                        out_qty = max(1, int(float(op[1])))
                rec_item = int(m.group(6)) if m.group(6) != "false" else None
                recipes[sid] = {
                    "spell_id": sid,
                    "prof_id": prof_id,
                    "skills": skills,  # [learn, yellow, green, gray]
                    "reagents": reags,
                    "out_item": out_item,
                    "out_qty": out_qty,
                    "recipe_item": rec_item,
                }

        if sec_rnames > 0:
            end_rn = sec_inames if sec_inames > sec_rnames else len(text)
            for a, b in re.findall(r'^\[(\d+)\]="([^"]*)"', text[sec_rnames:end_rn], re.M):
                recipe_names[int(a)] = b
        if sec_inames > 0:
            for a, b in re.findall(r'^\[(\d+)\]="([^"]*)"', text[sec_inames:], re.M):
                item_names[int(a)] = b

    # Supplement item_names from Syndicator.lua (covers world-drop gear & consumables not in Recipes)
    syn_path = account_dir / "SavedVariables" / "Syndicator.lua"
    if syn_path.is_file():
        stext = syn_path.read_text(encoding="utf-8", errors="replace")
        for iid_s, nm in re.findall(r"Hitem:(\d+):[^|]+\|h\[([^\]]+)\]", stext):
            iid = int(iid_s)
            if iid not in item_names:
                item_names[iid] = nm

    return recipes, recipe_names, item_names


def load_sources_and_npcs(root: Path) -> Dict[str, object]:
    src_path = root / "_forever_" / "Interface" / "AddOns" / "ForeverRecipes" / "Data" / "Sources.lua"
    npc_path = root / "_forever_" / "Interface" / "AddOns" / "ForeverRecipes" / "Data" / "Npcs.lua"

    npcs: Dict[int, Tuple[str, str, str]] = {}  # id -> (name, faction, zone)
    if npc_path.is_file():
        ntext = npc_path.read_text(encoding="utf-8", errors="replace")
        for m in re.finditer(r'^\[(\d+)\]=\{"([^"]+)",(false|"[^"]+"),\{\[1\]="([^"]+)"', ntext, re.M):
            fac = m.group(3).strip('"') if m.group(3) != "false" else "N"
            npcs[int(m.group(1))] = (m.group(2), fac, m.group(4))

    trainers: set[int] = set()
    sellers: Dict[int, List[int]] = {}
    drops: Dict[int, List[Tuple[int, float]]] = {}
    vendor_costs: Dict[int, str] = {}
    favor_items: set[int] = set()
    bindings: Dict[int, str] = {}

    if src_path.is_file():
        stext = src_path.read_text(encoding="utf-8", errors="replace")
        def section(start_key: str, end_key: Optional[str]) -> str:
            s = stext.find(start_key)
            if s < 0:
                return ""
            e = stext.find(end_key, s) if end_key else len(stext)
            return stext[s : e if e > 0 else len(stext)]

        for m in re.finditer(r"^\[(\d+)\]=", section("ns.Trainers =", "ns.AutomaticRecipes ="), re.M):
            trainers.add(int(m.group(1)))
        for m in re.finditer(r"^\[(\d+)\]=\{([^}]+)\}", section("ns.Sellers =", "ns.Drops ="), re.M):
            sellers[int(m.group(1))] = [int(x) for x in re.findall(r"\d+", m.group(2))]
        for m in re.finditer(r"^\[(\d+)\]=\{(.+)\},?$", section("ns.Drops =", "ns.OtherDrops ="), re.M):
            dlist = [(int(a), float(b)) for a, b in re.findall(r"\{(\d+),([\d.]+)\}", m.group(2))]
            drops[int(m.group(1))] = dlist
        for m in re.finditer(r"^\[(\d+)\]=\{(.+)\},?$", section("ns.RecipeVendorCosts =", "ns.MerchantFavorItems ="), re.M):
            iid = int(m.group(1))
            line = m.group(2)
            am = re.search(r'\["amount"\]=(\d+),\["kind"\]="([^"]+)"', line)
            if am:
                amt, kind = int(am.group(1)), am.group(2)
                if kind == "money":
                    vendor_costs[iid] = fmt_copper(amt)
                elif kind == "currency":
                    vendor_costs[iid] = f"{amt} Merchant's Favor"
                else:
                    vendor_costs[iid] = f"{amt} {kind}"
        for m in re.finditer(r"^\[(\d+)\]=true", section("ns.MerchantFavorItems =", "ns.SourceMeta ="), re.M):
            favor_items.add(int(m.group(1)))
        for m in re.finditer(r'^\[(\d+)\]="([^"]+)"', section("ns.RecipeItemBinding =", "ns.SeasonalRecipes ="), re.M):
            bindings[int(m.group(1))] = m.group(2)

    return {
        "npcs": npcs,
        "trainers": trainers,
        "sellers": sellers,
        "drops": drops,
        "vendor_costs": vendor_costs,
        "favor_items": favor_items,
        "bindings": bindings,
    }


def fmt_ah_line(iid: int, name: str, ah: Dict[int, Dict[str, object]]) -> str:
    rec = ah.get(iid)
    if not rec:
        return f"  [{iid:>6}] {name:<36} | NOT LISTED on AH"
    min_p = fmt_copper(rec.get("min"))  # type: ignore[arg-type]
    mkt_p = fmt_copper(rec.get("mkt"))  # type: ignore[arg-type]
    qty = rec.get("qty", 0)
    ts = rec.get("dt") or rec.get("seen")
    ts_str = dt.datetime.fromtimestamp(int(ts)).strftime("%m-%d %H:%M") if ts else "?"
    buckets = rec.get("d") or []
    b_str = ", ".join(f"{fmt_copper(p)} x{q}" for p, q in buckets[:4])  # type: ignore[misc]
    return f"  [{iid:>6}] {name:<36} | min={min_p:<12} | mkt={mkt_p:<12} | qty={qty:<4} | scan={ts_str} | depth: {b_str}"


def describe_recipe_source(spell_id: int, rec_item: Optional[int], src: Dict[str, object]) -> str:
    parts: List[str] = []
    if spell_id in src["trainers"]:  # type: ignore[operator]
        parts.append("Trainer")
    if rec_item:
        bind = src["bindings"].get(rec_item, "unknown")  # type: ignore[union-attr]
        if bind == "pickup":
            parts.append("BoP")
        elif bind == "none":
            parts.append("BoE/Tradeable")
        if rec_item in src["favor_items"]:  # type: ignore[operator]
            parts.append("Merchant's Favor")
        if rec_item in src["sellers"]:  # type: ignore[operator]
            npcs = src["npcs"]  # type: ignore[assignment]
            vcost = src["vendor_costs"].get(rec_item, "")  # type: ignore[union-attr]
            vnames = []
            for nid in src["sellers"][rec_item][:3]:  # type: ignore[index]
                if nid in npcs:
                    n, f, z = npcs[nid]
                    vnames.append(f"{n} [{f}, {z}]")
                else:
                    vnames.append(f"NPC#{nid}")
            cost_s = f" ({vcost})" if vcost else ""
            parts.append(f"Vendor{cost_s}: " + "; ".join(vnames))
        if rec_item in src["drops"]:  # type: ignore[operator]
            npcs = src["npcs"]  # type: ignore[assignment]
            dnames = []
            for nid, pct in src["drops"][rec_item][:3]:  # type: ignore[index]
                if nid in npcs:
                    n, _, z = npcs[nid]
                    dnames.append(f"{n} ({z}, {pct:.1f}%)")
                else:
                    dnames.append(f"Mob#{nid} ({pct:.1f}%)")
            parts.append("Drops: " + "; ".join(dnames))
    return " | ".join(parts) if parts else "Unknown / Quest / Special"


def main() -> int:
    parser = argparse.ArgumentParser(description="Look up WoW: Forever live AH prices and recipe craft costs.")
    parser.add_argument("--id", nargs="+", type=int, help="One or more exact item IDs to look up on AH")
    parser.add_argument("--search", default=None, help="Search item names (substring, case-insensitive)")
    parser.add_argument("--recipe", default=None, help="Search recipes by name/output and calculate live craft cost")
    parser.add_argument("--realm", default=None, help="GoonbergTerminal realm key (auto-detected if omitted)")
    parser.add_argument("--account", default=None, help="Explicit WTF/Account folder name (auto-detected by default)")
    parser.add_argument("--limit", type=int, default=25, help="Max matches to display (default: 25)")
    parser.add_argument("--root", default=None, help="Explicit WoW installation root directory (or set WOW_FOREVER_ROOT)")
    args = parser.parse_args()

    if not (args.id or args.search or args.recipe):
        parser.print_help()
        return 1

    root = find_wow_root(args.root)
    account_dir = find_account_dir(root, args.account)
    ah, gt_mtime, chosen_realm = load_goonberg_items(account_dir, args.realm)
    recipes, recipe_names, item_names = load_recipes_and_names(root, account_dir)

    print(
        f"GoonbergTerminal.lua last modified: {gt_mtime.strftime('%Y-%m-%d %H:%M:%S') if gt_mtime else '?'} "
        f"| Realm: {chosen_realm} ({len(ah)} items cached)"
    )

    if args.id:
        print("\n=== Live AH Prices by ID ===")
        for iid in args.id:
            print(fmt_ah_line(iid, item_names.get(iid, f"Item#{iid}"), ah))

    if args.search:
        q = args.search.lower()
        hits = [(iid, nm) for iid, nm in item_names.items() if q in nm.lower()]
        hits.sort(key=lambda x: (0 if x[0] in ah else 1, x[1].lower()))
        print(f"\n=== Item Search '{args.search}' ({len(hits)} match(es), showing up to {args.limit}) ===")
        for iid, nm in hits[: args.limit]:
            print(fmt_ah_line(iid, nm, ah))

    if args.recipe:
        src = load_sources_and_npcs(root)
        q = args.recipe.lower()
        matches: List[Tuple[int, str, Dict[str, object]]] = []
        for sid, r in recipes.items():
            rname = recipe_names.get(sid, "")
            out_id = r["out_item"]
            oname = item_names.get(out_id, "") if out_id else ""
            if q in rname.lower() or q in oname.lower():
                matches.append((sid, rname or oname or f"Spell#{sid}", r))
        matches.sort(key=lambda x: (x[2]["skills"][0] if x[2]["skills"] else 0, x[1].lower()))  # type: ignore[index]
        print(f"\n=== Recipe Craft Cost Search '{args.recipe}' ({len(matches)} match(es), showing up to {args.limit}) ===")
        for sid, rname, r in matches[: args.limit]:
            prof = PROF_NAMES.get(int(r["prof_id"]), f"Prof#{r['prof_id']}")
            sk = r["skills"]
            sk_s = "/".join(str(x) for x in sk) if sk else "?"
            rec_item = r["recipe_item"]
            out_id = r["out_item"]
            out_qty = int(r["out_qty"])

            print(f"\n  [{sid}] {rname}  ({prof} | learn/Y/G/Gr: {sk_s})")
            print(f"    Source: {describe_recipe_source(sid, rec_item, src)}")  # type: ignore[arg-type]
            if rec_item:
                r_iname = item_names.get(rec_item, f"Recipe#{rec_item}")
                print(f"    Recipe Item: {fmt_ah_line(rec_item, r_iname, ah).strip()}")

            total_min = 0
            total_mkt = 0
            missing_min = False
            missing_mkt = False
            for rid, rqty in r["reagents"]:  # type: ignore[misc]
                r_nm = item_names.get(rid, f"Item#{rid}")
                rec = ah.get(rid)
                u_min = rec.get("min") if rec else None
                u_mkt = rec.get("mkt") if rec else None
                if u_min is not None:
                    total_min += int(u_min) * rqty
                else:
                    missing_min = True
                if u_mkt is not None:
                    total_mkt += int(u_mkt) * rqty
                else:
                    missing_mkt = True
                print(
                    f"      - {rqty:>2}x [{rid:>6}] {r_nm:<30} | unit min={fmt_copper(u_min):<11} "
                    f"| sub={fmt_copper(int(u_min) * rqty if u_min is not None else None):<11} | qty={rec.get('qty', 0) if rec else 0}"
                )
            min_note = " (incomplete)" if missing_min else ""
            mkt_note = " (incomplete)" if missing_mkt else ""
            print(f"    Total Craft Cost: min={fmt_copper(total_min)}{min_note} | mkt={fmt_copper(total_mkt)}{mkt_note}")
            if out_id:
                o_nm = item_names.get(out_id, f"Item#{out_id}")
                qty_tag = f" (makes {out_qty}x)" if out_qty > 1 else ""
                print(f"    Output{qty_tag}: {fmt_ah_line(out_id, o_nm, ah).strip()}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
