# 0019. Replaceable components and image decoders

- Status: Accepted
- Date: 2026-12-12

## Context

Some parts of a browser are performance critical and slow in pure Python: image decoding, font rasterization and script execution. A library user may have a native library that does one of them much faster, or that handles a format we do not (JPEG XL, WebP, HEIC). [ADR 0002](0002-pure-python-and-dependency-policy.md) rules such libraries out as our dependencies, and [ADR 0005](0005-pluggable-js-engine-interface.md) already makes the JavaScript engine replaceable.

## Decision

1. A performance-critical pure Python component sits behind a small protocol. The built-in implements the same protocol, the caller passes a replacement explicitly, and a replacement's failure is reported rather than covered up by the built-in. There is no global registry and no entry point group; a plugin system may collect replacements later. ADR 0005 is the JavaScript engine's version of this rule, and fonts follow in a later step. Replacements live in the user's code, so ADR 0002 still holds.
2. Images go through `renderer.ImageDecoder`: `mime_types`, `matches(header)` and `decode(data, request)`. A decoder returns a `DecodedImage` with its frames already composited, so a consumer needs no format knowledge. The `DecodeRequest` carries `max_pixels` (over all returned frames), `max_frames` and the MIME type. `Page(image_decoders=...)` takes them per page.
3. `decode_image` tries the caller's decoders, then the built-in ones. The first whose `matches` accepts the first 1,024 bytes wins, because servers often send a wrong type. If none does, the first that lists the MIME essence wins, because some formats (WBMP) have no signature. Nothing is tried after the chosen one fails. Its exceptions surface as `ImageDecodeError`, and a result outside what was asked for is rejected. `Page` lists failures in `image_errors` and logs a warning for each.
4. A loader may return a `utils.resource.Resource` (`data` and `content_type`) to pass the MIME type on. It is a new form next to the old ones, whose tuple second item stays a character encoding. `css` reads its `charset` as the protocol encoding.

## Consequences

- Output is deterministic across machines only with the built-in decoders.
- A replacement runs with the caller's full privileges. Its code is trusted, its input is not: a native decoder fed hostile images is the caller's risk, and `max_pixels` is checked on the result, so only the decoder itself can bound its memory use while decoding.
- The built-in decoders are public through the same protocol, so their interface is now something users rely on.
- Decoding at a reduced size is left out. It needs the natural size, which layout uses, to be reported apart from the pixel size. `DecodeRequest` can gain the field later without breaking existing decoders.
