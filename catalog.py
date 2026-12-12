"""Extract preview tables from a downloaded game data snapshot."""

import csv
from collections import Counter
from decimal import Decimal, InvalidOperation
from functools import cache, cached_property
from io import StringIO
import json
import re


LEVELS = (40, 45, 50)
ARMORY_COLLECTION_LEVELS = {"gear": 216, "trinkets": 110, "dragon": 134}
HALF_STAT_PROGRESSION = re.compile(r"(?:^|_)event\d+\.5(?:_|$)", re.I)
EQUIPMENT = {
    "gear": ("GearSets", "eq_events_", ("helmet", "chest", "pants", "ring", "weapon", "boots"),
             "ArmoryCollectionTable_GearGen_GearSets", "gearset_events_", "GearsetTable_GearGen_GearSets"),
    "trinkets": ("Trinkets", "eq_events_trinket_", ("trinket",),
                 "ArmoryCollectionsTable", "", ""),
    "dragon": ("Dragon", "eq_events_dragongear_", ("chanfron", "saddle", "peytral"),
               "ArmoryCollectionTable_GearGen_Dragon", "gearset_events_dragongear_", "GearsetTable_GearGen_Dragon"),
}
CORE_TABLES = {
    "GearProgressions2", "PropertyTable", "HeroTable_VisGen_Launch", "HeroTraitsTable",
    "HeroSkillsTable_VisGen_Launch", "HeroPropertyProgressions_VisGen_Launch",
    "Herodex_Base", "Herodex_Base_PropertyModderTable", "HeroCollections_PropertyProgressions",
}
for suffix, _, _, armory, _, gearset in EQUIPMENT.values():
    CORE_TABLES.update({
        f"ItemTable_GearGen_{suffix}", f"ItemTable_GearGen_{suffix}_PropertyModderTable",
        f"ItemTable_GearGen_{suffix}_ArmoryGearTable", armory, f"{armory}_ArmoryPropertyModderTable",
    })
    if gearset:
        CORE_TABLES.add(gearset)

FALLBACK_NAMES = {
    "EQ_EVENTS_CONQUEST7_SET_NAME": "Red Wreathed Royal",
    "EQ_EVENTS_DRAGONGEAR_TERROROFTHETUNDRA_SET_NAME": "Terror of the Tundra",
    "EQ_TRINKET_REMNANTSOFFIREANDBLOOD_1_SET_NAME": "Remnants of Fire and Blood",
    "EQ_TRINKET_ASHFORDARTIFACTS_1_SET_NAME": "Ashford Artifacts",
    "HERO_EDMURETULLY_LORDOFRIVERRUN_NAME": "Edmure Tully, Lord of Riverrun",
    "HERO_ROSLINFREY_ROSEOFTHECROSSINGS_NAME": "Roslin Frey, Rose of the Crossings",
    "HEROIC9_COLLECTION_NAME": "Frost-Scarred Legion",
    "MYTHIC9_COLLECTION_NAME": "Iron Might",
}
HERO_FALLBACKS = {
    "macetyrell_lordofhighgarden": "Mace Tyrell, Lord of Highgarden",
    "benjenstark_coldhands": "Benjen Stark, Coldhands",
    "viserion_flameofthenightking": "Viserion, Flame of the Night King",
    "captivefirstman_harbingerofthelongnight": "Captive First Man",
    "yaragreyjoy_ironbornraider": "Yara Greyjoy, Ironborn Raider",
    "balongreyjoy_lordreaper": "Balon Greyjoy, Lord Reaper",
    "barristanselmy_lordcommander": "Barristan Selmy, Lord Commander",
    "daenerystargeryen_motherofdragons": "Daenerys Targaryen, Mother of Dragons",
    "hotd_rhaenyratargaryen_therealmsdelight": "Rhaenyra Targaryen, Realms Delight",
    "hotpie_thegravyknight": "Hot Pie, The Gravy Knight",
    "margaerytyrell_cleverrose": "Margaery Tyrell, Clever Rose",
    "renlybaratheon_lordparamount": "Renly Baratheon, Lord Paramount",
}
STAT_WORDS = sorted("""
    attack barracks base bonus building capacity cavalry commander construction council damage
    defender defense dragon efficiency enemy equipped event fortification fragment gear gather
    gathering healing health infantry item legendary level march marcher marching max monster
    number of on percent player players power production protection protected rally rallied
    ranged range rate recovery reduction regen reinforce reinforcement repair research resource
    scholarly seat siege size speed stone storage storehouse strategic terrain terrains time
    training troop troops type unit vs wounded
""".split(), key=len, reverse=True)
STAT_FALLBACKS = {
    "property_rangetrainingcapacity_hero": "Ranged Training Capacity",
    "property_marchingspeedreinforcesop_hero": "March Speed Reinforcing",
    "property_researchefficiencyreduction_item_scholarlyfragment_hero": "Research Efficiency: Scholarly Fragments",
    "property_ralliedtroopcapacityvsseatofpower_armory": "Rallied Troop Capacity vs SOP",
    "property_troopattackvsseatofpower_armory": "Troop Attack vs SOP",
    "driven_maxmarchsize": "March Size",
}
TRAITS = {
    "hand": "Hand", "masterofwar": "Master of War", "masterofcoins": "Master of Coins",
    "masterofwhisperers": "Master of Whisperers", "masteroflaws": "Master of Laws",
    "masterofships": "Master of Ships", "lordcommander": "Lord Commander", "grandmaester": "Grandmaester",
}


