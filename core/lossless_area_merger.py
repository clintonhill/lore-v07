#!/usr/bin/env python3
"""
Lossless ARE/GIT merger for v0.4
Combines ARE and GIT files into a unified area structure and splits them back perfectly
"""

import json
import yaml
import shutil
from pathlib import Path
from typing import Dict, Any, Tuple
import subprocess
import tempfile


class LosslessAreaMerger:
    """Merges and splits ARE/GIT files with perfect round-trip"""
    
    def __init__(self, tools_path: Path):
        self.tools_path = tools_path
        self.nwn_gff = tools_path / "nwn_gff"
    
    def merge(self, are_path: Path, git_path: Path, output_dir: Path) -> Path:
        """
        Merge ARE and GIT into unified area directory
        Uses the v0.4 transformer for semantic transformation
        """
        area_name = are_path.stem
        area_dir = output_dir / f"{area_name}.area"
        area_dir.mkdir(parents=True, exist_ok=True)
        
        # Transform ARE using lore_v04.py
        from transformer import LoreTransformer
        rules_path = Path("gff.xform.virtual.lore")
        transformer = LoreTransformer(rules_path, self.tools_path)
        
        # Transform ARE to lore
        with tempfile.TemporaryDirectory() as are_tmpdir:
            are_lore = transformer.transform_to_lore(are_path, Path(are_tmpdir))
            
            # The transformer returns the path to the lore file or directory
            if are_lore.is_file():
                # It's a file - check if parent is area directory with virtual types
                parent = are_lore.parent
                if parent.name.endswith('.area'):
                    # Copy the whole area directory
                    for item in parent.iterdir():
                        if item.is_file():
                            shutil.copy2(str(item), str(area_dir / item.name))
                        elif item.is_dir():
                            shutil.copytree(str(item), str(area_dir / item.name), dirs_exist_ok=True)
                else:
                    # Just copy the file
                    shutil.copy2(str(are_lore), str(area_dir / "area.lore"))
            else:
                # It's a directory - copy contents
                for item in are_lore.iterdir():
                    if item.is_file():
                        shutil.copy2(str(item), str(area_dir / item.name))
                    elif item.is_dir():
                        shutil.copytree(str(item), str(area_dir / item.name), dirs_exist_ok=True)
        
        # Transform GIT and merge into area.lore
        with tempfile.TemporaryDirectory() as git_tmpdir:
            git_lore = transformer.transform_to_lore(git_path, Path(git_tmpdir))
            
            # Parse the GIT data
            git_data = {}
            virtual_dirs = []
            
            if git_lore.is_file():
                # Check if parent contains virtual type directories
                parent = git_lore.parent
                if parent.name.endswith('area_instance'):
                    # Read the area_instance.lore
                    with open(parent / 'area_instance.lore', 'r') as f:
                        content = f.read()
                        parts = content.split('---\n')
                        if len(parts) >= 3:
                            git_data = yaml.safe_load(parts[2])
                    
                    # Collect virtual type directories
                    for item in parent.iterdir():
                        if item.is_dir():
                            virtual_dirs.append(item)
                else:
                    # Just read the file
                    with open(git_lore, 'r') as f:
                        content = f.read()
                        parts = content.split('---\n')
                        if len(parts) >= 3:
                            git_data = yaml.safe_load(parts[2])
            else:
                # It's a directory - look for area_instance.lore
                instance_file = git_lore / "area_instance.lore"
                if instance_file.exists():
                    with open(instance_file, 'r') as f:
                        content = f.read()
                        parts = content.split('---\n')
                        if len(parts) >= 3:
                            git_data = yaml.safe_load(parts[2])
                
                # Collect virtual type directories
                for item in git_lore.iterdir():
                    if item.is_dir():
                        virtual_dirs.append(item)
            
            # Copy virtual type directories to area root
            for vdir in virtual_dirs:
                dest_dir = area_dir / vdir.name
                shutil.copytree(str(vdir), str(dest_dir), dirs_exist_ok=True)
            
            # Merge GIT data into area.lore
            self._merge_git_into_area(area_dir / "area.lore", git_data)
        
        return area_dir
    
    def split(self, area_dir: Path, output_dir: Path) -> Tuple[Path, Path]:
        """
        Split unified area back into ARE and GIT files
        """
        output_dir.mkdir(parents=True, exist_ok=True)
        area_name = area_dir.name.replace('.area', '')
        
        # Use transformer for reverse conversion
        from transformer import LoreTransformer
        rules_path = Path("gff.xform.virtual.lore")
        transformer = LoreTransformer(rules_path, self.tools_path)
        
        # Read area.lore to separate ARE and GIT data
        area_lore = area_dir / "area.lore"
        with open(area_lore, 'r') as f:
            content = f.read()
        
        parts = content.split('---\n')
        if len(parts) >= 3:
            header_yaml = yaml.safe_load(parts[1])
            body = yaml.safe_load(parts[2])
        else:
            raise ValueError(f"Invalid lore file format in {area_lore}")
        
        # Separate ARE fields from GIT fields
        are_fields = {}
        git_fields = {}
        git_virtual_dirs = []
        
        # Known GIT fields
        git_field_names = {
            'AreaProperties', 'Creature List', 'Door List', 'Encounter List',
            'List', 'Placeable List', 'SoundList', 'StoreList', 'TriggerList', 'WaypointList'
        }
        
        for key, value in body.items():
            if key in git_field_names:
                git_fields[key] = value
                # Track virtual directories
                if isinstance(value, str) and value.startswith('./'):
                    dir_name = value[2:]  # Remove './'
                    if (area_dir / dir_name).is_dir():
                        git_virtual_dirs.append(dir_name)
            else:
                are_fields[key] = value
        
        # Process ARE
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_area_dir = Path(tmpdir) / (area_name + ".area")
            tmp_area_dir.mkdir()
            
            # Write ARE-only area.lore
            with open(tmp_area_dir / "area.lore", 'w') as f:
                f.write('---\n')
                yaml.dump(header_yaml, f, default_flow_style=False, sort_keys=False)
                f.write('---\n\n')
                yaml.dump(are_fields, f, default_flow_style=False, sort_keys=False, indent=2)
            
            # Copy tiles directory if present
            tiles_dir = area_dir / "tiles"
            if tiles_dir.exists():
                shutil.copytree(str(tiles_dir), str(tmp_area_dir / "tiles"), dirs_exist_ok=True)
            
            # Transform back to ARE
            are_path = transformer.transform_from_lore(tmp_area_dir, output_dir)
        
        # Rename ARE if needed
        if not are_path.name.endswith('.are'):
            final_are = output_dir / f"{area_name}.are"
            are_path.rename(final_are)
            are_path = final_are
        
        # Process GIT
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_git_dir = Path(tmpdir) / "area_instance"
            tmp_git_dir.mkdir()
            
            # Write GIT area_instance.lore
            git_header = {
                'version': header_yaml.get('version', '0.4'),
                'type': 'area_instance',
                'source': f"{area_name}.git"
            }
            
            with open(tmp_git_dir / "area_instance.lore", 'w') as f:
                f.write('---\n')
                yaml.dump(git_header, f, default_flow_style=False, sort_keys=False)
                f.write('---\n\n')
                yaml.dump(git_fields, f, default_flow_style=False, sort_keys=False, indent=2)
            
            # Copy virtual type directories
            for vdir_name in git_virtual_dirs:
                src_dir = area_dir / vdir_name
                if src_dir.exists():
                    shutil.copytree(str(src_dir), str(tmp_git_dir / vdir_name), dirs_exist_ok=True)
            
            # Transform back to GIT
            git_path = transformer.transform_from_lore(tmp_git_dir, output_dir)
        
        # Rename GIT if needed
        if not git_path.name.endswith('.git'):
            final_git = output_dir / "area_instance.git"
            git_path.rename(final_git)
            git_path = final_git
        
        return are_path, git_path
    
    def _merge_git_into_area(self, area_lore_path: Path, git_data: dict):
        """Merge GIT data directly into area.lore"""
        with open(area_lore_path, 'r') as f:
            content = f.read()
        
        parts = content.split('---\n')
        if len(parts) >= 3:
            header = parts[1]
            body = yaml.safe_load(parts[2])
            
            # Merge GIT fields into area
            for key, value in git_data.items():
                # Update folder references to be relative to area root
                if isinstance(value, str) and value.startswith('./'):
                    # Keep the relative path as is
                    body[key] = value
                else:
                    body[key] = value
            
            with open(area_lore_path, 'w') as f:
                f.write('---\n')
                f.write(header)
                f.write('---\n\n')
                yaml.dump(body, f, default_flow_style=False, sort_keys=False, indent=2)
    
    def _copy_without_instances(self, source: Path, dest: Path):
        """Copy lore file without instances reference"""
        with open(source, 'r') as f:
            content = f.read()
        
        parts = content.split('---\n')
        if len(parts) >= 3:
            header = parts[1]
            body = yaml.safe_load(parts[2])
            
            # Remove instances reference
            body.pop('instances', None)
            
            with open(dest, 'w') as f:
                f.write('---\n')
                f.write(header)
                f.write('---\n\n')
                yaml.dump(body, f, default_flow_style=False, sort_keys=False, indent=2)
        else:
            # Just copy as-is
            shutil.copy2(source, dest)
    
    def test_roundtrip(self, are_path: Path, git_path: Path) -> bool:
        """Test that merge->split produces identical files"""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            
            # Merge
            print("Merging ARE and GIT...")
            merged = self.merge(are_path, git_path, tmp / "merged")
            
            # Split
            print("Splitting back...")
            new_are, new_git = self.split(merged, tmp / "split")
            
            # Compare via JSON
            print("Comparing...")
            orig_are_json = self._to_json(are_path)
            orig_git_json = self._to_json(git_path)
            new_are_json = self._to_json(new_are)
            new_git_json = self._to_json(new_git)
            
            are_match = orig_are_json == new_are_json
            git_match = orig_git_json == new_git_json
            
            if are_match:
                print("✅ ARE round-trip successful!")
            else:
                print("❌ ARE mismatch")
                
            if git_match:
                print("✅ GIT round-trip successful!")
            else:
                print("❌ GIT mismatch")
                # Show first difference
                self._show_first_diff(orig_git_json, new_git_json)
            
            return are_match and git_match
    
    def _to_json(self, gff_path: Path) -> Dict[str, Any]:
        """Convert GFF to JSON for comparison"""
        with tempfile.NamedTemporaryFile(suffix='.json', delete=False) as tmp:
            tmp_path = Path(tmp.name)
        
        try:
            result = subprocess.run(
                [str(self.nwn_gff), '-i', str(gff_path), '-o', str(tmp_path)],
                capture_output=True, text=True
            )
            if result.returncode != 0:
                raise Exception(f"GFF conversion failed: {result.stderr}")
            
            with open(tmp_path) as f:
                return json.load(f)
        finally:
            tmp_path.unlink(missing_ok=True)
    
    def _show_first_diff(self, orig: Any, new: Any, path: str = ""):
        """Show first difference found"""
        if type(orig) != type(new):
            print(f"  Type mismatch at {path}: {type(orig)} vs {type(new)}")
            return True
        
        if isinstance(orig, dict):
            if set(orig.keys()) != set(new.keys()):
                missing = set(orig.keys()) - set(new.keys())
                extra = set(new.keys()) - set(orig.keys())
                if missing:
                    print(f"  Missing keys at {path}: {list(missing)[:3]}")
                if extra:
                    print(f"  Extra keys at {path}: {list(extra)[:3]}")
                return True
            
            for key in orig:
                if self._show_first_diff(orig[key], new[key], f"{path}.{key}"):
                    return True
        
        elif isinstance(orig, list):
            if len(orig) != len(new):
                print(f"  List length at {path}: {len(orig)} vs {len(new)}")
                return True
            
            for i, (o, n) in enumerate(zip(orig, new)):
                if self._show_first_diff(o, n, f"{path}[{i}]"):
                    return True
        
        elif orig != new:
            print(f"  Value mismatch at {path}: {orig!r} vs {new!r}")
            return True
        
        return False


