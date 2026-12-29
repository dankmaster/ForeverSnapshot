# ForeverSnapshot — LLM / AI Consumer Guide

This document explains how an AI assistant / LLM should interpret JSON or Lua snapshots produced by **ForeverSnapshot** for **World of Warcraft: Forever** (`_forever_`, Blizzard Classic+ build `1.60.1`, level cap `60`).

> **Critical Rule for AI Assistants:** Do **not** assume Vanilla 1.12, TBC, Season of Discovery, or private-server mechanics. WoW: Forever significantly modifies items, enchants, armor kits, food, elixirs, talents, and dungeons. Always trust the raw values in the snapshot and the Forever rules below.

---

## 1. Snapshot Structure (Sectioned Raw Format)

A `/snap copy` paste contains a compact **core** JSON object (or a single section via `/snap copy <section>`):

| Key | Contents & How to Interpret |
|---|---|
| `meta` | Character identity (`name`, `realm`, `classFile`, `race`, `faction`, `level`, `xp`/`xpMax`/`xpRested`), location (`zone`, `subZone`, `x`, `y`; inside instances use `lastPosition`), current shapeshift `formName` (`"Humanoid"`, `"Dire Bear Form"`, etc.), and `updatedAtStr`. |
| `money` | Total gold in **copper** (`10000` = `1g`, `100` = `1s`; e.g., `724258` = `72g 42s 58c`). |
| `stats` | Live combat stats **in `stats.formName`** (note: Druids in `"Humanoid"` form will show un-multiplied Bear HP/Armor — check `formName` before evaluating tank EHP!). Includes `hpMax`, `powerType`/`powerMax`, `attributes.{str,agi,sta,int,spi}`, `armor`, `defense`, `dodge`/`parry`/`block` (%), `meleeCrit`/`rangedCrit`/`spellCrit` (%), `hitModifier`, `attackPower`, `spellBonusDmg`/`spellBonusHeal`, `mp5Base`/`mp5Casting`, `resistances`. |
| `equipped` | Map keyed by WoW 0-based `slot` (`1`=Head, `2`=Neck, `3`=Shoulder, `4`=Shirt, `5`=Chest, `6`=Waist, `7`=Legs, `8`=Feet, `9`=Wrist, `10`=Hands, `11`=Finger1, `12`=Finger2, `13`=Trinket1, `14`=Trinket2, `15`=Back, `16`=MainHand, `17`=OffHand, `18`=Ranged/Relic, `19`=Tabard). Each item has `itemID`, `enchantID` (`0` = unenchanted), `suffixID` (non-zero = random enchant like *of the Monkey*), `name`, `ilvl`, `reqLevel`, `quality` (1=Common, 2=Uncommon, 3=Rare, 4=Epic), `itemSubType` (Leather/Plate/etc.), `dur`/`durMax`. |
| `buffs` | Active `helpful[]` and `harmful[]` auras with `spellId`, `name`, `stacks`, `duration` (sec), `remaining` (sec), plus `weaponEnchants` for temporary oils/stones/imbues. |
| `skills` | Character professions & secondary skills (`name`, `rank`, `maxRank`, `modifier`). |
| `talents` | WoW: Forever uses modern **`traitNodes[]`** (`nodeId`, `spellId`, `name`, `rank`, `maxRank`) plus `activeGroup`/`numGroups` for Dual Spec. |
| `currencies` | Map keyed by `currencyID` — notably **`3402` = Merchant's Favor** (used to buy BoP Forever recipes/enchants) and `1792` = Honor Points. |
| `forever` | WoW: Forever-specific state: `dualSpecUnlocked`, `merchantsFavor`, `legacyPoints`, `legacyTalents.{reagentEconomy, permanence, gourmand}`, and `lockouts[]`. |
| `legacyChallenges` | Every challenge that pays a Legacy point. `done` = finished on the account (the game does not say by which character), `criteria[]` = progress on unfinished ones. `earned` should equal `forever.legacyPoints`. `/snap copy legacy`. |
| `rxp` | RestedXP: `guideName`, `currentStep`/`totalSteps`, `nextGuide`, `steps[]` (open earlier steps, the current step and the next 8, each with `actions[{ tag, text, questId, x, y, zone, done }]`) and remaining quest IDs. `/snap copy rxp`. |
| *(On-demand sections)* | Only included if the user ran `/snap copy <section>` or `/snap copy all`: **`bags`** (incl. `keyring`), **`bank`**, **`quests`** (active Quest Log + objectives), **`reputations`**, **`mail`**, **`collections`** (mounts, companions, active combat pet). |

