# Lore v0.7 — Directory-Structured Rules

## Purpose

Lore v0.7 migrates all transformation rules from the v0.5 monolith (`gff.xform.virtual.lore`) into a structured directory of discrete rule files. Every rule in the monolith must have a corresponding home in this structure — nothing may be silently dropped.

The transformation engine, CLI, and lookup services are inherited from v0.6 and should not require changes unless a rule demands it.

---

## Workspace Hygiene (Mandatory)

| Location | Purpose |
|---|---|
| `rules/` | All transformation rule YAML files |
| `tests/` | All test files — unit, integration, round-trip |
| `docs/` | All generated or written documentation |
| `core/` | Core engine: transformer, CLI, config |
| `services/` | Lookup services: TLK, 2DA |
| `transforms/` | Pipeline step modules |
| `commands/` | CLI subcommand modules |

**No test files at the root.** No generated docs at the root. No scratch files committed.

---

## Rule Directory Structure

Every rule from the monolith lives in exactly one of these files. The rule loader must merge them all at startup.

```
rules/
  global/
    settings.yml           # Top-level settings (semantic_mode, resolve_tlk, etc.)
    field_name_mappings.yml  # All CamelCase → Human Readable mappings
    defaults.yml           # All named default templates (bool_byte, script_ref, etc.)
    global_patterns.yml    # All regex/glob pattern rules with $ref expansions

  core_objects/
    area.rules.yml         # ARE + GIT companion merge
    area_comments.rules.yml  # GIC files
    creature.rules.yml     # UTC files
    item.rules.yml         # UTI files
    placeable.rules.yml    # UTP files
    door.rules.yml         # UTD files
    trigger.rules.yml      # UTT files

  game_systems/
    store.rules.yml        # UTM files
    sound.rules.yml        # UTS files
    waypoint.rules.yml     # UTW files
    encounter.rules.yml    # UTE files
    conversation.rules.yml # DLG files
    module.rules.yml       # IFO files
    journal.rules.yml      # JRL files
    faction.rules.yml      # FAC files

  support_types/
    character.rules.yml    # BIC files (player characters)
    character_template.rules.yml  # CHR files

  virtual_types/
    placed_creature.rules.yml
    placed_door.rules.yml
    placed_placeable.rules.yml
    placed_trigger.rules.yml
    placed_waypoint.rules.yml
    placed_sound.rules.yml
    placed_store.rules.yml
    placed_encounter.rules.yml
    inventory_item.rules.yml
    equipped_item.rules.yml
    tile.rules.yml
    dialog_entry.rules.yml
    dialog_reply.rules.yml
```

---

## Global Rules (Migrated from Monolith Top-Level)

### settings.yml

Must preserve all settings from the monolith verbatim, version bumped to `0.7`:

```yaml
version: '0.7'
settings:
  semantic_mode: true
  resolve_tlk: true
  resolve_2da: true
  max_depth: unlimited
  byte_for_byte: true
  enable_virtual_types: true
  enable_semantic_grouping: true
  unknown_field_fallback: cexostring
  field_name_transformations: true
```

### field_name_mappings.yml

All mappings from the monolith `field_name_mappings:` block — no omissions:

- General: `AddCost`, `BaseItem`, `StackSize`, `DescIdentified`, `LocalizedName`, `TemplateResRef`, `PropertiesList`
- Armor parts: All 20 `ArmorPart_*` → `Armor Part *` mappings
- Body parts: All 17 `BodyPart_*` → `Body Part *` mappings
- Colors: `Cloth1Color`→`Cloth Color 1`, `Cloth2Color`→`Cloth Color 2`, `Leather1Color`→`Leather Color 1`, `Leather2Color`→`Leather Color 2`, `Metal1Color`→`Metal Color 1`, `Metal2Color`→`Metal Color 2`
- Spells: `MemorizedList0`→`Cantrips`, `MemorizedList1`–`MemorizedList9`→`Level 1-9 Spells`, `SpellFlags`→`Spell Status`, `SpellMetaMagic`→`Spell Metamagic`
- Scripts: `OnHeartbeat`, `OnUserDefined`, `OnEnter`, `OnExit`, `OnClick`, `OnOpen`, `OnClose`, `OnUsed`, `OnDeath`, `OnSpawn`, `OnAttacked`, `OnDamaged`
- Appearance: `Appearance_Type`→`Appearance Type`, `Appearance_Head`→`Appearance Head`
- Internal: `__struct_id`→`Struct Type`, `CurrentHitPoints`→`Current Hit Points`, `MaxHitPoints`→`Max Hit Points`, `PaletteID`→`Palette ID`, `PortraitId`→`Portrait ID`

