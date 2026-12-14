"""Verify a bounded offline handoff. No extraction, imports from input or child processes."""
import base64
import hashlib
import json
import sys
import zlib
from pathlib import Path

WIDTH = 6000
LIMIT = 65536
WIRE_LIMIT = 100000


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition):
    if not condition:
        raise ValueError()


def record(line):
    require(len(line) <= 6500)
    value = json.loads(line)
    require(json.dumps(value, sort_keys=True, separators=(',', ':')).encode() == line)
    return value


def check(data, metadata):
    require(type(metadata['bytes']) is int and len(data) == metadata['bytes'])
    require(sha(data) == metadata['sha256'])


def verify(wire, wire_digest, raw_size, raw_digest):
    require(0 < len(wire) <= WIRE_LIMIT and wire.endswith(b'\n'))
    require(type(raw_size) is int and 0 < raw_size <= LIMIT)
    lines = wire[:-1].split(b'\n')
    header = record(lines[0])
    size = header['base64']['bytes']
    require(type(size) is int and 0 < size <= WIRE_LIMIT)
    count = (size + WIDTH - 1) // WIDTH
    require(header['width'] == WIDTH and len(lines) - 1 == count == header['count'])
    require(header['raw'] == dict(bytes=raw_size, sha256=raw_digest))
    chunks = []
    for index, line in enumerate(lines[1:], 1):
        part = record(line)
        require(type(part['index']) is int and part['index'] == index and part['total'] == count)
        chunk = part['data'].encode('ascii')
        require(len(chunk) == min(WIDTH, size - WIDTH * (index - 1)))
        check(chunk, part)
        chunks.append(chunk)
    encoded = b''.join(chunks)
    check(encoded, header['base64'])
    require(sha(wire) == wire_digest)
    packed = base64.b64decode(encoded, validate=True)
    require(base64.b64encode(packed) == encoded)
    check(packed, header['gzip'])
    decoder = zlib.decompressobj(31)
    raw = decoder.decompress(packed, raw_size + 1)
    require(decoder.eof and not decoder.unused_data and not decoder.unconsumed_tail)
    check(raw, header['raw'])
    return raw


def main(args):
    event = dict(stage='handoff', receipt='NOT RECEIVED', execution='NOT STARTED', exit=None)
    try:
        path, wire_digest, size, raw_digest = args
        with Path(path).open('rb') as stream:
            wire = stream.read(WIRE_LIMIT + 1)
        if wire:
            event['receipt'] = 'RECEIVED'
        verify(wire, wire_digest, int(size), raw_digest)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OSError, zlib.error):
        event.update(verified=False, cause='Missing, incomplete, out-of-order or invalid handoff. Stop.')
        print(json.dumps(event), file=sys.stderr)
        return 2
    event.update(verified=True, receipt='VERIFIED', sha256=raw_digest)
    print(json.dumps(event))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
