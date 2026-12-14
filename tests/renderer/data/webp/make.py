"""Make the WebP fixtures of this folder; the README says what each one is.

Run in this folder with the package installed::

    python make.py

Needs ``magick``, ``cwebp``, ``dwebp`` and libwebp (for the options ``cwebp``
does not have). The tests only read the results. ``name.png`` holds what
``dwebp -nofancy -nodither`` gives for ``name.webp`` and for every
``name--variant.webp``.
"""

from __future__ import annotations

import ctypes
import subprocess
import tempfile
from pathlib import Path

from vp8_writer import frame
from vp8l_writer import stream

from fastenough.renderer import encode_png

HERE = Path(__file__).parent
WORK = Path(tempfile.mkdtemp())


def run(*command):
    subprocess.run([str(part) for part in command], check=True, capture_output=True)


def source(name, *arguments):
    path = WORK / f"{name}.png"
    run("magick", "-seed", "7", *arguments, "-depth", "8", f"PNG32:{path}")
    return path


def cwebp(name, png, *options):
    run("cwebp", "-quiet", *options, png, "-o", HERE / f"{name}.webp")


def expect(name):
    base = name.split("--")[0]
    pam = WORK / "expected.pam"
    # PAM keeps the alpha and the colours under it in every case.
    run("dwebp", "-nofancy", "-nodither", "-pam", HERE / f"{name}.webp", "-o", pam)
    header, _, pixels = pam.read_bytes().partition(b"ENDHDR\n")
    fields = dict(line.split(b" ", 1) for line in header.splitlines()[1:])
    png = encode_png(
        int(fields[b"WIDTH"]), int(fields[b"HEIGHT"]), pixels, compress_level=9
    )
    (HERE / f"{base}.png").write_bytes(png)


def chunk(tag, payload):
    padding = b"\0" * (len(payload) & 1)
    return tag + len(payload).to_bytes(4, "little") + payload + padding


def riff(*chunks):
    body = b"WEBP" + b"".join(chunks)
    return b"RIFF" + len(body).to_bytes(4, "little") + body


def payload(path, wanted):
    data = path.read_bytes()
    at = 12
    while True:
        tag, size = data[at : at + 4], int.from_bytes(data[at + 4 : at + 8], "little")
        if tag == wanted:
            return data[at + 8 : at + 8 + size]
        at += 8 + size + (size & 1)


def write(name, *chunks):
    (HERE / f"{name}.webp").write_bytes(riff(*chunks))


