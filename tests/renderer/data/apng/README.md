# APNG fixtures

`name.png` holds every frame of `name.apng`, one below the other.

| File | Made by | Expected frames from |
| --- | --- | --- |
| `testsrc`, `alpha` | `make.py` (ffmpeg n9.1, `-plays N -f apng`) | `ffmpeg -i name.apng -fps_mode passthrough -pix_fmt rgba` |
| `matrix` | a chunk writer: 13 frames, every `dispose_op` and `blend_op`, random pixels and alpha, a first frame that disposes to "previous" | Chrome 158, WebCodecs `ImageDecoder` over `file://` (`premultiplyAlpha: 'none'`, `copyTo` RGBA), premultiplied, since that is what Chrome keeps |

Where ffmpeg and Chrome differ (150 random files): ffmpeg's `blend_op` over
with partial alpha gives other pixels, and ffmpeg fails on every file whose
`IDAT` image is not part of the animation. The decoder follows Chrome.
