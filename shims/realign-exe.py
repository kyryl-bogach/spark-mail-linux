#!/usr/bin/env python3
"""Move every section of Spark Desktop.exe to a 4 KiB file offset.

The executable ships with 0x200 file alignment. Wine maps a section from the
file only when its file offset is page-aligned, so each Spark process reads
a private copy of the 240 MB image. Aligned sections share the page cache.
See docs/investigation.md.

Section contents and RVAs stay unchanged. The Authenticode signature becomes
invalid and is dropped. Wine does not check it. Re-extract the installer to
restore the original layout.
"""
import os
import struct
import sys
from pathlib import Path

ROOT = Path(os.environ.get('SPARK_ROOT') or Path(__file__).resolve().parents[1])
TARGET = ROOT / 'app/Spark Desktop.exe'
PAGE = 0x1000
SECURITY, DEBUG = 4, 6


def align(value):
    return (value + PAGE - 1) & ~(PAGE - 1)


def realign(data):
    """Return the realigned image, or None if it is already aligned."""
    if data[:2] != b'MZ':
        raise ValueError('not a PE file')
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    if data[pe:pe + 4] != b'PE\0\0':
        raise ValueError('not a PE file')
    count, = struct.unpack_from('<H', data, pe + 6)
    opt_size, = struct.unpack_from('<H', data, pe + 20)
    opt = pe + 24
    if struct.unpack_from('<H', data, opt)[0] != 0x20B:
        raise ValueError('expected a PE32+ image')
    dirs = opt + 112
    table = opt + opt_size
    sections = [table + 40 * i for i in range(count)]
    used = [o for o in sections if struct.unpack_from('<I', data, o + 16)[0]]
    if struct.unpack_from('<I', data, opt + 36)[0] % PAGE == 0 and \
            all(struct.unpack_from('<I', data, o + 20)[0] % PAGE == 0 for o in used):
        return None

    end = max(sum(struct.unpack_from('<II', data, o + 16)) for o in used)
    cert, cert_size = struct.unpack_from('<II', data, dirs + 8 * SECURITY)
    if len(data) != end and (cert, cert + cert_size) != (end, len(data)):
        raise ValueError('unexpected data after the last section')

    out = bytearray(data[:table + 40 * count])
    out += bytes(align(len(out)) - len(out))
    headers = len(out)
    moved = []
    for o in sorted(used, key=lambda o: struct.unpack_from('<I', data, o + 20)[0]):
        vsize, _, raw, ptr = struct.unpack_from('<IIII', data, o + 8)
        if align(raw) > align(max(vsize, raw)):
            raise ValueError('a padded section would overlap the next one')
        moved.append((ptr, raw, len(out)))
        struct.pack_into('<II', out, o + 16, align(raw), len(out))
        out += data[ptr:ptr + raw] + bytes(align(raw) - raw)

    struct.pack_into('<I', out, opt + 36, PAGE)       # FileAlignment
    struct.pack_into('<I', out, opt + 60, headers)    # SizeOfHeaders
    struct.pack_into('<I', out, opt + 64, 0)          # CheckSum
    struct.pack_into('<II', out, dirs + 8 * SECURITY, 0, 0)

    # Debug directory entries hold file offsets, not RVAs.
    rva, size = struct.unpack_from('<II', data, dirs + 8 * DEBUG)
    entries = None
    for o in used:
        vsize, va, raw, ptr = struct.unpack_from('<IIII', data, o + 8)
        if va <= rva < va + max(vsize, raw):
            entries = struct.unpack_from('<I', out, o + 20)[0] + rva - va
    if size and entries is None:
        raise ValueError('the debug directory lies outside every section')
    for field in range(entries or 0, (entries or 0) + size - 27, 28):
        offset, = struct.unpack_from('<I', out, field + 24)
        if not offset:
            continue
        new = [n + offset - p for p, r, n in moved if p <= offset < p + r]
        if not new:
            raise ValueError('debug data lies outside every section')
        struct.pack_into('<I', out, field + 24, new[0])
    return bytes(out)


def main():
    if not TARGET.exists():
        sys.exit('error: %s not found. Extract the installer into app/ first.' % TARGET)
    try:
        out = realign(TARGET.read_bytes())
    except (ValueError, struct.error) as error:
        sys.exit('error: cannot realign %s: %s' % (TARGET.name, error))
    if out is None:
        print('Already aligned; nothing to do.')
        return
    temp = TARGET.with_name(TARGET.name + '.realign-tmp')
    temp.write_bytes(out)
    os.chmod(temp, TARGET.stat().st_mode)
    os.replace(temp, TARGET)
    print('Moved the sections of %s to 4 KiB file offsets' % TARGET.name)


if __name__ == '__main__':
    main()