def read_json(path):
    return json.loads(path.read_bytes())


def records(document):
    """Game tables usually wrap records in Objects or Progressions."""
    if isinstance(document, dict):
        for key in ("Objects", "Progressions"):
            if key in document:
                document = document[key]
                break
    values = document.values() if isinstance(document, dict) else document
    if not isinstance(document, (dict, list)):
        return []
    return [row for row in values if isinstance(row, dict) and isinstance(row.get("DID"), dict)]


def code(row):
    return row.get("DID", {}).get("Name", "")


def words(token):
    token = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", token)
    token = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", token)
    token = re.sub(r"(\D)(\d)", r"\1 \2", token)
    parts = re.split(r"[_.\s]+", token.strip("_. "))
    spelling = {"sop": "SOP", "vs": "vs", "of": "of", "the": "the", "hp": "HP"}
    return " ".join(spelling.get(part.casefold(), part.capitalize()) for part in parts if part)


@cache
def split_stat(word):
    if not word:
        return ()
    for candidate in STAT_WORDS:
        if word.startswith(candidate):
            tail = split_stat(word[len(candidate):])
            if tail is not None:
                return (candidate, *tail)
    return None


def stat_words(token):
    expanded = " ".join(" ".join(split_stat(part.casefold()) or (part,)) for part in words(token).split())
    expanded = re.sub(r"\bplayers\b", "player", expanded, flags=re.I)
    expanded = re.sub(r"\bseat of power\b", "SOP", expanded, flags=re.I)
    expanded = re.sub(r"\bdragon dragon\b", "dragon", expanded, flags=re.I)
    return words(expanded)


def number(value):
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    if not parsed.is_finite():
        return None
    return int(parsed) if parsed == parsed.to_integral_value() else float(parsed)


def localization(path):
    raw = path.read_bytes()
    text = raw.decode("utf-16") if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else raw.decode("utf-8-sig")
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        document = None
    result = {}
    key_pattern = re.compile(r"^[A-Z][A-Z0-9_.-]+$", re.I)

    def add(key, value):
        if isinstance(key, str) and isinstance(value, str) and key_pattern.fullmatch(key):
            result[key.upper()] = value.strip()

    def walk(node):
        if isinstance(node, dict):
            fields = {key.casefold(): value for key, value in node.items()}
            key = fields.get("key", fields.get("id", fields.get("name")))
            value = fields.get("text", fields.get("value", fields.get("translation", fields.get("enus"))))
            add(key, value)
            for key, value in node.items():
                add(key, value)
                if isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    if document is not None:
        walk(document)
    elif "¬¬" in text:
        for entry in text.split("¯¯"):
            fields = entry.split("¬¬", 2)
            if len(fields) >= 2:
                add(fields[0].strip(), fields[1])
    else:
        for line in text.splitlines():
            match = re.match(r'^\s*["\x27]?([\w.-]+)["\x27]?\s*(?:\t|=|,|\||:)\s*(.*?)\s*$', line)
            if match:
                key, value = match.groups()
                if value.startswith('"'):
                    value = next(csv.reader(StringIO(value)), [value])[0]
                add(key, value)
    return result


