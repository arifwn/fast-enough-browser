# JPEG fixtures

Made with libjpeg-turbo 3.2.1 and ImageMagick 7.1.2 by the script below, run in
this directory. The tests only read the results. Each `name.png` holds the pixels
`djpeg -dct int -nosmooth` gives for `name.jpg`, which the decoder must match
exactly. `photo.jpg` is shared by the linearity test and `tools/bench_render.py`;
its restart marker after every MCU row lets both make taller images from it.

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
rm -r "$work"
```
