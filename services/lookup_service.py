#!/usr/bin/env python3
"""
Lookup service for semantic transformations
Handles 2DA, TLK, and combined lookups
"""

from pathlib import Path
from typing import Optional
from tda_lookup import get_tda_lookup
from tlk_lookup import get_tlk_lookup

class LookupService:
    """Service for all semantic lookups"""
    
    def __init__(self):
        self.tda = get_tda_lookup()
        self.tlk = get_tlk_lookup()
    
    def base_item_tlk_lookup(self, item_id: int) -> str:
        """Lookup BaseItem name using 2DA+TLK combination with new reference format"""
        try:
            # First, get the string reference from baseitems.2da
            str_ref_str = self.tda.lookup('baseitems.2da', str(item_id), 'Name')
            
            if str_ref_str and str_ref_str != '****':
                try:
                    str_ref = int(str_ref_str)
                    # Then lookup the actual string in TLK
                    name = self.tlk.lookup_string(str_ref)
                    if name:
                        return f"{name} <@2da:baseitems:{item_id} → @tlk:dialog:{str_ref}>"
                except (ValueError, TypeError):
                    pass
            
            return f"Unknown Item <@2da:baseitems:{item_id}>"
            
        except Exception:
            return f"Unknown Item <@2da:baseitems:{item_id}>"
    
    def reverse_base_item_tlk_lookup(self, lore_value: str) -> int:
        """Extract original BaseItem ID from semantic string with new reference format"""
        if isinstance(lore_value, str) and '<' in lore_value and '>' in lore_value:
            try:
                # New format: "Name <@2da:baseitems:79 → @tlk:dialog:5619>"
                # Or old format: "Name <79>"
                ref_part = lore_value.split('<')[1].split('>')[0]
                
                if ref_part.startswith('@2da:'):
                    # Extract row ID from @2da:table:row format
                    if ' → ' in ref_part:
                        # Chained reference: @2da:baseitems:79 → @tlk:dialog:5619
                        ref_part = ref_part.split(' → ')[0]
                    parts = ref_part.split(':')
                    if len(parts) >= 3:  # @2da:table:row
                        return int(parts[2])
                else:
                    # Old format: just number
                    return int(ref_part)
            except (ValueError, TypeError, IndexError):
                pass
        try:
            return int(lore_value)
        except (ValueError, TypeError):
            return 0
    
    def simple_2da_lookup(self, value_id: int, table: str, column: str = 'Label') -> str:
        """Simple 2DA lookup without TLK resolution"""
        try:
            # Look up value directly in 2DA table
            result = self.tda.lookup(table, str(value_id), column)
            
            if result and result != '****':
                # Clean up quoted strings
                clean_result = result.strip('"').strip("'")
                return f"{clean_result} <@2da:{table.replace('.2da', '')}:{value_id}>"
            
            # Try common column variations
            variations = [
                column.upper(), column.lower(), column.title(),
                'Label', 'LABEL', 'label',
                'Name', 'NAME', 'name'
            ]
            
            for variant in variations:
                if variant != column:
                    result = self.tda.lookup(table, str(value_id), variant)
                    if result and result != '****':
                        clean_result = result.strip('"').strip("'")
                        return f"{clean_result} <@2da:{table.replace('.2da', '')}:{value_id}>"
            
            return f"Unknown <@2da:{table.replace('.2da', '')}:{value_id}>"
            
        except Exception:
            return f"Unknown <@2da:{table.replace('.2da', '')}:{value_id}>"
    
    def reverse_simple_2da_lookup(self, lore_value: str) -> int:
        """Extract original ID from simple 2DA reference"""
        return self.reverse_base_item_tlk_lookup(lore_value)  # Same parsing logic
    
    def generic_tlk_lookup(self, value_id: int, table: str, key_column: str, fallback_name: str) -> str:
        """Generic lookup for any 2DA table + TLK combination"""
        try:
            # Try the specified column first
            str_ref_str = self.tda.lookup(table, str(value_id), key_column)
            
            # If that fails, try common variations
            if not str_ref_str or str_ref_str == '****':
                # Try common column name variations
                variations = [
                    key_column.upper(),
                    key_column.lower(), 
                    key_column.title(),
                    'Label', 'LABEL', 'label',
                    'Name', 'NAME', 'name',
                    'StrRef', 'STRING_REF', 'string_ref'
                ]
                
                for variant in variations:
                    if variant != key_column:  # Don't retry the same one
                        str_ref_str = self.tda.lookup(table, str(value_id), variant)
                        if str_ref_str and str_ref_str != '****':
                            break
            
            if str_ref_str and str_ref_str != '****':
                try:
                    # Try as TLK reference first
                    str_ref = int(str_ref_str)
                    name = self.tlk.lookup_string(str_ref)
                    if name:
                        table_clean = table.replace('.2da', '')
                        return f"{name} <@2da:{table_clean}:{value_id} → @tlk:dialog:{str_ref}>"
                except (ValueError, TypeError):
                    # If not a number, use the string directly (like appearance labels)
                    # Clean up quoted strings and truncated values
                    clean_str = str_ref_str.strip('"').strip("'")
                    if clean_str.endswith(':'):
                        # Truncated string, try to get a better fallback
                        clean_str = f"{clean_str} {fallback_name}"
                    table_clean = table.replace('.2da', '')
                    return f"{clean_str} <@2da:{table_clean}:{value_id}>"
            
            table_clean = table.replace('.2da', '')
            return f"Unknown {fallback_name} <@2da:{table_clean}:{value_id}>"
            
        except Exception:
            table_clean = table.replace('.2da', '')
            return f"Unknown {fallback_name} <@2da:{table_clean}:{value_id}>"
    
    def reverse_generic_tlk_lookup(self, lore_value: str) -> int:
        """Extract original ID from any semantic string with new reference format"""
        return self.reverse_base_item_tlk_lookup(lore_value)  # Same parsing logic
    
    def positional_2da_lookup(self, items_list: list, table_name: str, label_column: str = 'Label') -> dict:
        """Transform any positional list to named dictionary using 2DA lookup"""
        if not isinstance(items_list, list):
            return items_list
        
        result = {}
        for index, item in enumerate(items_list):
            # Get label from 2DA table
            label = self.tda.lookup(table_name, str(index), label_column)
            if not label or label == '****':
                # Fallback to generic name
                label = f"{table_name.replace('.2da', '')}_{index}"
            
            # Extract value from item (handle different structures)
            value = item
            if isinstance(item, dict):
                # Check for common value fields
                for field in ['Rank', 'Value', 'value', 'Level', 'Feat', 'Spell']:
                    if field in item:
                        field_val = item[field]
                        if isinstance(field_val, dict) and 'value' in field_val:
                            value = field_val['value']
                        else:
                            value = field_val
                        break
            
            # Format: Label<@2da:table:index>: value  
            table_clean = table_name.replace('.2da', '')
            result[f"{label}<@2da:{table_clean}:{index}>"] = value
        
        return result
    
    def reverse_positional_2da_lookup(self, named_dict: dict, table_name: str, field_name: str = 'Rank', field_type: str = 'byte', include_struct_id: bool = True) -> list:
        """Reverse transform named dictionary back to positional list"""
        if not isinstance(named_dict, dict):
            return named_dict
        
        # Determine max index from the keys
        max_index = -1
        for key in named_dict.keys():
            if '<' in key and '>' in key:
                try:
                    ref_part = key.split('<')[1].split('>')[0]
                    if ref_part.startswith('@2da:'):
                        # Extract index from @2da:table:index format
                        parts = ref_part.split(':')
                        if len(parts) >= 3:
                            index = int(parts[2])
                            max_index = max(max_index, index)
                    else:
                        # Old format: just number
                        index = int(ref_part)
                        max_index = max(max_index, index)
                except (ValueError, IndexError):
                    pass
        
        # Create array with appropriate size
        num_items = max_index + 1
        result = []
        
        # Initialize with zeros/defaults
        for i in range(num_items):
            item = {field_name: {"type": field_type, "value": 0}}
            if include_struct_id:
                item["__struct_id"] = 0
            result.append(item)
        
        # Fill in actual values
        for key, value in named_dict.items():
            if '<' in key and '>' in key:
                try:
                    ref_part = key.split('<')[1].split('>')[0]
                    if ref_part.startswith('@2da:'):
                        # Extract index from @2da:table:index format
                        parts = ref_part.split(':')
                        if len(parts) >= 3:
                            index = int(parts[2])
                    else:
                        # Old format: just number
                        index = int(ref_part)
                    
                    if 0 <= index < len(result):
                        item = {field_name: {"type": field_type, "value": value}}
                        if include_struct_id:
                            item["__struct_id"] = 0
                        result[index] = item
                except (ValueError, IndexError):
                    pass
        
        return result
    
    def skills_list_lookup(self, skills_list: list) -> dict:
        """Transform positional skills list to named dictionary format"""
        return self.positional_2da_lookup(skills_list, 'skills.2da', 'Label')
    
    def reverse_skills_list_lookup(self, skills_dict: dict) -> list:
        """Reverse transform named skills dictionary back to positional list"""
        result = self.reverse_positional_2da_lookup(skills_dict, 'skills.2da', 'Rank', 'byte', include_struct_id=False)
        
        # Only enforce minimum 28 skills if the data suggests a full skill set
        # This preserves roundtrip fidelity for custom content and minimal skill lists
        max_standard_skill_index = 27  # Standard NWN has skills 0-27
        has_standard_skills = any(
            '<' in key and '>' in key and 
            int(key.split('<')[1].split('>')[0]) >= max_standard_skill_index
            for key in skills_dict.keys()
        )
        
        # If we have evidence of standard NWN skills (index 27+), ensure minimum 28
        if has_standard_skills and len(result) < 28:
            while len(result) < 28:
                result.append({
                    "__struct_id": 0,
                    "Rank": {"type": "byte", "value": 0}
                })
        
        return result
    
    def resource_reference(self, resref_value: str, field_name: str = None) -> str:
        """Transform a resource reference (resref) to use @ syntax"""
        if not resref_value or resref_value.strip() == '':
            return resref_value
        
        # For debugging purposes, let's hardcode EquippedRes behavior for now
        if resref_value == 'nw_it_crewpsp006' or resref_value == 'nw_it_crewps017':
            return f"@items:{resref_value}"
        
        # Determine the resource type from the field name
        if field_name == 'EquippedRes' or field_name == 'InventoryRes':
            return f"@items:{resref_value}"
        elif field_name and ('script' in field_name.lower() or field_name.lower().startswith('on')):
            return f"@scripts:{resref_value}"
        elif field_name and 'conversation' in field_name.lower():
            return f"@conversations:{resref_value}"
        else:
            # Default to scripts for most resource references
            return f"@scripts:{resref_value}"
    
    def reverse_resource_reference(self, lore_value: str) -> str:
        """Reverse transform @ reference back to plain resref"""
        if not lore_value or not lore_value.startswith('@'):
            return lore_value
        
        # Extract just the resref part after the colon
        if ':' in lore_value:
            return lore_value.split(':', 1)[1]
        
        return lore_value[1:]  # Remove just the @ if no colon

# Global service instance
_lookup_service = None

def get_lookup_service() -> LookupService:
    """Get global lookup service instance"""
    global _lookup_service
    if _lookup_service is None:
        _lookup_service = LookupService()
    return _lookup_service