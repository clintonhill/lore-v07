#!/usr/bin/env python3
"""
Lore v0.7 - Directory-Structured Rules Game Asset Transformation System
"""

import sys
import argparse
from pathlib import Path

# Add core/ and services/ to path so transformer's lazy imports resolve
_HERE = Path(__file__).parent
sys.path.insert(0, str(_HERE / 'core'))
sys.path.insert(0, str(_HERE / 'services'))

from transformer import LoreTransformer
from rule_loader import load_rules

_DEFAULT_RULES_DIR = _HERE / 'rules'
_DEFAULT_NWN_TOOLS = Path('/Users/delta/Documents/Netheril-Agent-Dispatcher/bin')


class LoreTransformerV7(LoreTransformer):
    """Thin subclass that loads rules from the v0.7 rules/ directory tree
    instead of a single monolith YAML file."""

    def __init__(self, rules_dir: Path, tools_path: Path):
        self._rules_dir = Path(rules_dir)
        # Call parent __init__ but with a dummy rules_path — _load_rules
        # is called inside __init__ so we override it before the call.
        super().__init__(rules_dir, tools_path)

    def _load_rules(self):
        return load_rules(self._rules_dir)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _add_common_args(parser, include_rules=True):
    if include_rules:
        parser.add_argument(
            '-r', '--rules', type=Path, default=_DEFAULT_RULES_DIR,
            help='Rules directory (default: rules/)')
    parser.add_argument(
        '--nwn-tools', type=Path, default=_DEFAULT_NWN_TOOLS,
        help='Path to NWN tools directory')


def main():
    parser = argparse.ArgumentParser(
        description='Lore v0.7 — Directory-Structured Rules Transformation System')
    sub = parser.add_subparsers(dest='command', help='Available commands')

    # transform
    p = sub.add_parser('transform', help='Transform a source file to/from Lore format')
    p.add_argument('input', type=Path, help='Input file')
    p.add_argument('-o', '--output', type=Path, help='Output directory')
    p.add_argument('--direction', choices=['source-to-lore', 'lore-to-source'],
                   help='Force direction (auto-detected if omitted)')
    _add_common_args(p)

    # extract
    p = sub.add_parser('extract', help='Extract a .mod module to Lore format')
    p.add_argument('module', type=Path, help='Module file (.mod)')
    p.add_argument('-o', '--output', type=Path, required=True, help='Output directory')
    _add_common_args(p)

    # test
    p = sub.add_parser('test', help='Round-trip test a file (source → lore → source)')
    p.add_argument('input', type=Path, help='Input file to test')
    _add_common_args(p)

    # compile
    p = sub.add_parser('compile', help='Compile Lore files back to a .mod module')
    p.add_argument('directory', type=Path, help='Directory containing Lore files')
    p.add_argument('-o', '--output', type=Path, required=True, help='Output .mod file')
    _add_common_args(p)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        sys.exit(0)

    transformer = LoreTransformerV7(args.rules, args.nwn_tools)

    if args.command == 'transform':
        _cmd_transform(args, transformer)
    elif args.command == 'extract':
        _cmd_extract(args, transformer)
    elif args.command == 'test':
        _cmd_test(args, transformer)
    elif args.command == 'compile':
        _cmd_compile(args, transformer)


def _cmd_transform(args, transformer):
    output_dir = args.output or args.input.parent
    output_dir.mkdir(parents=True, exist_ok=True)

    direction = args.direction
    if direction is None:
        direction = 'lore-to-source' if args.input.suffix == '.lore' else 'source-to-lore'

    if direction == 'source-to-lore':
        result = transformer.transform_to_lore(args.input, output_dir)
        print(f'→ {result}')
    else:
        result = transformer.transform_from_lore(args.input, output_dir)
        print(f'→ {result}')


def _cmd_extract(args, transformer):
    args.output.mkdir(parents=True, exist_ok=True)
    transformer.extract_module(args.module, args.output)
    print(f'Extracted to {args.output}')


def _cmd_test(args, transformer):
    import tempfile, json, subprocess
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        lore_path = transformer.transform_to_lore(args.input, tmp_path)
        source_path = transformer.transform_from_lore(lore_path, tmp_path)

        # Compare JSON representations
        nwn_gff = args.nwn_tools / 'nwn_gff'
        orig = subprocess.run(
            [str(nwn_gff), '-i', str(args.input), '-o', '-', '--format', 'json'],
            capture_output=True, text=True)
        rtrip = subprocess.run(
            [str(nwn_gff), '-i', str(source_path), '-o', '-', '--format', 'json'],
            capture_output=True, text=True)

        if orig.stdout == rtrip.stdout:
            print(f'PASS  {args.input.name}')
        else:
            print(f'FAIL  {args.input.name}')
            orig_j = json.loads(orig.stdout)
            rtrip_j = json.loads(rtrip.stdout)
            _diff_json(orig_j, rtrip_j, '')
            sys.exit(1)


def _diff_json(a, b, path):
    if isinstance(a, dict) and isinstance(b, dict):
        for k in set(list(a.keys()) + list(b.keys())):
            _diff_json(a.get(k), b.get(k), f'{path}.{k}')
    elif isinstance(a, list) and isinstance(b, list):
        for i, (x, y) in enumerate(zip(a, b)):
            _diff_json(x, y, f'{path}[{i}]')
        if len(a) != len(b):
            print(f'  length mismatch at {path}: {len(a)} vs {len(b)}')
    else:
        if a != b:
            print(f'  {path}: {a!r} → {b!r}')


def _cmd_compile(args, transformer):
    result = transformer.compile_to_module(args.directory, args.output)
    print(f'Compiled to {result}')


if __name__ == '__main__':
    main()
