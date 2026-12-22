"""Check the already-frozen inventory; never print names or file data."""
import sys
from pathlib import Path
from probe import check_inventory, manifest_rows, DefinitionError

def check(manifest, inventory):
    rows = manifest_rows(manifest)
    if len(inventory) > 4096 or not inventory.endswith(b'\x00'):
        raise DefinitionError('definitions_directory_unreadable')
    records = inventory[:-1].split(b'\x00')
    if any(not r or r[0] not in b'fn' for r in records):
        raise DefinitionError('definitions_directory_unreadable')
    check_inventory(rows, [(r[1:].decode('utf-8', 'surrogateescape'), r[0] == ord('f')) for r in records])

if __name__ == '__main__':
    try:
        with Path(sys.argv[1]).open('rb') as f:
            manifest = f.read(257)
        check(manifest, sys.stdin.buffer.read(4097))
        print('definitions_inventory_ok')
    except DefinitionError as exc:
        print(str(exc))
        raise SystemExit(1)
    except OSError:
        print('definitions_directory_unreadable')
        raise SystemExit(1)
