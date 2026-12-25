"""Make the ffmpeg APNG fixtures of this folder; the README says more.

Run in this folder with the package installed: ``python make.py``.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from fastenough.renderer import decode_png, encode_png

HERE = Path(__file__).parent
WORK = Path(tempfile.mkdtemp())

SOURCES = {
    # Red, green and blue, 100 ms each: for the tests that play it.
    "rgb": (
        (
            "color=c=black:s=8x8:r=10:d=0.3,format=rgb24,"
            "geq=r='255*eq(N,0)':g='255*eq(N,1)':b='255*eq(N,2)'"
        ),
        0,
    ),
    "testsrc": ("testsrc=size=48x32:rate=10:duration=0.6", 3),
    "alpha": (
        "testsrc2=size=40x30:rate=15:duration=0.4,format=rgba,colorchannelmixer=aa=0.5",
        0,
    ),
}


def ffmpeg(*arguments):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *map(str, arguments)], check=True)


def main():
    for name, (source, plays) in SOURCES.items():
        path = HERE / f"{name}.apng"
        ffmpeg("-f", "lavfi", "-i", source, "-pix_fmt", "rgba",
               "-plays", plays, "-f", "apng", path)  # fmt: skip
        folder = WORK / name
        folder.mkdir()
        ffmpeg("-i", path, "-fps_mode", "passthrough", "-pix_fmt", "rgba",
               folder / "f%03d.png")  # fmt: skip
        frames = [decode_png(f.read_bytes()) for f in sorted(folder.glob("*.png"))]
        stacked = b"".join(frame.rgba for frame in frames)
        width, height = frames[0].width, frames[0].height * len(frames)
        (HERE / f"{name}.png").write_bytes(encode_png(width, height, stacked))


if __name__ == "__main__":
    main()