def encode_partitioned(png, name, partitions_log2, segments):
    """``cwebp`` has no option for token partitions: use ``WebPConfig``."""
    library = ctypes.CDLL("libwebp.so")

    class Config(ctypes.Structure):
        _fields_ = [
            ("lossless", ctypes.c_int),
            ("quality", ctypes.c_float),
            ("method", ctypes.c_int),
            ("image_hint", ctypes.c_int),
            ("target_size", ctypes.c_int),
            ("target_psnr", ctypes.c_float),
            *[
                (field, ctypes.c_int)
                for field in [
                    "segments",
                    "sns_strength",
                    "filter_strength",
                    "filter_sharpness",
                    "filter_type",
                    "autofilter",
                    "alpha_compression",
                    "alpha_filtering",
                    "alpha_quality",
                    "passes",
                    "show_compressed",
                    "preprocessing",
                    "partitions",
                    "partition_limit",
                    "emulate_jpeg_size",
                    "thread_level",
                    "low_memory",
                    "near_lossless",
                    "exact",
                    "use_delta_palette",
                    "use_sharp_yuv",
                    "qmin",
                    "qmax",
                ]
            ],
        ]

    class Writer(ctypes.Structure):
        _fields_ = [
            ("mem", ctypes.c_void_p),
            ("size", ctypes.c_size_t),
            ("max_size", ctypes.c_size_t),
            ("pad", ctypes.c_uint32),
        ]

    class Picture(ctypes.Structure):
        _fields_ = [
            ("use_argb", ctypes.c_int),
            ("colorspace", ctypes.c_int),
            ("width", ctypes.c_int),
            ("height", ctypes.c_int),
            ("planes", ctypes.c_void_p * 3),
            ("strides", ctypes.c_int * 2),
            ("a", ctypes.c_void_p),
            ("a_stride", ctypes.c_int),
            ("pad1", ctypes.c_uint32 * 2),
            ("argb", ctypes.c_void_p),
            ("argb_stride", ctypes.c_int),
            ("pad2", ctypes.c_uint32 * 3),
            ("writer", ctypes.c_void_p),
            ("custom_ptr", ctypes.c_void_p),
            ("extra_info_type", ctypes.c_int),
            ("extra_info", ctypes.c_void_p),
            ("stats", ctypes.c_void_p),
            ("error_code", ctypes.c_int),
            ("progress_hook", ctypes.c_void_p),
            ("user_data", ctypes.c_void_p),
            ("pad3", ctypes.c_uint32 * 3),
            ("pad4", ctypes.c_void_p * 2),
            ("pad6", ctypes.c_uint32 * 8),
            ("memory", ctypes.c_void_p * 2),
            ("pad7", ctypes.c_void_p * 2),
        ]

    size = subprocess.run(
        ["magick", "identify", "-format", "%w %h", str(png)],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    width, height = int(size[0]), int(size[1])
    rgba = subprocess.run(
        ["magick", str(png), "-depth", "8", "rgba:-"], check=True, capture_output=True
    ).stdout

    version = 0x0210
    config = Config()
    quality = ctypes.c_float(60)
    assert library.WebPConfigInitInternal(ctypes.byref(config), 0, quality, version)
    config.partitions = partitions_log2
    config.segments = segments
    # Without this, the usual method keeps everything in one partition.
    config.low_memory = 1
    picture = Picture()
    assert library.WebPPictureInitInternal(ctypes.byref(picture), version)
    picture.width, picture.height = width, height
    assert library.WebPPictureImportRGBA(ctypes.byref(picture), rgba, 4 * width)
    writer = Writer()
    library.WebPMemoryWriterInit(ctypes.byref(writer))
    picture.writer = ctypes.cast(library.WebPMemoryWrite, ctypes.c_void_p)
    picture.custom_ptr = ctypes.cast(ctypes.pointer(writer), ctypes.c_void_p)
    assert library.WebPEncode(ctypes.byref(config), ctypes.byref(picture))
    data = ctypes.string_at(writer.mem, writer.size)
    (HERE / f"{name}.webp").write_bytes(data)
    library.WebPPictureFree(ctypes.byref(picture))
    library.WebPMemoryWriterClear(ctypes.byref(writer))


def filtered(plane, width, height, method):
    """The forward alpha filter ``method``: the residuals of its predictions."""
    out = bytearray(len(plane))
    for y in range(height):
        for x in range(width):
            at = y * width + x
            left = plane[at - 1] if x else 0
            above = plane[at - width] if y else 0
            if not method or (not x and not y):
                guess = 0
            elif not y:
                guess = left
            elif not x:
                guess = above
            elif method == 1:
                guess = left
            elif method == 2:
                guess = above
            else:
                guess = min(255, max(0, left + above - plane[at - width - 1]))
            out[at] = (plane[at] - guess) & 255
    return bytes(out)


def lossy_files():
    flat = source("flat", "-size", "17x33", "xc:#3a7bd5")
    noise = source("noise", "-size", "32x32", "xc:", "+noise", "Random")
    sharp = source(
        "sharp",
        "-size",
        "96x80",
        "xc:white",
        "-fill",
        "red",
        "-draw",
        "rectangle 7,5 50,44",
        "-fill",
        "blue",
        "-draw",
        "circle 60,40 60,12",
        "-fill",
        "black",
        "-draw",
        "line 0,79 95,0",
        "-draw",
        "rectangle 70,50 71,77",
    )
    scene = source("scene", "-size", "56x40", "plasma:fractal", "-blur", "0x1")
    one = source("one", "-size", "1x1", "xc:#d04020")
    small = source("small", "-size", "7x9", "plasma:red-blue")
    block = source("block", "-size", "16x16", "plasma:green-yellow")

    cwebp("size-1x1", one, "-q", "75")
    cwebp("size-7x9", small, "-q", "10")
    cwebp("size-16x16", block, "-q", "0")
    cwebp("flat-q75", flat, "-q", "75")
    cwebp("noise-q100", noise, "-q", "100")
    cwebp("noise-q0", noise, "-q", "0")
    cwebp("sharp-q10", sharp, "-q", "10")
    cwebp("sharp-q100", sharp, "-q", "100", "-segments", "1")
    cwebp("scene-q75", scene, "-q", "75", "-segments", "4", "-sns", "100")
    cwebp("filter-simple", scene, "-q", "30", "-nostrong", "-f", "60")
    cwebp("filter-none", scene, "-q", "30", "-f", "0")
    cwebp("filter-sharp7", sharp, "-q", "20", "-f", "100", "-sharpness", "7")
    cwebp("filter-sharp3", scene, "-q", "20", "-f", "50", "-sharpness", "3")
    cwebp("segments-off", scene, "-q", "40", "-segments", "1", "-m", "6")
    # Nine rows of macroblocks, so that all eight partitions are used.
    tall = source("tall", "-size", "24x136", "plasma:fractal", "-blur", "0x1")
    encode_partitioned(tall, "partitions-8", 3, 4)
    encode_partitioned(noise, "partitions-2", 1, 1)

    # Features that no encoder here sets.
    write(
        "written-segments",
        chunk(
            b"VP8 ",
            frame(
                1,
                41,
                35,
                partitions=4,
                segments=(False, [0, 30, -30, 12], [0, 20, -20, 7]),
                quant=40,
                sharpness=2,
                magnitude=20,
            ),
        ),
    )
    write(
        "written-deltas",
        chunk(
            b"VP8 ",
            frame(
                2,
                33,
                49,
                deltas=[10, -5, 3, 2, -8, 1, 2, 3],
                quant_deltas=(-9, 8, -7, 6, -5),
                quant=30,
                level=25,
                skip=False,
                magnitude=40,
                scale_bits=2,
            ),
        ),
    )
    write(
        "written-simple",
        chunk(
            b"VP8 ",
            frame(
                3,
                50,
                30,
                partitions=8,
                simple=True,
                sharpness=6,
                segments=(True, [10, 40, 70, 100], [5, 20, 40, 63]),
                deltas=[-6, 0, 0, 0, 9, 0, 0, 0],
                magnitude=8,
            ),
        ),
    )
    # A frame level of 0 turns the filter off although segments set levels.
    write(
        "written-level0",
        chunk(
            b"VP8 ",
            frame(
                4,
                35,
                19,
                level=0,
                segments=(True, [30, 30, 30, 30], [40, 40, 40, 40]),
                updates=0.5,
                magnitude=30,
            ),
        ),
    )


def lossless_files():
    photo = source("photo", "-size", "48x36", "plasma:fractal", "-blur", "0x1")
    small = source(
        "tiny", "-size", "32x24", "plasma:fractal", "-blur", "0x1", "-posterize", "12"
    )
    cwebp("lossless-photo", photo, "-lossless")
    for level in range(10):
        cwebp(f"level--{level}", small, "-z", str(level))
    for colours in (1, 2, 4, 16, 256):
        # Few enough colours make the encoder index and bundle them.
        width, height = (33, 29) if colours == 256 else (31, 17)
        pixels = bytes(
            (value * 37 % colours * step) % 256
            for value in range(width * height)
            for step in (1, 89, 151)
        )
        raw = WORK / "indexed.rgb"
        raw.write_bytes(pixels)
        indexed = source(
            f"colours{colours}",
            "-size",
            f"{width}x{height}",
            "-depth",
            "8",
            f"rgb:{raw}",
        )
        cwebp(f"colours-{colours}", indexed, "-lossless", "-z", "9")
    see_through = source(
        "see",
        "-size",
        "40x30",
        "plasma:fractal",
        "(",
        "-size",
        "40x30",
        "gradient:",
        ")",
        "-alpha",
        "off",
        "-compose",
        "CopyOpacity",
        "-composite",
    )
    cwebp("lossless-alpha", see_through, "-lossless", "-exact")
    repeats = source("repeats", "-size", "64x64", "pattern:hexagons", "-negate")
    cwebp("lossless-pattern", repeats, "-lossless", "-z", "6")

    # Every predictor mode, transform orders, meta codes, the colour cache.
    written = {
        "predictors": {"transforms": [("predictor", 2, list(range(16)))]},
        "color-transform": {
            "transforms": [("color", 3), ("subtract",), ("predictor", 4, [11, 12, 13])]
        },
        "palette-first": {
            "transforms": [("palette", 5), ("predictor", 2, [1, 7, 5]), ("color", 2)],
            "lz77": True,
        },
        "meta-cache": {"cache_bits": 6, "meta": (2, 9), "lz77": True},
        "cache-11": {"cache_bits": 11, "lz77": True, "alpha_used": False},
        "cache-1": {"cache_bits": 1, "meta": (3, 2)},
        "bundled": {"transforms": [("palette", 2), ("subtract",)], "lz77": True},
    }
    for seed, (name, options) in enumerate(written.items()):
        write(f"written-{name}", chunk(b"VP8L", stream(seed, 29, 21, **options)))


def alpha_files():
    width, height = 29, 19
    picture = source("base", "-size", f"{width}x{height}", "plasma:fractal")
    cwebp("alpha-base", picture, "-q", "60")
    vp8 = payload(HERE / "alpha-base.webp", b"VP8 ")
    (HERE / "alpha-base.webp").unlink()
    plane = bytes(
        (x * 9 + y * 13 if x > 9 else 0 if y < 7 else 255) % 256
        for y in range(height)
        for x in range(width)
    )
    header = chunk(
        b"VP8X",
        bytes((0x10, 0, 0, 0))
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little"),
    )
    for method, name in enumerate(("none", "horizontal", "vertical", "gradient")):
        residuals = filtered(plane, width, height, method)
        raw = WORK / "alpha.rgb"
        raw.write_bytes(bytes(c for value in residuals for c in (0, value, 0)))
        green = source(
            "green", "-size", f"{width}x{height}", "-depth", "8", f"rgb:{raw}"
        )
        run("cwebp", "-quiet", "-lossless", "-exact", green, "-o", WORK / "green.webp")
        # A compressed ALPH chunk is a VP8L stream without its 5 byte header.
        stream_ = payload(WORK / "green.webp", b"VP8L")[5:]
        for kind, body in (
            ("raw", bytes((method << 2,)) + residuals),
            ("packed", bytes((method << 2 | 1,)) + stream_),
        ):
            write(
                f"alph--{kind}-{name}",
                header,
                chunk(b"ALPH", body),
                chunk(b"VP8 ", vp8),
            )
    see = source(
        "soft",
        "-size",
        "48x32",
        "plasma:fractal",
        "(",
        "-size",
        "48x32",
        "radial-gradient:",
        ")",
        "-alpha",
        "off",
        "-compose",
        "CopyOpacity",
        "-composite",
    )
    cwebp("alph-cwebp-best", see, "-q", "50", "-alpha_filter", "best")
    cwebp("alph-cwebp-fast", see, "-q", "90", "-alpha_q", "30", "-m", "6")


def main():
    for old in (*HERE.glob("*.webp"), *HERE.glob("*.png")):
        old.unlink()
    lossy_files()
    lossless_files()
    alpha_files()
    for path in sorted(HERE.glob("*.webp")):
        expect(path.stem)


if __name__ == "__main__":
    main()
