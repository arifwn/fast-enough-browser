# WebP fixtures

Made with libwebp 1.6.0 and ImageMagick 7.1.2 by `make.py`, run in this folder
(`python make.py`). The tests only read the results. `name.png` holds the pixels
`dwebp -nofancy -nodither` gives for `name.webp` and every
`name--variant.webp`, which the decoder must match exactly. It is written from
`dwebp -pam` output, since `dwebp`'s own PNG drops alpha when a lossless file
says it has none.

`magick -seed 7 ... -depth 8` draws every source picture; the calls are in
`make.py`. Below, `cwebp -quiet` is implied.

## Lossy

| Files | Source | Command |
| --- | --- | --- |
| `size-1x1` | one colour | `cwebp -q 75` |
| `size-7x9` | plasma | `cwebp -q 10` |
| `size-16x16` | plasma | `cwebp -q 0` |
| `flat-q75` | one colour, 17x33 | `cwebp -q 75` |
| `noise-q0`, `noise-q100` | random noise, 32x32 | `cwebp -q 0`, `-q 100` |
| `sharp-q10`, `sharp-q100` | shapes with hard edges, 96x80 | `cwebp -q 10`, `-q 100 -segments 1` |
| `scene-q75` | blurred plasma, 56x40 | `cwebp -q 75 -segments 4 -sns 100` |
| `filter-simple` | scene | `cwebp -q 30 -nostrong -f 60` |
| `filter-none` | scene | `cwebp -q 30 -f 0` |
| `filter-sharp3`, `filter-sharp7` | scene, shapes | `cwebp -q 20 -f 50 -sharpness 3`, `-f 100 -sharpness 7` |
| `segments-off` | scene | `cwebp -q 40 -segments 1 -m 6` |
| `partitions-2`, `partitions-8` | noise, blurred plasma 24x136 | `WebPEncode` through `ctypes`, with `partitions` and `low_memory` set (`cwebp` has no option) |

The `written-segments`, `-deltas`, `-simple` and `-level0` files use what no
encoder here sets: segment values given as differences, loop filter deltas, all
quantizer deltas, the upscaling bits, and a frame filter level of 0 with
segments that set their own. `vp8_writer.py` writes them from random modes and
coefficients, and `dwebp` says what they look like. Coefficients are kept small:
with values no picture can have, libwebp's 32 bit arithmetic overflows.

## Lossless

| Files | Source | Command |
| --- | --- | --- |
| `lossless-photo` | blurred plasma, 48x36 | `cwebp -lossless` |
| `level--0` to `level--9` | posterized plasma, 32x24 | `cwebp -z 0` to `-z 9` |
| `colours-1`, `-2`, `-4`, `-16`, `-256` | that many colours, one of each way of bundling | `cwebp -lossless -z 9` |
| `lossless-alpha` | plasma with a gradient as alpha | `cwebp -lossless -exact` |
| `lossless-pattern` | a repeated pattern | `cwebp -lossless -z 6` |

The other `written-*` files hold all predictor modes, transforms in other orders,
meta prefix codes, colour caches of 1 and 11 bits, long prefix codes and copies.
`vp8l_writer.py` writes them.

## Alpha

`alph--raw-*` and `alph--packed-*` are one lossy picture (`cwebp -q 60`) with an
`ALPH` chunk for each of the four filters, uncompressed and compressed, which
`make.py` builds itself: `cwebp` chooses the filter on its own. The compressed
ones are the bytes of a `cwebp -lossless -exact` file of the filtered plane,
without the 5 byte header. `alph-cwebp-best` is `cwebp -q 50 -alpha_filter
best`, and `alph-cwebp-fast` is `cwebp -q 90 -alpha_q 30 -m 6`.