### Asking the User for More Data (Without Bloating Context)
If you need a section that isn't in the pasted `core` JSON, ask the user to run **only** that specific command in-game (no `/reload` required):
- `/snap copy bags` — check bag items / consumables / upgrade gear waiting for a level-up
- `/snap copy quests` — check active dungeon/zone quests
- `/snap copy bank` — check banked gear/mats (must have opened bank at least once)
- `/snap copy reps` — check faction reputations (e.g., *Durotar Supply and Logistics*)
- `/snap copy mounts` or `/snap copy mail` — check collections or mailbox

---

## 2. Common Enchant IDs (`equipped[slot].enchantID`)

| ID | Enchant / Armor Kit (WoW: Forever Values) |
|---|---|
| `8481` | **Thick Armor Kit** (`+4 Stamina, +32 Armor`) |
| `8490` | **Rugged Armor Kit** (`+5 Stamina, +40 Armor`) |
| `884` | **Cloak - Greater Defense** (`+60 Armor`, buffed from +50) |
| `1888` | **Cloak - Superior Defense** (`+70 Armor`) |
| `2622` | **Cloak - Dodge** (`+1% Dodge`) |
| `925` | **Bracer - Deflection** (`+7 Defense`, buffed from +3) |
| `856` / `929` | **Bracer - Greater Strength (`+7 Str`) / Greater Stamina (`+7 Sta`)** |
| `904` / `1887` | **Gloves - Agility (`+7 Agi`) / Greater Agility (`+10 Agi`)** |
| `911` | **Boots - Minor Speed** |
| `928` / `1891` | **Chest - Stats (`+3 All`) / Greater Stats (`+4 All`)** |
| `34` | **Iron Counterweight** (`+3% Haste`, 2H Mace/Axe/Polearm only) |

---

## 3. Key WoW: Forever Mechanics (Do Not Confuse With Vanilla 1.12)

1. **Elixirs & Flasks:**
   - **No Battle / Guardian split.**
   - **Flasks stack with Elixirs** (1 Flask + multiple Elixirs).
   - **1 Elixir per stat/effect type** (different stats stack freely; same-stat elixirs do not add together — highest wins). Greater elemental Protection Potions are **2-minute potions**.
2. **Food & Well Fed:**
   - All Forever Well Fed buffs grant **+5% Kill XP** below level 60 and **1 stat per aura** (Stamina, Armor, Agility, Strength, AP, **Crit**, Intellect, Spell Damage, Healing Teas, Spirit Smoothies).
   - **`Grilled Squid` gives Critical Strike in Forever, NOT Agility.**
3. **Armor Kits & Enchants:**
   - Leatherworking **Armor Kits** (Chest/Legs/Hands/Feet) grant **Stamina + Armor** (`Rugged` = `+5 Sta, +40 Arm`), plus `Forceful` (+AP/+Arm), `Mystic` (+SP/+Arm), `Core` (+3 Def), and `Wild Leather` (+10 Sta, +4 Def).
   - **Necklace enchants** exist (learn 210, Merchant's Favor BoP: `+5 Agi/Str/Def`, `+6 SP`, `+11 Heal/+4 SP`).
   - **Mid-level 2H enchants** (`Lesser Agility +15 Agi`, `Lesser Strength +15 Str`) and **Weapon procs** (`Recovery`, `Insight`, `Revelation`, `Grand Crusader`, `Grand Sorcerer`) exist.
4. **Classes, Races & Bear Form:**
   - **Undead Paladins**, **Dwarf Shamans**, **Skyborne** race, and **Dual Spec** (lvl 40, 50g) exist. Viable specs include **Shockadin**, **Enhancement Shaman Tank**, and **Battle Mage**.
   - **Druid Bear/Cat Form:** `+Weapon Damage` enchants (`Impact`/`Striking`) and `Windfury Totem` do **not** work in form. Base item armor is multiplied by Dire Bear Form (`+360%` + Thick Hide); flat bonus armor from Armor Kits/Cloak enchants is additive.
5. **Camping & Legacy System:**
   - `Camp Benefits` (`1229741`) lasts 1h (2h with `Pouch of Violet Dust`); overlapping stronger class buffs suppress camp buffs to 0 instead of canceling them.
   - Account-wide **Legacy Talents** include `Working Overtime` (+20% skill-up chance), `Reagent Economy` (no vendor reagents), `Permanence` (longer party/raid buffs), and `Gourmand` (up to +100% food duration).
6. **9 New 5-Player Dungeons:**
   - *Hall of Thanes* (13–18), *Ruins of Lordaeron* (15–20), *Excavation Site: Wetlands* (24–29), *City of Dalaran* (28–33), *The Drowned City* (35–40), *Krol'dok Stronghold* (40–47, *Riverglades*), *Alcaz Prison* (48–55), *Blackmaw Hold* (55–60), *Shaper's Terrace* (58–60).
