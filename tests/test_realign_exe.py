"""Check the executable realignment on a small synthetic PE32+ image."""
import importlib.util
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'shims/realign-exe.py'
spec = importlib.util.spec_from_file_location('realign_exe', SCRIPT)
realign = importlib.util.module_from_spec(spec)
spec.loader.exec_module(realign)

PE, OPT_SIZE = 0x40, 240
OPT = PE + 24
DIRS = OPT + 112
TABLE = OPT + OPT_SIZE
DEBUG_RVA, DEBUG_DATA = 0x2010, 0x900
SIGNATURE = b'S' * 16


def image(overlay=SIGNATURE, cert=True):
    """Two sections at 0x200 alignment, a debug entry, and a signature."""
    data = bytearray(0xC00)
    data[:2] = b'MZ'
    struct.pack_into('<I', data, 0x3C, PE)
    data[PE:PE + 4] = b'PE\0\0'
    struct.pack_into('<HH', data, PE + 4, 0x8664, 2)
    struct.pack_into('<H', data, PE + 20, OPT_SIZE)
    struct.pack_into('<H', data, OPT, 0x20B)
    struct.pack_into('<II', data, OPT + 32, 0x1000, 0x200)
    struct.pack_into('<I', data, OPT + 60, 0x400)
    struct.pack_into('<I', data, OPT + 108, 16)
    for i, (name, va, ptr) in enumerate(((b'.text', 0x1000, 0x400), (b'.rdata', 0x2000, 0x800))):
        o = TABLE + 40 * i
        data[o:o + len(name)] = name
        struct.pack_into('<IIII', data, o + 8, 0x300, va, 0x400, ptr)
        data[ptr:ptr + 0x400] = bytes([i + 1]) * 0x400
    struct.pack_into('<II', data, DIRS + 8 * 6, DEBUG_RVA, 28)
    struct.pack_into('<I', data, 0x800 + 0x10 + 24, DEBUG_DATA)
    if cert:
        struct.pack_into('<II', data, DIRS + 8 * 4, len(data), len(overlay))
    return bytes(data + overlay)


class RealignTests(unittest.TestCase):
    def test_sections_move_to_page_offsets_with_the_same_bytes(self):
        before = image()
        after = realign.realign(before)
        self.assertEqual(struct.unpack_from('<I', after, OPT + 36)[0], 0x1000)
        self.assertEqual(struct.unpack_from('<I', after, OPT + 60)[0], 0x1000)
        self.assertEqual(struct.unpack_from('<II', after, DIRS + 8 * 4), (0, 0))
        self.assertEqual(len(after), 0x3000)
        debug = 0x2000 + 0x10 + 24
        self.assertEqual(struct.unpack_from('<I', after, debug)[0], 0x2000 + 0x100)
        expected = bytearray(after)
        struct.pack_into('<I', expected, debug, DEBUG_DATA)
        for i, (old, new) in enumerate(((0x400, 0x1000), (0x800, 0x2000))):
            raw, ptr = struct.unpack_from('<II', after, TABLE + 40 * i + 16)
            self.assertEqual((raw, ptr), (0x1000, new))
            self.assertEqual(expected[new:new + 0x400], before[old:old + 0x400])
            self.assertEqual(after[new + 0x400:new + 0x1000], bytes(0xC00))
        self.assertIsNone(realign.realign(after))

    def test_unexpected_overlay_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'after the last section'):
            realign.realign(image(cert=False))

    def test_script_rewrites_in_place_once(self):
        with tempfile.TemporaryDirectory() as root:
            target = Path(root) / 'app/Spark Desktop.exe'
            target.parent.mkdir()
            target.write_bytes(image())
            target.chmod(0o755)
            env = dict(os.environ, SPARK_ROOT=root)
            run = lambda: subprocess.run([sys.executable, SCRIPT], env=env,
                                         capture_output=True, text=True, check=True).stdout
            self.assertIn('4 KiB file offsets', run())
            self.assertEqual(target.stat().st_mode & 0o777, 0o755)
            realigned = target.read_bytes()
            self.assertIn('Already aligned', run())
            self.assertEqual(target.read_bytes(), realigned)
            self.assertEqual(list(target.parent.iterdir()), [target])


if __name__ == '__main__':
    unittest.main()