### defaults.yml

All named default templates from the monolith `defaults:` block — must be complete:

**Primitive types**: `bool_byte`, `bool_word`, `bool_dword`, `bool_int`, `bool_short`, `uint_byte`, `uint_word`, `uint_dword`, `uint_int`, `uint_short`, `sint_int`, `sint_short`, `float_val`, `double_val`, `string_val`, `locstring_val`, `resref_val`, `collection_val`, `struct_val`, `void_val`, `direct_val`

**Semantic lookups** (2DA+TLK chains):
- `base_item_semantic` — `baseitems.2da` → TLK, field_type: int
- `race_semantic` — `racialtypes.2da` → TLK, field_type: byte
- `class_semantic` — `classes.2da` → TLK, field_type: int
- `appearance_semantic` — `appearance.2da` Label, field_type: word
- `spell_semantic` — `spells.2da` → TLK, field_type: word
- `feat_semantic` — `feat.2da` FEAT → TLK, field_type: word
- `gender_semantic` — `gender.2da` Name, field_type: byte
- `phenotype_semantic` — `phenotype.2da` Name, field_type: int
- `portrait_semantic` — `portraits.2da` ResRef, field_type: word
- `soundset_semantic` — `soundset.2da` Label, field_type: word
- `localized_name_semantic` — cexolocstring localized_name_transform

**Enum maps**:
- `color_semantic` — 22-value color enum (0:black … 21:gold), fallback: custom
- `spell_flags_semantic` — 4-value enum (0:Not Ready, 1:Ready, 2:Spontaneous, 3:Domain)
- `spell_metamagic_semantic` — 8-value bitmask enum (1:Empower … 128:Permanent)
- `armor_part_semantic` — 18-value armor part enum (0:none … 50:robe)

### global_patterns.yml

All entries from the monolith `global_patterns:` block, preserving field_type precision:

**Exact field matches**: `Area_Name` (resref), `Tile_ID/Orientation/Height` (int), `Tile_MainLight1/2` `Tile_SrcLight1/2` `Tile_AnimLoop1/2/3` (byte), `VarTable` (collection, semantic_vartable), `Comment` (cexostring), `Plot` (bool_byte), `Cursed` (bool_byte), `Appearance` (uint dword), `Conversation` (resref), `CurrentHP/HP` (short), `Faction` (dword), `KeyName` (cexostring), `LoadScreenID` (word), `PortraitId` (word), `Repos_PosX/Repos_Posy` (word), `Active` (resref), `Index` (dword), `IsChild` (byte), `LinkComment` (cexostring), `STRREF` (dword), `PropertyName/CostValue/Subtype` (word), `GenericType_New` (dword), `FactionID1/FactionID2/FactionRep` (dword), `FactionGlobal` (word), `FactionName` (cexostring), `Identified/Stolen/Lootable` (bool_byte), `PaletteID` (uint_byte), `Tag` (cexostring), `InventoryRes` (resref), `Charges` (uint_byte), `StackSize` (uint_word), `BaseItem` (base_item_semantic), `Class` (class_semantic), `Race` (race_semantic), `__struct_id` (metadata/preserve), `Spell` (spell_semantic), `SpellFlags` (spell_flags_semantic), `SpellMetaMagic` (spell_metamagic_semantic), `Feat` (feat_semantic), `Text` (cexolocstring), `Sound` (resref), `Speaker` (cexostring), `Quest` (cexostring), `Animation` (dword), `AnimLoop` (byte), `Delay` (float)

