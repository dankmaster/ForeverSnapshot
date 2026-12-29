-- ForeverSnapshot: Event-driven, throttled, combat-safe raw character data exporter for WoW: Forever (1.60.1).
-- Zero OnUpdate loops. Never runs heavy scans in combat. Writes clean raw tables to ForeverSnapshotDB.

local ADDON_NAME = ...
local SCHEMA_VERSION = 1

local frame = CreateFrame("Frame", "ForeverSnapshotFrame")
local dirty = {}
local flushTimer = nil
local auraTimer = nil
local bankOpen = false
local mailOpen = false
local mailTimer = nil
local criteriaMoved = false
local charKey = nil
local copyFrame = nil

-- Safe pcall wrapper returning nil on error. Passes on every value: some calls
-- have useful ones after the tenth (GetItemInfo: vendor price and bind type).
local function dropStatus(ok, ...)
    if ok then
        return ...
    end
    return nil
end

local function safe(fn, ...)
    if type(fn) ~= "function" then
        return nil
    end
    return dropStatus(pcall(fn, ...))
end

local function inCombat()
    return (InCombatLockdown and InCombatLockdown()) or (UnitAffectingCombat and UnitAffectingCombat("player"))
end

local function getSpellName(spellId)
    if not spellId or spellId == 0 then return "" end
    if C_Spell and C_Spell.GetSpellName then
        local n = safe(C_Spell.GetSpellName, spellId)
        if n and n ~= "" then return n end
    end
    if GetSpellInfo then
        local n = safe(GetSpellInfo, spellId)
        if n and n ~= "" then return n end
    end
    return ""
end

local function getRealmSafe()
    local r = (GetNormalizedRealmName and safe(GetNormalizedRealmName)) or ""
    if r == "" and GetRealmName then r = safe(GetRealmName) or "" end
    if r == "" and GetCVar then r = safe(GetCVar, "realmName") or "" end
    return r
end

local function getCharKey()
    if charKey and not charKey:match("%-$") then
        return charKey
    end
    local name, realm = safe(UnitFullName, "player")
    name = name or UnitName("player") or "Unknown"
    realm = (realm and realm ~= "" and realm) or getRealmSafe()
    if realm == "" then realm = "Forever" end
    charKey = name .. "-" .. realm
    return charKey
end

local function ensureDB()
    ForeverSnapshotDB = ForeverSnapshotDB or {}
    ForeverSnapshotDB.schemaVersion = SCHEMA_VERSION
    ForeverSnapshotDB.characters = ForeverSnapshotDB.characters or {}
    local key = getCharKey()
    local c = ForeverSnapshotDB.characters[key]
    if not c then
        c = {}
        ForeverSnapshotDB.characters[key] = c
    end
    return c
end

