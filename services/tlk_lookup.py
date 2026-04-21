#!/usr/bin/env python3
"""
TLK file lookup utilities for semantic transformations
"""

import json
import subprocess
from pathlib import Path
from typing import Dict, Any, Optional

class TLKLookup:
    """Handles TLK file lookups for string resolution"""
    
    def __init__(self, tlk_path: Path, tools_path: Path):
        self.tlk_path = tlk_path
        self.tools_path = tools_path
        self._cache = {}
    
    def _load_tlk_file(self, tlk_filename: str) -> Dict[str, str]:
        """Load a TLK file and return as dict"""
        if tlk_filename in self._cache:
            return self._cache[tlk_filename]
        
        tlk_file_path = self.tlk_path / tlk_filename
        if not tlk_file_path.exists():
            print(f"Warning: TLK file not found: {tlk_file_path}")
            return {}
        
        try:
            # Use nwn_tlk tool to convert TLK to JSON
            tool_path = self.tools_path / "nwn_tlk"
            result = subprocess.run([
                str(tool_path), '-i', str(tlk_file_path), '-k', 'json'
            ], capture_output=True, text=True)
            
            if result.returncode != 0:
                print(f"Error converting TLK file {tlk_filename}: {result.stderr}")
                return {}
            
            # Parse JSON output
            tlk_data = json.loads(result.stdout)
            
            # Build lookup dict
            string_dict = {}
            for entry in tlk_data.get('entries', []):
                str_ref = str(entry.get('id', ''))
                text = entry.get('text', '')
                string_dict[str_ref] = text
            
            self._cache[tlk_filename] = string_dict
            return string_dict
            
        except Exception as e:
            print(f"Error loading TLK file {tlk_filename}: {e}")
            return {}
    
    def lookup_string(self, str_ref: int) -> Optional[str]:
        """Look up a string reference in dialog.tlk"""
        try:
            str_ref_str = str(str_ref)
            string_dict = self._load_tlk_file('dialog.tlk')
            
            return string_dict.get(str_ref_str)
            
        except Exception as e:
            print(f"Error in TLK lookup dialog.tlk[{str_ref}]: {e}")
            return None

# Global lookup instance
_tlk_lookup = None

def get_tlk_lookup() -> TLKLookup:
    """Get global TLK lookup instance"""
    global _tlk_lookup
    if _tlk_lookup is None:
        _tlk_lookup = TLKLookup(
            Path(__file__).parent.parent.parent.parent / 'input',
            Path(__file__).parent.parent.parent.parent / 'bin'
        )
    return _tlk_lookup