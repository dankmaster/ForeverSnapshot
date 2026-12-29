# ForeverSnapshot

**ForeverSnapshot** is a lightweight, 100% read-only, event-driven character snapshot addon (plus optional Python CLI tools) for **World of Warcraft: Forever** (`_forever_`, Interface `16001`).

- **Zero lag:** No `OnUpdate` loops; never runs scans in combat (`InCombatLockdown()` / `UnitAffectingCombat("player")`); debounced (2s general / 5s auras); bank & mail only scan when opened.
- **100% ToS-safe:** Uses only official, read-only WoW Lua APIs and writes to its own `SavedVariables` (`ForeverSnapshotDB`). No automation, no protected calls, no chat output to other players, no memory reading.
- **Multi-character & account-agnostic:** Automatically stores every character separately under `ForeverSnapshotDB.characters["<Name>-<Realm>"]`.
- **LLM / AI Ready:** See **[LLM.md](LLM.md)** for a compact AI-facing specification you can drop into ChatGPT, Claude, Gemini, or any coding agent so it understands the JSON schema and WoW: Forever rules immediately.

---

## Installation

### Option A — Download Release Zip (Recommended)
1. Download **`ForeverSnapshot.zip`** from the [Latest Release](https://github.com/dankmaster/ForeverSnapshot/releases/latest).
2. Extract it into your WoW: Forever AddOns folder so you end up with:
   ```text
   <WoW Folder>/_forever_/Interface/AddOns/ForeverSnapshot/ForeverSnapshot.toc
   <WoW Folder>/_forever_/Interface/AddOns/ForeverSnapshot/ForeverSnapshot.lua
   ```
3. Restart WoW: Forever once so the client discovers the new addon, and enable **ForeverSnapshot** in the AddOns menu.

### Option B — Clone from GitHub
```bash
git clone https://github.com/dankmaster/ForeverSnapshot.git "<WoW Folder>/_forever_/Interface/AddOns/ForeverSnapshot"
```

---

## In-Game Slash Commands

Aliases: `/snap` or `/fsnap`

| Command | Behavior | Requires `/reload`? |
|---|---|---|
| `/snap` | Immediate lightweight refresh of all sections into RAM (prints execution time in ms). Automatically written to disk on your next `/reload` or logout. | No (writes on logout/reload) |
| `/snap reload` (or `/snap rl`) | Full refresh + single `ReloadUI()` so `SavedVariables/ForeverSnapshot.lua` is flushed to disk immediately (including fresh enchants on already-equipped gear). | Yes (1× automatic) |
| `/snap copy` | Refreshes live data and opens a pre-selected **Raw JSON** copy window with the compact **core** payload (`meta`, `money`, `stats`, `equipped`, `buffs`, `currencies`, `skills`, `talents`, `forever`). Press `Ctrl+C`, then `Esc`. | **No** |
| `/snap copy <section>` | Opens the Raw JSON copy window for **one specific section** (`meta` + that section). Supported names & aliases: `stats`, `gear` (`equipped`), `buffs`, `skills` (`profs`), `talents`, `quests`, `currencies`, `reps` (`reputations`), `bags`, `bank`, `mail`, `collections` (`mounts`, `pets`), `forever` (`lockouts`), `legacyChallenges` (`legacy`). | **No** |
| `/snap copy all` | Opens the Raw JSON copy window with **every section** (including all bag/bank slots, quests, reputations, mail, and collections). | **No** |
| `/snap status` | Prints character key, last snapshot timestamp, total flush count, and last flush duration in ms. | No |

---

## SavedVariables & Raw JSON Data Schema (`schemaVersion = 1`)

Saved on disk at:
```text
_forever_/WTF/Account/<ACCOUNT_ID>/SavedVariables/ForeverSnapshot.lua
```

Top-level Lua structure:
```lua
ForeverSnapshotDB = {
  schemaVersion = 1,
  characters = {
    ["<Name>-<NormalizedRealm>"] = {
      meta        = { ... },
      money       = 123456,        -- copper (10000 = 1g)
      stats       = { ... },
      equipped    = { [0..19] = { ... } },
      buffs       = { ... },
      skills      = { ... },
      talents     = { ... },
      quests      = { ... },
      currencies  = { [currencyID] = { ... } },
      reputations = { ... },
      bags        = { ... },
      bank        = { ... },
      mail        = { ... },
      collections = { ... },
      forever     = { ... },
      legacyChallenges = { ... },
      snapMeta    = { ... },
    }
  }
}
```

### Section Reference

| Section Key | Copy Alias | Trigger Events | Raw Fields |
|---|---|---|---|
| `meta` | `meta` | `PLAYER_ENTERING_WORLD`, `PLAYER_LEVEL_UP`, `UPDATE_SHAPESHIFT_FORM`, any flush | `schemaVersion`, `name`, `realm`, `fullKey`, `class`, `classFile`, `race`, `raceFile`, `faction`, `level`, `xp`, `xpMax`, `xpRested`, `zone`, `subZone`, `mapID`, `x`, `y`, `lastPosition`, `formIndex`, `formName`, `updatedAt`, `updatedAtStr` |
| `stats` | `stats` | Gear/form/talent/aura changes (never in combat) | `capturedAt`, `formIndex`, `formName`, `hpMax`, `powerType`, `powerMax`, `attributes.{str,agi,sta,int,spi}.{base,effective,posBuff,negBuff}`, `armor.{base,effective,bonus,posBuff,negBuff}`, `defense.{base,modifier,total}`, `dodge`, `parry`, `block`, `meleeCrit`, `rangedCrit`, `spellCrit`, `hitModifier`, `spellHitModifier`, `attackPower.{base,posBuff,negBuff,total}`, `rangedAttackPower`, `mainSpeed`, `offSpeed`, `mainDmgMin`, `mainDmgMax`, `spellBonusDmg`, `spellBonusHeal`, `spellSchools[2..7]`, `mp5Base`, `mp5Casting`, `moveSpeedPct`, `resistances.{holy,fire,nature,frost,shadow,arcane}` |
| `equipped` | `gear` | `PLAYER_EQUIPMENT_CHANGED`, `UNIT_INVENTORY_CHANGED` (`"player"`) | Map `[0..19]` (`0`=Ammo, `1`=Head, `2`=Neck, `3`=Shoulder, `4`=Shirt, `5`=Chest, `6`=Waist, `7`=Legs, `8`=Feet, `9`=Wrist, `10`=Hands, `11`=Finger1, `12`=Finger2, `13`=Trinket1, `14`=Trinket2, `15`=Back, `16`=MainHand, `17`=OffHand, `18`=Ranged, `19`=Tabard). Each slot: `slot`, `itemID`, `enchantID`, `suffixID`, `link`, `name`, `quality`, `ilvl`, `reqLevel`, `itemType`, `itemSubType`, `equipLoc`, `dur`, `durMax` |
| `buffs` | `buffs` | `UNIT_AURA` (`"player"`, 5s debounce, out of combat) | `capturedAt`, `helpful[]`, `harmful[]` (`{ name, spellId, stacks, duration, remaining, source }`), `weaponEnchants.{hasMain, mainExpSec, mainCharges, mainId, hasOff, offExpSec, offCharges, offId}` |
| `skills` | `skills`, `profs` | `SKILL_LINES_CHANGED` | Array of `{ category, name, rank, maxRank, modifier }` (Professions, Secondary Skills, Weapon Skills) |
| `talents` | `talents` | `CHARACTER_POINTS_CHANGED`, `PLAYER_TALENT_UPDATE`, `ACTIVE_TALENT_GROUP_CHANGED`, `TRAIT_CONFIG_UPDATED` | `capturedAt`, `activeGroup`, `numGroups`, `groups[1..numGroups]` (full Dual Spec trees with `{ index, name, points, talents[] }`), `tabs` (active group shortcut), `traitNodes[]` (Forever `C_Traits` nodes `{ nodeId, entryId, spellId, name, rank, maxRank }`) |
| `quests` | `quests` | `QUEST_LOG_UPDATE` | Array of `{ title, level, tag, header, questId, isComplete, objectives[{ text, type, finished }] }` |
| `money` | *(in `core`)* | `PLAYER_MONEY` | Integer copper amount (`10000` = 1g) |
| `currencies` | `currencies` | `CURRENCY_DISPLAY_UPDATE` | Map `[currencyID] = { id, name, quantity, maxQuantity }` (always includes Merchant's Favor `3402`) |
| `reputations` | `reps` | `UPDATE_FACTION` | Array of `{ name, factionId, standingId, barMin, barMax, barValue }` (`standingId`: 1=Hated .. 4=Neutral .. 8=Exalted) |
| `bags` | `bags` | `BAG_UPDATE_DELAYED` | `updatedAt`, `slots[]` (bags `0..4`, reagent bag `5`), `keyring[]` (bag `-1`). Each slot: `{ bag, slot, itemID, enchantID, suffixID, count, quality, ilvl, reqLevel, isBound, bindType, sellPrice, name, link }`. `bindType`: `none`, `bop`, `boe`, `bou` or `quest`. `sellPrice`: vendor price per item in copper, `0` when a vendor does not buy it |
| `bank` | `bank` | `BANKFRAME_OPENED`, `PLAYERBANKSLOTS_CHANGED`, `BAG_UPDATE_DELAYED` while open (preserved when closed) | `updatedAt`, `purchasedBagSlots`, `slotsFull`, `slots[]` (bank tabs, containers `6..14`) |
| `mail` | `mail` | `MAIL_SHOW`, `MAIL_INBOX_UPDATE` (preserved when closed) | `updatedAt`, `count`, `total` (including mail the client has not listed yet), `inbox[{ sender, subject, money, cod, daysLeft, wasRead, items[{ id, name, count, link }] }]` |
| `collections` | `mounts`, `pets` | `COMPANION_LEARNED`, `UNIT_PET` (`"player"`) | `capturedAt`, `mounts[{ id, spellId, name }]`, `companions[{ id/speciesID, name, ... }]`, `activePet` (`{ name, level, family, hpMax, happiness }` or `nil`) |
| `forever` | `lockouts` | Currency/talent/instance updates | `capturedAt`, `dualSpecUnlocked`, `legacyPoints`, `legacyTalents.{reagentEconomy, permanence, gourmand}`, `merchantsFavor`, `lockouts[{ name, id, resetSec, difficulty, isRaid, maxPlayers, progress }]` |
| `legacyChallenges` | `legacy`, `challenges` | `ACHIEVEMENT_EARNED`, `CRITERIA_UPDATE` (at most once a minute) | `capturedAt`, `earned` (points), `list[{ id, name, description, category, points, done, date, criteria[{ text, done, quantity, required }] }]` (`done` is account-wide, `criteria` only on unfinished ones) |
| `rxp` | `rxp`, `guide` | `QUEST_LOG_UPDATE`, every 15 s out of combat, logout | `capturedAt`, `guideGroup`, `guideName`, `currentStep`, `totalSteps`, `nextGuide`, `steps[{ step, sticky, actions[] }]`, `remainingAccept[]`, `remainingTurnin[]`, `remainingComplete[]` |
| `snapMeta` | *(internal)* | Every flush | `flushes`, `lastFlushMs`, `lastSections[]` |

---

## Companion Python CLI Tools (`tools/`)

Requires Python 3.9+ (standard library only, zero external packages). Account folder and realm are auto-discovered from `_forever_/WTF/Account/` (or pass `--root`, `--account`, `--realm`, or set `WOW_FOREVER_ROOT`).

### `tools/inspect_character.py`
```bash
# List all characters across ForeverSnapshot.lua & Syndicator.lua
python tools/inspect_character.py --list

# Compact section index (recommended to avoid large outputs)
python tools/inspect_character.py --section index

# Targeted section analysis
python tools/inspect_character.py <char_name> --section stats buffs
python tools/inspect_character.py <char_name> --section gear
python tools/inspect_character.py <char_name> --section talents forever
python tools/inspect_character.py <char_name> --section quests

# Raw JSON output for one section
python tools/inspect_character.py <char_name> --section stats --json

# Analyze a pasted /snap copy JSON file from any player
python tools/inspect_character.py --from-json snapshot.json --section gear skills
```

### `tools/ah_lookup.py`
Reads live Auction House prices from `GoonbergTerminal.lua` and recipe crafting costs/sources from `ForeverRecipes`:
```bash
python tools/ah_lookup.py --search "Rugged Armor Kit"
python tools/ah_lookup.py --id 15564 11174 11177
python tools/ah_lookup.py --recipe "Enchant Bracer - Deflection"
```

## License

MIT — see [LICENSE](LICENSE).
