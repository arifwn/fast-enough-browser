# GIF fixtures

Made with ImageMagick 7.1.2 by the script below, run in this directory. The tests
only read the results. Each `name.png` holds the frames of `name.gif` as
`magick -coalesce` composites them, one below the other, which the decoder must
match exactly in alpha, and in colour where alpha is 255. `photo.gif` is also the
input of `tools/bench_render.py`.

```sh
work=$(mktemp -d)

# A dithered photo-like scene in one frame.
magick -seed 11 -size 144x108 gradient:'#4a78c8'-'#d8c8a0' \
    \( -size 144x108 plasma:'#305020'-'#a08850' -blur 0x1 \) \
    -compose over -gravity south -crop 144x108+0+0 +repage \
    \( -size 144x108 gradient:black-white \) -composite \
    -fill '#f8f0d0' -draw 'circle 112,20 112,29' \
    -attenuate 0.25 +noise Gaussian \
    -dither FloydSteinberg -colors 256 -strip photo.gif

# The same scene small: GIF87a, interlaced, and two colours.
magick photo.gif -resize '45x34!' -colors 16 -strip gif87:old.gif
magick photo.gif -resize '45x34!' -colors 64 -interlace GIF -strip interlaced.gif
magick photo.gif -resize '45x34!' -monochrome -strip mono.gif

# An animation of partial frames with transparent pixels, playing twice.
magick photo.gif -resize '64x48!' -strip "$work/base.png"
frames=()
for i in 0 1 2 3 4 5; do
    frames+=( \( "$work/base.png" \
        -fill '#e01030' -draw "circle $((10 + i * 8)),24 $((10 + i * 8)),32" \
        -fill '#10e060' -draw "rectangle $((i * 9)),4 $((i * 9 + 9)),12" \) )
done
magick -delay 7 "${frames[@]}" -loop 2 -dither None -colors 128 \
    -layers OptimizeFrame -layers OptimizeTransparency -strip anim.gif

# Frames that are cleared again (disposal 2) on a transparent canvas.
magick -size 30x20 xc:none \
    \( -clone 0 -fill '#c02040' -draw 'circle 8,10 8,15' \) \
    \( -clone 0 -fill '#2040c0' -draw 'circle 21,10 21,16' \) \
    \( -clone 0 -fill '#20a040' -draw 'rectangle 10,4 20,15' \) \
    -delete 0 -set dispose Background -set delay 20 -loop 0 -strip cleared.gif

for gif in *.gif; do
    magick "$gif" -coalesce -append -depth 8 -strip \
        -define png:exclude-chunks=date,time "PNG32:${gif%.gif}.png"
done
```
