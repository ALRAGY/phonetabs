#!/usr/bin/env python3
"""Puts PNG pictures into one icon file: ico.py OUTPUT PNG..."""

import struct
import sys

pictures = []
for path in sys.argv[2:]:
    with open(path, "rb") as f:
        pictures.append(f.read())
offset = 6 + 16 * len(pictures)
with open(sys.argv[1], "wb") as f:
    f.write(struct.pack("<HHH", 0, 1, len(pictures)))
    for data in pictures:
        width, height = struct.unpack(">II", data[16:24])
        f.write(struct.pack("<BBBBHHII", width % 256, height % 256, 0, 0, 1, 32, len(data), offset))
        offset += len(data)
    f.write(b"".join(pictures))