class Index:
    def __init__(self, rows):
        self.rows = rows
        self.by_id = {str(row["DID"]["ID"]): row for row in rows if row["DID"].get("ID") is not None}
        self.by_name = {}
        for row in rows:
            name = code(row).casefold()
            self.by_name[name] = None if name in self.by_name else row

    def get(self, reference):
        if isinstance(reference, dict):
            exact = self.by_id.get(str(reference.get("ID")))
            if exact is not None:
                return exact
            reference = reference.get("Name", "")
        return self.by_name.get(str(reference).casefold())

    def select_in_source_order(self, references):
        selected, missing = {}, []
        for reference in references:
            row = self.get(reference)
            if row is None:
                missing.append(reference)
            else:
                selected[id(row)] = reference
        return [(selected[id(row)], row) for row in self.rows if id(row) in selected], missing


class Catalog:
    def __init__(self, root):
        self.paths = {path.name.casefold(): path for path in root.rglob("*") if path.is_file()}
        self.indexes = {}
        self.labels = {}
        self.warnings = []
        for name in ("enUS.txt", "Deltas_enUS.txt"):
            path = self.paths.get(name.casefold())
            if path:
                try:
                    labels = localization(path)
                except (ValueError, UnicodeError):
                    labels = {}
                if labels:
                    self.labels.update(labels)
                else:
                    self.warnings.append(f"No localization entries could be read from {name}.")
        if not self.labels:
            self.warnings.append("English localization is unavailable in this snapshot. Some labels use readable fallback names.")

    def index(self, name):
        if name not in self.indexes:
            path = self.paths.get(f"{name}.json".casefold())
            if path is None:
                raise ValueError(f"Snapshot is missing {name}.json.")
            self.indexes[name] = Index(records(read_json(path)))
        return self.indexes[name]

    def label(self, key, fallback):
        key = (key or "").upper()
        return self.labels.get(key) or FALLBACK_NAMES.get(key) or fallback

    def property(self, reference):
        entry = self.index("PropertyTable").get(reference)
        token = reference.get("Name", "")
        if entry:
            key = entry.get("Name", "")
            fallback = stat_words(re.sub(r"^PROPERTY_", "", key)) if key else ""
            fallback = STAT_FALLBACKS.get(token.casefold(), fallback)
            name = self.label(key, fallback)
            kind = "percent" if entry.get("Percentage") else "decimal" if entry.get("FloatDisplay") else "number"
        else:
            name = STAT_FALLBACKS.get(token.casefold(), "")
            kind = "number" if token.casefold() == "driven_maxmarchsize" else "unknown"
        if not name:
            name = stat_words(re.sub(r"_(gear|hero|armory)$", "", re.sub(r"^(property|driven)_", "", token, flags=re.I), flags=re.I))
        return name or token or "Unknown stat", kind

    def last_value(self, modifier, table, key="Progression"):
        reference = modifier.get(key)
        if not reference:
            return number(modifier.get("Value", modifier.get("Modifier")))
        row = self.index(table).get(reference)
        if row is None and table == "GearProgressions2" and "gearprogressions.json" in self.paths:
            row = self.index("GearProgressions").get(reference)
        values = row.get("Entries", []) if row else []
        return number(values[-1]) if values else None

    def item_search(self, category, tokens, levels):
        suffix, prefix, slots, armory_table, set_prefix, set_table = EQUIPMENT[category]
        source = f"ItemTable_GearGen_{suffix}"
        mods = self.index(source + "_PropertyModderTable")
        items = self.index(source)
        links = self.index(source + "_ArmoryGearTable")
        result = {"title": "", "groups": [], "armories": [], "warnings": list(self.warnings)}
        collections = {}
        terms = {}
        for term in tokens:
            token = term.casefold().removeprefix(prefix)
            if not re.fullmatch(r"[a-z0-9_]+", token):
                raise ValueError(f"Use a short equipment ID such as conquest7. Invalid ID: {term}")
            terms[token] = term
        matcher = re.compile(rf"^{re.escape(prefix)}(.+?)_(\d+)_({'|'.join(slots)})(?:_|$)", re.I)
        matches = {}
        for item in mods.rows:
            match = matcher.match(code(item))
            if not match:
                continue
            token, level, slot = match[1].casefold(), int(match[2]), match[3].casefold()
            if token not in terms or level not in levels:
                continue
            found = matches.setdefault(token, {})
            if (level, slot) in found:
                raise ValueError(f"Multiple items match {terms[token]}, level {level}, slot {slot}.")
            found[level, slot] = item
        for token, term in terms.items():
            if token not in matches:
                result["warnings"].append(f"No items matched {term} at the selected levels.")
        for token, found in matches.items():
            if set_table:
                set_row = self.index(set_table).get(set_prefix + token) or {}
                title = self.label(set_row.get("Name"), words(token))
            else:
                base_item = items.get(next(iter(found.values()))["DID"]) or {}
                title = self.label(base_item.get("Name"), words(token))
                title = re.sub(r"\s*\((?:L|Level\s+)\d+\)\s*$", "", title, flags=re.I)
            result["title"] = title if not result["title"] else result["title"] + " / " + title
            slot_order = dict.fromkeys([*(slot for _, slot in found), *slots])
            for slot in slot_order:
                stats = {}
                for level in levels:
                    if (level, slot) not in found:
                        result["warnings"].append(f"{title} · {slot.title()} is missing at level {level}.")
                for (level, item_slot), item in found.items():
                    if item_slot != slot:
                        continue
                    link = links.get(item["DID"])
                    if link and link.get("ArmoryCollection"):
                        reference = link["ArmoryCollection"]
                        _, members = collections.setdefault(reference.get("ID") or reference.get("Name"), (reference, []))
                        if title not in members:
                            members.append(title)
                    counts = Counter()
                    for modifier in item.get("PropMods", []):
                        prop = modifier.get("Property")
                        if not prop:
                            continue
                        prop_key = prop.get("ID") or prop.get("Name", "").casefold()
                        counts[prop_key] += 1
                        key = (prop_key, counts[prop_key])
                        name, kind = self.property(prop)
                        row = stats.setdefault(key, {"name": name, "kind": kind, "values": {}, "half_levels": set()})
                        reference = (modifier.get("Progression") or {}).get("Name", "")
                        if HALF_STAT_PROGRESSION.search(reference):
                            row["half_levels"].add(level)
                        value = self.last_value(modifier, "GearProgressions2")
                        row["values"][level] = value
                        if value is None:
                            result["warnings"].append(f"Missing value for {title} · {slot} · {level} · {reference or prop.get('Name')}.")
                if stats:
                    heading = title if category == "trinkets" else slot.title() if len(terms) == 1 else f"{title} · {slot.title()}"
                    half_stats = []
                    for index, row in enumerate(stats.values()):
                        if row["half_levels"]:
                            half_stats.append([index, 0])
                            half_stats.extend([index, column] for column, level in enumerate(levels, 1) if level in row["half_levels"])
                    result["groups"].append({
                        "title": heading, "headers": ["Stat", *(f"Value {level}" for level in levels)],
                        "rows": [[row["name"], *[row["values"].get(level) for level in levels]] for row in stats.values()],
                        "formats": [["text", *[row["kind"]] * len(levels)] for row in stats.values()],
                        "half_stats": half_stats,
                    })
            if set_table:
                armory = self.index(armory_table).get(prefix.replace("eq_", "armcol_", 1) + token)
                if armory and not any(self.index(armory_table).get(ref) is armory for ref, _ in collections.values()):
                    collections[armory["DID"]["ID"]] = (armory["DID"], [title])
        collection_level = ARMORY_COLLECTION_LEVELS[category]
        # Collection levels are one-based positions in the progression entries.
        entry_index = collection_level - 1
        armory_progressions = None
        if collections:
            if "armorypropertyprogressions.json" in self.paths:
                armory_progressions = self.index("ArmoryPropertyProgressions")
            else:
                result["warnings"].append("Armory values unavailable. Snapshot is missing ArmoryPropertyProgressions.json.")
        for reference, members in collections.values():
            armory = self.index(armory_table).get(reference)
            if not armory:
                result["warnings"].append(f"Armory definition missing for {reference.get('Name')}.")
                continue
            name = self.label(armory.get("CollectionName"), members[0] if set_table else words(code(armory).removeprefix("armcol_trinket_").rsplit("_", 1)[0]))
            stats = []
            for bonus in armory.get("Bonuses", []):
                modifier_row = self.index(armory_table + "_ArmoryPropertyModderTable").get(bonus.get("DID", {}))
                if not modifier_row:
                    result["warnings"].append(f"Missing armory bonus {bonus.get('DID', {}).get('Name', '')}.")
                    continue
                for modifier in modifier_row.get("PropMods", []):
                    prop = modifier.get("Property")
                    if not prop:
                        continue
                    stat_name, kind = self.property(prop)
                    value = None
                    if armory_progressions is not None:
                        progression = armory_progressions.get(modifier.get("Progression"))
                        entries = (progression or {}).get("Entries") or []
                        if entry_index < len(entries):
                            value = number(entries[entry_index])
                        if value is None:
                            result["warnings"].append(f"Missing armory value for {name} · {stat_name} at CL {collection_level}.")
                    stats.append({"name": stat_name, "value": value, "kind": kind})
            result["armories"].append({"name": name, "members": members, "collection_level": collection_level, "stats": stats})
        if not result["groups"]:
            raise ValueError(" ".join(result["warnings"] or ["No equipment with stats was found."]))
        return result

    def hero_name(self, hero):
        slug = code(hero).removeprefix("hero_")
        return self.label(hero.get("Name"), HERO_FALLBACKS.get(slug, words(slug)))

    @cached_property
    def calculations(self):
        if "calculationtable.json" not in self.paths:
            return Index([])
        return Index([calculation for row in self.index("CalculationTable").rows
                      for calculation in row.get("Calculations", [])])

    def hero_property(self, reference):
        name, kind = self.property(reference)
        target = reference.get("Name", "")
        if kind != "unknown" or not target.casefold().startswith("driven_"):
            return name, kind

        # Driven totals refer to the underlying hero properties through their calculation.
        calculation = self.calculations.get(reference) or {}
        hero_property = next((driver for driver in calculation.get("DriverProperties", [])
                              if driver.get("Name", "").casefold().endswith("_hero")), None)
        if hero_property is None:
            match = self.index("PropertyTable").get("property_" + target[len("driven_"):] + "_hero")
            hero_property = match["DID"] if match else None
        return self.property(hero_property) if hero_property else (name, kind)

    def heroes(self, tokens):
        heroes = self.index("HeroTable_VisGen_Launch")
        skills = self.index("HeroSkillsTable_VisGen_Launch")
        groups, warnings = [], list(self.warnings)
        references = ["hero_" + token.casefold().removeprefix("hero_") for token in tokens]
        selected, missing = heroes.select_in_source_order(references)
        warnings.extend(f"Unknown hero ID: {ref.removeprefix('hero_')}." for ref in missing)
        for _, hero in selected:
            trait_refs = hero.get("Traits", [])
            first = trait_refs[0] if trait_refs else {}
            trait = self.index("HeroTraitsTable").get(first) if first else None
            trait_code = first.get("Name", "").casefold().removeprefix("herotrait_").replace("_", "")
            role = self.label(trait.get("Name") if trait else None, TRAITS.get(trait_code, words(trait_code)))
            rarity = {3: "Heroic", 4: "Mythic"}.get(hero.get("Rarity"), "")
            rows, formats = [], []
            entries = []
            title = self.hero_name(hero)
            for ref in hero.get("Skills", []):
                skill = skills.get(ref)
                if not skill:
                    warnings.append(f"Missing skill for {title}: {ref.get('Name', '')}.")
                    continue
                suffix = code(skill).rsplit("_", 1)[-1]
                index = int(suffix) if suffix.isdigit() else 999
                level = skill.get("UnlockLevel")
                unlock = f"Signature {index}" if index in (1, 2) else level
                entries.append(((0, index) if index in (1, 2) else (1, level or index), unlock, skill))
            shown = set()
            for _, unlock, skill in sorted(entries, key=lambda entry: entry[0]):
                modifiers = skill.get("PropertyModifiers", [])
                if not modifiers or unlock in shown:
                    continue
                if unlock is not None:
                    shown.add(unlock)
                modifier = modifiers[0]
                name, kind = self.hero_property(modifier.get("TargetProperty", {}))
                value = self.last_value(modifier, "HeroPropertyProgressions_VisGen_Launch", "ModifierProgression")
                if value is None:
                    warnings.append(f"Missing value for {title} · {name}.")
                position = {"MARCH": "Marcher", "COUNCIL": "Council"}.get(skill.get("SkillType"), skill.get("SkillType", ""))
                rows.append([unlock, name, value, position])
                formats.append(["number", "text", kind, "text"])
            groups.append({"title": title, "subtitle": " · ".join(filter(None, (rarity, role))),
                           "tone": rarity.casefold(), "headers": ["Unlock", "Stat", "Value", "Role"],
                           "rows": rows, "formats": formats})
        if not groups:
            raise ValueError(" ".join(warnings))
        return {"title": "Heroes", "groups": groups, "warnings": warnings}

    def decks(self, tokens, detailed):
        decks = self.index("Herodex_Base")
        mods = self.index("Herodex_Base_PropertyModderTable")
        progressions = self.index("HeroCollections_PropertyProgressions")
        heroes = self.index("HeroTable_VisGen_Launch")
        groups, warnings = [], list(self.warnings)
        references = {token.casefold().removesuffix("_hero_collection") + "_hero_collection": token for token in tokens}
        selected, missing = decks.select_in_source_order(references)
        warnings.extend(f"Unknown deck: {references[key]}." for key in missing)
        for key, deck in selected:
            token = references[key]
            modifier_row = mods.get(key)
            if not modifier_row:
                warnings.append(f"Missing deck modifiers: {token}.")
                continue
            names, kinds, series, caps = [], [], [], []
            for mod in modifier_row.get("PropMods", []):
                name, kind = self.property(mod.get("Property", {}))
                names.append(name)
                kinds.append(kind)
                reference = mod.get("Progression", {})
                progression = progressions.get(reference)
                values = [number(value) for value in progression.get("Entries", [])] if progression else []
                if not values:
                    warnings.append(f"Missing deck progression for {token} · {name}.")
                series.append(values)
                end = len(values)
                while end > 1 and values[end - 2] == values[-1]:
                    end -= 1
                caps.append(end if values and values[-1] is not None else None)
            star_count = max(map(len, series), default=0)
            if detailed:
                stars = range(1, star_count + 1)
            elif star_count:
                stars = sorted({1, star_count, *(cap for cap in caps if cap)})
            else:
                stars = []
            rows = [[star, *[values[star - 1] if star <= len(values) else None for values in series]] for star in stars]
            roster = [self.hero_name(heroes.get(ref) or {"DID": ref}) for ref in deck.get("Heroes", [])]
            rarity = "Mythic" if key.startswith("mythic") else "Heroic" if key.startswith("heroic") else ""
            groups.append({
                "title": self.label(deck.get("Name"), words(token)), "subtitle": f"{rarity} · {star_count} stars".strip(" ·"),
                "tone": rarity.casefold(), "roster": roster, "headers": ["Stars", *names], "rows": rows,
                "formats": [["number", *kinds] for _ in rows],
                "emphasis": [[index, column + 1] for index, star in enumerate(stars) for column, cap in enumerate(caps) if star == cap],
            })
        if not groups:
            raise ValueError(" ".join(warnings))
        return {"title": "Hero decks", "groups": groups, "warnings": warnings,
                "note": "Bold marks the first star at which each stat reaches its final sustained value."}

    def options(self, category):
        if category == "heroes":
            return [{"id": code(row).removeprefix("hero_"), "name": self.hero_name(row)}
                    for row in self.index("HeroTable_VisGen_Launch").rows if code(row).startswith("hero_")]
        if category == "decks":
            return [{"id": code(row).removesuffix("_hero_collection"), "name": self.label(row.get("Name"), words(code(row)))}
                    for row in self.index("Herodex_Base").rows]
        suffix, prefix, slots, _, _, _ = EQUIPMENT[category]
        pattern = re.compile(rf"^{re.escape(prefix)}(.+?)_(40|45|50)_({'|'.join(slots)})(?:_|$)", re.I)
        options = {}
        for row in self.index(f"ItemTable_GearGen_{suffix}_PropertyModderTable").rows:
            match = pattern.match(code(row))
            if match:
                options.setdefault(match[1].casefold(), match[1])
        return list(options.values())
