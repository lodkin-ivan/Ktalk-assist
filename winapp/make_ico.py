"""Собирает .ico из PNG разных размеров (PNG внутри ICO, Windows Vista+).

python3 make_ico.py out.ico 16.png 24.png 32.png ...  — размер берётся из заголовка PNG.
"""
import struct
import sys


def png_size(data: bytes):
    assert data[:8] == b"\x89PNG\r\n\x1a\n", "не PNG"
    return struct.unpack(">II", data[16:24])


def main(out, files):
    imgs = []
    for f in files:
        with open(f, "rb") as fh:
            d = fh.read()
        w, h = png_size(d)
        imgs.append((w, h, d))
    imgs.sort()
    head = struct.pack("<HHH", 0, 1, len(imgs))
    offset = 6 + 16 * len(imgs)
    entries, blobs = b"", b""
    for w, h, d in imgs:
        entries += struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 1, 32, len(d), offset + len(blobs))
        blobs += d
    with open(out, "wb") as fh:
        fh.write(head + entries + blobs)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
