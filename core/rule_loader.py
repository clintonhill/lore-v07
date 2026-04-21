"""
rule_loader.py — Merges the lore-v0.7 rules/ directory into a single dict
that is structurally identical to the parsed v0.5 monolith YAML.

The transformer consumes self.rules which must look like:
{
    'version': '0.7',
    'settings': {...},
    'field_name_mappings': {...},
    'defaults': {...},
    'global_patterns': {...},
    'types': {
        'area':    { 'data_type': 'ARE ', 'extension': 'are', ... },
        'creature': { ... },
        'placed_creature': { '$ref': 'creature', 'additional_fields': {...} },
        ...
    }
}
"""

from pathlib import Path
from typing import Any, Dict
import yaml


def load_rules(rules_dir: Path) -> Dict[str, Any]:
    """Load and merge all rule files from rules_dir into a single dict."""
    rules_dir = Path(rules_dir)

    merged: Dict[str, Any] = {}

    # --- Global files ---
    _load_global(rules_dir / 'global', merged)

    # --- Type files ---
    types: Dict[str, Any] = {}
    for category in ('core_objects', 'game_systems', 'support_types', 'virtual_types'):
        cat_dir = rules_dir / category
        if not cat_dir.exists():
            continue
        for path in sorted(cat_dir.glob('*.rules.yml')):
            _load_type_file(path, types)

    merged['types'] = types
    return merged


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _load_global(global_dir: Path, merged: Dict[str, Any]) -> None:
    """Load rules/global/*.yml into the top-level merged dict."""
    for path in sorted(global_dir.glob('*.yml')):
        doc = _read_yaml(path)
        if doc is None:
            continue
        # Each global file contributes its keys directly at the top level
        merged.update(doc)


def _load_type_file(path: Path, types: Dict[str, Any]) -> None:
    """Load a single *.rules.yml file and register its type(s) into types."""
    doc = _read_yaml(path)
    if not doc:
        return

    # gff_stubs consolidates many stub types under a single key
    if 'stub_types' in doc:
        for type_name, type_body in doc['stub_types'].items():
            types[type_name] = _normalise_stub(type_body)
        return

    # Determine the type name from the filename: area.rules.yml -> 'area'
    type_name = path.name.replace('.rules.yml', '')

    # Standard type file: has 'metadata' at root plus fields/field_order/etc.
    metadata = doc.get('metadata', {})
    entry = _build_type_entry(metadata, doc)
    types[type_name] = entry


def _build_type_entry(metadata: Dict[str, Any], doc: Dict[str, Any]) -> Dict[str, Any]:
    """
    Flatten a type file into the shape the transformer expects.

    Virtual types that inherit from a base use '$ref' + 'additional_fields'.
    All other types spread metadata keys at the top level.
    """
    base_type = metadata.get('base_type')

    if base_type:
        # Placed / virtual type with inheritance
        entry: Dict[str, Any] = {'$ref': base_type}
        if 'additional_fields' in doc:
            entry['additional_fields'] = doc['additional_fields']
        # Preserve use_global_patterns override if present
        if 'use_global_patterns' in metadata:
            entry['use_global_patterns'] = metadata['use_global_patterns']
        return entry

    # Regular type — spread metadata keys, then overlay remaining doc keys
    entry = {}
    for k, v in metadata.items():
        if k != 'base_type':
            entry[k] = v

    for k, v in doc.items():
        if k != 'metadata':
            entry[k] = v

    return entry


def _normalise_stub(body: Dict[str, Any]) -> Dict[str, Any]:
    """Stubs are already flat dicts — return as-is."""
    return body


def _read_yaml(path: Path) -> Any:
    with open(path, 'r') as f:
        content = f.read()
    # Strip leading document separator so yaml.safe_load handles it cleanly
    if content.startswith('---\n'):
        content = content[4:]
    return yaml.safe_load(content)
