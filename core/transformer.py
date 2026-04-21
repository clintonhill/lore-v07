#!/usr/bin/env python3
"""
Rule-based transformer for Lore v0.4
All transformation logic comes from rules file
"""

import json
import yaml
import subprocess
import tempfile
import re
from pathlib import Path
from typing import Dict, Any, Optional
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor
import multiprocessing as mp

def _clean_yaml_quotes(yaml_content: str) -> str:
    """Post-process YAML to remove quotes from @ references and lookup values"""
    import re
    
    # Remove quotes from @ references: "'@scripts:name'" -> @scripts:name
    yaml_content = re.sub(r"'(@[^']+)'", r'\1', yaml_content)
    yaml_content = re.sub(r'"(@[^"]+)"', r'\1', yaml_content)
    
    # Remove quotes from lookup values: '"Name <@2da:table:id>"' -> Name <@2da:table:id>
    yaml_content = re.sub(r"'([^']*<@[^>]+>[^']*)'", r'\1', yaml_content)
    yaml_content = re.sub(r'"([^"]*<@[^>]+>[^"]*)"', r'\1', yaml_content)
    
    # Fix ugly empty string representations: '''''' -> '' (only for field values)
    yaml_content = re.sub(r": '{3,}'", ": ''", yaml_content)  # Field with multiple quotes -> double quotes
    yaml_content = re.sub(r': "{3,}"', ': ""', yaml_content)  # Field with multiple double quotes -> double quotes
    # Fix cases where we have multiple alternating quotes like '''''' 
    yaml_content = re.sub(r": ''{2,}", ": ''", yaml_content)
    
    return yaml_content


def _prepare_yaml_for_parsing(yaml_content: str) -> str:
    """Pre-process YAML content to quote @ references for parsing"""
    import re
    
    # Quote unquoted @ references: @scripts:name -> "@scripts:name"  
    yaml_content = re.sub(r':\s*(@[^\s\n]+)', r': "\1"', yaml_content)
    # Quote @ references in complex values: Name <@2da:table:id> -> "Name <@2da:table:id>"
    yaml_content = re.sub(r':\s*([^"\n]*<@[^>]+>[^\n]*)', r': "\1"', yaml_content)
    
    return yaml_content


