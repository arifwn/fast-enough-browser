"""Make the animated WebP fixtures of this folder.

Run in this folder with the package installed::

    python make.py

Needs ``cwebp``, ``webpmux``, ``img2webp``, ``gif2webp``, ``anim_dump``,
``dwebp`` and ``ffmpeg`` (libwebp 1.6.0). ``name.png`` holds every composited
frame of ``name.webp``, one below the other. It is what
``anim_dump -folder DIR -pam name.webp`` writes, except for ``colour-lossy``:
``anim_dump`` smooths the chroma of lossy frames and cannot be told not to,
while our still decoder matches ``dwebp -nofancy``. So its frames are those of
``webpmux -get frame N`` and ``dwebp -nofancy -nodither``. The other lossy
files are grey, where both ways of upsampling agree.
"""

from __future__ import annotations

import random
import subprocess
import tempfile
from pathlib import Path

from fastenough.renderer import encode_png

HERE = Path(__file__).parent
WORK = Path(tempfile.mkdtemp())


def run(*command):
    subprocess.run([str(part) for part in command], check=True, capture_output=True)


def png(name, width, height, seed, *, grey=False, alpha="mixed"):
    """Blocks of random colours: opaque, clear and in between."""
    rng = random.Random(seed)
    blocks = {}
    rgba = bytearray()
    for y in range(height):
        for x in range(width):
            key = (x // 3, y // 3)
            if key not in blocks:
                value = [rng.randrange(256) for _ in range(3)]
                if grey:
                    value = value[:1] * 3
                if alpha == "mixed":
                    a = rng.choice((0, 0, 255, 255, 1, 128, 254, rng.randrange(256)))
                else:
                    a = 255
                blocks[key] = bytes((*value, a))
            rgba += blocks[key]
    path = WORK / f"{name}.png"
    path.write_bytes(encode_png(width, height, bytes(rgba)))
    return path


def cwebp(source, *options):
    path = source.with_suffix(".webp")
    run("cwebp", "-quiet", *options, source, "-o", path)
    return path


def mux(name, frames, *, loops=0):
    """``frames``: (file, duration, x, y, dispose, blend)."""
    command = ["webpmux"]
    for path, duration, x, y, dispose, blend in frames:
        command += ["-frame", path, f"+{duration}+{x}+{y}+{dispose}{blend}"]
    run(*command, "-loop", loops, "-bgcolor", "255,10,200,30", "-o", HERE / name)


def read_pam(path):
    header, _, pixels = path.read_bytes().partition(b"ENDHDR\n")
    fields = dict(line.split(b" ", 1) for line in header.splitlines()[1:])
    return int(fields[b"WIDTH"]), int(fields[b"HEIGHT"]), pixels


def stack(name, pams):
    frames = [read_pam(path) for path in pams]
    width, height = frames[0][:2]
    pixels = b"".join(frame[2] for frame in frames)
    (HERE / f"{name}.png").write_bytes(encode_png(width, height * len(frames), pixels))


def expect(name):
    folder = WORK / f"{name}-dump"
    folder.mkdir()
    run("anim_dump", "-folder", folder, "-pam", HERE / f"{name}.webp")
    stack(name, sorted(folder.glob("*.pam")))


def blends(name, *options, grey, first_alpha="mixed"):
    """Every pair of disposal and blending, over full and partial rectangles.

    The frames take turns with the given ``cwebp`` options.
    """
    canvas = png(f"{name}-0", 20, 16, 1, grey=grey, alpha=first_alpha)
    frames = [(cwebp(canvas, *options[0]), 30, 0, 0, 0, "-b")]
    number = 1
    for dispose in (0, 1):
        for blend in ("+b", "-b"):
            for x, y, width, height in ((2, 2, 12, 10), (8, 4, 12, 12)):
                part = png(f"{name}-{number}", width, height, number + 1, grey=grey)
                frames.append(
                    (
                        cwebp(part, *options[number % len(options)]),
                        10 * number,
                        x,
                        y,
                        dispose,
                        blend,
                    )
                )
                number += 1
    # A full canvas that replaces, one after a disposed full one, and overlaps.
    for dispose, blend, width, height in (
        (1, "-b", 20, 16),
        (0, "+b", 10, 8),
        (1, "+b", 20, 16),
        (1, "+b", 10, 8),
        (0, "+b", 20, 16),
    ):
        part = png(f"{name}-{number}", width, height, number + 1, grey=grey)
        made = cwebp(part, *options[number % len(options)])
        frames.append((made, 50, 0, 0, dispose, blend))
        number += 1
    mux(f"{name}.webp", frames, loops=3)
    expect(name)


def colour_lossy():
    frames = []
    for number in range(4):
        source = png(f"colour-{number}", 21, 15, 40 + number, alpha="opaque")
        frames.append((cwebp(source, "-q", "60"), 40, 0, 0, 0, "-b"))
    mux("colour-lossy.webp", frames)
    pams = []
    for number in range(1, 5):
        frame = WORK / f"frame{number}.webp"
        pam = WORK / f"frame{number}.pam"
        run("webpmux", "-get", "frame", number, HERE / "colour-lossy.webp", "-o", frame)
        run("dwebp", "-nofancy", "-nodither", "-pam", frame, "-o", pam)
        pams.append(pam)
    stack("colour-lossy", pams)


def encoders():
    """What the two animation encoders write: cropped frames and their flags."""
    sources = [png(f"enc-{n}", 24, 18, 60 + n // 2, grey=True) for n in range(5)]
    for name, options in (
        ("img2webp-lossless", ["-lossless"]),
        ("img2webp-lossy", ["-lossy", "-q", "70"]),
        ("img2webp-mixed", ["-mixed"]),
    ):
        command = ["img2webp", "-loop", "2", *options]
        for number, source in enumerate(sources):
            command += ["-d", 20 + number, source]
        run(*command, "-o", HERE / f"{name}.webp")
        expect(name)
    gif = WORK / "bars.gif"
    run(
        "ffmpeg", "-y", "-f", "lavfi", "-i",
        "testsrc=size=48x32:rate=10:duration=0.6", gif,
    )  # fmt: skip
    run("gif2webp", "-q", "100", gif, "-o", HERE / "gif2webp-lossless.webp")
    expect("gif2webp-lossless")


def rgb():
    """Red, green and blue, 100 ms each: for the tests that play it."""
    command = ["img2webp", "-loop", "0", "-lossless"]
    for number, colour in enumerate(("ff0000", "00ff00", "0000ff")):
        path = WORK / f"rgb-{number}.png"
        path.write_bytes(encode_png(8, 8, bytes.fromhex(colour + "ff") * 64))
        command += ["-d", 100, path]
    run(*command, "-o", HERE / "rgb.webp")
    expect("rgb")


def main():
    lossless = ["-lossless", "-exact"]
    lossy = ["-q", "70"]
    blends("blend-lossless", lossless, grey=False)
    blends("blend-lossy", lossy, grey=True)
    blends("blend-mixed", lossy, lossless, grey=True)
    blends("blend-opaque-first", lossless, grey=False, first_alpha="opaque")
    colour_lossy()
    encoders()
    rgb()


if __name__ == "__main__":
    main()
