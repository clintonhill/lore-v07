#!/usr/bin/env python3
"""
2DA file lookup utilities for semantic transformations
"""

import csv
from pathlib import Path
from typing import Dict, Any, Optional

class TDALookup:
    """Handles 2DA file lookups for semantic transformations"""
    
    def __init__(self, tda_path: Path):
        self.tda_path = tda_path
        self._cache = {}
    
    def _load_2da_file(self, filename: str) -> Dict[str, Dict[str, str]]:
        """Load a 2DA file and return as dict"""
        if filename in self._cache:
            return self._cache[filename]
        
        file_path = self.tda_path / filename
        if not file_path.exists():
            print(f"Warning: 2DA file not found: {file_path}")
            return {}
        
        try:
            # 2DA files have a specific format:
            # Version line, then header, then data
            data = {}
            with open(file_path, 'r', encoding='utf-8') as f:
                lines = f.readlines()
            
            if len(lines) < 3:
                return {}
            
            # Skip version line (first line)
            # Second line is blank
            # Third line is column headers  
            headers = lines[2].split()
            
            # Process data lines starting from line 4
            for line_num, line in enumerate(lines[3:], start=0):
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                
                # 2DA files can use tabs or spaces as separators
                parts = line.split()
                if len(parts) < 2:
                    continue
                
                # First column is row ID
                row_id = parts[0]
                
                # Build row dict - headers start from second column
                row_data = {'__row_id': row_id}
                for i, header in enumerate(headers):
                    data_index = i + 1  # Headers map to columns starting from index 1
                    if data_index < len(parts):
                        value = parts[data_index].strip()
                        # Handle special 2DA values
                        if value == '****':
                            value = None
                        row_data[header] = value
                
                data[row_id] = row_data
            
            self._cache[filename] = data
            return data
            
        except Exception as e:
            print(f"Error loading 2DA file {filename}: {e}")
            return {}
    
    def lookup(self, filename: str, row_id: str, column: str) -> Optional[str]:
        """Look up a value in a 2DA file"""
        try:
            row_id_str = str(row_id)
            data = self._load_2da_file(filename)
            
            if row_id_str in data:
                return data[row_id_str].get(column)
            
            return None
            
        except Exception as e:
            print(f"Error in 2DA lookup {filename}[{row_id}][{column}]: {e}")
            return None
    
    def get_name_from_baseitems(self, item_id: int) -> Optional[str]:
        """Get item name from baseitems.2da"""
        result = self.lookup('baseitems.2da', str(item_id), 'Name')
        if result and result != '****':
            return result
        return None
    
    def get_appearance_label(self, appearance_id: int) -> Optional[str]:
        """Get appearance label from appearance.2da"""
        result = self.lookup('appearance.2da', str(appearance_id), 'LABEL')
        if result and result != '****':
            return result
        return None

# Global lookup instance
_tda_lookup = None

def get_tda_lookup() -> TDALookup:
    """Get global 2DA lookup instance"""
    global _tda_lookup
    if _tda_lookup is None:
        _tda_lookup = TDALookup(Path(__file__).parent.parent.parent.parent / 'data' / '2da')
    return _tda_lookup