**Glob/regex patterns** (must be quoted to avoid YAML alias conflicts):
- `'.*Script'` → script_ref (resref)
- `'Script.*'` → script_ref (resref)
- `'Script'` → script_ref (resref)
- `'On.*'` → script_ref (resref)
- `'*Name'` → locstring_val (cexolocstring)
- `'*Description'` → locstring_val (cexolocstring)
- `'Description'` → locstring_val (cexolocstring)
- `'LocalizedName'` → locstring_val (cexolocstring)
- `'LocName'` → locstring_val (cexolocstring)
- `'MapNote'` → locstring_val (cexolocstring)
- `'DescIdentified'` → locstring_val (cexolocstring)
- `'Desc*'` → locstring_val (cexolocstring)
- `'MemorizedList*'` → collection (list, struct_id: 3)
- `'*Color'` → uint_byte (byte)
- `'*ResRef'` → resref_val (resref)
- `'*List'` → collection_val (list)
- `'*Cost'` → uint_dword (dword)
- `'*Level'` → direct_value (byte)
- `'ArmorPart_*'` → armor_part_semantic (byte)

**Equipment slot enum** (inline in global_patterns):
- `equipment_slot_semantic` — 17-slot enum covering head through creature bite

---

## Type Rules — Required Fields per Type

Every type file must include: `description`, `data_type`, `extension`, `use_global_patterns`, `fields`, `field_order`, and where applicable: `virtual_fields`, `semantic_groups`, `companion_file`.

### core_objects/area.rules.yml
- `data_type: 'ARE '`, `extension: are`, `companion_file: git`
- **virtual_fields**: `Tile_List`→tiles, `Creature List`→creatures, `Door List`→doors, `Placeable List`→placeables, `TriggerList`→triggers, `WaypointList`→waypoints, `SoundList`→sounds, `StoreList`→stores, `Encounter List`→encounters
- **fields**: Width, Height, Tileset, ChanceLightning, ChanceRain, ChanceSnow, WindPower, DayNightCycle, IsNight, LightingScheme, ShadowOpacity, SunAmbientColor, SunDiffuseColor, SunFogAmount, SunFogColor, SunShadows, MoonAmbientColor, MoonDiffuseColor, MoonFogAmount, MoonFogColor, MoonShadows, FogClipDist, SkyBox, NoRest, PlayerVsPlayer, LoadScreenID, ModListenCheck, ModSpotCheck, Name, Tag, ResRef, Comments, Creator_ID, ID, Version, Flags, Expansion_List, Tile_List, AreaProperties, all `*List` placed-object collections, all four script fields (OnEnter, OnExit, OnHeartbeat, OnUserDefined)
- **semantic_groups**: environment, layout, lighting, identity, scripts, gameplay, placed_objects, technical

### core_objects/area_comments.rules.yml
- `data_type: 'GIC '`, `extension: gic`
- **fields**: Creature List, Door List, Encounter List, List, Placeable List, SoundList, StoreList, TriggerList, WaypointList, AreaProperties