local function parseLinkFields(link)
    if type(link) ~= "string" then
        return 0, 0, 0, ""
    end
    local payload, itemName = link:match("Hitem:([^|]+)|h%[([^%]]+)%]")
    if not payload then
        return 0, 0, 0, ""
    end
    local parts = {}
    for p in (payload .. ":"):gmatch("([^:]*):") do
        parts[#parts + 1] = p
    end
    local itemID = tonumber(parts[1]) or 0
    local enchantID = tonumber(parts[2]) or 0
    local suffixID = tonumber(parts[7]) or 0
    return itemID, enchantID, suffixID, itemName or ""
end

---------------------------------------------------------------------------
-- Section Scanners (all lightweight & pcall-guarded)
---------------------------------------------------------------------------

local function scanMeta(c)
    local name = UnitName("player") or "Unknown"
    local realm = getRealmSafe()
    local className, classFile = UnitClass("player")
    local raceName, raceFile = UnitRace("player")
    local faction = UnitFactionGroup("player")
    local level = UnitLevel("player") or 0
    local xp = safe(UnitXP, "player") or 0
    local xpMax = safe(UnitXPMax, "player") or 0
    local xpRested = safe(GetXPExhaustion) or 0
    local zone = safe(GetRealZoneText) or safe(GetZoneText) or ""
    local subZone = safe(GetSubZoneText) or ""

    local mapID, px, py = nil, nil, nil
    if C_Map and C_Map.GetBestMapForUnit then
        mapID = safe(C_Map.GetBestMapForUnit, "player")
        if mapID and C_Map.GetPlayerMapPosition then
            local pos = safe(C_Map.GetPlayerMapPosition, mapID, "player")
            if pos and pos.GetXY then
                local x, y = pos:GetXY()
                if x and y then
                    px = math.floor(x * 1000 + 0.5) / 10
                    py = math.floor(y * 1000 + 0.5) / 10
                end
            end
        end
    end

    local formIdx = safe(GetShapeshiftForm) or 0
    local formName = "Humanoid"
    if formIdx > 0 and GetShapeshiftFormInfo then
        local _, _, _, spellId = safe(GetShapeshiftFormInfo, formIdx)
        local sname = getSpellName(spellId)
        if sname ~= "" then
            formName = sname
        end
    end

    local now = time()
    -- Instances have no player map position. Keep the last known one next to the live zone.
    local lastPosition = c.meta and c.meta.lastPosition
    if px and py then
        lastPosition = { zone = zone, subZone = subZone, mapID = mapID, x = px, y = py, at = now }
    end
    c.meta = {
        schemaVersion = SCHEMA_VERSION,
        name = name,
        realm = realm,
        fullKey = getCharKey(),
        class = className or "",
        classFile = classFile or "",
        race = raceName or "",
        raceFile = raceFile or "",
        faction = faction or "",
        level = level,
        xp = xp,
        xpMax = xpMax,
        xpRested = xpRested,
        zone = zone,
        subZone = subZone,
        mapID = mapID,
        x = px,
        y = py,
        lastPosition = lastPosition,
        formIndex = formIdx,
        formName = formName,
        updatedAt = now,
        updatedAtStr = date("%Y-%m-%d %H:%M:%S", now),
    }
end

local function scanStats(c)
    local attrs = {}
    local attrKeys = { "str", "agi", "sta", "int", "spi" }
    for i = 1, 5 do
        local base, eff, pos, neg = safe(UnitStat, "player", i)
        if eff ~= nil then
            attrs[attrKeys[i]] = {
                base = base or 0,
                effective = eff or 0,
                posBuff = pos or 0,
                negBuff = neg or 0,
            }
        end
    end

    local armBase, armEff, armBonus, armPos, armNeg = safe(UnitArmor, "player")
    local defBase, defMod = safe(UnitDefense, "player")
    if (defBase or 0) == 0 and GetCombatRating and CR_DEFENSE_SKILL then
        defBase = (UnitLevel("player") or 0) * 5
        defMod = math.floor(safe(GetCombatRatingBonus, CR_DEFENSE_SKILL) or 0)
    end
    local apBase, apPos, apNeg = safe(UnitAttackPower, "player")
    local rapBase, rapPos, rapNeg = safe(UnitRangedAttackPower, "player")
    local mainSpd, offSpd = safe(UnitAttackSpeed, "player")
    local minDmg, maxDmg = safe(UnitDamage, "player")
    local mp5Base, mp5Cast = safe(GetManaRegen)
    local curSpeed = safe(GetUnitSpeed, "player") or 0

    local maxSpellDmg = 0
    local maxSpellCrit = 0
    local spellSchools = {}
    for school = 2, 7 do
        local sd = safe(GetSpellBonusDamage, school) or 0
        local sc = safe(GetSpellCritChance, school) or 0
        spellSchools[school] = { dmg = sd, crit = sc }
        if sd > maxSpellDmg then maxSpellDmg = sd end
        if sc > maxSpellCrit then maxSpellCrit = sc end
    end

    local resistances = {}
    local resNames = { [0] = "physical", [1] = "holy", [2] = "fire", [3] = "nature", [4] = "frost", [5] = "shadow", [6] = "arcane" }
    for r = 1, 6 do
        local rBase, rTotal, rBonus, rMinus = safe(UnitResistance, "player", r)
        if rTotal ~= nil then
            resistances[resNames[r]] = {
                base = rBase or 0,
                total = rTotal or 0,
                bonus = rBonus or 0,
                minus = rMinus or 0,
            }
        end
    end

    local formIdx = safe(GetShapeshiftForm) or 0
    local formName = (c.meta and c.meta.formName) or "Humanoid"
    local pType, pToken = safe(UnitPowerType, "player")

    c.stats = {
        capturedAt = time(),
        formIndex = formIdx,
        formName = formName,
        hpMax = safe(UnitHealthMax, "player") or 0,
        powerType = pToken or tostring(pType or ""),
        powerMax = safe(UnitPowerMax, "player") or 0,
        attributes = attrs,
        armor = {
            base = armBase or 0,
            effective = armEff or 0,
            bonus = armBonus or 0,
            posBuff = armPos or 0,
            negBuff = armNeg or 0,
        },
        defense = {
            base = defBase or 0,
            modifier = defMod or 0,
            total = (defBase or 0) + (defMod or 0),
        },
        dodge = safe(GetDodgeChance) or 0,
        parry = safe(GetParryChance) or 0,
        block = safe(GetBlockChance) or 0,
        meleeCrit = safe(GetCritChance) or 0,
        rangedCrit = safe(GetRangedCritChance) or 0,
        spellCrit = maxSpellCrit,
        hitModifier = safe(GetHitModifier) or 0,
        spellHitModifier = safe(GetSpellHitModifier) or 0,
        attackPower = {
            base = apBase or 0,
            posBuff = apPos or 0,
            negBuff = apNeg or 0,
            total = (apBase or 0) + (apPos or 0) + (apNeg or 0),
        },
        rangedAttackPower = {
            base = rapBase or 0,
            posBuff = rapPos or 0,
            negBuff = rapNeg or 0,
            total = (rapBase or 0) + (rapPos or 0) + (rapNeg or 0),
        },
        mainSpeed = mainSpd or 0,
        offSpeed = offSpd or 0,
        mainDmgMin = minDmg or 0,
        mainDmgMax = maxDmg or 0,
        spellBonusDmg = maxSpellDmg,
        spellBonusHeal = safe(GetSpellBonusHealing) or 0,
        spellSchools = spellSchools,
        mp5Base = (mp5Base or 0) * 5,
        mp5Casting = (mp5Cast or 0) * 5,
        moveSpeedPct = math.floor((curSpeed / 7) * 100 + 0.5),
        resistances = resistances,
    }
end

local function scanGear(c)
    local eq = {}
    for slot = 0, 19 do
        local link = safe(GetInventoryItemLink, "player", slot)
        if link then
            local itemID, enchantID, suffixID, linkName = parseLinkFields(link)
            local name, _, quality, ilvl, reqLevel, itemType, itemSubType, _, equipLoc = safe(GetItemInfo, link)
            local dur, durMax = safe(GetInventoryItemDurability, slot)
            eq[slot] = {
                slot = slot,
                itemID = itemID,
                enchantID = enchantID,
                suffixID = suffixID,
                link = link,
                name = name or linkName,
                quality = quality or safe(GetInventoryItemQuality, "player", slot) or 0,
                ilvl = ilvl or 0,
                reqLevel = reqLevel or 0,
                itemType = itemType or "",
                itemSubType = itemSubType or "",
                equipLoc = equipLoc or "",
                dur = dur,
                durMax = durMax,
            }
        end
    end
    c.equipped = eq
    c.equippedUpdatedAt = time()
end

local function scanBuffs(c)
    local helpful = {}
    local harmful = {}
    local nowG = GetTime()

    local function collect(filter, dest)
        if C_UnitAuras and C_UnitAuras.GetAuraDataByIndex then
            for i = 1, 60 do
                local aura = safe(C_UnitAuras.GetAuraDataByIndex, "player", i, filter)
                if not aura then break end
                local exp = aura.expirationTime or 0
                local rem = (exp > 0) and math.max(0, math.floor(exp - nowG)) or 0
                dest[#dest + 1] = {
                    name = aura.name or "",
                    spellId = aura.spellId or 0,
                    stacks = aura.applications or 0,
                    duration = math.floor(aura.duration or 0),
                    remaining = rem,
                    source = aura.sourceUnit or "",
                }
            end
        elseif UnitAura then
            for i = 1, 60 do
                local name, _, count, _, duration, expTime, source, _, _, spellId = safe(UnitAura, "player", i, filter)
                if not name then break end
                local rem = (expTime and expTime > 0) and math.max(0, math.floor(expTime - nowG)) or 0
                dest[#dest + 1] = {
                    name = name,
                    spellId = spellId or 0,
                    stacks = count or 0,
                    duration = math.floor(duration or 0),
                    remaining = rem,
                    source = source or "",
                }
            end
        end
    end

    collect("HELPFUL", helpful)
    collect("HARMFUL", harmful)

    local hasMain, mainExp, mainCharges, mainId, hasOff, offExp, offCharges, offId = safe(GetWeaponEnchantInfo)
    c.buffs = {
        capturedAt = time(),
        helpful = helpful,
        harmful = harmful,
        weaponEnchants = {
            hasMain = hasMain and true or false,
            mainExpSec = mainExp and math.floor(mainExp / 1000) or 0,
            mainCharges = mainCharges or 0,
            mainId = mainId or 0,
            hasOff = hasOff and true or false,
            offExpSec = offExp and math.floor(offExp / 1000) or 0,
            offCharges = offCharges or 0,
            offId = offId or 0,
        },
    }
end

local function scanContainerRange(bagIds)
    local getSlots = (C_Container and C_Container.GetContainerNumSlots) or GetContainerNumSlots
    local getInfo = C_Container and C_Container.GetContainerItemInfo
    local getLink = (C_Container and C_Container.GetContainerItemLink) or GetContainerItemLink
    local slots = {}
    if not getSlots then
        return slots
    end
    for _, bag in ipairs(bagIds) do
        local n = safe(getSlots, bag) or 0
        for s = 1, n do
            local link, count, quality, itemID, isBound = nil, 1, 0, 0, nil
            if getInfo then
                local info = safe(getInfo, bag, s)
                if info and info.hyperlink then
                    link = info.hyperlink
                    count = info.stackCount or 1
                    quality = info.quality or 0
                    itemID = info.itemID or 0
                    isBound = info.isBound and true or false
                end
            elseif getLink then
                link = safe(getLink, bag, s)
                if link and GetContainerItemInfo then
                    local _, cnt, _, qual = safe(GetContainerItemInfo, bag, s)
                    count = cnt or 1
                    quality = qual or 0
                end
            end
            if link then
                local pid, eid, sid, lname = parseLinkFields(link)
                if itemID == 0 then itemID = pid end
                local bindMap = { [0] = "none", [1] = "bop", [2] = "boe", [3] = "bou", [4] = "quest" }
                local _, _, _, ilvl, reqLevel, _, _, _, _, _, sellPrice, _, _, bindType = safe(GetItemInfo, link)
                slots[#slots + 1] = {
                    bag = bag,
                    slot = s,
                    itemID = itemID,
                    enchantID = eid,
                    suffixID = sid,
                    count = count,
                    quality = quality,
                    ilvl = ilvl or 0,
                    reqLevel = reqLevel or 0,
                    isBound = isBound,
                    bindType = bindMap[bindType or 0] or "none",
                    sellPrice = sellPrice or 0,
                    name = lname,
                    link = link,
                }
            end
        end
    end
    return slots
end

-- Bags, keyring and bank have other container IDs in Forever than in the older Classic clients:
-- 5 is the reagent bag, -1 the keyring and 6..14 the bank tabs. Read them from the client.
local function containerIDs()
    local idx = Enum and Enum.BagIndex
    if not (idx and idx.CharacterBankTab_1) then
        return { 0, 1, 2, 3, 4 }, { -2 }, { -1, 5, 6, 7, 8, 9, 10 }
    end
    local bags, bank = { 0, 1, 2, 3, 4 }, {}
    if idx.ReagentBag then bags[#bags + 1] = idx.ReagentBag end
    for i = 1, 9 do
        local tab = idx["CharacterBankTab_" .. i]
        if tab then bank[#bank + 1] = tab end
    end
    return bags, { idx.Keyring }, bank
end

local function scanBags(c)
    local bags, keyring = containerIDs()
    c.bags = {
        updatedAt = time(),
        slots = scanContainerRange(bags),
        keyring = scanContainerRange(keyring),
    }
end

local function scanBank(c)
    if not bankOpen then
        return
    end
    local _, _, bankBags = containerIDs()
    local slots = scanContainerRange(bankBags)
    local numSlots, full = safe(GetNumBankSlots)
    c.bank = {
        updatedAt = time(),
        purchasedBagSlots = numSlots or 0,
        slotsFull = full and true or false,
        slots = slots,
    }
end

local function scanMail(c)
    if not GetInboxNumItems or not GetInboxHeaderInfo then
        return
    end
    -- Away from a mailbox the client reports an empty inbox. Keep the last one read.
    if not mailOpen then
        return
    end
    local n, total = safe(GetInboxNumItems)
    n = n or 0
    local inbox = {}
    for i = 1, n do
        local _, _, sender, subject, money, cod, daysLeft, _, wasRead = safe(GetInboxHeaderInfo, i)
        if sender or subject then
            local items = {}
            if GetInboxItem then
                for a = 1, ATTACHMENTS_MAX_RECEIVE or 16 do
                    -- An item the client has not loaded yet has an ID but no name.
                    local iname, itemID, _, count = safe(GetInboxItem, i, a)
                    if iname or itemID then
                        local ilink = GetInboxItemLink and safe(GetInboxItemLink, i, a) or ""
                        if not iname or iname == "" then
                            iname = ilink:match("%[(.-)%]") or ("item:" .. tostring(itemID))
                        end
                        items[#items + 1] = { id = itemID, name = iname, count = count or 1, link = ilink }
                    end
                end
            end
            inbox[#inbox + 1] = {
                sender = sender or "",
                subject = subject or "",
                money = money or 0,
                cod = cod or 0,
                daysLeft = daysLeft and math.floor(daysLeft * 10 + 0.5) / 10 or 0,
                wasRead = wasRead and true or false,
                items = items,
            }
        end
    end
    c.mail = {
        updatedAt = time(),
        count = #inbox,
        -- The client lists a limited number at a time; total includes the ones still waiting.
        total = math.max(total or 0, #inbox),
        inbox = inbox,
    }
end

local function scanMoneyAndCurrencies(c)
    c.money = safe(GetMoney) or 0

    local cur = {}
    if C_CurrencyInfo then
        -- Always capture Merchant's Favor (3402) explicitly
        if C_CurrencyInfo.GetCurrencyInfo then
            local mf = safe(C_CurrencyInfo.GetCurrencyInfo, 3402)
            if mf and mf.name then
                cur[3402] = {
                    id = 3402,
                    name = mf.name,
                    quantity = mf.quantity or 0,
                    maxQuantity = mf.maxQuantity or 0,
                }
            end
        end
        if C_CurrencyInfo.GetCurrencyListSize and C_CurrencyInfo.GetCurrencyListInfo then
            local n = safe(C_CurrencyInfo.GetCurrencyListSize) or 0
            for i = 1, n do
                local info = safe(C_CurrencyInfo.GetCurrencyListInfo, i)
                if info and not info.isHeader then
                    local cid = info.currencyTypesID
                    if not cid and C_CurrencyInfo.GetCurrencyListLink and C_CurrencyInfo.GetCurrencyIDFromLink then
                        local link = safe(C_CurrencyInfo.GetCurrencyListLink, i)
                        if link then
                            cid = safe(C_CurrencyInfo.GetCurrencyIDFromLink, link)
                        end
                    end
                    if cid then
                        cur[cid] = {
                            id = cid,
                            name = info.name or "",
                            quantity = info.quantity or 0,
                            maxQuantity = info.maxQuantity or 0,
                        }
                    end
                end
            end
        end
    end
    c.currencies = cur
end

local function scanReputations(c)
    local reps = {}
    -- Modern C_Reputation API (WoW: Forever 1.60.1)
    if C_Reputation and C_Reputation.GetNumFactions and C_Reputation.GetFactionDataByIndex then
        local n = safe(C_Reputation.GetNumFactions) or 0
        for i = 1, n do
            local d = safe(C_Reputation.GetFactionDataByIndex, i)
            if d and d.name and (not d.isHeader or d.isHeaderWithRep) then
                reps[#reps + 1] = {
                    name = d.name,
                    factionId = d.factionID or 0,
                    standingId = d.reaction or 0,
                    barMin = d.currentReactionThreshold or 0,
                    barMax = d.nextReactionThreshold or 0,
                    barValue = d.currentStanding or 0,
                }
            end
        end
    elseif GetNumFactions and GetFactionInfo then
        local n = safe(GetNumFactions) or 0
        for i = 1, n do
            local name, _, standingId, barMin, barMax, barValue, _, _, isHeader, _, hasRep, _, _, factionId = safe(GetFactionInfo, i)
            if name and (not isHeader or hasRep) then
                reps[#reps + 1] = {
                    name = name,
                    factionId = factionId or 0,
                    standingId = standingId or 0,
                    barMin = barMin or 0,
                    barMax = barMax or 0,
                    barValue = barValue or 0,
                }
            end
        end
    end
    c.reputations = reps
end

local function scanProfessions(c)
    local skills = {}
    -- Modern GetProfessions API (used on Forever 1.60.1)
    if GetProfessions and GetProfessionInfo then
        local p1, p2, arch, fish, cook, firstAid = safe(GetProfessions)
        local slots = {
            { idx = p1, cat = "Professions" },
            { idx = p2, cat = "Professions" },
            { idx = arch, cat = "Secondary Skills" },
            { idx = fish, cat = "Secondary Skills" },
            { idx = cook, cat = "Secondary Skills" },
            { idx = firstAid, cat = "Secondary Skills" },
        }
        for _, entry in ipairs(slots) do
            if entry.idx then
                local name, _, rank, maxRank, _, _, _, mod = safe(GetProfessionInfo, entry.idx)
                if name then
                    skills[#skills + 1] = {
                        category = entry.cat,
                        name = name,
                        rank = rank or 0,
                        maxRank = maxRank or 0,
                        modifier = mod or 0,
                    }
                end
            end
        end
    end
    -- Classic GetSkillLineInfo fallback
    if #skills == 0 and GetNumSkillLines and GetSkillLineInfo then
        local currentHeader = ""
        local n = safe(GetNumSkillLines) or 0
        for i = 1, n do
            local name, isHeader, _, rank, _, modifier, maxRank = safe(GetSkillLineInfo, i)
            if name then
                if isHeader then
                    currentHeader = name
                else
                    skills[#skills + 1] = {
                        category = currentHeader,
                        name = name,
                        rank = rank or 0,
                        maxRank = maxRank or 0,
                        modifier = modifier or 0,
                    }
                end
            end
        end
    end
    c.skills = skills
end

local function scanTalents(c)
    local activeGroup = (GetActiveTalentGroup and safe(GetActiveTalentGroup)) or 1
    local numGroups = (GetNumTalentGroups and safe(GetNumTalentGroups)) or 1
    local out = {
        capturedAt = time(),
        activeGroup = activeGroup,
        numGroups = numGroups,
        groups = {},
        tabs = {},
        traitNodes = {},
    }

    -- Classic / Dual Spec talent tree API (captures BOTH Dual Spec groups 1..numGroups)
    if GetNumTalentTabs and GetTalentTabInfo then
        local nTabs = safe(GetNumTalentTabs) or 0
        for g = 1, math.max(1, numGroups) do
            local gTabs = {}
            for tab = 1, nTabs do
                local tName, _, pts = safe(GetTalentTabInfo, tab, false, false, g)
                if not tName then
                    tName, _, pts = safe(GetTalentTabInfo, tab)
                end
                local tabEntry = {
                    index = tab,
                    name = tName or ("Tab" .. tab),
                    points = tonumber(pts) or 0,
                    talents = {},
                }
                if GetNumTalents and GetTalentInfo then
                    local nTal = safe(GetNumTalents, tab) or 0
                    local sumPts = 0
                    for ti = 1, nTal do
                        local name, _, tier, col, rank, maxRank = safe(GetTalentInfo, tab, ti, false, false, g)
                        if not name then
                            name, _, tier, col, rank, maxRank = safe(GetTalentInfo, tab, ti)
                        end
                        if name and (rank or 0) > 0 then
                            sumPts = sumPts + (rank or 0)
                            tabEntry.talents[#tabEntry.talents + 1] = {
                                name = name,
                                tier = tier or 0,
                                col = col or 0,
                                rank = rank or 0,
                                maxRank = maxRank or 0,
                            }
                        end
                    end
                    if tabEntry.points == 0 and sumPts > 0 then
                        tabEntry.points = sumPts
                    end
                end
                gTabs[#gTabs + 1] = tabEntry
            end
            out.groups[g] = gTabs
            if g == activeGroup then
                out.tabs = gTabs
            end
        end
    end

    -- Forever C_Traits API (if active)
    if C_ClassTalents and C_ClassTalents.GetActiveConfigID and C_Traits and C_Traits.GetConfigInfo then
        local cfgId = safe(C_ClassTalents.GetActiveConfigID)
        if cfgId then
            local cfgInfo = safe(C_Traits.GetConfigInfo, cfgId)
            if cfgInfo and cfgInfo.treeIDs then
                for _, treeId in ipairs(cfgInfo.treeIDs) do
                    local nodes = safe(C_Traits.GetTreeNodes, treeId) or {}
                    for _, nodeId in ipairs(nodes) do
                        local ni = safe(C_Traits.GetNodeInfo, cfgId, nodeId)
                        if ni and (ni.currentRank or 0) > 0 then
                            local entryId = ni.activeEntry and ni.activeEntry.entryID
                            local spellId, spellName = 0, ""
                            if entryId and C_Traits.GetEntryInfo then
                                local ei = safe(C_Traits.GetEntryInfo, cfgId, entryId)
                                if ei and ei.definitionID and C_Traits.GetDefinitionInfo then
                                    local di = safe(C_Traits.GetDefinitionInfo, ei.definitionID)
                                    if di and di.spellID then
                                        spellId = di.spellID
                                        spellName = getSpellName(spellId)
                                    end
                                end
                            end
                            out.traitNodes[#out.traitNodes + 1] = {
                                nodeId = nodeId,
                                entryId = entryId or 0,
                                spellId = spellId,
                                name = spellName,
                                rank = ni.currentRank or 0,
                                maxRank = ni.maxRanks or 0,
                            }
                        end
                    end
                end
            end
        end
    end

    c.talents = out
end

local function scanCollections(c)
    local mounts = {}
    local companions = {}

    -- Modern Mount Journal (if Forever exposes it)
    if C_MountJournal and C_MountJournal.GetMountIDs and C_MountJournal.GetMountInfoByID then
        local ids = safe(C_MountJournal.GetMountIDs) or {}
        for _, mid in ipairs(ids) do
            local name, spellId, _, _, _, _, _, _, _, _, isCollected = safe(C_MountJournal.GetMountInfoByID, mid)
            if isCollected and name then
                mounts[#mounts + 1] = { id = mid, spellId = spellId or 0, name = name }
            end
        end
    elseif GetNumCompanions and GetCompanionInfo then
        local nm = safe(GetNumCompanions, "MOUNT") or 0
        for i = 1, nm do
            local cid, cname, spellId = safe(GetCompanionInfo, "MOUNT", i)
            if cname then
                mounts[#mounts + 1] = { id = cid or 0, spellId = spellId or 0, name = cname }
            end
        end
    end

    -- Companions / Mini-pets
    if C_PetJournal and C_PetJournal.GetNumPets and C_PetJournal.GetPetInfoByIndex then
        local _, owned = safe(C_PetJournal.GetNumPets)
        local n = math.min(owned or 0, 500)
        for i = 1, n do
            local petID, speciesID, isOwned, customName, level, _, _, speciesName = safe(C_PetJournal.GetPetInfoByIndex, i)
            if isOwned and (speciesName or customName) then
                companions[#companions + 1] = {
                    speciesID = speciesID or 0,
                    name = customName or speciesName or "",
                    species = speciesName or "",
                    level = level or 1,
                }
            end
        end
    elseif GetNumCompanions and GetCompanionInfo then
        local nc = safe(GetNumCompanions, "CRITTER") or 0
        for i = 1, nc do
            local cid, cname, spellId = safe(GetCompanionInfo, "CRITTER", i)
            if cname then
                companions[#companions + 1] = { id = cid or 0, spellId = spellId or 0, name = cname }
            end
        end
    end

    -- Active Hunter/Warlock combat pet
    local activePet = nil
    if UnitExists and safe(UnitExists, "pet") then
        local hap = GetPetHappiness and safe(GetPetHappiness)
        activePet = {
            name = safe(UnitName, "pet") or "",
            level = safe(UnitLevel, "pet") or 0,
            family = safe(UnitCreatureFamily, "pet") or "",
            hpMax = safe(UnitHealthMax, "pet") or 0,
            happiness = hap or 0,
        }
    end

    c.collections = {
        capturedAt = time(),
        mounts = mounts,
        companions = companions,
        activePet = activePet,
    }
end

local function hasSpell(spellId)
    if IsPlayerSpell and safe(IsPlayerSpell, spellId) then return true end
    if IsSpellKnown and safe(IsSpellKnown, spellId) then return true end
    return false
end

local function scanForeverSpecifics(c)
    local legacyTalents = {
        reagentEconomy = hasSpell(1225503),
        permanence = hasSpell(1225502),
        gourmand = hasSpell(1225499),
    }

    -- Read ALL Legacy talent trees & currency/points via C_Traits + Constants.LegacyConsts
    local legacyNodes = {}
    local legacySpent = 0
    local legacyAvailable = 0
    local legacyTotal = 0
    if C_Traits and C_Traits.GetConfigIDByTreeID and C_Traits.GetTreeNodes and C_Traits.GetNodeInfo then
        local treeIds = {}
        local seenTrees = {}
        local consts = rawget(_G, "Constants")
        local lConsts = type(consts) == "table" and consts.LegacyConsts
        if type(lConsts) == "table" then
            for k, v in pairs(lConsts) do
                if type(k) == "string" and k:find("TREE") and type(v) == "number" and not seenTrees[v] then
                    seenTrees[v] = true
                    treeIds[#treeIds + 1] = { key = k, id = v }
                end
            end
        end
        -- Fallback to known Professions tree 1187 if Constants.LegacyConsts wasn't populated
        if #treeIds == 0 then
            treeIds[#treeIds + 1] = { key = "LEGACY_TREE_PROFESSIONS_ID", id = 1187 }
        end

        local seenConfigs = {}
        local seenNodes = {}
        for _, tEntry in ipairs(treeIds) do
            local cfgId = safe(C_Traits.GetConfigIDByTreeID, tEntry.id)
            if cfgId then
                -- Also discover any sibling trees in the same Legacy config
                if not seenConfigs[cfgId] then
                    seenConfigs[cfgId] = true
                    if C_Traits.GetConfigInfo then
                        local ci = safe(C_Traits.GetConfigInfo, cfgId)
                        if ci and ci.treeIDs then
                            for _, sid in ipairs(ci.treeIDs) do
                                if not seenTrees[sid] then
                                    seenTrees[sid] = true
                                    treeIds[#treeIds + 1] = { key = "TREE_" .. sid, id = sid }
                                end
                            end
                        end
                    end
                end

                if C_Traits.GetTreeCurrencyInfo then
                    local cinfo = safe(C_Traits.GetTreeCurrencyInfo, cfgId, tEntry.id, true)
                    if type(cinfo) == "table" then
                        for _, ci in ipairs(cinfo) do
                            if type(ci) == "table" then
                                local q = tonumber(ci.quantity) or 0
                                local m = tonumber(ci.maxQuantity) or 0
                                local s = tonumber(ci.spent) or 0
                                if q > legacyAvailable then legacyAvailable = q end
                                if s > legacySpent then legacySpent = s end
                                if (q + s) > legacyTotal then legacyTotal = q + s end
                                if m > legacyTotal then legacyTotal = m end
                            end
                        end
                    end
                end

                local nodes = safe(C_Traits.GetTreeNodes, tEntry.id) or {}
                for _, nodeId in ipairs(nodes) do
                    if not seenNodes[nodeId] then
                        local ni = safe(C_Traits.GetNodeInfo, cfgId, nodeId)
                        local rank = ni and (tonumber(ni.activeRank) or tonumber(ni.currentRank) or 0) or 0
                        if rank > 0 then
                            seenNodes[nodeId] = true
                            local entryId = ni.activeEntry and ni.activeEntry.entryID
                            local spellId, spellName = 0, ""
                            if entryId and C_Traits.GetEntryInfo then
                                local ei = safe(C_Traits.GetEntryInfo, cfgId, entryId)
                                if ei and ei.definitionID and C_Traits.GetDefinitionInfo then
                                    local di = safe(C_Traits.GetDefinitionInfo, ei.definitionID)
                                    if di then
                                        spellId = di.spellID or 0
                                        spellName = (di.overrideName and di.overrideName ~= "" and di.overrideName) or getSpellName(spellId)
                                    end
                                end
                            end
                            legacyNodes[#legacyNodes + 1] = {
                                treeId = tEntry.id,
                                treeKey = tEntry.key,
                                nodeId = nodeId,
                                spellId = spellId,
                                name = spellName,
                                rank = rank,
                                maxRank = tonumber(ni.maxRanks) or 0,
                            }
                        end
                    end
                end
            end
        end
    end
    if legacySpent == 0 and #legacyNodes > 0 then
        for _, n in ipairs(legacyNodes) do
            legacySpent = legacySpent + (n.rank or 0)
        end
    end

    local lockouts = {}
    if GetNumSavedInstances and GetSavedInstanceInfo then
        local n = safe(GetNumSavedInstances) or 0
        for i = 1, n do
            local name, id, reset, diff, locked, extended, _, isRaid, maxPlayers, diffName, numEnc, encProg = safe(GetSavedInstanceInfo, i)
            if name and (locked or extended) then
                lockouts[#lockouts + 1] = {
                    name = name,
                    id = id or 0,
                    resetSec = reset or 0,
                    difficulty = diffName or tostring(diff or ""),
                    isRaid = isRaid and true or false,
                    maxPlayers = maxPlayers or 0,
                    progress = string.format("%d/%d", encProg or 0, numEnc or 0),
                }
            end
        end
    end

    local dualSpecUnlocked = ((GetNumTalentGroups and safe(GetNumTalentGroups)) or 1) > 1
    local legacyPts = (legacyTotal > 0 and legacyTotal) or ((GetTotalAchievementPoints and safe(GetTotalAchievementPoints)) or 0)
    local favor = 0
    if C_CurrencyInfo and C_CurrencyInfo.GetCurrencyInfo then
        local mf = safe(C_CurrencyInfo.GetCurrencyInfo, 3402)
        if mf and mf.quantity then favor = mf.quantity end
    end

    c.forever = {
        capturedAt = time(),
        dualSpecUnlocked = dualSpecUnlocked,
        legacyPoints = legacyPts,
        legacySpent = legacySpent,
        legacyAvailable = legacyAvailable,
        legacyNodes = legacyNodes,
        legacyTalents = legacyTalents,
        merchantsFavor = favor,
        lockouts = lockouts,
    }
end

-- Which Legacy challenges the account has finished and what is left of the others. The game lists
-- them as achievements, and only the ones that pay a Legacy point are kept.
-- Who finished one is not saved: wasEarnedByMe is true on every character of the account.
local function scanLegacyChallenges(c)
    if not (GetCategoryList and GetCategoryNumAchievements and GetAchievementInfo and C_Traits and C_Traits.GetTraitCurrencyForAchievement) then
        return
    end
    local consts = rawget(_G, "Constants")
    consts = type(consts) == "table" and consts.LegacyConsts
    local currencyID = type(consts) == "table" and consts.LEGACY_POINTS_TRAIT_CURRENCY_ID or 4225

    local list, seen = {}, {}
    local earned = 0
    local function add(id, category)
        if not id or seen[id] then return end
        seen[id] = true
        local points = tonumber((safe(C_Traits.GetTraitCurrencyForAchievement, currencyID, id))) or 0
        if points <= 0 then return end
        local _, name, _, completed, month, day, year, description = safe(GetAchievementInfo, id)
        if not name then return end
        local entry = {
            id = id,
            name = name,
            description = description or "",
            category = category,
            points = points,
            done = completed and true or false,
        }
        if completed then
            earned = earned + points
            if year and month and day then
                entry.date = string.format("%04d-%02d-%02d", year < 100 and year + 2000 or year, month, day)
            end
        else
            local criteria = {}
            for i = 1, tonumber((safe(GetAchievementNumCriteria, id))) or 0 do
                local text, _, met, quantity, required = safe(GetAchievementCriteriaInfo, id, i)
                criteria[i] = {
                    text = text or "",
                    done = met and true or false,
                    quantity = tonumber(quantity) or 0,
                    required = tonumber(required) or 0,
                }
            end
            entry.criteria = criteria
        end
        list[#list + 1] = entry
    end

    for _, categoryID in ipairs(safe(GetCategoryList) or {}) do
        local category = safe(GetCategoryInfo, categoryID) or ""
        for index = 1, tonumber((safe(GetCategoryNumAchievements, categoryID))) or 0 do
            local id = safe(GetAchievementInfo, categoryID, index)
            add(id, category)
            -- Only one step of a series (level 25, 45, 60) may be listed: follow it both ways.
            local step = id and safe(GetPreviousAchievement, id)
            while step and not seen[step] do
                add(step, category)
                step = safe(GetPreviousAchievement, step)
            end
            step = id and safe(GetNextAchievement, id)
            while step and not seen[step] do
                add(step, category)
                step = safe(GetNextAchievement, step)
            end
        end
    end

    -- Nothing listed means the game is not ready yet: keep what was saved before.
    if #list == 0 then return end
    c.legacyChallenges = { capturedAt = time(), earned = earned, list = list }
end

local function scanQuests(c)
    local quests = {}
    local curHeader = ""
    -- Modern C_QuestLog API (WoW: Forever 1.60.1)
    if C_QuestLog and C_QuestLog.GetNumQuestLogEntries and C_QuestLog.GetInfo then
        local n = safe(C_QuestLog.GetNumQuestLogEntries) or 0
        for i = 1, n do
            local info = safe(C_QuestLog.GetInfo, i)
            if info and info.title then
                if info.isHeader then
                    curHeader = info.title
                elseif not info.isHidden then
                    local qid = info.questID or 0
                    local objs = {}
                    if qid > 0 and C_QuestLog.GetQuestObjectives then
                        local rawObjs = safe(C_QuestLog.GetQuestObjectives, qid) or {}
                        for _, o in ipairs(rawObjs) do
                            if o and o.text then
                                objs[#objs + 1] = {
                                    text = o.text,
                                    type = o.type or "",
                                    finished = o.finished and true or false,
                                }
                            end
                        end
                    end
                    local isComp = 0
                    if qid > 0 and C_QuestLog.IsComplete and safe(C_QuestLog.IsComplete, qid) then
                        isComp = 1
                    elseif qid > 0 and C_QuestLog.IsFailed and safe(C_QuestLog.IsFailed, qid) then
                        isComp = -1
                    end
                    local tag = ""
                    if qid > 0 and C_QuestLog.GetQuestTagInfo then
                        local ti = safe(C_QuestLog.GetQuestTagInfo, qid)
                        if ti and ti.tagName then tag = ti.tagName end
                    end
                    quests[#quests + 1] = {
                        title = info.title,
                        level = info.level or 0,
                        tag = tag,
                        header = curHeader,
                        questId = qid,
                        isComplete = isComp,
                        objectives = objs,
                    }
                end
            end
        end
    elseif GetNumQuestLogEntries and GetQuestLogTitle then
        local n = safe(GetNumQuestLogEntries) or 0
        for i = 1, n do
            local title, level, questTag, isHeader, _, isComplete, _, questId = safe(GetQuestLogTitle, i)
            if title then
                if isHeader then
                    curHeader = title
                else
                    local objs = {}
                    if GetNumQuestLeaderBoards and GetQuestLogLeaderBoard then
                        local no = safe(GetNumQuestLeaderBoards, i) or 0
                        for oi = 1, no do
                            local text, otype, done = safe(GetQuestLogLeaderBoard, oi, i)
                            if text then
                                objs[#objs + 1] = {
                                    text = text,
                                    type = otype or "",
                                    finished = done and true or false,
                                }
                            end
                        end
                    end
                    quests[#quests + 1] = {
                        title = title,
                        level = level or 0,
                        tag = questTag or "",
                        header = curHeader,
                        questId = questId or 0,
                        isComplete = isComplete or 0,
                        objectives = objs,
                    }
                end
            end
        end
    end
    c.quests = quests
end

local RXP_UPCOMING_STEPS = 8

local function cleanText(t)
    if type(t) ~= "string" then return "" end
    t = t:gsub("|T.-|t", ""):gsub("|A.-|a", "")
    t = t:gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|cn[^:|]+:", ""):gsub("|cRXP_%u+_", ""):gsub("|r", "")
    t = t:gsub("|H.-|h", ""):gsub("|h", "")
    t = t:gsub("%s+", " "):gsub("^ ", ""):gsub(" $", "")
    return t
end

local function getMapName(mapID)
    local info = C_Map and C_Map.GetMapInfo and safe(C_Map.GetMapInfo, mapID)
    return info and info.name or nil
end

-- Compact, plain-text copy of one RestedXP step (never references the live tables).
local function describeRXPStep(step, index)
    local out = { step = index, sticky = step.sticky and true or nil, actions = {} }
    if type(step.elements) ~= "table" then return out end
    for _, el in ipairs(step.elements) do
        if type(el) == "table" then
            local qid = tonumber(el.questId or el.questID)
            if qid and qid <= 0 then qid = nil end
            local text = cleanText(el.text)
            if qid and (text == "" or text:find("*quest*", 1, true)) then
                local title = cleanText(el.title)
                if title == "" and C_QuestLog and C_QuestLog.GetTitleForQuestID then
                    title = cleanText(safe(C_QuestLog.GetTitleForQuestID, qid))
                end
                if title == "" then title = "quest " .. qid end
                if text == "" then
                    text = title
                else
                    local a, b = text:find("*quest*", 1, true)
                    text = text:sub(1, a - 1) .. title .. text:sub(b + 1)
                end
            end
            local x, y, zone = tonumber(el.x), tonumber(el.y), tonumber(el.zone)
            if text ~= "" or qid or (x and y) then
                out.actions[#out.actions + 1] = {
                    tag = el.tag,
                    text = text ~= "" and text or nil,
                    questId = qid,
                    x = x and math.floor(x * 10 + 0.5) / 10 or nil,
                    y = y and math.floor(y * 10 + 0.5) / 10 or nil,
                    mapID = zone,
                    zone = zone and getMapName(zone) or nil,
                    done = (el.completed or el.skip) and true or nil,
                }
            end
        end
    end
    return out
end

local function scanRXP(c)
    local rcd = _G.RXPCData
    if type(rcd) ~= "table" then
        return
    end
    local out = {
        capturedAt = time(),
        guideGroup = rcd.currentGuideGroup or "",
        guideName = rcd.currentGuideName or "",
        currentStep = tonumber(rcd.currentStep) or 0,
    }
    -- LibStub is a callable table, not a function, so use its method.
    local ace = LibStub and LibStub.GetLibrary and safe(LibStub.GetLibrary, LibStub, "AceAddon-3.0", true)
    local rxp = ace and safe(ace.GetAddon, ace, "RXPGuides", true)
    local cg = rxp and rxp.currentGuide
    if type(cg) == "table" then
        if type(cg.next) == "string" then
            out.nextGuide = cg.next
        end
        if type(cg.steps) == "table" then
            local total = #cg.steps
            out.totalSteps = total
            local startIdx = math.max(1, out.currentStep)
            out.steps = {}
            for i = 1, math.min(total, startIdx + RXP_UPCOMING_STEPS) do
                local st = cg.steps[i]
                -- Earlier steps can stay open alongside the current one ("sticky").
                if type(st) == "table" and (i >= startIdx or (st.sticky and st.active)) then
                    local d = safe(describeRXPStep, st, i)
                    if d and #d.actions > 0 then
                        out.steps[#out.steps + 1] = d
                    end
                end
            end
            local seen = { accept = {}, turnin = {}, complete = {} }
            local ids = { accept = {}, turnin = {}, complete = {} }
            for i = startIdx, total do
                local st = cg.steps[i]
                if type(st) == "table" and type(st.elements) == "table" then
                    for _, el in ipairs(st.elements) do
                        local tag = type(el) == "table" and el.tag
                        local qid = tag and seen[tag] and tonumber(el.questId or el.questID)
                        if qid and qid > 0 and not seen[tag][qid] then
                            seen[tag][qid] = true
                            ids[tag][#ids[tag] + 1] = qid
                        end
                    end
                end
            end
            out.remainingAccept = ids.accept
            out.remainingTurnin = ids.turnin
            out.remainingComplete = ids.complete
        end
    end
    c.rxp = out
end

---------------------------------------------------------------------------
-- Throttled / Combat-Safe Scheduler
---------------------------------------------------------------------------

local SCANNERS = {
    meta = scanMeta,
    stats = scanStats,
    gear = scanGear,
    buffs = scanBuffs,
    bags = scanBags,
    bank = scanBank,
    mail = scanMail,
    money = scanMoneyAndCurrencies,
    reputations = scanReputations,
    skills = scanProfessions,
    talents = scanTalents,
    quests = scanQuests,
    rxp = scanRXP,
    collections = scanCollections,
    forever = scanForeverSpecifics,
    challenges = scanLegacyChallenges,
}

local function flushDirty(forceAll)
    if not forceAll and inCombat() then
        return
    end
    local startMs = debugprofilestop and debugprofilestop() or 0
    local c = ensureDB()
    local ran = {}

    if forceAll then
        for k, fn in pairs(SCANNERS) do
            safe(fn, c)
            ran[#ran + 1] = k
        end
        dirty = {}
    else
        local any = false
        for k in pairs(dirty) do
            any = true
            break
        end
        if not any then
            return
        end
        -- Always refresh meta timestamp when any section updates
        dirty.meta = true
        for k in pairs(dirty) do
            local fn = SCANNERS[k]
            if fn then
                safe(fn, c)
                ran[#ran + 1] = k
            end
        end
        dirty = {}
    end

    local elapsedMs = debugprofilestop and (debugprofilestop() - startMs) or 0
    c.snapMeta = c.snapMeta or { flushes = 0 }
    c.snapMeta.flushes = (c.snapMeta.flushes or 0) + 1
    c.snapMeta.lastFlushMs = math.floor(elapsedMs * 100 + 0.5) / 100
    c.snapMeta.lastSections = ran
end

local function scheduleFlush(delay)
    if flushTimer then
        return
    end
    if C_Timer and C_Timer.After then
        flushTimer = true
        C_Timer.After(delay or 2.0, function()
            flushTimer = nil
            flushDirty(false)
        end)
    else
        flushDirty(false)
    end
end

local function markDirty(...)
    for i = 1, select("#", ...) do
        dirty[select(i, ...)] = true
    end
    if not inCombat() then
        scheduleFlush(2.0)
    end
end

-- Read the inbox on the next frame. With the normal 2 s delay, a mailbox that is closed
-- right after the mail is taken would never be read.
local function markMailDirty()
    dirty.mail = true
    if mailTimer or inCombat() then
        return
    end
    if C_Timer and C_Timer.After then
        mailTimer = true
        C_Timer.After(0, function()
            mailTimer = nil
            if not inCombat() then
                dirty.mail = nil
                safe(scanMail, ensureDB())
            end
        end)
    else
        flushDirty(false)
    end
end

local function markAuraDirty()
    dirty.buffs = true
    dirty.stats = true
    if inCombat() or auraTimer then
        return
    end
    if C_Timer and C_Timer.After then
        auraTimer = true
        C_Timer.After(5.0, function()
            auraTimer = nil
            if not inCombat() then
                flushDirty(false)
            end
        end)
    end
end

---------------------------------------------------------------------------
-- Compact Raw JSON Serializer (only runs on /snap copy — never in background)
---------------------------------------------------------------------------

local function jsonEscape(s)
    return s:gsub("\\", "\\\\"):gsub('"', '\\"'):gsub("\n", "\\n"):gsub("\r", "\\r"):gsub("\t", "\\t")
end

local function toJson(v, depth)
    depth = depth or 0
    if depth > 8 then return "null" end
    local t = type(v)
    if t == "nil" then
        return "null"
    elseif t == "boolean" then
        return v and "true" or "false"
    elseif t == "number" then
        if v ~= v or v == math.huge or v == -math.huge then return "0" end
        return tostring(v)
    elseif t == "string" then
        return '"' .. jsonEscape(v) .. '"'
    elseif t == "table" then
        -- Detect array vs object
        local maxIdx, count = 0, 0
        local isArray = true
        for k in pairs(v) do
            count = count + 1
            if type(k) ~= "number" or k < 1 or math.floor(k) ~= k then
                isArray = false
            elseif k > maxIdx then
                maxIdx = k
            end
        end
        if count == 0 then return "{}" end
        if isArray and maxIdx == count then
            local parts = {}
            for i = 1, count do
                parts[i] = toJson(v[i], depth + 1)
            end
            return "[" .. table.concat(parts, ",") .. "]"
        else
            local parts = {}
            for k, val in pairs(v) do
                parts[#parts + 1] = '"' .. jsonEscape(tostring(k)) .. '":' .. toJson(val, depth + 1)
            end
            return "{" .. table.concat(parts, ",") .. "}"
        end
    end
    return "null"
end

local function showCopyWindow(text, label)
    if not copyFrame then
        copyFrame = CreateFrame("Frame", "ForeverSnapshotCopyFrame", UIParent, "BackdropTemplate")
        copyFrame:SetSize(640, 420)
        copyFrame:SetPoint("CENTER")
        copyFrame:SetFrameStrata("DIALOG")
        copyFrame:SetMovable(true)
        copyFrame:EnableMouse(true)
        copyFrame:RegisterForDrag("LeftButton")
        copyFrame:SetScript("OnDragStart", copyFrame.StartMoving)
        copyFrame:SetScript("OnDragStop", copyFrame.StopMovingOrSizing)
        if copyFrame.SetBackdrop then
            copyFrame:SetBackdrop({
                bgFile = "Interface\\DialogFrame\\UI-DialogBox-Background",
                edgeFile = "Interface\\DialogFrame\\UI-DialogBox-Border",
                tile = true, tileSize = 32, edgeSize = 16,
                insets = { left = 4, right = 4, top = 4, bottom = 4 },
            })
        end

        local title = copyFrame:CreateFontString(nil, "OVERLAY", "GameFontHighlightLarge")
        title:SetPoint("TOP", 0, -12)
        copyFrame.title = title

        local closeBtn = CreateFrame("Button", nil, copyFrame, "UIPanelCloseButton")
        closeBtn:SetPoint("TOPRIGHT", -4, -4)

        local scroll = CreateFrame("ScrollFrame", nil, copyFrame, "UIPanelScrollFrameTemplate")
        scroll:SetPoint("TOPLEFT", 14, -38)
        scroll:SetPoint("BOTTOMRIGHT", -32, 14)

        local editBox = CreateFrame("EditBox", nil, scroll)
        editBox:SetMultiLine(true)
        editBox:SetFontObject(ChatFontNormal)
        editBox:SetWidth(580)
        editBox:SetAutoFocus(true)
        pcall(editBox.SetMaxLetters, editBox, 0)
        pcall(editBox.SetMaxBytes, editBox, 0)
        editBox:SetScript("OnEscapePressed", function() copyFrame:Hide() end)
        scroll:SetScrollChild(editBox)
        copyFrame.editBox = editBox
    end

    local kb = string.format("%.1f KB", #text / 1024)
    copyFrame.title:SetText(string.format("ForeverSnapshot [%s, %s] — Ctrl+C to copy, Esc to close", label or "core", kb))
    copyFrame.editBox:SetText(text)
    copyFrame:Show()
    copyFrame.editBox:SetFocus()
    copyFrame.editBox:HighlightText()
end

---------------------------------------------------------------------------
-- Events
---------------------------------------------------------------------------

local EVENTS = {
    "PLAYER_ENTERING_WORLD",
    "PLAYER_REGEN_ENABLED",
    "PLAYER_EQUIPMENT_CHANGED",
    "UNIT_INVENTORY_CHANGED",
    "BAG_UPDATE_DELAYED",
    "BANKFRAME_OPENED",
    "BANKFRAME_CLOSED",
    "PLAYERBANKSLOTS_CHANGED",
    "MAIL_SHOW",
    "MAIL_INBOX_UPDATE",
    "MAIL_CLOSED",
    "PLAYER_MONEY",
    "CURRENCY_DISPLAY_UPDATE",
    "UPDATE_FACTION",
    "SKILL_LINES_CHANGED",
    "QUEST_LOG_UPDATE",
    "PLAYER_LEVEL_UP",
    "UPDATE_SHAPESHIFT_FORM",
    "CHARACTER_POINTS_CHANGED",
    "PLAYER_TALENT_UPDATE",
    "ACTIVE_TALENT_GROUP_CHANGED",
    "TRAIT_CONFIG_UPDATED",
    "COMPANION_LEARNED",
    "UNIT_PET",
    "UPDATE_INSTANCE_INFO",
    "ACHIEVEMENT_EARNED",
    "CRITERIA_UPDATE",
    "UNIT_AURA",
    "PLAYER_LOGOUT",
}

for _, ev in ipairs(EVENTS) do
    pcall(frame.RegisterEvent, frame, ev)
end

frame:SetScript("OnEvent", function(_, event, arg1)
    if event == "PLAYER_ENTERING_WORLD" then
        mailOpen = false
        -- Initial lightweight capture 2s after load so login stays instant
        if C_Timer and C_Timer.After then
            C_Timer.After(2.0, function()
                if not inCombat() then
                    flushDirty(true)
                else
                    markDirty("meta", "stats", "gear", "buffs", "bags", "money", "reputations", "skills", "talents", "quests")
                end
            end)
        else
            flushDirty(true)
        end
    elseif event == "PLAYER_REGEN_ENABLED" then
        scheduleFlush(1.0)
    elseif event == "PLAYER_EQUIPMENT_CHANGED" then
        markDirty("gear", "stats")
    elseif event == "UNIT_INVENTORY_CHANGED" then
        if arg1 == "player" then
            markDirty("gear", "stats")
        end
    elseif event == "BAG_UPDATE_DELAYED" then
        markDirty("bags")
        -- Bank tabs are ordinary containers in Forever, so moves in them arrive here.
        if bankOpen then
            markDirty("bank")
        end
    elseif event == "BANKFRAME_OPENED" then
        bankOpen = true
        markDirty("bank")
    elseif event == "BANKFRAME_CLOSED" then
        bankOpen = false
    elseif event == "PLAYERBANKSLOTS_CHANGED" then
        if bankOpen then
            markDirty("bank")
        end
    elseif event == "MAIL_SHOW" then
        mailOpen = true
        markDirty("mail")
    elseif event == "MAIL_INBOX_UPDATE" then
        if not mailOpen and MailFrame and MailFrame:IsShown() then
            mailOpen = true
        end
        if mailOpen then
            markMailDirty()
        end
    elseif event == "MAIL_CLOSED" then
        mailOpen = false
    elseif event == "PLAYER_MONEY" or event == "CURRENCY_DISPLAY_UPDATE" then
        markDirty("money", "forever")
    elseif event == "UPDATE_FACTION" then
        markDirty("reputations")
    elseif event == "SKILL_LINES_CHANGED" then
        markDirty("skills")
    elseif event == "QUEST_LOG_UPDATE" then
        markDirty("quests", "rxp")
    elseif event == "PLAYER_LEVEL_UP" or event == "UPDATE_SHAPESHIFT_FORM" then
        markDirty("meta", "stats")
    elseif event == "CHARACTER_POINTS_CHANGED" or event == "PLAYER_TALENT_UPDATE" or event == "ACTIVE_TALENT_GROUP_CHANGED" or event == "TRAIT_CONFIG_UPDATED" then
        markDirty("talents", "stats", "forever")
    elseif event == "COMPANION_LEARNED" or (event == "UNIT_PET" and arg1 == "player") then
        markDirty("collections")
    elseif event == "UPDATE_INSTANCE_INFO" then
        markDirty("forever")
    elseif event == "ACHIEVEMENT_EARNED" then
        markDirty("challenges", "forever")
    elseif event == "CRITERIA_UPDATE" then
        -- Fires on every kill: only note it, the ticker below reads the progress once a minute.
        criteriaMoved = true
    elseif event == "UNIT_AURA" then
        if arg1 == "player" then
            markAuraDirty()
        end
    elseif event == "PLAYER_LOGOUT" then
        -- Unit, map and stat APIs already return empty values here. Rescanning would replace the
        -- last good snapshot with zeros. RestedXP progress lives in plain Lua tables and is safe.
        safe(scanRXP, ensureDB())
    end
end)

-- Walking fires no event. Keep position, XP and guide step at most 15 s old for the next save.
if C_Timer and C_Timer.NewTicker then
    local tick = 0
    C_Timer.NewTicker(15, function()
        tick = tick + 1
        dirty.meta = true
        dirty.rxp = true
        if criteriaMoved and tick % 4 == 0 then
            criteriaMoved = false
            dirty.challenges = true
        end
        flushDirty(false)
    end)
end

---------------------------------------------------------------------------
-- On-Demand Public API Surface Dumper (/snap api) — 100% read-only
---------------------------------------------------------------------------

local function scanApiSurface()
    local t0 = debugprofilestop and debugprofilestop() or 0
    local version, build, buildDate, tocVersion = safe(GetBuildInfo)
    local cNamespaces = {}
    local cCount = 0
    local fnCount = 0

    for k, v in pairs(_G) do
        if type(k) == "string" and k:sub(1, 2) == "C_" and type(v) == "table" then
            local fns = {}
            for fk, fv in pairs(v) do
                if type(fk) == "string" and type(fv) == "function" then
                    fns[#fns + 1] = fk
                end
            end
            table.sort(fns)
            cNamespaces[k] = fns
            cCount = cCount + 1
            fnCount = fnCount + #fns
        end
    end

    local enums = {}
    if type(_G.Enum) == "table" then
        for ek, ev in pairs(_G.Enum) do
            if type(ek) == "string" and type(ev) == "table" then
                enums[#enums + 1] = ek
            end
        end
        table.sort(enums)
    end

    local buildKey = string.format("%s.%s", tostring(version or "?"), tostring(build or "?"))
    local snap = {
        capturedAt = time(),
        capturedAtStr = date("%Y-%m-%d %H:%M:%S"),
        version = version or "",
        build = build or "",
        buildDate = buildDate or "",
        tocVersion = tocVersion or 0,
        namespaceCount = cCount,
        functionCount = fnCount,
        enumCount = #enums,
        cNamespaces = cNamespaces,
        enums = enums,
    }

    ForeverSnapshotDB = ForeverSnapshotDB or {}
    ForeverSnapshotDB.apiSurfaces = ForeverSnapshotDB.apiSurfaces or {}
    ForeverSnapshotDB.apiSurfaces[buildKey] = snap
    ForeverSnapshotDB.latestApiBuild = buildKey

    local dt = debugprofilestop and (debugprofilestop() - t0) or 0
    return snap, buildKey, dt
end

---------------------------------------------------------------------------
-- Slash Commands: /snap, /snap reload, /snap copy [section], /snap api, /snap status
---------------------------------------------------------------------------

SLASH_FOREVERSNAPSHOT1 = "/snap"
SLASH_FOREVERSNAPSHOT2 = "/fsnap"
SlashCmdList["FOREVERSNAPSHOT"] = function(msg)
    local raw = (msg or ""):lower():match("^%s*(.-)%s*$")
    local cmd, arg = raw:match("^(%S+)%s*(.*)$")
    cmd = cmd or ""
    arg = arg or ""

    if cmd == "api" then
        local snap, buildKey, dt = scanApiSurface()
        print(string.format("|cff00ff99[ForeverSnapshot]|r API surface captured for build %s (TOC %s): %d C_* namespaces, %d functions, %d Enums in %.2f ms. Use '/snap reload' to save to disk or '/snap copy api' for JSON.",
            buildKey, tostring(snap.tocVersion), snap.namespaceCount, snap.functionCount, snap.enumCount, dt))
    elseif cmd == "copy" then
        if arg == "api" then
            local snap = scanApiSurface()
            showCopyWindow(toJson(snap), "api")
            return
        end
        flushDirty(true)
        local c = ensureDB()
        local alias = {
            gear = "equipped",
            reps = "reputations",
            profs = "skills",
            mounts = "collections",
            pets = "collections",
            legacy = "legacyChallenges",
            challenges = "legacyChallenges",
            lockouts = "forever",
            guide = "rxp",
            restedxp = "rxp",
        }
        local sec = alias[arg] or arg
        if sec == "all" then
            showCopyWindow(toJson(c), "all")
        elseif sec ~= "" and c[sec] ~= nil then
            showCopyWindow(toJson({ meta = c.meta, [sec] = c[sec] }), sec)
        else
            local core = {
                meta = c.meta,
                money = c.money,
                stats = c.stats,
                equipped = c.equipped,
                buffs = c.buffs,
                currencies = c.currencies,
                skills = c.skills,
                talents = c.talents,
                forever = c.forever,
            }
            showCopyWindow(toJson(core), "core")
        end
    elseif cmd == "reload" or cmd == "rl" then
        flushDirty(true)
        if ReloadUI then
            ReloadUI()
        end
    elseif cmd == "status" then
        local c = ensureDB()
        local ts = (c.meta and c.meta.updatedAtStr) or "never"
        local ms = (c.snapMeta and c.snapMeta.lastFlushMs) or 0
        local fl = (c.snapMeta and c.snapMeta.flushes) or 0
        print(string.format("|cff00ff99[ForeverSnapshot]|r Key=%s | Last=%s | Flushes=%d | LastFlush=%.2f ms", getCharKey(), ts, fl, ms))
    else
        flushDirty(true)
        local c = ensureDB()
        local ms = (c.snapMeta and c.snapMeta.lastFlushMs) or 0
        print(string.format("|cff00ff99[ForeverSnapshot]|r Snapshot refreshed in %.2f ms. Use '/snap reload' to flush to disk now, '/snap copy [section]' for raw JSON, or '/snap api' to snapshot public C_* APIs.", ms))
    end
end