class LoreTransformer:
    """Rule-driven transformer - no hardcoded format knowledge"""
    
    def __init__(self, rules_path: Path, tools_path: Path):
        self.rules_path = Path(rules_path) if not isinstance(rules_path, Path) else rules_path
        self.tools_path = Path(tools_path) if not isinstance(tools_path, Path) else tools_path
        
        # Load transformation rules
        self.rules = self._load_rules()
        
        # Performance: Caches to avoid re-computation
        self._resolved_rules_cache = {}  # Cache for _resolve_rule_refs
        self._global_pattern_cache = {}  # Cache for _match_global_pattern
        self._field_mapping_cache = {}   # Cache for field name mappings
        
        # Subprocess pooling for nwn_gff calls
        self._subprocess_pool = None
        self._subprocess_pool_size = min(4, mp.cpu_count())  # Limit concurrent subprocesses
        
        # Validate rules on initialization
        self._validate_rules()
    
    def _load_rules(self) -> Dict[str, Any]:
        """Load transformation rules from xform.lore file"""
        # print(f"DEBUG: Loading rules from: {self.rules_path}")
        try:
            with open(self.rules_path, 'r') as f:
                content = f.read()
                
                # Parse YAML - handle document separator properly
                if content.startswith('---\n'):
                    # Remove the document separator line
                    content = content[4:]
                
                return yaml.safe_load(content)
                
        except Exception as e:
            raise Exception(f"Failed to load transformation rules: {e}")
    
    def transform_to_lore(self, source_path: Path, output_dir: Path) -> Path:
        """Transform source file to Lore format using rules"""
        
        # Special handling for .git files - they should be processed with their companion .are file
        if source_path.suffix.lower() == '.git':
            # Look for the companion .are file
            are_path = source_path.with_suffix('.are')
            if are_path.exists():
                # Process the .are file instead, which will automatically include the .git data
                return self.transform_to_lore(are_path, output_dir)
            else:
                # If no companion .are file exists, skip this .git file
                # (it might be a GIC file or orphaned)
                print(f"Warning: Skipping standalone .git file {source_path.name} (no companion .are file found)")
                return None
        
        import time as _time
        _t = _time.monotonic

        # Convert source to JSON first
        print(f'    [to_lore:1] _source_to_json...', flush=True); _t0=_t()
        json_data = self._source_to_json(source_path)
        print(f'    [to_lore:1] done {_t()-_t0:.2f}s  fields={len(json_data)}', flush=True)

        # Determine file type from rules
        file_type = self._get_type_from_rules(source_path, json_data)
        print(f'    [to_lore:1] file_type={file_type}', flush=True)

        # Check if this type has a companion file (e.g., ARE + GIT)
        type_config = self.rules.get('types', {}).get(file_type, {})
        companion_extension = type_config.get('companion_file')

        if companion_extension:
            # Look for companion file (e.g., area.git for area.are)
            companion_path = source_path.with_suffix(f'.{companion_extension}')
            if companion_path.exists():
                # Load and merge companion data
                companion_data = self._source_to_json(companion_path)
                json_data = self._merge_companion_data(json_data, companion_data, file_type)

        # Apply transformation rules
        print(f'    [to_lore:2] _transform_by_rules...', flush=True); _t0=_t()
        lore_data = self._transform_by_rules(json_data, file_type)
        print(f'    [to_lore:2] done {_t()-_t0:.2f}s  lore_fields={len(lore_data)}', flush=True)

        # Check if we should use virtual types for this file type
        type_config = self.rules.get('types', {}).get(file_type, {})
        has_virtual_fields = bool(type_config.get('virtual_fields'))

        if self.rules.get('settings', {}).get('enable_virtual_types', False) and has_virtual_fields:
            # Create directory named after the resref
            file_dir = output_dir / source_path.stem
            file_dir.mkdir(parents=True, exist_ok=True)

            # Extract virtual types to subdirectories
            print(f'    [to_lore:3] _extract_virtual_types...', flush=True); _t0=_t()
            lore_data = self._extract_virtual_types(lore_data, file_type, file_dir, source_path.stem)
            print(f'    [to_lore:3] done {_t()-_t0:.2f}s', flush=True)

            # Save main file inside the directory as resref.type.lore
            output_path = file_dir / f"{source_path.stem}.{file_type}.lore"
        else:
            # Save as regular single file
            output_path = output_dir / f"{source_path.stem}.{file_type}.lore"

        # Validate output
        self._validate_lore_output(lore_data, file_type)

        # Save as Lore file
        print(f'    [to_lore:4] _save_lore_file...', flush=True); _t0=_t()
        self._save_lore_file(lore_data, output_path, file_type, source_path.name)
        print(f'    [to_lore:4] done {_t()-_t0:.2f}s', flush=True)
        
        return output_path
    
    def _merge_companion_data(self, main_data: Dict[str, Any], companion_data: Dict[str, Any], file_type: str) -> Dict[str, Any]:
        """Merge companion file data (e.g., GIT) with main file data (e.g., ARE)"""
        # For areas, merge GIT data into ARE data
        if file_type == 'area':
            merged_data = main_data.copy()
            
            # Add GIT fields to the main data structure
            # The virtual_fields configuration will handle extracting them to subdirectories
            git_fields = ['Creature List', 'Door List', 'Placeable List', 'TriggerList', 
                         'WaypointList', 'SoundList', 'StoreList', 'Encounter List']
            
            # Also merge AreaProperties and List fields from GIT
            if 'AreaProperties' in companion_data:
                merged_data['AreaProperties'] = companion_data['AreaProperties']
            
            if 'List' in companion_data:
                merged_data['List'] = companion_data['List']
            
            # Merge VarTable if present
            if 'VarTable' in companion_data:
                merged_data['VarTable'] = companion_data['VarTable']
            
            for field in git_fields:
                if field in companion_data:
                    merged_data[field] = companion_data[field]
                    
            return merged_data
        
        # For other file types, just return main data (no companion merging defined)
        return main_data
    
    def _split_to_companion(self, json_data: Dict[str, Any], file_type: str) -> tuple[Dict[str, Any], Dict[str, Any]]:
        """Split data back into main and companion files (e.g., ARE and GIT)"""
        # For areas, split GIT fields from ARE data
        if file_type == 'area':
            main_data = json_data.copy()
            
            # Extract GIT data from transformed main data
            companion_data = {
                '__data_type': 'GIT '
                # Note: GIT files don't have __struct_id at root level
            }
            
            # GIT fields to move to companion file
            git_fields = ['Creature List', 'Door List', 'Placeable List', 'TriggerList', 
                         'WaypointList', 'SoundList', 'StoreList', 'Encounter List']
            
            # Also check for AreaProperties (part of GIT file)
            if 'AreaProperties' in main_data:
                companion_data['AreaProperties'] = main_data.pop('AreaProperties')
            
            # Check for List field (also part of GIT)
            if 'List' in main_data:
                companion_data['List'] = main_data.pop('List')
            
            # Check for VarTable field (also part of GIT)
            if 'VarTable' in main_data:
                companion_data['VarTable'] = main_data.pop('VarTable')
            
            for field in git_fields:
                if field in main_data:
                    companion_data[field] = main_data.pop(field)
                else:
                    # Add empty list if field doesn't exist
                    companion_data[field] = {'type': 'list', 'value': []}
                    
            return main_data, companion_data
        
        # For other file types, no split needed
        return json_data, {}
    
    def transform_from_lore(self, lore_path: Path, output_dir: Path) -> Path:
        """Transform Lore file back to source format using rules"""
        
        # Handle both directory and file inputs
        if lore_path.is_dir():
            # Look for the main file inside the directory
            # Expected pattern: resref/resref.type.lore
            possible_names = []
            for child in lore_path.iterdir():
                if child.suffix == '.lore' and not child.stem.startswith('_'):
                    possible_names.append(child)
            
            if len(possible_names) == 1:
                actual_lore_path = possible_names[0]
            elif len(possible_names) > 1:
                # Multiple .lore files - look for resref.type.lore pattern
                resref_name = lore_path.name
                matching_files = [f for f in possible_names if f.stem.startswith(f"{resref_name}.")]
                if len(matching_files) == 1:
                    actual_lore_path = matching_files[0]
                else:
                    raise ValueError(f"Multiple main lore files found in directory {lore_path}: {[f.name for f in possible_names]}")
            else:
                raise ValueError(f"No main lore file found in directory {lore_path}")
            
            # The directory is the container for virtual types
            virtual_type_dir = lore_path
            # Extract resref from directory name: resref.type -> resref
            if '.' in lore_path.name:
                base_name = lore_path.name.split('.')[0]
            else:
                base_name = lore_path.name
        else:
            # Regular file
            actual_lore_path = lore_path
            virtual_type_dir = lore_path.parent
            
            # Extract resref from filename: resref.type.lore -> resref
            if '.' in lore_path.stem:
                base_name = lore_path.stem.split('.')[0]
            else:
                base_name = lore_path.stem
        
        # Load Lore file
        lore_data, file_type = self._load_lore_file(actual_lore_path)
        
        # Collect virtual types if they exist
        enable_virtual = self.rules.get('settings', {}).get('enable_virtual_types', False)
        # print(f"DEBUG: enable_virtual_types = {enable_virtual}")
        if enable_virtual:
            lore_data = self._collect_virtual_types(lore_data, file_type, actual_lore_path, virtual_type_dir)
        else:
            # print(f"DEBUG: Virtual type collection skipped")
            pass
        
        # Apply reverse transformation rules
        json_data = self._reverse_transform_by_rules(lore_data, file_type)
        
        # Check if this type has a companion file that needs to be split out
        type_config = self.rules.get('types', {}).get(file_type, {})
        companion_extension = type_config.get('companion_file')
        
        if companion_extension:
            # Split data into main and companion files
            main_data, companion_data = self._split_to_companion(json_data, file_type)
            
            # Write main file
            extension = self._get_extension_from_rules(file_type)
            main_path = output_dir / f"{base_name}.{extension}"
            self._json_to_source(main_data, main_path)
            
            # Write companion file
            companion_path = output_dir / f"{base_name}.{companion_extension}"
            self._json_to_source(companion_data, companion_path)
            
            # Return tuple of both paths for area files
            return (main_path, companion_path)
        else:
            # No companion file - normal single file output
            extension = self._get_extension_from_rules(file_type)
            output_path = output_dir / f"{base_name}.{extension}"
            self._json_to_source(json_data, output_path)
            return output_path
    
    def _get_type_from_rules(self, source_path: Path, json_data: Dict[str, Any]) -> str:
        """Get file type using rules"""
        # Check data type in JSON
        data_type = json_data.get('__data_type', '')
        
        # Look up type from rules
        for type_name, type_config in self.rules.get('types', {}).items():
            if type_config.get('data_type') == data_type:
                return type_name
        
        # Fallback to extension lookup in rules
        ext = source_path.suffix.lower().lstrip('.')  # Remove leading dot
        for type_name, type_config in self.rules.get('types', {}).items():
            if type_config.get('extension') == ext:
                return type_name
        
        return 'unknown'
    
    def _transform_by_rules(self, json_data: Dict[str, Any], file_type: str) -> Dict[str, Any]:
        """Transform data using rules"""
        if file_type not in self.rules.get('types', {}):
            return {}
        
        type_rules = self.rules['types'][file_type]
        # Resolve the type rules to handle $ref and additional_fields
        resolved_type_rules = self._resolve_rule_refs(type_rules)
        field_rules = resolved_type_rules.get('fields', {})
        lore_data = {}
        
        for field_name, field_data in json_data.items():
            if field_name.startswith('__') and field_name != '__struct_id':
                continue
            
            # Get clean value using rules
            if isinstance(field_data, dict) and 'value' in field_data:
                value = field_data['value']
                field_type = field_data['type']
                
                # Apply field-specific rules
                if field_name in field_rules:
                    rule_config = self._resolve_rule_refs(field_rules[field_name])
                    # Special case: if transform is extract_value, pass the full field_data
                    if rule_config.get('transform') == 'extract_value':
                        clean_value = self._apply_field_rules(field_data, field_type, rule_config, field_name, file_type)
                    else:
                        clean_value = self._apply_field_rules(value, field_type, rule_config, field_name, file_type)
                else:
                    # Try global patterns if enabled
                    pattern_rule = self._match_global_pattern(field_name, type_rules)
                    if pattern_rule:
                        rule_config = self._resolve_rule_refs(pattern_rule)
                        # Special case: if transform is extract_value, pass the full field_data
                        if rule_config.get('transform') == 'extract_value':
                            clean_value = self._apply_field_rules(field_data, field_type, rule_config, field_name, file_type)
                        else:
                            clean_value = self._apply_field_rules(value, field_type, rule_config, field_name, file_type)
                    else:
                        clean_value = self._default_clean(value, field_type)
            else:
                clean_value = field_data
            
            # Transform field name if enabled and mapping exists
            # Try to get field config for display_name support
            field_config_for_name = None
            if field_name in field_rules:
                field_config_for_name = self._resolve_rule_refs(field_rules[field_name])
            else:
                pattern_rule = self._match_global_pattern(field_name, type_rules)
                if pattern_rule:
                    field_config_for_name = self._resolve_rule_refs(pattern_rule)
            
            output_field_name = self._transform_field_name_forward(field_name, field_config_for_name)
            
            # Debug field name transformation
            if field_name != output_field_name:
                # print(f"DEBUG: Field name transformed: {field_name} -> {output_field_name}")
                pass
            
            # Only include non-empty values
            if self._should_include(clean_value):
                lore_data[output_field_name] = clean_value
        
        return lore_data
    
    def _reverse_transform_by_rules(self, lore_data: Dict[str, Any], file_type: str) -> Dict[str, Any]:
        """Reverse transform using rules"""
        # print(f"DEBUG: _reverse_transform_by_rules input: {len(lore_data)} lore fields")
        # print(f"DEBUG: Sample input fields: {list(lore_data.keys())[:5]}")
        
        if file_type not in self.rules.get('types', {}):
            # print(f"DEBUG: No rules for file type: {file_type}")
            return {}
        
        type_rules = self.rules['types'][file_type]
        # Resolve the type rules to handle $ref and additional_fields
        resolved_type_rules = self._resolve_rule_refs(type_rules)
        field_rules = resolved_type_rules.get('fields', {})
        # print(f"DEBUG: Found {len(field_rules)} field rules for type {file_type}")
        if file_type == 'creature' and 'Tail' in field_rules:
            # print(f"DEBUG: Tail IS in creature field_rules: {field_rules['Tail']}")
            pass
        elif file_type == 'creature':
            # print(f"DEBUG: Tail NOT in creature field_rules!")
            pass
        
        # Start with data type
        json_data = {}
        if 'data_type' in type_rules:
            json_data['__data_type'] = type_rules['data_type']
        
        # Process ALL lore fields in a single pass
        # This is much simpler and ensures no fields are lost
        processed_count = 0
        
        for human_readable_name, lore_value in lore_data.items():
            # Transform human-readable name back to technical name
            technical_name = self._transform_field_name_reverse(human_readable_name, file_type)
            
            # Look up transformation rules for this technical field
            if technical_name in field_rules:
                rule_config = self._resolve_rule_refs(field_rules[technical_name])
                field_type = rule_config.get('field_type', 'string')
                # Performance: Disabled debug output for speed
                # if technical_name == 'Tail':
                #     print(f"  rule_config: {rule_config}")
                #     print(f"  field_type: {field_type}")
                #     print(f"  lore_value: {lore_value}")
                # if technical_name == 'Description':
                #     print(f"DEBUG: Description rule_config: {rule_config}")
                #     print(f"DEBUG: Description lore_value: {lore_value}")
                restored_value = self._apply_reverse_field_rules(lore_value, rule_config, technical_name, file_type)
                # if technical_name == 'Tail':
                #     print(f"  restored_value: {restored_value}")
                # if technical_name == 'Description':
                #     print(f"DEBUG: Description restored_value: {restored_value}")
                
                # Check if restored_value is already in GFF format to avoid double-wrapping
                if isinstance(restored_value, dict):
                    # Check for struct with __struct_id (no wrapping needed)
                    if '__struct_id' in restored_value:
                        # This is a struct - wrap it properly
                        json_data[technical_name] = {'type': 'struct', 'value': restored_value}
                    elif 'type' in restored_value:
                        # Check for standard GFF format (type + value) or void format (type + value64)
                        if 'value' in restored_value or 'value64' in restored_value:
                            # Already in GFF format, don't double-wrap
                            json_data[technical_name] = restored_value
                        else:
                            # Has 'type' but no value field, needs wrapping
                            json_data[technical_name] = {'type': field_type, 'value': restored_value}
                    else:
                        # Dict without type or __struct_id - wrap normally
                        json_data[technical_name] = {'type': field_type, 'value': restored_value}
                else:
                    # Needs wrapping - check if cexolocstring needs special handling
                    if field_type == 'cexolocstring' and isinstance(restored_value, str):
                        # Plain string for cexolocstring - wrap in proper format
                        json_data[technical_name] = {'type': 'cexolocstring', 'value': {'0': restored_value}}
                    else:
                        # Normal wrapping
                        json_data[technical_name] = {'type': field_type, 'value': restored_value}
                processed_count += 1
            else:
                # Try global patterns if enabled
                pattern_rule = self._match_global_pattern(technical_name, resolved_type_rules)
                if pattern_rule:
                    rule_config = self._resolve_rule_refs(pattern_rule)
                    field_type = rule_config.get('field_type', 'string')
                    restored_value = self._apply_reverse_field_rules(lore_value, rule_config, technical_name, file_type)
                    
                    # Check if restored_value is already in GFF format to avoid double-wrapping
                    if isinstance(restored_value, dict):
                        # Check for struct with __struct_id (no wrapping needed)
                        if '__struct_id' in restored_value:
                            # This is a struct - wrap it properly
                            json_data[technical_name] = {'type': 'struct', 'value': restored_value}
                        elif 'type' in restored_value:
                            # Check for standard GFF format (type + value) or void format (type + value64)
                            if 'value' in restored_value or 'value64' in restored_value:
                                # Already in GFF format, don't double-wrap
                                json_data[technical_name] = restored_value
                            else:
                                # Has 'type' but no value field, needs wrapping
                                json_data[technical_name] = {'type': field_type, 'value': restored_value}
                        else:
                            # Dict without type or __struct_id - wrap normally
                            json_data[technical_name] = {'type': field_type, 'value': restored_value}
                    else:
                        # Needs wrapping - check if cexolocstring needs special handling
                        if field_type == 'cexolocstring' and isinstance(restored_value, str):
                            # Plain string for cexolocstring - wrap in proper format
                            json_data[technical_name] = {'type': 'cexolocstring', 'value': {'0': restored_value}}
                        else:
                            # Normal wrapping
                            json_data[technical_name] = {'type': field_type, 'value': restored_value}
                    processed_count += 1
                else:
                    # Field not in rules, use fallback
                    fallback = self.rules.get('settings', {}).get('unknown_field_fallback')
                    if fallback:
                        json_data[technical_name] = {'type': fallback, 'value': str(lore_value)}
                        processed_count += 1

        # print(f"DEBUG: Processed {processed_count} fields in single pass")
        # print(f"DEBUG: Input lore fields: {list(lore_data.keys())[:5]}...")
        # print(f"DEBUG: Final JSON data has {len(json_data)} fields")
        return json_data
    
    def _get_extension_from_rules(self, file_type: str) -> str:
        """Get file extension from rules"""
        if file_type in self.rules.get('types', {}):
            return self.rules['types'][file_type].get('extension', 'dat')
        return 'dat'

    
    def _source_to_json(self, source_path: Path) -> Dict[str, Any]:
        """Convert source file to JSON using tools"""
        
        # Handle script files differently (.nss) - bypass JSON entirely
        if source_path.suffix.lower() == '.nss':
            return self._script_to_dict(source_path)
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as temp_file:
            temp_json_path = temp_file.name
        
        try:
            import time as _time
            tool_path = self.tools_path / "nwn_gff"
            print(f'      [s2j:a] nwn_gff subprocess...', flush=True); _t0=_time.monotonic()
            result = subprocess.run([
                str(tool_path), '-i', str(source_path), '-o', temp_json_path
            ], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
            print(f'      [s2j:a] done {_time.monotonic()-_t0:.2f}s  rc={result.returncode}', flush=True)

            if result.returncode != 0:
                raise Exception(f"Failed to convert {source_path}: {result.stderr}")

            print(f'      [s2j:b] json.load...', flush=True); _t0=_time.monotonic()
            with open(temp_json_path, 'r') as f:
                data = json.load(f)
            print(f'      [s2j:b] done {_time.monotonic()-_t0:.2f}s', flush=True)

            # Fix Delay fields that might be incorrect in the original
            print(f'      [s2j:c] fix_delay_fields...', flush=True); _t0=_time.monotonic()
            def fix_delay_fields(obj):
                if isinstance(obj, dict):
                    for key, value in obj.items():
                        if key == 'Delay' and isinstance(value, dict) and 'value' in value:
                            if isinstance(value['value'], float) and value['value'] >= 4294967295:
                                # Fix the bad data from the original file
                                value['type'] = 'dword'
                                value['value'] = 4294967295
                        elif isinstance(value, (dict, list)):
                            fix_delay_fields(value)
                elif isinstance(obj, list):
                    for item in obj:
                        fix_delay_fields(item)
            
            fix_delay_fields(data)
            print(f'      [s2j:c] done {_time.monotonic()-_t0:.2f}s', flush=True)
            return data

        finally:
            Path(temp_json_path).unlink(missing_ok=True)

    def _json_to_source(self, json_data: Dict[str, Any], output_path: Path):
        """Convert JSON data to source file using tools"""
        
        # Handle script files differently (.nss)
        if output_path.suffix.lower() == '.nss':
            return self._dict_to_script(json_data, output_path)
        
        # Debug: Check input data
        # print(f"DEBUG: _json_to_source input has {len(json_data)} fields")
        
        # Fix Delay fields that might have become floats
        def fix_delay_fields(obj):
            if isinstance(obj, dict):
                for key, value in obj.items():
                    if key == 'Delay' and isinstance(value, dict) and 'value' in value:
                        if isinstance(value['value'], float) and value['value'] >= 4294967295:
                            value['value'] = 4294967295
                    elif isinstance(value, (dict, list)):
                        fix_delay_fields(value)
            elif isinstance(obj, list):
                for item in obj:
                    fix_delay_fields(item)
        
        fix_delay_fields(json_data)
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as temp_file:
            json.dump(json_data, temp_file, indent=2)
            temp_json_path = temp_file.name
        
        try:
            # Debug: Verify temp file was written correctly
            import json as json_module
            with open(temp_json_path, 'r') as verify_file:
                written_data = json_module.load(verify_file)
            # Disabled: print(f"DEBUG: Temp file contains {len(written_data)} fields")
            
            tool_path = self.tools_path / "nwn_gff"
            result = subprocess.run([
                str(tool_path), '-i', temp_json_path, '-o', str(output_path)
            ], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            
            if result.returncode != 0:
                raise Exception(f"Failed to convert to {output_path}: {result.stderr}")
            # Disabled: else: print(f"DEBUG: nwn_gff conversion successful")
                
        finally:
            # Clean up temp file for performance
            Path(temp_json_path).unlink(missing_ok=True)
    
    
    def _save_lore_file(self, lore_data: Dict[str, Any], file_path: Path, file_type: str, source: str):
        """Save clean Lore data to file with semantic grouping"""
        
        # print(f"DEBUG: _save_lore_file saving {len(lore_data)} fields")
        # print(f"DEBUG: Sample save fields: {list(lore_data.keys())[:5]}")
        
        with open(file_path, 'w') as f:
            # Write YAML frontmatter
            f.write('---\n')
            yaml.dump({
                'version': self.rules['version'],
                'type': file_type,
                'source': source
            }, f, default_flow_style=False, sort_keys=False, allow_unicode=True)
            f.write('---\n\n')
            
            # Apply semantic grouping if enabled and configured
            if self.rules.get('settings', {}).get('enable_semantic_grouping', True):
                grouped_content = self._apply_semantic_grouping(lore_data, file_type)
                # Clean quotes from @ references and lookup values
                grouped_content = _clean_yaml_quotes(grouped_content)
                f.write(grouped_content)
            else:
                # Write body content as clean YAML (original behavior)
                import io
                temp_stream = io.StringIO()
                yaml.dump(lore_data, temp_stream, default_flow_style=False, sort_keys=False, indent=2, allow_unicode=True)
                yaml_content = temp_stream.getvalue()
                yaml_content = _clean_yaml_quotes(yaml_content)
                f.write(yaml_content)
    
    def _apply_semantic_grouping(self, lore_data: Dict[str, Any], file_type: str) -> str:
        """Apply semantic grouping to organize fields under headers"""
        
        # Get semantic groups configuration for this type (resolved to handle $ref inheritance)
        type_config = self.rules.get('types', {}).get(file_type, {})
        resolved_config = self._resolve_rule_refs(type_config)
        semantic_groups = resolved_config.get('semantic_groups', {})
        
        if not semantic_groups:
            # No grouping configured, use standard YAML output
            import io
            stream = io.StringIO()
            yaml.dump(lore_data, stream, default_flow_style=False, sort_keys=False, indent=2, allow_unicode=True)
            return stream.getvalue()
        
        # Build output with semantic groups
        output_lines = []
        used_fields = set()
        
        # Sort groups by order
        sorted_groups = sorted(semantic_groups.items(), key=lambda x: x[1].get('order', 999))
        
        for group_name, group_config in sorted_groups:
            header = group_config.get('header', f'# {group_name.title()}')
            group_fields = group_config.get('fields', [])
            group_virtual_fields = group_config.get('virtual_fields', [])
            
            # Check if this group has any actual data
            has_data = False
            group_data = {}
            
            # Collect regular fields for this group
            for field_name in group_fields:
                if field_name in lore_data:
                    group_data[field_name] = lore_data[field_name]
                    used_fields.add(field_name)
                    has_data = True
            
            # Collect virtual fields for this group
            for virtual_field in group_virtual_fields:
                if virtual_field in lore_data:
                    group_data[virtual_field] = lore_data[virtual_field]
                    used_fields.add(virtual_field)
                    has_data = True
            
            # Only output this group if it has data
            if has_data:
                # Ensure header is a proper YAML comment
                if not header.startswith('#'):
                    header = f"# {header}"
                output_lines.append(f"\n{header}")
                
                # Convert group data to YAML and add it
                import io
                stream = io.StringIO()
                yaml.dump(group_data, stream, default_flow_style=False, sort_keys=False, indent=2, allow_unicode=True)
                group_yaml = stream.getvalue().strip()
                output_lines.append(group_yaml)
        
        # Add any remaining fields that weren't in groups
        remaining_fields = {k: v for k, v in lore_data.items() if k not in used_fields}
        if remaining_fields:
            output_lines.append("\n# 🔍 Other Properties")
            import io
            stream = io.StringIO()
            yaml.dump(remaining_fields, stream, default_flow_style=False, sort_keys=False, indent=2, allow_unicode=True)
            remaining_yaml = stream.getvalue().strip()
            output_lines.append(remaining_yaml)
        
        return '\n'.join(output_lines)
    
    def _parse_semantically_grouped_content(self, content: str) -> Dict[str, Any]:
        """Parse content that may have semantic grouping headers"""
        
        try:
            # Pre-process content to quote @ references for YAML parsing
            processed_content = _prepare_yaml_for_parsing(content)
            # Try parsing the processed content
            return yaml.safe_load(processed_content) or {}
        except yaml.YAMLError as e:
            print(f"Warning: Failed to parse semantically grouped YAML: {e}")
            print(f"Content preview: {content[:200]}...")
            
            # Fallback: Remove comment-only lines and try again
            lines = content.split('\n')
            yaml_lines = []
            
            for line in lines:
                stripped = line.strip()
                # Include all lines except pure comment lines (no YAML content)
                if not stripped or not stripped.startswith('#') or ':' in line:
                    yaml_lines.append(line)
            
            clean_yaml = '\n'.join(yaml_lines)
            
            try:
                # Also apply reference quoting to fallback content
                processed_fallback = _prepare_yaml_for_parsing(clean_yaml)
                return yaml.safe_load(processed_fallback) or {}
            except yaml.YAMLError as e2:
                print(f"Warning: Fallback parsing also failed: {e2}")
                return {}
    
    def _load_lore_file(self, lore_path: Path) -> tuple[Dict[str, Any], str]:
        """Load Lore file and extract type information"""
        
        # print(f"DEBUG: _load_lore_file loading from: {lore_path}")
        # print(f"DEBUG: File exists: {lore_path.exists()}")
        
        with open(lore_path, 'r') as f:
            content = f.read()
        
        if '---\n' in content:
            parts = content.split('---\n', 2)
            if len(parts) >= 3:
                # Parse frontmatter
                frontmatter = yaml.safe_load(parts[1]) or {}
                file_type = frontmatter.get('type', 'unknown')
                
                # Parse body - handle both regular YAML and semantically grouped content
                body_content = parts[2]
                body = self._parse_semantically_grouped_content(body_content)
                
                # Fix Delay field if it's been read as float
                if 'Delay' in body and isinstance(body['Delay'], float):
                    # Convert back to int, handling the max uint32 case
                    delay_val = int(body['Delay'])
                    if delay_val >= 4294967295:
                        body['Delay'] = 4294967295
                    else:
                        body['Delay'] = delay_val
                
                # DEBUG: _load_lore_file loaded {len(body)} fields")
                # DEBUG: Sample loaded fields: {list(body.keys())[:5]}")
                
                return body, file_type
        
        raise Exception(f"Invalid Lore file format: {lore_path}")

    def _resolve_rule_refs(self, rule_config: Dict[str, Any]) -> Dict[str, Any]:
        """Resolve $ref references to defaults and types with caching"""
        # Use rule_config as cache key (convert to string for hashing)
        cache_key = str(rule_config)
        if cache_key in self._resolved_rules_cache:
            return self._resolved_rules_cache[cache_key]
        
        result = rule_config
        if '$ref' in rule_config:
            ref_path = rule_config['$ref']
            if ref_path.startswith('defaults.'):
                default_key = ref_path[9:]  # Remove 'defaults.'
                if 'defaults' in self.rules and default_key in self.rules['defaults']:
                    # Merge default with any overrides
                    resolved = self.rules['defaults'][default_key].copy()
                    for key, value in rule_config.items():
                        if key != '$ref':
                            resolved[key] = value
                    result = resolved
            else:
                # Handle type references (e.g., $ref: creature)
                if 'types' in self.rules and ref_path in self.rules['types']:
                    base_type = self.rules['types'][ref_path].copy()
                    
                    # Start with the base type
                    resolved = base_type.copy()
                    
                    # Merge additional_fields into fields
                    if 'additional_fields' in rule_config:
                        if 'fields' not in resolved:
                            resolved['fields'] = {}
                        resolved['fields'].update(rule_config['additional_fields'])
                    
                    # Ensure virtual_fields are inherited from base type
                    if 'virtual_fields' in base_type and 'virtual_fields' not in rule_config:
                        resolved['virtual_fields'] = base_type['virtual_fields']
                    
                    # Ensure semantic groups are inherited
                    if 'semantic_groups' in base_type and 'semantic_groups' not in resolved:
                        resolved['semantic_groups'] = base_type['semantic_groups']
                    
                    # Merge any other overrides (except $ref and additional_fields)
                    for key, value in rule_config.items():
                        if key not in ['$ref', 'additional_fields']:
                            resolved[key] = value
                    
                    result = resolved
        
        # Cache the result
        self._resolved_rules_cache[cache_key] = result
        return result
    
    def _match_global_pattern(self, field_name: str, type_rules: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Match field name against global patterns for generalization with caching"""
        if not type_rules.get('use_global_patterns', False):
            return None
        
        # Check cache first
        cache_key = f"pattern:{field_name}"
        if cache_key in self._global_pattern_cache:
            return self._global_pattern_cache[cache_key]
        
        global_patterns = self.rules.get('global_patterns', {})
        result = None
        
        # Try exact match first
        if field_name in global_patterns:
            result = global_patterns[field_name]
        else:
            # Try regex patterns
            for pattern, rule in global_patterns.items():
                if '*' in pattern or '.' in pattern:
                    # Convert glob pattern to regex
                    regex_pattern = pattern.replace('*', '.*').replace('?', '.')
                    if re.fullmatch(regex_pattern, field_name):
                        result = rule
                        break
        
        # Cache the result (even if None)
        self._global_pattern_cache[cache_key] = result
        return result

    def _apply_field_rules(self, value: Any, field_type: str, field_config: Dict[str, Any], parent_field_name: str = None, file_type: str = None) -> Any:
        """Apply field-specific transformation rules"""
        
        # Get transformation rule from config first
        transform_rule = field_config.get('transform')
        transform_type = field_config.get('type')
        
        # Check for special list transforms before generic list processing
        if isinstance(value, list) and transform_rule:
            # If there's a specific transform for this list, use it
            if transform_rule in ['skills_list_lookup', 'positional_2da_lookup', 'semantic_vartable']:
                return self._apply_transform(value, field_config)
        
        # Process lists by applying transformations to nested fields
        if isinstance(value, list):
            # DEBUG _apply_field_rules: Processing list with {len(value)} items")
            return self._transform_list(value, field_config, parent_field_name, file_type)
        
        # Handle semantic transformations
        if transform_type == 'semantic_enum':
            enum_map = field_config.get('enum_map', {})
            fallback = field_config.get('fallback_value', value)
            try:
                int_value = int(value) if not isinstance(value, int) else value
                semantic_value = enum_map.get(int_value, fallback)
                # Add original value in angle brackets for lossless conversion
                if int_value in enum_map:
                    return f"{semantic_value} <{int_value}>"
                else:
                    return f"{fallback} <{int_value}>"
            except (ValueError, TypeError):
                return f"{fallback} <{value}>"
        elif transform_type == 'semantic_lookup':
            # Use the transform field to determine how to handle lookup
            return self._apply_transform(value, field_config)
        elif transform_type == 'semantic_tlk_lookup':
            # Use the transform field for TLK+2DA lookups
            return self._apply_transform(value, field_config)
        elif transform_type == 'semantic_locstring' or transform_type == 'localized_string':
            # Use the transform field for localized string transforms
            return self._apply_transform(value, field_config)
        
        if transform_rule == 'int_to_bool':
            if isinstance(value, int) and value in [0, 1]:
                return bool(value)
        
        elif transform_rule == 'reference':
            # Handle reference transformations
            if isinstance(value, str):
                if value:  # Non-empty string
                    target_type = field_config.get('target_type', 'object')
                    result = f"@{target_type}s:{value}"
                    return result
                else:  # Empty string - show as 'none'
                    return 'none'
        
        # Resource reference transforms are now handled by the lookup service
        
        elif transform_rule == 'extract_value':
            # Extract value from {type: x, value: y} structure
            if isinstance(value, dict) and 'value' in value:
                extracted = value['value']
                # If the extracted value is a struct, recursively transform its fields
                if isinstance(extracted, dict) and field_type == 'struct':
                    transformed_struct = {}
                    for k, v in extracted.items():
                        if k == '__struct_id':
                            # Keep struct_id as-is
                            transformed_struct[k] = v
                        elif isinstance(v, dict) and 'value' in v and 'type' in v:
                            # This is a GFF field, extract just the value
                            transformed_struct[k] = v['value']
                        else:
                            transformed_struct[k] = v
                    return transformed_struct
                return extracted
            return value
        
        # Check if there's a transform that should be applied
        if transform_rule and transform_rule not in ['int_to_bool']:  # Skip transforms already handled above
            return self._apply_transform(value, field_config, parent_field_name)
        
        return value
    
    def _transform_list(self, items: list, parent_field_config: Dict[str, Any] = None, parent_field_name: str = None, file_type: str = None) -> list:
        """Transform items in a list by applying field rules to nested structures"""
        transformed = []
        
        # Check if parent config wants to transform struct_id to a semantic field
        transform_struct_id_to = None
        item_fields = None
        if parent_field_config:
            transform_struct_id_to = parent_field_config.get('transform_struct_id_to')
            item_fields = parent_field_config.get('item_fields', {})
        
        # Check if this is a virtual field with a virtual_type (similar to reverse direction)
        virtual_type_name = None
        virtual_type_field_rules = {}
        if parent_field_name and file_type:
            type_config = self.rules.get('types', {}).get(file_type, {})
            resolved_config = self._resolve_rule_refs(type_config)
            virtual_fields = resolved_config.get('virtual_fields', {})
            if parent_field_name in virtual_fields:
                virtual_type_name = virtual_fields[parent_field_name].get('virtual_type')
                # Get the virtual type's field rules
                virtual_type_rules = self.rules.get('types', {}).get(virtual_type_name, {})
                virtual_type_rules = self._resolve_rule_refs(virtual_type_rules)
                virtual_type_field_rules = virtual_type_rules.get('fields', {})
                
                # Resolve each field rule individually to handle nested $ref
                resolved_field_rules = {}
                for field_name, field_rule in virtual_type_field_rules.items():
                    resolved_field_rules[field_name] = self._resolve_rule_refs(field_rule)
                virtual_type_field_rules = resolved_field_rules
        
        for item in items:
            if isinstance(item, dict):
                transformed_item = {}
                
                # If we need to transform struct_id, do it first
                if transform_struct_id_to and '__struct_id' in item:
                    struct_id_value = item['__struct_id']
                    # Add the struct_id as a semantic field
                    transformed_item[transform_struct_id_to] = struct_id_value
                
                for field_name, field_value in item.items():
                    # Check if we have specific item_fields configuration for this field
                    field_rule = None
                    # Check field rules in priority order:
                    # 1. Virtual type field rules (highest priority for virtual types)
                    # 2. Item fields (specific to collection items)
                    # 3. Parent field config (collection field definitions)
                    # 4. Global patterns (fallback)
                    if virtual_type_name and field_name in virtual_type_field_rules:
                        # Virtual type field rules have highest priority
                        field_rule = virtual_type_field_rules[field_name]
                    elif item_fields and field_name in item_fields:
                        field_rule = item_fields[field_name]
                    elif parent_field_config and 'fields' in parent_field_config and field_name in parent_field_config['fields']:
                        # Check parent collection field definitions (e.g., EntryList, ReplyList)
                        field_rule = parent_field_config['fields'][field_name]
                    else:
                        # Try to match global patterns (supports wildcards)
                        field_rule = self._match_global_pattern(field_name, {'use_global_patterns': True})
                    
                    # Transform field name with field rule for display_name support
                    transformed_field_name = self._transform_field_name_forward(field_name, field_rule)
                    
                    if field_rule:
                        field_config = self._resolve_rule_refs(field_rule)
                        
                        # Don't skip __struct_id - it gets transformed to "Struct Type"
                        
                        # Check if field should be omitted
                        if field_config.get('transform') == 'omit':
                            continue  # Skip this field
                        
                        
                        # Extract value from nested structure if needed
                        if isinstance(field_value, dict) and 'value' in field_value and 'type' in field_value:
                            raw_value = field_value['value']
                            gff_type = field_value['type']
                            # DEBUG: Applying field rules to {field_name} with type {gff_type}, value type: {type(raw_value)}")
                            
                            # For resref fields, just extract the value directly if no special transform
                            if gff_type == 'resref' and not field_config.get('transform'):
                                transformed_item[transformed_field_name] = raw_value
                            else:
                                transformed_value = self._apply_field_rules(raw_value, gff_type, field_config, field_name, file_type)
                                transformed_item[transformed_field_name] = transformed_value
                        else:
                            transformed_value = self._apply_field_rules(field_value, 'unknown', field_config, field_name, file_type)
                            transformed_item[transformed_field_name] = transformed_value
                    else:
                        # No transformation rule, but check for special cases
                        if field_name.startswith('__') and field_name != '__struct_id':
                            # Skip internal fields except __struct_id which gets transformed
                            continue
                        else:
                            # No transformation rule, but extract value from GFF structure if present
                            if isinstance(field_value, dict) and 'value' in field_value and 'type' in field_value:
                                # Extract the value from GFF structure
                                # DEBUG: No pattern for {field_name}, extracting value from GFF: {field_value['value']}")
                                transformed_item[transformed_field_name] = field_value['value']
                            else:
                                # Keep as-is
                                # DEBUG: No pattern for {field_name}, keeping as-is: {type(field_value)}")
                                transformed_item[transformed_field_name] = field_value
                
                transformed.append(transformed_item)
            else:
                # Not a dict, keep as-is
                transformed.append(item)
        
        return transformed
    
    def _apply_transform(self, value: Any, field_config: Dict[str, Any], parent_field_name: str = None) -> Any:
        """Apply specific named transforms"""
        transform_name = field_config.get('transform')
        
        if transform_name == 'base_item_tlk_lookup':
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                return service.base_item_tlk_lookup(int(value))
            except Exception:
                return f"Unknown Item <{value}>"
        elif transform_name == 'generic_tlk_lookup':
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                table = field_config.get('lookup_table')
                key_column = field_config.get('lookup_key')
                fallback = field_config.get('fallback_value', 'Item')
                return service.generic_tlk_lookup(int(value), table, key_column, fallback)
            except Exception:
                fallback = field_config.get('fallback_value', 'Item')
                table_clean = field_config.get('lookup_table', '').replace('.2da', '')
                return f"Unknown {fallback} <@2da:{table_clean}:{value}>"
        elif transform_name == 'simple_2da_lookup':
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                table = field_config.get('lookup_table')
                column = field_config.get('lookup_column', 'Label')
                return service.simple_2da_lookup(int(value), table, column)
            except Exception:
                fallback = field_config.get('fallback_value', 'Item')
                table_clean = field_config.get('lookup_table', '').replace('.2da', '')
                return f"Unknown {fallback} <@2da:{table_clean}:{value}>"
        elif transform_name == 'resource_reference':
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                # Pass the field name to the service for context
                return service.resource_reference(str(value), parent_field_name)
            except Exception:
                return value
        elif transform_name == 'semantic_vartable':
            # Transform VarTable to semantic format
            if isinstance(value, list):
                transformed_vars = []
                for var_item in value:
                    if isinstance(var_item, dict):
                        var_name = var_item.get('Name', {}).get('value', 'unnamed')
                        var_type = var_item.get('Type', {}).get('value', 1)
                        var_value = var_item.get('Value', {}).get('value', 0)
                        
                        # Map type numbers to semantic names
                        type_names = {
                            1: 'Int',
                            2: 'Float', 
                            3: 'String',
                            4: 'Object',
                            5: 'Location'
                        }
                        type_name = type_names.get(var_type, f'Unknown ({var_type})')
                        
                        # Create semantic representation based on type
                        semantic_var = {
                            'Name': var_name,
                            'Type': f'{type_name} <{var_type}>',  # Show semantic name with numeric for reconstruction
                            'Value': var_value  # Keep raw value, will be typed correctly on reverse
                        }
                        transformed_vars.append(semantic_var)
                return transformed_vars
            return value
        elif transform_name == 'localized_name_transform':
            # Transform complex LocalizedName structure to simple format
            if isinstance(value, dict):
                # Check if we have multiple language entries
                lang_keys = [k for k in value.keys() if k != 'id' and k.isdigit()]
                str_id = value.get('id')  # Don't default to '', use None
                
                # If we have multiple languages, preserve them all in a special format
                if len(lang_keys) > 1:
                    # Create a multi-language representation
                    parts = []
                    for lang in sorted(lang_keys, key=int):
                        text = value.get(lang, '')
                        if text:
                            parts.append(f"[{lang}]{text}")
                    if str_id is not None:
                        parts.append(f"<{str_id}>")
                    return "{MULTI:" + "|".join(parts) + "}"
                
                # Single language case (backwards compatible)
                text = value.get('0', '')
                if text and str_id:
                    return f"{text} <{str_id}>"
                elif '0' in value and not str_id:
                    # Handle empty string case properly
                    return text if text else "''"
                elif str_id:
                    return f"String <{str_id}>"
                else:
                    # Empty localized string - return empty string
                    return ''
            # For non-dict values, return as-is
            return value if not isinstance(value, dict) else ''
        elif transform_name == 'geometry_points':
            # Transform Geometry list to a nice readable format
            if isinstance(value, list):
                points = []
                for point in value:
                    if isinstance(point, dict):
                        x = point.get('PointX', {}).get('value', 0)
                        y = point.get('PointY', {}).get('value', 0)
                        z = point.get('PointZ', {}).get('value', 0)
                        # Format with reasonable precision
                        points.append(f"[{x:.3f}, {y:.3f}, {z:.3f}]")
                return points
            return value
        elif transform_name == 'simple_locstring_transform':
            # Transform locstring to simple text-only format, but preserve TLK IDs and multi-language for lossless conversion
            if isinstance(value, dict):
                # If dict is empty, preserve it for lossless conversion
                if not value:
                    return value
                
                # Check if we have multiple language entries
                lang_keys = [k for k in value.keys() if k != 'id' and k.isdigit()]
                tlk_id = value.get('id')
                
                # If we have multiple languages OR a single non-zero language, preserve them in a special format
                if len(lang_keys) > 1 or (len(lang_keys) == 1 and '0' not in lang_keys):
                    # Create a multi-language representation
                    parts = []
                    for lang in sorted(lang_keys, key=int):
                        text = value.get(lang, '')
                        if text:
                            parts.append(f"[{lang}]{text}")
                    if tlk_id is not None:
                        parts.append(f"<{tlk_id}>")
                    return "{MULTI:" + "|".join(parts) + "}"
                
                # Single language case with ID 0 (backwards compatible)
                text = value.get('0', '')
                
                # If there's text and ID, preserve both for lossless conversion
                if text and tlk_id is not None:
                    return f"{text} <{tlk_id}>"
                # If there's only text (no TLK ID) - including empty string
                elif '0' in value and tlk_id is None:
                    return text if text else "''"
                # If there's only a TLK ID with no text, do TLK lookup and show as "Translation <ID>"
                elif tlk_id is not None:
                    # For ID-only (no custom text), use special format to preserve round-trip
                    try:
                        from lookup_service import get_lookup_service
                        service = get_lookup_service()
                        translated_text = service.tlk.lookup_string(tlk_id)
                        if translated_text:
                            # Use [tlk:id] format to indicate ID-only reference
                            return f"{translated_text} [tlk:{tlk_id}]"
                        else:
                            return f"[tlk:{tlk_id}]"  # Fallback if lookup fails
                    except Exception:
                        return f"[tlk:{tlk_id}]"  # Fallback if lookup service unavailable
                # No text and no ID
                else:
                    return ''
            return str(value)
        elif transform_name == 'skills_list_lookup':
            # Transform positional skills list to named dictionary
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                return service.skills_list_lookup(value)
            except Exception:
                return value
        elif transform_name == 'positional_2da_lookup':
            # Generic positional list to named dictionary using 2DA
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                table = field_config.get('lookup_table')  # Required - no default
                column = field_config.get('lookup_column', 'Label')
                if table:
                    return service.positional_2da_lookup(value, table, column)
                return value
            except Exception:
                return value
        
        return value
    
    def _reverse_transform(self, lore_value: Any, field_config: Dict[str, Any]) -> Any:
        """Apply reverse transforms for specific named transforms"""
        transform_name = field_config.get('transform')
        
        if transform_name == 'base_item_tlk_lookup':
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                return service.reverse_base_item_tlk_lookup(lore_value)
            except Exception:
                return 0
        elif transform_name == 'generic_tlk_lookup':
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                return service.reverse_generic_tlk_lookup(lore_value)
            except Exception:
                return 0
        elif transform_name == 'simple_2da_lookup':
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                return service.reverse_simple_2da_lookup(lore_value)
            except Exception:
                return 0
        elif transform_name == 'resource_reference':
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                return service.reverse_resource_reference(str(lore_value))
            except Exception:
                return lore_value
        elif transform_name == 'localized_name_transform':
            # Reverse transform from simple format back to complex structure
            if isinstance(lore_value, str):
                # Handle multi-language format: "{MULTI:[0]text1|[4]text2|<id>}"
                if lore_value.startswith('{MULTI:') and lore_value.endswith('}'):
                    try:
                        content = lore_value[7:-1]  # Remove {MULTI: and }
                        parts = content.split('|')
                        result = {}
                        
                        for part in parts:
                            if part.startswith('<') and part.endswith('>'):
                                # TLK ID
                                result['id'] = int(part[1:-1])
                            elif part.startswith('[') and ']' in part:
                                # Language entry [lang]text
                                lang_end = part.index(']')
                                lang = part[1:lang_end]
                                text = part[lang_end + 1:]
                                result[lang] = text
                        
                        return result
                    except (ValueError, IndexError):
                        pass
                
                # Handle text with ID format: "Text <id>"
                if '<' in lore_value and '>' in lore_value:
                    try:
                        # Extract text and ID
                        text_part = lore_value.split(' <')[0]
                        id_part = lore_value.split('<')[1].split('>')[0]
                        return {'0': text_part, 'id': int(id_part)}
                    except (ValueError, TypeError, IndexError):
                        pass
                # Handle empty string special case
                if lore_value == "''":
                    return {'0': ''}
                # Simple string without ID
                return {'0': lore_value}
            elif lore_value == '' or lore_value is None:
                # Empty localized string
                return {'0': ''}
            # Fallback for unexpected types
            return {'0': str(lore_value) if lore_value else ''}
        elif transform_name == 'geometry_points':
            # Reverse transform from nice format back to GFF structure
            if isinstance(lore_value, list):
                points = []
                for point_str in lore_value:
                    if isinstance(point_str, str) and point_str.startswith('[') and point_str.endswith(']'):
                        # Parse "[x, y, z]" format
                        coords = point_str[1:-1].split(',')
                        if len(coords) == 3:
                            try:
                                x = float(coords[0].strip())
                                y = float(coords[1].strip())
                                z = float(coords[2].strip())
                                points.append({
                                    '__struct_id': 3,  # Geometry point struct ID
                                    'PointX': {'type': 'float', 'value': x},
                                    'PointY': {'type': 'float', 'value': y},
                                    'PointZ': {'type': 'float', 'value': z}
                                })
                            except ValueError:
                                pass
                return points
            return lore_value
        elif transform_name == 'simple_locstring_transform':
            # Reverse transform from simple text back to locstring structure
            # If the value is already a dict (empty dict case), return as-is
            if isinstance(lore_value, dict):
                return lore_value
            
            lore_str = str(lore_value)
            
            # Handle multi-language format: "{MULTI:[0]text1|[4]text2|<id>}"
            if lore_str.startswith('{MULTI:') and lore_str.endswith('}'):
                try:
                    content = lore_str[7:-1]  # Remove {MULTI: and }
                    parts = content.split('|')
                    result = {}
                    
                    for part in parts:
                        if part.startswith('<') and part.endswith('>'):
                            # TLK ID
                            result['id'] = int(part[1:-1])
                        elif part.startswith('[') and ']' in part:
                            # Language entry [lang]text
                            lang_end = part.index(']')
                            lang = part[1:lang_end]
                            text = part[lang_end + 1:]
                            result[lang] = text
                    
                    return result
                except (ValueError, IndexError):
                    pass
            
            # Handle TLK-only format: "Text [tlk:12396]" or "[tlk:12396]"
            if '[tlk:' in lore_str and lore_str.endswith(']'):
                try:
                    # Extract ID from [tlk:id] format
                    tlk_part = lore_str[lore_str.index('[tlk:'):]
                    tlk_id = int(tlk_part[5:-1])  # Extract ID from "[tlk:ID]"
                    # This is ID-only (no custom text)
                    return {'id': tlk_id}
                except (ValueError, IndexError):
                    pass
            
            # Handle text with custom ID format: "Text <12396>"
            if ' <' in lore_str and lore_str.endswith('>'):
                try:
                    text_part, id_part = lore_str.rsplit(' <', 1)
                    id_str = id_part[:-1]  # Remove the '>'
                    tlk_id = int(id_str)
                    
                    # Return both text and ID for lossless conversion
                    return {'0': text_part, 'id': tlk_id}
                except ValueError:
                    pass
            
            # Plain text without TLK ID
            # Handle empty string special case
            if lore_str == "''":
                return {'0': ''}
            return {'0': lore_str}
        elif transform_name == 'skills_list_lookup':
            # Reverse transform named skills dictionary back to positional list
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                return service.reverse_skills_list_lookup(lore_value)
            except Exception:
                return lore_value
        elif transform_name == 'semantic_vartable':
            # Reverse transform semantic VarTable back to GFF format
            if isinstance(lore_value, list):
                gff_vars = []
                for var_item in lore_value:
                    if isinstance(var_item, dict):
                        var_name = var_item.get('Name', 'unnamed')
                        var_type_field = var_item.get('Type', 1)
                        var_value = var_item.get('Value', 0)
                        
                        # Parse semantic type format "TypeName <number>" back to numeric
                        if isinstance(var_type_field, str) and '<' in var_type_field and '>' in var_type_field:
                            # Extract numeric value from "TypeName <number>" format
                            import re
                            match = re.search(r'<(\d+)>', var_type_field)
                            var_type = int(match.group(1)) if match else 1
                        else:
                            # Handle raw numeric or fallback
                            var_type = int(var_type_field) if isinstance(var_type_field, (int, str)) else 1
                        
                        # Build GFF structure with proper types based on Type field
                        gff_var = {
                            'Name': {'type': 'cexostring', 'value': var_name},
                            'Type': {'type': 'dword', 'value': var_type}
                        }
                        
                        
                        # Set Value field type based on Type value
                        if var_type == 1:  # Int
                            gff_var['Value'] = {'type': 'int', 'value': int(var_value) if not isinstance(var_value, int) else var_value}
                        elif var_type == 2:  # Float
                            gff_var['Value'] = {'type': 'float', 'value': float(var_value) if not isinstance(var_value, float) else var_value}
                        elif var_type == 3:  # String
                            gff_var['Value'] = {'type': 'cexostring', 'value': str(var_value)}
                        elif var_type == 4:  # Object/dword
                            gff_var['Value'] = {'type': 'dword', 'value': int(var_value) if not isinstance(var_value, int) else var_value}
                        elif var_type == 5:  # Location (struct)
                            gff_var['Value'] = {'type': 'struct', 'value': var_value}
                        else:
                            # Unknown type, default to int
                            gff_var['Value'] = {'type': 'int', 'value': var_value}
                        
                        gff_vars.append(gff_var)
                return gff_vars
            return lore_value
        elif transform_name == 'positional_2da_lookup':
            # Reverse generic named dictionary back to positional list
            try:
                from lookup_service import get_lookup_service
                service = get_lookup_service()
                table = field_config.get('lookup_table')
                field_name = field_config.get('field_name', 'Rank')
                field_type = field_config.get('field_type', 'byte')
                min_items = field_config.get('min_items', 0)
                if table:
                    result = service.reverse_positional_2da_lookup(lore_value, table, field_name, field_type)
                    # Ensure minimum items if specified
                    while len(result) < min_items:
                        result.append({
                            "__struct_id": 0,
                            field_name: {"type": field_type, "value": 0}
                        })
                    return result
                return lore_value
            except Exception:
                return lore_value
        
        return lore_value

    def _reverse_transform_list_items(self, lore_list: list, parent_field_config: Dict[str, Any] = None, parent_field_name: str = None, file_type: str = None) -> list:
        """Reverse transform list items back to proper GFF structure"""
        # if parent_field_name == 'VarTable':
        #     print(f"DEBUG: Processing VarTable list with {len(lore_list)} items")
        # print(f"DEBUG: _reverse_transform_list_items called with {len(lore_list)} items")
        if lore_list and isinstance(lore_list[0], dict):
            pass  # DEBUG: First item keys: {list(lore_list[0].keys())}")
        transformed = []
        
        # Check if this is a virtual field with a virtual_type
        virtual_type_name = None
        virtual_type_field_rules = {}
        if parent_field_name and file_type:
            type_config = self.rules.get('types', {}).get(file_type, {})
            resolved_config = self._resolve_rule_refs(type_config)
            virtual_fields = resolved_config.get('virtual_fields', {})
            if parent_field_name in virtual_fields:
                virtual_type_name = virtual_fields[parent_field_name].get('virtual_type')
                # DEBUG: Processing virtual field {parent_field_name} with virtual_type {virtual_type_name}")
                # Get the virtual type's field rules - MUST resolve $ref and additional_fields
                virtual_type_rules = self.rules.get('types', {}).get(virtual_type_name, {})
                # Resolve the virtual type configuration (handles $ref and additional_fields)
                virtual_type_rules = self._resolve_rule_refs(virtual_type_rules)
                virtual_type_field_rules = virtual_type_rules.get('fields', {})
        
        # Get struct_id info from parent field config if available
        struct_id = None
        struct_id_mapping = None
        if parent_field_config:
            struct_id = parent_field_config.get('struct_id')
            struct_id_mapping = parent_field_config.get('struct_id_mapping')
        
        for item_index, item in enumerate(lore_list):
            if isinstance(item, dict):
                transformed_item = {}
                for field_name, field_value in item.items():
                    # Reverse transform field name to technical name
                    # For nested fields, we need to look in the parent field's configuration
                    if parent_field_config and 'fields' in parent_field_config:
                        technical_field_name = self._reverse_field_name_from_config(field_name, parent_field_config)
                    elif virtual_type_field_rules:
                        # Try virtual type rules
                        technical_field_name = self._reverse_field_name_from_fields(field_name, virtual_type_field_rules)
                    else:
                        technical_field_name = self._transform_field_name_reverse(field_name, file_type)
                    
                    # Also check global field_name_mappings if not found
                    if technical_field_name == field_name and self.rules.get('settings', {}).get('field_name_transformations', False):
                        # Check reverse mapping in field_name_mappings
                        reverse_mappings = {v: k for k, v in self.rules.get('field_name_mappings', {}).items()}
                        if field_name in reverse_mappings:
                            technical_field_name = reverse_mappings[field_name]
                    
                    # Special handling for __struct_id - MUST remain plain integer
                    if technical_field_name == '__struct_id':
                        # CRITICAL: __struct_id must remain a plain integer, never wrapped in GFF structure
                        if isinstance(field_value, dict) and 'value' in field_value:
                            transformed_item['__struct_id'] = field_value['value']
                        else:
                            transformed_item['__struct_id'] = field_value
                        continue
                    
                    # Check field config in priority order:
                    # 1. Parent collection field definitions (for well-defined collections like SpecAbilityList)
                    # 2. Virtual type field rules  
                    # 3. Global patterns (lowest priority)
                    field_config = None
                    
                    # First check parent collection field definitions for collections with nested field definitions
                    if (parent_field_config and 'fields' in parent_field_config and technical_field_name in parent_field_config['fields']):
                        field_config = self._resolve_rule_refs(parent_field_config['fields'][technical_field_name])
                    # Then check virtual type field rules if available
                    elif virtual_type_name and technical_field_name in virtual_type_field_rules:
                        # Use virtual type's field rules
                        field_config = self._resolve_rule_refs(virtual_type_field_rules[technical_field_name])
                    else:
                        # Finally try to match global patterns for this field using technical name
                        # Use the virtual type's use_global_patterns setting if available
                        use_global = True
                        if 'virtual_type_rules' in locals() and virtual_type_rules:
                            use_global = virtual_type_rules.get('use_global_patterns', True)
                        pattern_rule = self._match_global_pattern(technical_field_name, {'use_global_patterns': use_global})
                        if pattern_rule:
                            field_config = self._resolve_rule_refs(pattern_rule)
                    
                    
                    if field_config:
                        # Skip omitted fields
                        if field_config.get('transform') == 'omit':
                            continue
                        
                        # Apply reverse transformation to get original value
                        field_type = field_config.get('field_type', 'int')
                        
                        # Debug problematic fields
                        # if technical_field_name in ['SpellCasterLevel', 'Delay']:
                        #     print(f"DEBUG: {technical_field_name} got field_config with field_type={field_type}, parent_field_name={parent_field_name}")
                        
                        # Special handling for localized strings
                        if field_type == 'cexolocstring' and field_config.get('transform') == 'simple_locstring_transform':
                            restored_value = self._reverse_transform(field_value, field_config)
                        # If this is a list field, recursively process its items
                        elif isinstance(field_value, list) and field_type == 'list':
                            # Check if this list has a special transform that handles its own structure
                            if field_config.get('transform') == 'semantic_vartable':
                                # VarTable transform returns properly formatted GFF items, don't process further
                                restored_value = self._reverse_transform(field_value, field_config)
                            else:
                                # DEBUG: Recursively processing list field {field_name}")
                                restored_value = self._reverse_transform_list_items(field_value, field_config, technical_field_name, virtual_type_name or file_type)
                        # Special handling for resref fields with 'none' value
                        elif field_type == 'resref' and field_value == 'none':
                            restored_value = ''  # Convert 'none' back to empty string for resref fields
                        else:
                            restored_value = self._apply_reverse_transform_single(field_value, field_config)
                        
                        # Restore proper GFF structure using technical field name
                        # Check if restored_value is already in GFF format to avoid double-wrapping
                        if isinstance(restored_value, dict) and 'type' in restored_value:
                            # Check for standard GFF format (type + value) or void format (type + value64)
                            if 'value' in restored_value or 'value64' in restored_value:
                                # Already in GFF format, don't double-wrap
                                transformed_item[technical_field_name] = restored_value
                            else:
                                # Has 'type' but no value field, needs wrapping
                                transformed_item[technical_field_name] = {'type': field_type, 'value': restored_value}
                        else:
                            # Needs wrapping - use field_type from config which respects the rules
                            transformed_item[technical_field_name] = {'type': field_type, 'value': restored_value}
                    else:
                        # No transformation rule found - check if we can find a field type rule
                        field_type_from_rule = None
                        virtual_type_rules = None
                        
                        # Try to find field type from rules for this specific field
                        if virtual_type_name and virtual_type_name in self.rules.get('data_types', {}):
                            virtual_type_rules = self.rules['data_types'][virtual_type_name]
                            if 'fields' in virtual_type_rules and technical_field_name in virtual_type_rules['fields']:
                                field_rule = self._resolve_rule_refs(virtual_type_rules['fields'][technical_field_name])
                                field_type_from_rule = field_rule.get('field_type')
                        
                        # Handle the field with proper type information
                        # If not found in virtual type, try main file type
                        if not field_type_from_rule and file_type in self.rules.get('data_types', {}):
                            file_type_rules = self.rules['data_types'][file_type]
                            if 'fields' in file_type_rules and technical_field_name in file_type_rules['fields']:
                                field_rule = self._resolve_rule_refs(file_type_rules['fields'][technical_field_name])
                                field_type_from_rule = field_rule.get('field_type')
                        
                        # If still not found, try global patterns
                        if not field_type_from_rule:
                            # Use the virtual type's use_global_patterns setting if available
                            use_global = True
                            if virtual_type_rules:
                                use_global = virtual_type_rules.get('use_global_patterns', True)
                            pattern_rule = self._match_global_pattern(technical_field_name, {'use_global_patterns': use_global})
                            if pattern_rule:
                                field_rule = self._resolve_rule_refs(pattern_rule)
                                field_type_from_rule = field_rule.get('field_type')
                        
                        # Now handle the field with proper type information
                        if technical_field_name == '__struct_id':
                            # CRITICAL: __struct_id must remain a plain integer, never wrapped in GFF structure
                            if isinstance(field_value, dict) and 'value' in field_value:
                                transformed_item['__struct_id'] = field_value['value']
                            else:
                                transformed_item['__struct_id'] = field_value
                        elif field_type_from_rule:
                            # Use the field type from rules
                            transformed_item[technical_field_name] = {'type': field_type_from_rule, 'value': field_value}
                        elif isinstance(field_value, bool):
                            # Booleans must be converted to int and stored as byte
                            transformed_item[technical_field_name] = {'type': 'byte', 'value': int(field_value)}
                        elif isinstance(field_value, int):
                            # Better heuristics for integer field types
                            if field_value < 256:
                                field_type = 'byte'
                            elif field_value < 65536:
                                field_type = 'word' if field_value >= 0 else 'short'
                            else:
                                field_type = 'dword' if field_value >= 0 else 'int'
                            transformed_item[technical_field_name] = {'type': field_type, 'value': field_value}
                        elif isinstance(field_value, float):
                            # Use the field type from rules if available, otherwise default to float
                            if field_type_from_rule:
                                if field_type_from_rule in ['dword', 'word', 'byte', 'int', 'short']:
                                    # Convert float to int for integer field types
                                    transformed_item[technical_field_name] = {'type': field_type_from_rule, 'value': int(field_value)}
                                else:
                                    transformed_item[technical_field_name] = {'type': field_type_from_rule, 'value': field_value}
                            elif technical_field_name == 'Delay' and field_value >= 4294967295:
                                # This is the max uint32 value, keep it as dword
                                transformed_item[technical_field_name] = {'type': 'dword', 'value': 4294967295}
                            else:
                                transformed_item[technical_field_name] = {'type': 'float', 'value': field_value}
                        elif isinstance(field_value, str):
                            # Use the field type from rules if available
                            if field_type_from_rule:
                                # Check if this is a semantic value with angle brackets for a numeric field
                                if field_type_from_rule in ['byte', 'word', 'dword', 'int', 'short'] and ' <' in field_value and field_value.endswith('>'):
                                    # This is a semantic enum/lookup value - extract the numeric part
                                    try:
                                        id_part = field_value[field_value.rfind(' <')+2:-1]
                                        numeric_value = int(id_part)
                                        transformed_item[technical_field_name] = {'type': field_type_from_rule, 'value': numeric_value}
                                    except Exception:
                                        # Fallback to string if parsing fails
                                        transformed_item[technical_field_name] = {'type': 'cexostring', 'value': field_value}
                                # Handle localized strings specially
                                elif field_type_from_rule == 'cexolocstring' and (' <' in field_value and field_value.endswith('>')):
                                    # Format: "Text <ID>"
                                    text_part = field_value[:field_value.rfind(' <')]
                                    id_part = field_value[field_value.rfind(' <')+2:-1]
                                    try:
                                        tlk_id = int(id_part)
                                        transformed_item[technical_field_name] = {'type': 'cexolocstring', 'value': {'0': text_part, 'id': tlk_id}}
                                    except Exception as e:
                                        transformed_item[technical_field_name] = {'type': field_type_from_rule, 'value': field_value}
                                elif field_type_from_rule == 'cexolocstring' and ('[tlk:' in field_value and field_value.endswith(']')):
                                    # Format: "Text [tlk:ID]"
                                    tlk_part = field_value[field_value.index('[tlk:'):]
                                    tlk_id = int(tlk_part[5:-1])
                                    transformed_item[technical_field_name] = {'type': 'cexolocstring', 'value': {'id': tlk_id}}
                                elif field_type_from_rule == 'cexolocstring':
                                    # Plain string for cexolocstring - wrap in proper format
                                    transformed_item[technical_field_name] = {'type': 'cexolocstring', 'value': {'0': field_value}}
                                else:
                                    # Use the specified field type
                                    transformed_item[technical_field_name] = {'type': field_type_from_rule, 'value': field_value}
                            elif ' <' in field_value and field_value.endswith('>'):
                                # Try to determine if this is a semantic value for a numeric field
                                # by checking if the angle bracket content is purely numeric
                                id_part = field_value[field_value.rfind(' <')+2:-1]
                                try:
                                    numeric_value = int(id_part)
                                    # If we can parse it as int, it's likely a semantic enum value
                                    # Use byte for small values, otherwise appropriate int type
                                    if 0 <= numeric_value <= 255:
                                        transformed_item[technical_field_name] = {'type': 'byte', 'value': numeric_value}
                                    elif 0 <= numeric_value <= 65535:
                                        transformed_item[technical_field_name] = {'type': 'word', 'value': numeric_value}
                                    else:
                                        transformed_item[technical_field_name] = {'type': 'dword', 'value': numeric_value}
                                except Exception:
                                    # Not a pure numeric value, treat as localized string
                                    text_part = field_value[:field_value.rfind(' <')]
                                    try:
                                        tlk_id = int(id_part)
                                        transformed_item[technical_field_name] = {'type': 'cexolocstring', 'value': {'0': text_part, 'id': tlk_id}}
                                    except Exception:
                                        transformed_item[technical_field_name] = {'type': 'cexostring', 'value': field_value}
                            elif '[tlk:' in field_value and field_value.endswith(']'):
                                # Format: "Text [tlk:ID]"
                                tlk_part = field_value[field_value.index('[tlk:'):]
                                tlk_id = int(tlk_part[5:-1])
                                transformed_item[technical_field_name] = {'type': 'cexolocstring', 'value': {'id': tlk_id}}
                            else:
                                if technical_field_name == 'Active':
                                    pass  # DEBUG: Active field falling back to cexostring (no config found!): value='{field_value}'")
                                transformed_item[technical_field_name] = {'type': 'cexostring', 'value': field_value}
                        elif isinstance(field_value, list):
                            # Wrap lists in proper GFF structure
                            transformed_item[technical_field_name] = {'type': 'list', 'value': field_value}
                        elif isinstance(field_value, dict) and not ('type' in field_value and 'value' in field_value):
                            # This is a struct that needs wrapping
                            transformed_item[technical_field_name] = {'type': 'struct', 'value': field_value}
                        else:
                            # Keep as-is for already properly structured fields
                            transformed_item[technical_field_name] = field_value
                
                # Add struct_id based on field configuration
                # CRITICAL: struct_id must be a plain integer, NOT wrapped in GFF field structure
                # Check if we should include __struct_id based on field configuration
                include_struct_id = parent_field_config.get('include_struct_id', True) if parent_field_config else True
                
                if include_struct_id:
                    if struct_id_mapping is not None:
                        # Use mapping based on item position - generic approach from rules
                        mapped_struct_id = struct_id_mapping.get(item_index, struct_id_mapping.get(str(item_index)))
                        if mapped_struct_id is not None:
                            transformed_item['__struct_id'] = mapped_struct_id
                    elif struct_id is not None:
                        # Use fixed struct_id for lists without mapping
                        if isinstance(struct_id, dict) and 'value' in struct_id:
                            # If somehow wrapped, extract the value
                            transformed_item['__struct_id'] = struct_id['value']
                        else:
                            transformed_item['__struct_id'] = struct_id
                
                
                transformed.append(transformed_item)
            else:
                # Not a dict, keep as-is
                transformed.append(item)
        
        return transformed

    def _apply_reverse_field_rules(self, lore_value: Any, field_config: Dict[str, Any], field_name: str = None, file_type: str = None) -> Any:
        """Apply reverse transformation rules"""
        
        # Check for special transforms first
        transform_rule = field_config.get('transform')
        field_type = field_config.get('field_type', 'string')
        
        # Handle extract_value transform (for structs)
        if transform_rule == 'extract_value' and field_type == 'struct':
            # This is a struct that was extracted, need to rebuild it
            if isinstance(lore_value, dict):
                # Rebuild the GFF structure for each field
                rebuilt_struct = {}
                for k, v in lore_value.items():
                    if k == '__struct_id':
                        rebuilt_struct[k] = v
                    else:
                        # Need to wrap each field back in GFF format
                        # Check if it's already in GFF format
                        if isinstance(v, dict) and 'type' in v and 'value' in v:
                            # Already in GFF format, don't double-wrap
                            rebuilt_struct[k] = v
                        # Try to determine the appropriate type
                        elif isinstance(v, bool):
                            rebuilt_struct[k] = {'type': 'byte', 'value': int(v)}
                        elif isinstance(v, int):
                            # Use appropriate int type based on value
                            if -2147483648 <= v <= 2147483647:
                                rebuilt_struct[k] = {'type': 'int', 'value': v}
                            else:
                                rebuilt_struct[k] = {'type': 'dword', 'value': v}
                        elif isinstance(v, float):
                            rebuilt_struct[k] = {'type': 'float', 'value': v}
                        elif isinstance(v, str):
                            rebuilt_struct[k] = {'type': 'cexostring', 'value': v}
                        elif isinstance(v, dict):
                            # Other dict structure, preserve as-is
                            rebuilt_struct[k] = v
                        elif isinstance(v, list):
                            # List - preserve as-is (might be a GFF list)
                            rebuilt_struct[k] = v
                        else:
                            # Unknown type, preserve as-is
                            rebuilt_struct[k] = v
                return rebuilt_struct
            return lore_value
        
        # Handle special transforms that change data structure
        if transform_rule in ['skills_list_lookup', 'positional_2da_lookup', 'semantic_vartable']:
            return self._reverse_transform(lore_value, field_config)
        
        # Handle lists by processing each item's fields
        if isinstance(lore_value, list):
            # Pass the original field_config to preserve 'fields' section for parent collection lookup
            return self._reverse_transform_list_items(lore_value, field_config, field_name, file_type)
        
        # For locstring transforms, always call _reverse_transform
        if transform_rule == 'simple_locstring_transform':
            return self._reverse_transform(lore_value, field_config)
        
        return self._apply_reverse_transform_single(lore_value, field_config)

    def _apply_reverse_transform_single(self, lore_value: Any, field_config: Dict[str, Any]) -> Any:
        """Apply reverse transformation for a single (non-list) value"""
        
        # Get transformation rule from config
        transform_rule = field_config.get('transform')
        transform_type = field_config.get('type')
        
        # Handle locstring transforms
        if transform_rule == 'simple_locstring_transform':
            return self._reverse_transform(lore_value, field_config)
        
        # Resource reference reverse transforms are now handled by the lookup service
        
        # Handle reverse semantic transformations
        if transform_type == 'semantic_enum':
            # Extract original value from angle brackets if present
            if isinstance(lore_value, str) and '<' in lore_value and '>' in lore_value:
                try:
                    value_part = lore_value.split('<')[1].split('>')[0]
                    return int(value_part)
                except (ValueError, TypeError, IndexError):
                    pass
            
            # Fallback: try to match enum values
            enum_map = field_config.get('enum_map', {})
            if isinstance(lore_value, (int, float)):
                return int(lore_value)
            for numeric_val, string_val in enum_map.items():
                if str(lore_value).lower() == str(string_val).lower():
                    return numeric_val
            try:
                return int(lore_value)
            except (ValueError, TypeError):
                return 0
        elif transform_type == 'semantic_lookup':
            # Check if value has angle brackets (semantic value with original)
            if isinstance(lore_value, str) and '<' in lore_value and '>' in lore_value:
                try:
                    # Extract numeric value from angle brackets
                    value_part = lore_value.split('<')[1].split('>')[0]
                    return int(value_part)
                except (ValueError, TypeError, IndexError):
                    pass
            return self._reverse_transform(lore_value, field_config)
        elif transform_type == 'semantic_tlk_lookup':
            return self._reverse_transform(lore_value, field_config)
        elif transform_type == 'semantic_locstring':
            return self._reverse_transform(lore_value, field_config)
        
        # Always handle boolean transformation, even without explicit transform rule
        # This catches cases where booleans are used in fields without specific rules
        if isinstance(lore_value, bool):
            return int(lore_value)
        
        if transform_rule == 'int_to_bool':
            if isinstance(lore_value, bool):
                return int(lore_value)
        
        elif transform_rule == 'reference':
            # Handle reference transformations
            if isinstance(lore_value, str):
                if lore_value.startswith('@'):
                    # Extract value from @type:value format
                    if ':' in lore_value:
                        return lore_value.split(':', 1)[1]
                    return lore_value[1:]  # Remove @ prefix
                elif lore_value == 'none':
                    # Convert 'none' back to empty string
                    return ''
                else:
                    # Plain string - preserve as-is
                    return lore_value
        
        return lore_value

    def _default_clean(self, value: Any, field_type: str) -> Any:
        """Default cleaning when no specific rules are found"""
        return value

    def _should_include(self, value: Any) -> bool:
        """Check if a value should be included in output - preserve ALL fields for byte-for-byte recreation"""
        # For lossless conversion, include everything except None
        return value is not None
    
    def _transform_field_name_forward(self, field_name: str, field_config: Dict[str, Any] = None) -> str:
        """Transform field name from technical to human-readable format"""
        settings = self.rules.get('settings', {})
        enabled = settings.get('field_name_transformations', False)
        if not enabled:
            # DEBUG: Field name transformations disabled. Settings: {settings}")
            return field_name
        
        # First check if field_config has display_name
        if field_config and 'display_name' in field_config:
            return field_config['display_name']
        
        # Fallback to global field_name_mappings
        field_mappings = self.rules.get('field_name_mappings', {})
        result = field_mappings.get(field_name, field_name)
        if field_name in field_mappings:
            pass  # DEBUG: Forward transform: {field_name} -> {result}")
        return result
    
    def _transform_field_name_reverse(self, field_name: str, file_type: str = None) -> str:
        """Transform field name from human-readable back to technical format"""
        if not self.rules.get('settings', {}).get('field_name_transformations', False):
            return field_name
        
        # First try to find display_name in field configurations for the file type
        if file_type and file_type in self.rules.get('types', {}):
            type_config = self.rules['types'][file_type]
            if 'fields' in type_config:
                for tech_name, field_config in type_config['fields'].items():
                    # Skip if field_config is not a dict (could be string or other type)
                    if not isinstance(field_config, dict):
                        continue
                    resolved_config = self._resolve_rule_refs(field_config)
                    # Ensure resolved_config is a dict before calling .get()
                    if isinstance(resolved_config, dict) and resolved_config.get('display_name') == field_name:
                        return tech_name
        
        # Fallback to global field_name_mappings
        field_mappings = self.rules.get('field_name_mappings', {})
        # Create reverse mapping
        reverse_mappings = {v: k for k, v in field_mappings.items()}
        return reverse_mappings.get(field_name, field_name)
    
    def _reverse_field_name_from_config(self, field_name: str, parent_config: Dict[str, Any]) -> str:
        """Reverse field name using parent field configuration"""
        if 'fields' in parent_config:
            for tech_name, field_config in parent_config['fields'].items():
                resolved_config = self._resolve_rule_refs(field_config)
                if resolved_config.get('display_name') == field_name:
                    return tech_name
        return field_name
        
    def _reverse_field_name_from_fields(self, field_name: str, field_rules: Dict[str, Any]) -> str:
        """Reverse field name using field rules dictionary"""
        for tech_name, field_config in field_rules.items():
            resolved_config = self._resolve_rule_refs(field_config)
            # Handle case where resolved_config might be a string or other non-dict
            if isinstance(resolved_config, dict) and resolved_config.get('display_name') == field_name:
                return tech_name
        return field_name
    
    def _validate_rules(self):
        """Validate transformation rules for consistency"""
        # Check field_name_mappings are bijective (one-to-one)
        field_mappings = self.rules.get('field_name_mappings', {})
        if field_mappings:
            values = list(field_mappings.values())
            if len(values) != len(set(values)):
                # Find duplicates
                seen = set()
                duplicates = set()
                for v in values:
                    if v in seen:
                        duplicates.add(v)
                    seen.add(v)
                print(f"WARNING: Non-bijective field mappings detected. Duplicates: {duplicates}")
    
    def _validate_lore_output(self, lore_data: Dict[str, Any], file_type: str) -> bool:
        """Validate lore output meets invariants"""
        issues = []
        
        # Check for unresolved locstring keys (numeric keys at top level)
        for key, value in lore_data.items():
            # Check for numeric string keys which indicate unresolved locstrings
            if key.isdigit():
                issues.append(f"Numeric key '{key}' found - possible unresolved locstring")
            
            # Check for raw locstring structures
            if isinstance(value, dict) and '0' in value and len(value) <= 2:
                if 'id' in value or (len(value) == 1 and isinstance(value.get('0'), str)):
                    issues.append(f"Field '{key}' appears to have unresolved locstring structure")
        
        # Check for fields ending in Res that aren't references
        for key, value in lore_data.items():
            if key.endswith('Res') and isinstance(value, str):
                if not value.startswith('@'):
                    # Scripts ending in *Res might be okay as plain resrefs
                    if not key.endswith('TemplateRes') and not key.endswith('EquippedRes'):
                        issues.append(f"Field '{key}' ends with 'Res' but isn't a reference: {value}")
        
        if issues:
            print(f"Validation issues in {file_type}:")
            for issue in issues:
                print(f"  - {issue}")
        
        return len(issues) == 0
    
    def _extract_virtual_types(self, lore_data: Dict[str, Any], file_type: str, output_dir: Path, base_name: str) -> Dict[str, Any]:
        """Extract nested collections into virtual type files based on rules"""
        if not self.rules.get('settings', {}).get('enable_virtual_types', False):
            return lore_data
        
        # Get extraction rules for this type (resolve to handle $ref inheritance)
        type_config = self.rules.get('types', {}).get(file_type, {})
        resolved_config = self._resolve_rule_refs(type_config)
        virtual_fields = resolved_config.get('virtual_fields', {})
        
        if not virtual_fields:
            return lore_data
        
        modified_data = lore_data.copy()
        
        for field_name, field_config in virtual_fields.items():
            # Check if field exists and is a list
            if field_name not in modified_data:
                continue
            
            field_value = modified_data[field_name]
            if not isinstance(field_value, list) or not field_value:
                continue
            
            # Extract to virtual type
            subdir = field_config.get('subdirectory', field_name.lower())
            vtype_name = field_config.get('virtual_type', 'virtual')
            
            # Create subdirectory (output_dir is already the file's directory)
            subdir_path = output_dir / subdir
            subdir_path.mkdir(parents=True, exist_ok=True)
            
            # Extract each item
            for index, item in enumerate(field_value):
                # Use zero-padded indices for proper lexicographical sorting
                filename = f"{field_config.get('file_prefix', 'item')}_{index:04d}.{vtype_name}.lore"
                file_path = subdir_path / filename
                
                # Save virtual type file
                self._save_virtual_type_file(item, file_path, vtype_name, field_name)
            
            # Replace list with subdirectory reference
            modified_data[field_name] = f"./{subdir}"
        
        return modified_data
    
    def _collect_virtual_types(self, lore_data: Dict[str, Any], file_type: str, lore_path: Path, virtual_type_dir: Path = None) -> Dict[str, Any]:
        """Collect virtual type files back into parent structure based on rules"""
        if not self.rules.get('settings', {}).get('enable_virtual_types', False):
            return lore_data
        
        # print(f"DEBUG: _collect_virtual_types called for {file_type}")
        # print(f"DEBUG: lore_path: {lore_path}")
        
        # Get collection rules for this type (resolve to handle $ref inheritance)
        type_config = self.rules.get('types', {}).get(file_type, {})
        resolved_config = self._resolve_rule_refs(type_config)
        virtual_fields = resolved_config.get('virtual_fields', {})
        
        if not virtual_fields:
            # DEBUG: No virtual fields configured for {file_type}")
            return lore_data
        
        # print(f"DEBUG: Virtual fields configured: {list(virtual_fields.keys())}")
        modified_data = lore_data.copy()
        
        # Use the parent directory (since lore_path is now the directory containing area.lore)
        if lore_path.is_file():
            vtype_dir = lore_path.parent
        else:
            vtype_dir = lore_path
        
        # print(f"DEBUG: Looking for virtual type files in: {vtype_dir}")
        if not vtype_dir.exists():
            # DEBUG: Directory does not exist: {vtype_dir}")
            return modified_data
        
        for field_name, field_config in virtual_fields.items():
            # DEBUG: Processing virtual field {field_name}")
            # Check if field is a subdirectory reference
            if field_name not in modified_data:
                continue
            
            subdir = field_config.get('subdirectory', field_name.lower())
            if modified_data[field_name] != f"./{subdir}":
                continue
            
            # Collect from subdirectory
            subdir_path = vtype_dir / subdir
            if not subdir_path.exists():
                continue
            
            vtype_name = field_config.get('virtual_type', 'virtual')
            collected_items = []
            
            # Read all virtual type files/directories in order (zero-padded names sort correctly)
            vtype_entries = sorted(subdir_path.glob(f"*.{vtype_name}*"))
            for ventry in vtype_entries:
                if ventry.is_dir():
                    # This is a nested virtual type directory
                    # Look for the main .lore file inside
                    main_file_pattern = f"*.{vtype_name}.lore"
                    main_files = list(ventry.glob(main_file_pattern))
                    if main_files:
                        # Load the main file from the directory
                        item_data = self._load_virtual_type_file(main_files[0])
                        if item_data is not None:
                            # Recursively collect nested virtual types
                            item_data = self._collect_virtual_types(item_data, vtype_name, main_files[0])
                            collected_items.append(item_data)
                elif ventry.suffix == '.lore':
                    # Regular virtual type file
                    item_data = self._load_virtual_type_file(ventry)
                    if item_data is not None:
                        # Virtual type files contain transformed data (semantic format).
                        # Just collect them as-is; they'll be reverse-transformed later
                        # when _reverse_transform_by_rules processes the whole document
                        collected_items.append(item_data)
            
            # Restore the list
            if collected_items:
                modified_data[field_name] = collected_items
        
        return modified_data
    
    def _save_virtual_type_file(self, item_data: Any, file_path: Path, vtype_name: str, source_field: str):
        """Save a virtual type file with transformation and semantic grouping"""
        # The item_data is already transformed (it came from the parent's transformed list)
        
        # Check if this virtual type itself has virtual_fields that need extraction
        # Get the resolved type configuration (handles $ref inheritance)
        type_config = self.rules.get('types', {}).get(vtype_name, {})
        resolved_config = self._resolve_rule_refs(type_config)
        virtual_fields = resolved_config.get('virtual_fields', {})
        
        if virtual_fields and self.rules.get('settings', {}).get('enable_virtual_types', False):
            # Create directory for this virtual type file (remove .lore extension)
            vtype_dir = file_path.parent / file_path.stem
            vtype_dir.mkdir(parents=True, exist_ok=True)
            
            # Extract virtual types recursively
            # Use the base name without type suffix
            base_name = file_path.stem.split('.')[0] if '.' in file_path.stem else file_path.stem
            modified_data = self._extract_virtual_types(item_data, vtype_name, vtype_dir, base_name)
            
            # Save the main virtual type file inside its directory
            # Use just the stem name without the type suffix for nested virtual types
            base_name = file_path.stem.split('.')[0] if '.' in file_path.stem else file_path.stem
            actual_file_path = vtype_dir / f"{base_name}.{vtype_name}.lore"
            self._save_lore_file(modified_data, actual_file_path, vtype_name, source_field)
        else:
            # No nested virtual types, save normally
            self._save_lore_file(item_data, file_path, vtype_name, source_field)
    
    def _load_virtual_type_file(self, file_path: Path) -> Optional[Dict[str, Any]]:
        """Load a virtual type file and return the data"""
        try:
            with open(file_path, 'r') as f:
                content = f.read()
            
            if '---\n' in content:
                parts = content.split('---\n', 2)
                if len(parts) >= 3:
                    # Parse body (the data is already in transformed format)
                    body = parts[2].strip()
                    if body:
                        return yaml.safe_load(body)
            
            return None
        except Exception as e:
            print(f"Warning: Failed to load virtual type file {file_path}: {e}")
            return None
    
    def _script_to_dict(self, source_path: Path) -> Dict[str, Any]:
        """Convert .nss script file to simple dict for Lore transformation"""
        
        script_name = source_path.stem
        
        try:
            with open(source_path, 'r', encoding='utf-8') as f:
                source_content = f.read()
            
            return {
                'resref': script_name,
                'source': source_content
            }
        except Exception as e:
            raise Exception(f"Failed to read NSS file {source_path}: {e}")
    
    def _dict_to_script(self, data: Dict[str, Any], output_path: Path):
        """Convert dict back to .nss script file"""
        
        source_data = data.get('source', '// Empty script\nvoid main() {\n}\n')
        
        # Handle case where source might be wrapped in a dict with 'value' field
        if isinstance(source_data, dict) and 'value' in source_data:
            source_content = source_data['value']
        else:
            source_content = str(source_data)
        
        try:
            with open(output_path, 'w', encoding='utf-8') as f:
                f.write(source_content)
        except Exception as e:
            raise Exception(f"Failed to write NSS file {output_path}: {e}")
    
    def batch_transform_to_lore(self, source_files: list[Path], output_dir: Path) -> list[Path]:
        """Transform multiple source files to Lore format in batch for improved performance"""
        
        if not source_files:
            return []
        
        # Group files by type to optimize subprocess calls
        files_by_type = {}
        for source_file in source_files:
            file_type = source_file.suffix.lower().lstrip('.')
            if file_type not in files_by_type:
                files_by_type[file_type] = []
            files_by_type[file_type].append(source_file)
        
        output_paths = []
        
        # Process each file individually to ensure companion file processing works
        for file_type, files in files_by_type.items():
            for source_file in files:
                try:
                    output_path = self.transform_to_lore(source_file, output_dir)
                    # Only append if we got a valid output (None means skipped .git file)
                    if output_path is not None:
                        output_paths.append(output_path)
                except Exception as e:
                    # Continue processing other files even if one fails
                    print(f"Warning: Failed to transform {source_file}: {e}")
                    continue
        
        return output_paths
    
    def batch_transform_from_lore(self, lore_files: list[Path], output_dir: Path) -> list[Path]:
        """Transform multiple Lore files back to source format in batch for improved performance"""
        
        if not lore_files:
            return []
        
        # Prepare data for batch conversion
        json_conversion_data = []
        output_paths = []
        
        for lore_file in lore_files:
            # Handle both directory and file inputs
            if lore_file.is_dir():
                # Look for the main file inside the directory
                possible_names = []
                for child in lore_file.iterdir():
                    if child.suffix == '.lore' and not child.stem.startswith('_'):
                        possible_names.append(child)
                
                if len(possible_names) == 1:
                    actual_lore_path = possible_names[0]
                elif len(possible_names) > 1:
                    # Multiple .lore files - look for resref.type.lore pattern
                    resref_name = lore_file.name
                    matching_files = [f for f in possible_names if f.stem.startswith(f"{resref_name}.")]
                    if len(matching_files) == 1:
                        actual_lore_path = matching_files[0]
                    else:
                        continue  # Skip problematic files
                else:
                    continue  # Skip if no main file found
                
                virtual_type_dir = lore_file
                base_name = lore_file.name
            else:
                actual_lore_path = lore_file
                virtual_type_dir = lore_file.parent
                
                # Extract resref from filename: resref.type.lore -> resref
                if '.' in lore_file.stem:
                    base_name = lore_file.stem.split('.')[0]
                else:
                    base_name = lore_file.stem
            
            # Load Lore file
            lore_data, file_type = self._load_lore_file(actual_lore_path)
            
            # Collect virtual types if enabled
            enable_virtual = self.rules.get('settings', {}).get('enable_virtual_types', False)
            if enable_virtual:
                lore_data = self._collect_virtual_types(lore_data, file_type, actual_lore_path, virtual_type_dir)
            
            # Apply reverse transformation rules
            json_data = self._reverse_transform_by_rules(lore_data, file_type)
            
            # Check if this type has a companion file that needs to be split out
            type_config = self.rules.get('types', {}).get(file_type, {})
            companion_extension = type_config.get('companion_file')
            
            if companion_extension:
                # Split data into main and companion files
                main_data, companion_data = self._split_to_companion(json_data, file_type)
                
                # Get output extension from rules
                extension = self._get_extension_from_rules(file_type)
                
                # Store both files for batch conversion
                main_path = output_dir / f"{base_name}.{extension}"
                companion_path = output_dir / f"{base_name}.{companion_extension}"
                
                output_paths.extend([main_path, companion_path])
                json_conversion_data.append((main_data, main_path))
                json_conversion_data.append((companion_data, companion_path))
            else:
                # Get output extension from rules
                extension = self._get_extension_from_rules(file_type)
                
                # Store for batch conversion
                output_path = output_dir / f"{base_name}.{extension}"
                output_paths.append(output_path)
                
                # Check if this is a script file (bypass JSON conversion)
                if extension == 'nss':
                    self._dict_to_script(json_data, output_path)
                else:
                    json_conversion_data.append((json_data, output_path))
        
        # Batch convert JSON to source format for non-script files
        if json_conversion_data:
            self._batch_json_to_source(json_conversion_data)
        
        return output_paths
    
    def _batch_source_to_json(self, source_files: list[Path]) -> list[Dict[str, Any]]:
        """Convert multiple source files to JSON in batch using subprocess pooling"""
        
        json_data_list = []
        
        # For now, process files individually but reuse temp files more efficiently
        # Future optimization: Use subprocess pooling or parallel processing
        for source_file in source_files:
            try:
                json_data = self._source_to_json(source_file)
                json_data_list.append(json_data)
            except Exception as e:
                # Skip problematic files but log the error
                print(f"Warning: Failed to convert {source_file}: {e}")
                json_data_list.append({})
        
        return json_data_list
    
    def _batch_json_to_source(self, conversion_data: list[tuple[Dict[str, Any], Path]]):
        """Convert multiple JSON data structures to source files in batch"""
        
        # For now, process files individually but with optimized temp file handling
        # Future optimization: Use subprocess pooling or parallel processing
        for json_data, output_path in conversion_data:
            try:
                self._json_to_source(json_data, output_path)
            except Exception as e:
                print(f"Warning: Failed to convert to {output_path}: {e}")
    
    def parallel_transform_to_lore(self, source_files: list[Path], output_dir: Path, max_workers: int = None) -> list[Path]:
        """Transform multiple source files to Lore format using parallel processing"""
        
        if not source_files:
            return []
        
        if max_workers is None:
            max_workers = min(len(source_files), mp.cpu_count())
        
        # For small numbers of files, use regular batch processing
        if len(source_files) < 4:
            return self.batch_transform_to_lore(source_files, output_dir)
        
        # Split files into chunks for parallel processing
        chunk_size = max(1, len(source_files) // max_workers)
        file_chunks = [source_files[i:i + chunk_size] for i in range(0, len(source_files), chunk_size)]
        
        all_output_paths = []
        
        # Use ThreadPoolExecutor for I/O bound operations (file reading/writing)
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # Submit each chunk for processing
            futures = []
            for chunk in file_chunks:
                future = executor.submit(self.batch_transform_to_lore, chunk, output_dir)
                futures.append(future)
            
            # Collect results
            for future in futures:
                try:
                    chunk_results = future.result()
                    all_output_paths.extend(chunk_results)
                except Exception as e:
                    print(f"Warning: Parallel processing chunk failed: {e}")
        
        return all_output_paths
    
    def parallel_transform_from_lore(self, lore_files: list[Path], output_dir: Path, max_workers: int = None) -> list[Path]:
        """Transform multiple Lore files back to source format using parallel processing"""
        
        if not lore_files:
            return []
        
        if max_workers is None:
            max_workers = min(len(lore_files), mp.cpu_count())
        
        # For small numbers of files, use regular batch processing
        if len(lore_files) < 4:
            return self.batch_transform_from_lore(lore_files, output_dir)
        
        # Split files into chunks for parallel processing
        chunk_size = max(1, len(lore_files) // max_workers)
        file_chunks = [lore_files[i:i + chunk_size] for i in range(0, len(lore_files), chunk_size)]
        
        all_output_paths = []
        
        # Use ThreadPoolExecutor for I/O bound operations
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # Submit each chunk for processing
            futures = []
            for chunk in file_chunks:
                future = executor.submit(self.batch_transform_from_lore, chunk, output_dir)
                futures.append(future)
            
            # Collect results
            for future in futures:
                try:
                    chunk_results = future.result()
                    all_output_paths.extend(chunk_results)
                except Exception as e:
                    print(f"Warning: Parallel processing chunk failed: {e}")
        
        return all_output_paths
    
    def parallel_batch_source_to_json(self, source_files: list[Path], max_workers: int = None) -> list[Dict[str, Any]]:
        """Convert multiple source files to JSON using parallel subprocess calls"""
        
        if not source_files:
            return []
        
        if max_workers is None:
            max_workers = min(len(source_files), mp.cpu_count())
        
        # For small numbers of files, use regular processing
        if len(source_files) < 4:
            return self._batch_source_to_json(source_files)
        
        json_data_list = [None] * len(source_files)  # Pre-allocate to maintain order
        
        # Use ThreadPoolExecutor for subprocess calls (I/O bound)
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            # Submit individual file conversions
            futures = {}
            for i, source_file in enumerate(source_files):
                future = executor.submit(self._source_to_json, source_file)
                futures[future] = i
            
            # Collect results in order
            for future in futures:
                try:
                    index = futures[future]
                    json_data = future.result()
                    json_data_list[index] = json_data
                except Exception as e:
                    index = futures[future]
                    print(f"Warning: Failed to convert {source_files[index]}: {e}")
                    json_data_list[index] = {}
        
        return json_data_list
    
    def __enter__(self):
        """Context manager entry - initialize subprocess pool"""
        if self._subprocess_pool is None:
            self._subprocess_pool = ProcessPoolExecutor(max_workers=self._subprocess_pool_size)
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        """Context manager exit - cleanup subprocess pool"""
        if self._subprocess_pool is not None:
            self._subprocess_pool.shutdown(wait=True)
            self._subprocess_pool = None
    
    def _pooled_source_to_json(self, source_file: Path) -> Dict[str, Any]:
        """Convert source file to JSON using pooled subprocess execution"""
        
        # Handle script files differently (.nss) - bypass JSON entirely
        if source_file.suffix.lower() == '.nss':
            return self._script_to_dict(source_file)
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as temp_file:
            temp_json_path = temp_file.name
        
        try:
            tool_path = self.tools_path / "nwn_gff"
            
            # If pool is available, use it; otherwise fall back to regular subprocess
            if self._subprocess_pool is not None:
                future = self._subprocess_pool.submit(
                    subprocess.run,
                    [str(tool_path), '-i', str(source_file), '-o', temp_json_path],
                    capture_output=True,
                    text=True
                )
                result = future.result()
            else:
                result = subprocess.run([
                    str(tool_path), '-i', str(source_file), '-o', temp_json_path
                ], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            
            if result.returncode != 0:
                raise Exception(f"Failed to convert {source_file}: {result.stderr}")
            
            with open(temp_json_path, 'r') as f:
                data = json.load(f)
            
            # Fix Delay fields that might be incorrect in the original
            def fix_delay_fields(obj):
                if isinstance(obj, dict):
                    for key, value in obj.items():
                        if key == 'Delay' and isinstance(value, dict) and 'value' in value:
                            if isinstance(value['value'], float) and value['value'] >= 4294967295:
                                # Fix the bad data from the original file
                                value['type'] = 'dword'
                                value['value'] = 4294967295
                        elif isinstance(value, (dict, list)):
                            fix_delay_fields(value)
                elif isinstance(obj, list):
                    for item in obj:
                        fix_delay_fields(item)
            
            fix_delay_fields(data)
            return data
                
        finally:
            Path(temp_json_path).unlink(missing_ok=True)
    
    def _pooled_json_to_source(self, json_data: Dict[str, Any], output_path: Path):
        """Convert JSON data to source file using pooled subprocess execution"""
        
        # Handle script files differently (.nss)
        if output_path.suffix.lower() == '.nss':
            return self._dict_to_script(json_data, output_path)
        
        # Fix Delay fields that might have become floats
        def fix_delay_fields(obj):
            if isinstance(obj, dict):
                for key, value in obj.items():
                    if key == 'Delay' and isinstance(value, dict) and 'value' in value:
                        if isinstance(value['value'], float) and value['value'] >= 4294967295:
                            value['value'] = 4294967295
                    elif isinstance(value, (dict, list)):
                        fix_delay_fields(value)
            elif isinstance(obj, list):
                for item in obj:
                    fix_delay_fields(item)
        
        fix_delay_fields(json_data)
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as temp_file:
            json.dump(json_data, temp_file, indent=2)
            temp_json_path = temp_file.name
        
        try:
            tool_path = self.tools_path / "nwn_gff"
            
            # If pool is available, use it; otherwise fall back to regular subprocess
            if self._subprocess_pool is not None:
                future = self._subprocess_pool.submit(
                    subprocess.run,
                    [str(tool_path), '-i', temp_json_path, '-o', str(output_path)],
                    capture_output=True,
                    text=True
                )
                result = future.result()
            else:
                result = subprocess.run([
                    str(tool_path), '-i', temp_json_path, '-o', str(output_path)
                ], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            
            if result.returncode != 0:
                raise Exception(f"Failed to convert to {output_path}: {result.stderr}")
                
        finally:
            # Clean up temp file for performance
            Path(temp_json_path).unlink(missing_ok=True)
    
    def pooled_batch_transform_to_lore(self, source_files: list[Path], output_dir: Path) -> list[Path]:
        """Transform multiple source files to Lore format using pooled subprocess execution"""
        
        if not source_files:
            return []
        
        output_paths = []
        
        # Use pooled conversion for better subprocess management
        for source_file in source_files:
            try:
                # Convert source to JSON using pooled subprocess
                json_data = self._pooled_source_to_json(source_file)
                
                # Determine file type from rules
                file_type = self._get_type_from_rules(source_file, json_data)
                
                # Apply transformation rules
                lore_data = self._transform_by_rules(json_data, file_type)
                
                # Handle virtual types and output path
                type_config = self.rules.get('types', {}).get(file_type, {})
                has_virtual_fields = bool(type_config.get('virtual_fields'))
                
                if self.rules.get('settings', {}).get('enable_virtual_types', False) and has_virtual_fields:
                    # Create directory named after the resref
                    file_dir = output_dir / source_file.stem
                    file_dir.mkdir(parents=True, exist_ok=True)
                    
                    # Extract virtual types to subdirectories
                    lore_data = self._extract_virtual_types(lore_data, file_type, file_dir, source_file.stem)
                    
                    # Save main file inside the directory as resref.type.lore
                    output_path = file_dir / f"{source_file.stem}.{file_type}.lore"
                else:
                    # Save as regular single file
                    output_path = output_dir / f"{source_file.stem}.{file_type}.lore"
                
                # Validate output
                self._validate_lore_output(lore_data, file_type)
                
                # Save as Lore file
                self._save_lore_file(lore_data, output_path, file_type, source_file.name)
                
                output_paths.append(output_path)
                
            except Exception as e:
                print(f"Warning: Failed to transform {source_file}: {e}")
        
        return output_paths
    
    def pooled_batch_transform_from_lore(self, lore_files: list[Path], output_dir: Path) -> list[Path]:
        """Transform multiple Lore files back to source format using pooled subprocess execution"""
        
        if not lore_files:
            return []
        
        output_paths = []
        
        for lore_file in lore_files:
            try:
                # Handle both directory and file inputs
                if lore_file.is_dir():
                    # Look for the main file inside the directory
                    possible_names = []
                    for child in lore_file.iterdir():
                        if child.suffix == '.lore' and not child.stem.startswith('_'):
                            possible_names.append(child)
                    
                    if len(possible_names) == 1:
                        actual_lore_path = possible_names[0]
                    elif len(possible_names) > 1:
                        # Multiple .lore files - look for resref.type.lore pattern
                        resref_name = lore_file.name
                        matching_files = [f for f in possible_names if f.stem.startswith(f"{resref_name}.")]
                        if len(matching_files) == 1:
                            actual_lore_path = matching_files[0]
                        else:
                            continue  # Skip problematic files
                    else:
                        continue  # Skip if no main file found
                    
                    virtual_type_dir = lore_file
                    base_name = lore_file.name
                else:
                    actual_lore_path = lore_file
                    virtual_type_dir = lore_file.parent
                    
                    # Extract resref from filename: resref.type.lore -> resref
                    if '.' in lore_file.stem:
                        base_name = lore_file.stem.split('.')[0]
                    else:
                        base_name = lore_file.stem
                
                # Load Lore file
                lore_data, file_type = self._load_lore_file(actual_lore_path)
                
                # Collect virtual types if enabled
                enable_virtual = self.rules.get('settings', {}).get('enable_virtual_types', False)
                if enable_virtual:
                    lore_data = self._collect_virtual_types(lore_data, file_type, actual_lore_path, virtual_type_dir)
                
                # Apply reverse transformation rules
                json_data = self._reverse_transform_by_rules(lore_data, file_type)
                
                # Get output extension from rules
                extension = self._get_extension_from_rules(file_type)
                
                # Convert JSON back to source format using pooled subprocess
                output_path = output_dir / f"{base_name}.{extension}"
                self._pooled_json_to_source(json_data, output_path)
                
                output_paths.append(output_path)
                
            except Exception as e:
                print(f"Warning: Failed to transform {lore_file}: {e}")
        
        return output_paths
    
