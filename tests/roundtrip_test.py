#!/usr/bin/env python3
"""Quick round-trip test runner for lore-v0.7."""
import sys
import os
import tempfile
import subprocess
import time
from pathlib import Path

# Ensure core/ and services/ are on path
HERE = Path(__file__).parent.parent
sys.path.insert(0, str(HERE / 'core'))
sys.path.insert(0, str(HERE / 'services'))

print('[init] Importing rule_loader...', flush=True)
from rule_loader import load_rules
print('[init] Importing transformer...', flush=True)
from transformer import LoreTransformer
print('[init] Imports done.', flush=True)

NWN_GFF = Path('/Users/delta/Documents/Netheril-Agent-Dispatcher/bin/nwn_gff')

SUBPROCESS_TIMEOUT = 30  # seconds per nwn_gff call


class LoreTransformerV7(LoreTransformer):
    def __init__(self, rules_dir, tools_path):
        self._rules_dir = Path(rules_dir)
        super().__init__(rules_dir, tools_path)

    def _load_rules(self):
        return load_rules(self._rules_dir)


def roundtrip(t, src: Path) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)

        print(f'  [1] transform_to_lore...', flush=True)
        t0 = time.monotonic()
        lore = t.transform_to_lore(src, tmp)
        print(f'  [1] done in {time.monotonic()-t0:.1f}s  →  {lore}', flush=True)

        print(f'  [2] transform_from_lore...', flush=True)
        t0 = time.monotonic()
        out = t.transform_from_lore(lore, tmp)
        print(f'  [2] done in {time.monotonic()-t0:.1f}s  →  {out}', flush=True)

        # If area returned a tuple (main + companion), use the main file for comparison
        if isinstance(out, tuple):
            out = out[0]

        print(f'  [3] nwn_gff original...', flush=True)
        t0 = time.monotonic()
        orig = subprocess.run(
            [str(NWN_GFF), '-i', str(src), '-o', '-', '--format', 'json'],
            capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT, stdin=subprocess.DEVNULL)
        print(f'  [3] done in {time.monotonic()-t0:.1f}s  returncode={orig.returncode}', flush=True)

        print(f'  [4] nwn_gff roundtrip...', flush=True)
        t0 = time.monotonic()
        rtrip = subprocess.run(
            [str(NWN_GFF), '-i', str(out), '-o', '-', '--format', 'json'],
            capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT, stdin=subprocess.DEVNULL)
        print(f'  [4] done in {time.monotonic()-t0:.1f}s  returncode={rtrip.returncode}', flush=True)

        if orig.stdout != rtrip.stdout:
            # Show first diff for debugging
            orig_lines  = orig.stdout.splitlines()
            rtrip_lines = rtrip.stdout.splitlines()
            for i, (a, b) in enumerate(zip(orig_lines, rtrip_lines)):
                if a != b:
                    print(f'  [diff] first mismatch line {i}: orig={a!r}  got={b!r}', flush=True)
                    break
            else:
                if len(orig_lines) != len(rtrip_lines):
                    print(f'  [diff] length mismatch: orig={len(orig_lines)} rtrip={len(rtrip_lines)}', flush=True)
        return 'PASS' if orig.stdout == rtrip.stdout else 'FAIL'


def main():
    rules_dir = HERE / 'rules'
    tools_dir = Path('/Users/delta/Documents/Netheril-Agent-Dispatcher/bin')

    print(f'[init] Loading rules from {rules_dir}...', flush=True)
    t0 = time.monotonic()
    t = LoreTransformerV7(rules_dir, tools_dir)
    print(f'[init] Rules loaded in {time.monotonic()-t0:.1f}s', flush=True)

    extract_dir = Path('/Users/delta/Documents/Netheril-Agent-Dispatcher/netheril-agent-dispatcher/netheril_proper_extract')
    v05_dir     = Path('/Users/delta/Documents/Netheril-Agent-Dispatcher/lore/lore-v0.5')

    test_files = [
        v05_dir / 'andlenblade001.uti',
        v05_dir / 'item013.uti',
        extract_dir / 'cnrbrownbear.utc',
        extract_dir / 'nr_deephulk.utc',
        extract_dir / 'hadrian_dukarrus.dlg',
        extract_dir / 'rit_flower.dlg',
    ]

    passed = failed = errors = 0
    for f in test_files:
        if not f.exists():
            print(f'SKIP  {f.name}  (file not found)', flush=True)
            errors += 1
            continue
        print(f'\n--- {f.name} ---', flush=True)
        try:
            t0 = time.monotonic()
            result = roundtrip(t, f)
            elapsed = time.monotonic() - t0
            print(f'{result}  {f.name}  ({elapsed:.1f}s)', flush=True)
            if result == 'PASS':
                passed += 1
            else:
                failed += 1
        except subprocess.TimeoutExpired as e:
            print(f'TIMEOUT {f.name}: subprocess exceeded {SUBPROCESS_TIMEOUT}s', flush=True)
            errors += 1
        except Exception as e:
            import traceback
            print(f'ERROR {f.name}: {e}', flush=True)
            traceback.print_exc()
            errors += 1

    print(f'\n{passed} passed, {failed} failed, {errors} errors out of {len(test_files)} files')
    sys.exit(0 if failed == 0 and errors == 0 else 1)


if __name__ == '__main__':
    main()