### core_objects/creature.rules.yml
- `data_type: 'UTC '`, `extension: utc`
- **virtual_fields**: `ItemList`→inventory, `Equip_ItemList`→equipment
- **fields**: All 20 ArmorPart_* (armor_part_semantic), all 17 BodyPart_* (bool_byte), Appearance_Type (appearance_semantic), Appearance_Head, BodyBag, Cha, ChallengeRating, ClassList, Color_Hair/Skin/Tattoo1/Tattoo2 (color_semantic), Comment, Con, Conversation, CRAdjust, CurrentHitPoints, DecayTime, Deity, Description, Dex, Disarmable, Equip_ItemList (preserve_struct_id_as Slot), FactionID, FeatList, FirstName, fortbonus, Gender (enum: Male/Female), GoodEvil, HitPoints, Int, Interruptable, IsImmortal, IsPC, ItemList, LastName, LawfulChaotic, Lootable, MaxHitPoints, NaturalAC, NoPermDeath, PaletteID, PerceptionRange, Phenotype (phenotype_semantic), Plot, PortraitId (portrait_semantic), Race (race_semantic), refbonus, all Script* fields (13 total), SkillList (semantic_skills), SoundSetFile (soundset_semantic), SpecAbilityList, StartingPackage, Str, Subrace, Tag, Tail, Tail_New, TemplateList, TemplateResRef, WalkRate, willbonus, Wings, Wings_New, Wis
- **semantic_groups**: identity, stats, classes_skills, combat, behavior, faction_social, equipment, technical, variables

### core_objects/item.rules.yml
- `data_type: 'UTI '`, `extension: uti`
- **fields**: AddCost, all 20 ArmorPart_* (armor_part_semantic), BaseItem (base_item_semantic), Charges, Cloth1/2Color, Leather1/2Color, Metal1/2Color (all color_semantic), Comment, Cost, Cursed, DescIdentified, Description, EntryList, Identified, LocalizedName, ModelPart1/2/3, xModelPart1/2/3, PaletteID, Plot, PropertiesList, ReplyList, StackSize, Stolen, Tag, TemplateResRef, VarTable

### core_objects/placeable.rules.yml
- `data_type: 'UTP '`, `extension: utp`
- **virtual_fields**: `ItemList`→inventory
- **fields**: Appearance (dword), AnimationState, AutoRemoveKey, BodyBag, CloseLockDC, Comment, Conversation, CurrentHP, Description, DisarmDC, Faction, Fort, Hardness, HasInventory, HP, Interruptable, KeyName, KeyRequired, Lockable, Locked, LocName, all On* scripts (14 total), OpenLockDC, PaletteID, Plot, PortraitId (word), Ref, Static, Tag, TemplateResRef, TrapDetectable, TrapDetectDC, TrapDisarmable, TrapFlag, TrapOneShot, TrapType, Type (byte), Useable, Will

### core_objects/door.rules.yml
- `data_type: 'UTD '`, `extension: utd`
- **fields**: Appearance (dword), AnimationState, AutoRemoveKey, CloseLockDC, Comment, Conversation, CurrentHP, Description, DisarmDC, Faction, Fort, Hardness, HasInventory, HP, Interruptable, KeyName, KeyRequired, LinkedToFlags, Lockable, Locked, LocName, all On* scripts (14 total), OpenLockDC, PaletteID, Plot, PortraitId, Ref, Static, Tag, TemplateResRef, TrapDetectable, TrapDetectDC, TrapDisarmable, TrapFlag, TrapOneShot, TrapType, Will

### core_objects/trigger.rules.yml
- `data_type: 'UTT '`, `extension: utt`
- **fields**: AutoRemoveKey (byte), Comment, Cursor, DisarmDC, Faction, GenericType, Highlight, HighlightHeight, KeyName, KeyRequired, LinkTo, LinkedToFlags, LocalizedName, PaletteID, Tag, TemplateResRef, TrapDetectable, TrapDetectDC, TrapDisarmable, TrapFlag, TrapOneShot, TrapType, Type (sint int), VertexList, all On* scripts (7 total: OnClick, OnDisarm, OnEnter, OnExit, OnHeartbeat, OnTrapTriggered, OnUserDefined)

### game_systems/store.rules.yml
- `data_type: 'UTM '`, `extension: utm`
- **fields**: BlackMarket, BM_MarkDown, Comment, ID (byte), IdentifyPrice, MarkDown, MarkUp, MaxBuyPrice, OnCloseStore, OnOpenStore, PaletteID, Plot, ResRef, StoreGold, StoreList, Tag, WillNotBuy, WillOnlyBuy

