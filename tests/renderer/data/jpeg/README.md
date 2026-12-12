# JPEG fixtures

Made with libjpeg-turbo 3.2.1 and ImageMagick 7.1.2 by the script below, run in
this directory. The tests only read the results. Each `name.png` holds the pixels
`djpeg -dct int -nosmooth` gives for `name.jpg`, which the decoder must match
exactly. `photo.jpg` is shared by the linearity test and `tools/bench_render.py`;
its restart marker after every MCU row lets both make taller images from it.

The `p-*.jpg` files are progressive. `jpegtran` rewrites a file in other scans
without changing a coefficient, so most decode to the same pixels as their
sequential source and need no PNG of their own. `p-flat.jpg` has its own, and
`p-cmyk.jpg` is compared with `cmyk.jpg`, since `djpeg` writes no PPM of CMYK.
`p-photo.jpg` is `photo.jpg` for the same two users.

```sh
work=$(mktemp -d)

# Sources: noisy gradients with sharp coloured edges, and a photo-like scene.
make_source() {  # width height
    magick -seed 5 -size "$1x$2" gradient:'#1040c0'-'#f0c020' \
        +noise Gaussian -attenuate 0.4 \
        -fill '#e01030' -draw "rectangle 0,0 $(($1 / 3)),$(($2 / 2))" \
        -fill '#10e060' -draw "rectangle $(($1 / 2)),$(($2 / 3)) $(($1 * 3 / 4)),$2" \
        -depth 8 "$work/$1x$2.ppm"
}
for size in "1 1" "7 9" "8 8" "16 16" "17 33" "37 27"; do make_source $size; done
magick -seed 11 -size 512x384 gradient:'#4a78c8'-'#d8c8a0' \
    \( -size 512x384 plasma:'#305020'-'#a08850' -blur 0x1 \) \
    -compose over -gravity south -crop 512x384+0+0 +repage \
    \( -size 512x384 gradient:black-white \) -composite \
    -fill '#f8f0d0' -draw 'circle 400,70 400,100' \
    -fill '#402818' -draw 'polygon 40,383 130,170 220,383' \
    -attenuate 0.25 +noise Gaussian -depth 8 "$work/photo.ppm"

# name, source size, cjpeg options
encode() {
    name=$1 size=$2
    shift 2
    cjpeg "$@" -outfile "$name.jpg" "$work/$size.ppm"
}
encode grey 37x27 -grayscale
encode s444 37x27 -sample 1x1
encode s422 37x27 -sample 2x1
encode s420 37x27 -sample 2x2
encode s440 37x27 -sample 1x2
encode s411 37x27 -sample 4x1
encode s31 37x27 -sample 3x1
encode rgb 37x27 -rgb
printf '0;\n1;\n2;\n' > "$work/three.txt"
printf '0;\n1 2;\n' > "$work/two.txt"
encode scans 37x27 -scans "$work/three.txt"
encode scans2 37x27 -optimize -scans "$work/two.txt"
encode restart1 37x27 -restart 1B
encode restart3 37x27 -sample 2x1 -restart 3B
encode q10 37x27 -quality 10 -baseline
encode q75 37x27 -quality 75
encode q100 37x27 -quality 100
encode q16bit 37x27 -quality 3
for size in 1x1 7x9 8x8 16x16 17x33; do encode "size$size" "$size"; done

for jpg in *.jpg; do
    djpeg -dct int -nosmooth -ppm "$jpg" > "$work/out.ppm"
    magick "$work/out.ppm" -strip -define png:exclude-chunks=date,time \
        "${jpg%.jpg}.png"
done

cjpeg -quality 80 -restart 1 -outfile photo.jpg "$work/photo.ppm"
# The same coefficients in progressive scans, so these decode to the PNGs above.
for name in grey s444 s422 s420 s440 s411 s31 rgb q10 q100 \
    size1x1 size7x9 size8x8 size16x16 size17x33; do
    jpegtran -progressive -outfile "p-$name.jpg" "$name.jpg"
done
jpegtran -progressive -restart 1B -outfile p-restart1.jpg restart1.jpg
jpegtran -progressive -restart 3B -outfile p-restart3.jpg restart3.jpg

# Scan scripts of s420.jpg (components 0, 1, 2 are Y, Cb, Cr).
script() {  # name, scan lines
    name=$1
    shift
    printf '%s;\n' "$@" > "$work/$name.txt"
    jpegtran -scans "$work/$name.txt" -outfile "p-$name.jpg" s420.jpg
}
script spectral '0 1 2: 0 0 0 0' '0: 1 1 0 0' '0: 2 9 0 0' '0: 10 63 0 0' \
    '1: 1 63 0 0' '2: 1 63 0 0'
script successive '0 1 2: 0 0 0 1' '0: 1 63 0 1' '1: 1 63 0 1' '2: 1 63 0 1' \
    '0 1 2: 0 0 1 0' '0: 1 63 1 0' '1: 1 63 1 0' '2: 1 63 1 0'
script deep '0 1 2: 0 0 0 3' '0: 1 5 0 4' '0: 6 63 0 2' '1: 1 63 0 2' \
    '2: 1 63 0 2' '0: 1 5 4 3' '0 1 2: 0 0 3 2' '0: 1 5 3 2' '0: 1 63 2 1' \
    '1: 1 63 2 1' '2: 1 63 2 1' '0 1 2: 0 0 2 1' '0 1 2: 0 0 1 0' \
    '0: 1 63 1 0' '1: 1 63 1 0' '2: 1 63 1 0'
script separate '2: 0 0 0 1' '0: 0 0 0 1' '1: 0 0 0 1' '1: 0 0 1 0' \
    '0: 1 63 0 0' '2: 0 0 1 0' '0: 0 0 1 0' '1: 1 63 0 0' '2: 1 63 0 0'

# A flat image of more than 32,767 blocks: the longest end-of-band runs.
magick -size 1456x1456 xc:'#8a8a8a' -depth 8 pgm:"$work/flat.pgm"
cjpeg -grayscale -progressive -outfile p-flat.jpg "$work/flat.pgm"
djpeg -dct int -nosmooth -pnm p-flat.jpg > "$work/out.pgm"
magick "$work/out.pgm" -strip -define png:exclude-chunks=date,time p-flat.png

# CMYK, which djpeg cannot write as PPM: progressive must equal sequential.
magick -size 37x27 gradient:'#1040c0'-'#f0c020' -colorspace CMYK -strip cmyk.jpg
jpegtran -progressive -outfile p-cmyk.jpg cmyk.jpg

# photo.jpg in progressive scans, with restart markers in every one.
jpegtran -progressive -restart 1 -outfile p-photo.jpg photo.jpg
rm -r "$work"
```
