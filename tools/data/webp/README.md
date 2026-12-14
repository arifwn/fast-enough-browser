# WebP photos for `tools/bench_render.py`

WebP files cannot be tiled into larger ones as the JPEG photo can, and these
would not fit the size limit of the test fixtures. Made with libwebp 1.6.0 and
ImageMagick 7.1.2:

```sh
magick -seed 5 -size 768x512 plasma:fractal -blur 0x2 -seed 6 -attenuate 0.3 \
  +noise Gaussian -depth 8 photo.png
cwebp -q 75 photo.png -o photo-lossy.webp
magick photo.png -resize '256x192!' -depth 8 small.png
cwebp -lossless small.png -o photo-lossless.webp
```