### game_systems/sound.rules.yml
- `data_type: 'UTS '`, `extension: uts`
- **fields**: Active (bool_byte), Continuous, Elevation, Interval, IntervalVrtn, Looping, MaxDistance, MinDistance, PitchVariation, Priority, Random, RandomRange, Tag, TemplateResRef, Times, Volume, VolumeVrtn

### game_systems/waypoint.rules.yml
- `data_type: 'UTW '`, `extension: utw`
- **fields**: Appearance (byte — NOT dword), Description, HasMapNote, LinkedTo, LocalizedName, MapNote, MapNoteEnabled, PaletteID, Tag, TemplateResRef

### game_systems/encounter.rules.yml
- `data_type: 'UTE '`, `extension: ute`
- **fields**: Active (bool_byte), CreatureList, Difficulty, DifficultyIndex, Faction, MaxCreatures, OnEntered, OnExhausted, OnExit, OnHeartbeat, OnUserDefined, PlayerOnly, RecCreatures, Reset, ResetTime, Respawns, Tag, TemplateResRef, VertexList

### game_systems/conversation.rules.yml
- `data_type: 'DLG '`, `extension: dlg`
- **Note**: Keep everything in one .lore file — no virtual directories for entries/replies
- **fields**: StartingList, EntryList (with sub-fields: Delay/dword, Animation/dword, AnimLoop/byte, Text, Speaker, Script, Sound, Quest, Comment), ReplyList (same sub-fields), PreventZoomIn, PreventZoomOut, AnimationState (dword), Sound, DelayEntry, NumWords, EndConverAbort, EndConversation, ConversationTag, NPC_Name, PlayerList

### game_systems/journal.rules.yml
- `data_type: 'JRL '`, `extension: jrl`
- **fields**: Categories list with sub-fields (Comment, EntryList, Name, PaletteID, Picture, Priority, Tag, XP)

### game_systems/faction.rules.yml
- `data_type: 'FAC '`, `extension: fac`
- **fields**: FactionList (with sub-fields: FactionGlobal, FactionID1, FactionID2, FactionName, FactionRep)

### game_systems/module.rules.yml
- `data_type: 'IFO '`, `extension: ifo`
- **fields**: All module properties including area list, scripts, hak packs, TLK references, global variables, starting area, entry position

### support_types/character.rules.yml
- `data_type: 'BIC '`, `extension: bic`
- Extends creature rules with PC-specific fields

### support_types/character_template.rules.yml
- `data_type: 'CHR '`, `extension: chr`
- Mirrors character rules

---

## Virtual Type Rules

Each virtual type file must define the field rules for objects extracted into subdirectories. They do not have a `data_type` or `extension` — they are embedded types.

| File | Extracted From | Fields |
|---|---|---|
| `placed_creature.rules.yml` | area `Creature List` | Position XYZ, bearing, resref, all overrides |
| `placed_door.rules.yml` | area `Door List` | Position XYZ, bearing, linked_to, overrides |
| `placed_placeable.rules.yml` | area `Placeable List` | Position XYZ, bearing, overrides |
| `placed_trigger.rules.yml` | area `TriggerList` | VertexList geometry, overrides |
| `placed_waypoint.rules.yml` | area `WaypointList` | Position XYZ, map note |
| `placed_sound.rules.yml` | area `SoundList` | Position XYZ, sound settings |
| `placed_store.rules.yml` | area `StoreList` | Position XYZ, store ref |
| `placed_encounter.rules.yml` | area `Encounter List` | VertexList, spawn settings |
| `inventory_item.rules.yml` | creature/placeable `ItemList` | InventoryRes (resref), Repos_PosX/Y |
| `equipped_item.rules.yml` | creature `Equip_ItemList` | EquippedRes (resref), struct_id→slot name |
| `tile.rules.yml` | area `Tile_List` | Tile_ID, Tile_Orientation, Tile_Height, Tile_MainLight1/2, Tile_SrcLight1/2, Tile_AnimLoop1/2/3 |
| `dialog_entry.rules.yml` | conversation `EntryList` | Text, Speaker, Script, Sound, Animation, Quest |
| `dialog_reply.rules.yml` | conversation `ReplyList` | Text, Script, Sound, Animation, Quest |

