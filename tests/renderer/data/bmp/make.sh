#!/bin/sh
# Rebuild the BMP fixtures and the PNGs the tests compare against.
#
# Each BMP is made with ImageMagick and decoded back with ImageMagick, so the
# expected PNG says exactly what the file holds. Hand-built files (top-down,
# 16-bit BI_RGB, 32-bit, the error cases) live in the tests instead, because
# ImageMagick writes neither 32-bit BMP nor a top-down one.
set -eu

here=$(dirname "$0")
cd "$here"

# A 4x4 source with 16 distinct colours, so one palette covers 1, 4 and 24 bits.
magick -size 4x4 xc:black \
    -fill red -draw "point 0,0" \
    -fill green -draw "point 1,0" \
    -fill blue -draw "point 2,0" \
    -fill white -draw "point 3,0" \
    -fill black -draw "point 0,1" \
    -fill yellow -draw "point 1,1" \
    -fill cyan -draw "point 2,1" \
    -fill magenta -draw "point 3,1" \
    -fill "rgb(128,128,128)" -draw "point 0,2" \
    -fill "rgb(64,64,64)" -draw "point 1,2" \
    -fill "rgb(192,192,192)" -draw "point 2,2" \
    -fill "rgb(255,165,0)" -draw "point 3,2" \
    -fill "rgb(128,0,128)" -draw "point 0,3" \
    -fill "rgb(0,128,128)" -draw "point 1,3" \
    -fill "rgb(128,128,0)" -draw "point 2,3" \
    -fill "rgb(128,0,0)" -draw "point 3,3" \
    src.png

# 24-bit BI_RGB.
magick src.png -type TrueColor BMP3:rgb24.bmp
magick rgb24.bmp -strip rgb24.png

# 16-bit BI_BITFIELDS, 5-6-5 and 5-5-5, with the masks in the DIB header.
magick src.png -type TrueColor -define bmp:format=bmp3 \
    -define bmp:subtype=RGB565 -depth 16 rgb16.bmp
magick rgb16.bmp -strip rgb16.png
magick src.png -type TrueColor -define bmp:format=bmp3 \
    -define bmp:subtype=RGB555 -depth 16 rgb555.bmp
magick rgb555.bmp -strip rgb555.png

# 8-bit palette (a 64-step ramp, so it needs eight bits). ImageMagick writes
# 8-bit BMP as RLE8 unless asked not to; this one is uncompressed, the RLE ones
# are added further down.
magick -size 64x1 gradient:black-white -type Palette -compress None \
    -define bmp:format=bmp3 pal8.bmp
magick pal8.bmp -strip pal8.png

# 4-bit palette.
magick src.png -type Palette BMP3:pal4.bmp
magick pal4.bmp -strip pal4.png

# 1-bit palette.
magick src.png -colors 2 -type Palette -define bmp:format=bmp3 pal1.bmp
magick pal1.bmp -strip pal1.png

# OS/2 v1 header (BITMAPCOREHEADER, 12 bytes, 3-byte palette entries).
magick src.png BMP2:core.bmp
magick core.bmp -strip core.png

# A source with runs, so the RLE encoders actually encode runs.
magick -size 8x4 xc:black \
    -fill red -draw "rectangle 0,0 3,0" \
    -fill blue -draw "rectangle 4,0 7,0" \
    -fill green -draw "rectangle 0,1 7,1" \
    -fill white -draw "rectangle 0,2 1,2" \
    -fill black -draw "rectangle 2,2 3,2" \
    -fill white -draw "rectangle 4,2 5,2" \
    -fill black -draw "rectangle 6,2 7,2" \
    -fill yellow -draw "point 0,3" \
    -fill cyan -draw "point 1,3" \
    -fill magenta -draw "point 2,3" \
    -fill "rgb(64,64,64)" -draw "point 3,3" \
    -fill "rgb(128,128,128)" -draw "point 4,3" \
    -fill "rgb(192,192,192)" -draw "point 5,3" \
    -fill "rgb(255,165,0)" -draw "point 6,3" \
    -fill "rgb(0,128,128)" -draw "point 7,3" \
    srcrle.png

# 8-bit RLE.
magick srcrle.png -type Palette -compress RLE -define bmp:format=bmp3 rle8.bmp
magick rle8.bmp -strip rle8.png

# 4-bit RLE. ImageMagick reads BI_RLE4 but only ever writes BI_RLE8, so
# make_rle4.py writes the file and ImageMagick still makes the expected PNG.
python3 make_rle4.py

rm -f src.png srcrle.png