def main():
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: lossless_area_merger.py <command> [args]")
        print("Commands:")
        print("  merge <are> <git> <output_dir>")
        print("  split <area_dir> <output_dir>")
        print("  test <are> <git>")
        sys.exit(1)
    
    tools_path = Path("/Users/delta/Documents/Netheril-Agent-Dispatcher/bin")
    merger = LosslessAreaMerger(tools_path)
    
    command = sys.argv[1]
    
    if command == "merge":
        if len(sys.argv) != 5:
            print("Usage: lossless_area_merger.py merge <are> <git> <output_dir>")
            sys.exit(1)
        
        are = Path(sys.argv[2])
        git = Path(sys.argv[3])
        output = Path(sys.argv[4])
        
        result = merger.merge(are, git, output)
        print(f"Merged to: {result}")
    
    elif command == "split":
        if len(sys.argv) != 4:
            print("Usage: lossless_area_merger.py split <area_dir> <output_dir>")
            sys.exit(1)
        
        area = Path(sys.argv[2])
        output = Path(sys.argv[3])
        
        are, git = merger.split(area, output)
        print(f"Split to: {are} and {git}")
    
    elif command == "test":
        if len(sys.argv) != 4:
            print("Usage: lossless_area_merger.py test <are> <git>")
            sys.exit(1)
        
        are = Path(sys.argv[2])
        git = Path(sys.argv[3])
        
        if merger.test_roundtrip(are, git):
            print("\n✅ PERFECT LOSSLESS ROUND-TRIP!")
            sys.exit(0)
        else:
            print("\n❌ Round-trip has issues")
            sys.exit(1)
    
    else:
        print(f"Unknown command: {command}")
        sys.exit(1)


if __name__ == "__main__":
    main()