---

## Migration Completeness Checklist

Before v0.7 is considered complete, every item below must be verified:

- [ ] All 21 default templates present in `defaults.yml`
- [ ] All field name mappings present in `field_name_mappings.yml` (verify against monolith count)
- [ ] All global pattern entries present in `global_patterns.yml`
- [ ] All 4 semantic enum defaults (color, spell_flags, spell_metamagic, armor_part) present
- [ ] All 10 semantic lookup defaults (base_item, race, class, appearance, spell, feat, gender, phenotype, portrait, soundset) present
- [ ] All 13 core_objects / game_systems / support_types type files created
- [ ] All 13 virtual type files created
- [ ] Round-trip test passes on `.uti` files
- [ ] Round-trip test passes on `.utc` files
- [ ] Round-trip test passes on `.are` + `.git` files
- [ ] Round-trip test passes on `.dlg` files
- [ ] Round-trip test passes on `.utm` files
- [ ] Round-trip test passes on `.jrl` files
- [ ] `field_order` preserved for every type (output field order must be deterministic)
- [ ] `semantic_groups` defined for area and creature (others optional)
- [ ] `companion_file: git` wired for area type

---

## Transformation Invariants

These constraints must hold in every commit:

1. **Lossless round-trip**: `source → lore → source` must produce byte-identical GFF output
2. **Deterministic field order**: `field_order` drives output; same input always produces same output
3. **No silent drops**: Any field not matched by a type rule or global pattern must fall through to `unknown_field_fallback: cexostring` — never silently omitted
4. **Semantic preservation**: Numeric IDs must be preserved alongside resolved names using scalar format `Name <@2da:table:row → @tlk:dialog:str_ref>` when human-readable name differs from raw value
5. **Type precision**: `bool_byte` is not `uint_byte` — field_type matters for round-trip fidelity
6. **Pattern priority**: Type-specific fields always win over global patterns

---

## Naming Conventions

- **Output lore files**: `{name}.{type}.lore` — always two-part extension, type must match a registered type name
  - Examples: `goblin_warrior.creature.lore`, `main_hall.area.lore`, `bazaarseller.store.lore`
  - Virtual type files inside subdirectories follow the same convention: `creature_001.placed_creature.lore`
  - The `{name}` segment comes from the object's resref or tag, lowercased, underscores for spaces
- Rule files: `{type}.rules.yml`
- Test files: `tests/test_{scope}.py`
- Generated output: `docs/` or temporary working directories, never root
- No `__pycache__`, `.pyc`, or temp files committed

---

## Tool Locations

- `nwn_gff`, `nwn_tlk`, `nwn_twoda`, `nwn_resman_extract`, `nwn_erf` → `/Users/delta/Documents/Netheril-Agent-Dispatcher/bin/`
- Input data → `/Users/delta/Documents/Netheril-Agent-Dispatcher/input/`
- 2DA tables → `/Users/delta/Documents/Netheril-Agent-Dispatcher/data/2da/`
- TLK files → `/Users/delta/Documents/Netheril-Agent-Dispatcher/data/tlk/`
- Test module → `/Users/delta/Documents/Netheril-Agent-Dispatcher/lore/lore-v0.2/test_module/Elven Spirit.mod`

---

## Development Workflow

1. Pick a type from the migration checklist
2. Extract its section from `lore-v0.5/gff.xform.virtual.lore`
3. Write `rules/{category}/{type}.rules.yml` — all fields, field_order, virtual_fields, semantic_groups
4. Write `tests/test_{type}_roundtrip.py` — use real files from the test module
5. Run round-trip: confirm byte-identical output
6. Check the migration checklist item
7. Commit atomically — one type per commit

Do not batch multiple types into one commit. Atomic changes make regressions easy to bisect.
