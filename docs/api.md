# Public API reference

This document lists every public name in `fastenough` 0.4.0.

## Stability

- **0.x semantics**: `fastenough` is at version `0.x`. Any public name, signature, or return type may change in a minor release (`0.4.0`, etc.).
- **Internal modules**: `fastenough.css.tokenizer`, `fastenough.css.parser`, `fastenough.css._calc`, `fastenough.css._states`, `fastenough.dom.html.*`, `fastenough.dom.nodes`, `fastenough.dom.attributes`, `fastenough.dom.namespaces`, `fastenough.dom.elements`, `fastenough.dom.serialize`, `fastenough.browser`, `fastenough.ui`, and any underscore-prefixed name are internal and may change without notice.

## `fastenough`

| Name | Description | Stability |
| --- | --- | --- |
| `__version__` | Package version string (`"0.4.0"`). | 0.x |
| `execute_from_command_line` | Entry point for the `fastenough` and `fbrowse` CLI and `python -m fastenough`. | 0.x |

## `fastenough.driver`

The page driver ([ADR 0043](adr/0043-page-driver-and-front-ends.md), [modules/driver.md](modules/driver.md)). Arguments and results are plain data.

| Name | Description | Stability |
| --- | --- | --- |
| `PageSession` | One loaded document: frames as pixels or cells, pointer and keyboard input, forms, find, scrolling. | 0.x |
| `Navigator` | History, fetching, downloads, error pages and Stop, driven by a `selectors` loop. | 0.x |
| `InProcessPages` | The page factory that runs pages in this process, without a sandbox. `sandbox.SandboxPages` is the sandboxed one. | 0.x |

`PageSession(color_scheme=)`, both factories' `color_scheme=` and `PageSession.set_color_scheme("light" | "dark")` set the user's color scheme preference; `renderer.Page(color_scheme=)` is the same for the renderer.

## `fastenough.dom`

| Name | Description | Stability |
| --- | --- | --- |
| `parse` | Parse an HTML `str` into a `Document`. | 0.x |
| `parse_bytes` | Sniff encoding, decode raw HTML bytes, and parse into a `Document`. | 0.x |
| `parse_fragment` | Parse an HTML fragment string in a context element into a `DocumentFragment`. | 0.x |
| `Parser` | Parse input given in chunks (`feed`, `feed_bytes`, `close`, `finish_loading`), running scripts through a `ScriptHost`. | 0.x |
| `ScriptHost` | Protocol of what loads and runs the scripts of a `Parser` (`fetch`, `execute`). | 0.x |
| `Script` | A prepared script: its type, mode, `url`, `result`, `ready()` and `fail()`. | 0.x |
| `Document` | Root document node with factory methods, encoding, `ready_state`, `write`/`writeln` (during a `Parser`'s script) and `outer_html`. | 0.x |
| `DocumentFragment` | Lightweight container node returned by `parse_fragment` and `TemplateElement.content`. | 0.x |
| `DocumentType` | `<!DOCTYPE>` node with `name`, `public_id`, and `system_id`. | 0.x |
| `Element` | DOM element with attributes, `class_list`, selectors, and HTML serialization. | 0.x |
| `TemplateElement` | `<template>` element holding a separate `content` `DocumentFragment`. | 0.x |
| `Node` | Base class for all DOM nodes with parent/sibling traversal and mutation. | 0.x |
| `ParentNode` | Base class for nodes that can contain children (`Document`, `DocumentFragment`, `Element`). | 0.x |
| `CharacterData` | Base class for `Text` and `Comment` nodes. | 0.x |
| `Text` | Text node. | 0.x |
| `Comment` | HTML comment node. | 0.x |
| `ClassList` | Live set-like view of an element's `class` attribute. | 0.x |
| `ActivationBehavior` | Protocol of an element's activation behavior (`activate`, optional `pre_activate` and `cancel`). | 0.x |
| `AbortController` | Aborts the operations watching its `signal`. | 0.x |
| `AbortSignal` | Event target that tells when to abort; `abort()`, `any()`, `throw_if_aborted()`. | 0.x |
| `Event` | A DOM event, with propagation and cancelation. | 0.x |
| `CustomEvent` | `Event` carrying `detail`. | 0.x |
| `MouseEvent` | `Event` whose `click` runs activation behavior. | 0.x |
| `EventTarget` | `add_event_listener`, `remove_event_listener`, `dispatch_event`; the base of `Node`. | 0.x |
| `EventListener` | Protocol of a listener object with `handle_event`. | 0.x |
| `fire_event` | Dispatch a new trusted event, as a host does for input. | 0.x |
| `MutationObserver` | `observe`, `disconnect`, `take_records`. | 0.x |
| `MutationRecord` | One change to the tree, an attribute or character data. | 0.x |
| `DOMException` | Base of the DOM exception classes. | 0.x |
| `InvalidStateError` | Dispatching a dispatching or uninitialized event, or using a `Parser` or `Script` in the wrong state. | 0.x |
| `NotSupportedError` | An unsupported operation, such as an unknown `create_event` interface or a `document.write` that would need `document.open`. | 0.x |
| `IndexSizeError` | A character data offset out of range. | 0.x |
| `AbortError` | Default abort reason. | 0.x |
| `set_exception_reporter` | Replace how listener and observer exceptions are reported (per thread). | 0.x |
| `set_mutation_microtask_hook` | Let a host queue observer delivery (per thread). | 0.x |
| `set_activation_behavior_provider` | Supply activation behaviors by target (per thread). | 0.x |
| `HierarchyRequestError` | `ValueError` raised on invalid DOM tree mutations. | 0.x |
| `SelectorError` | `ValueError` raised on invalid CSS selector syntax. | 0.x |
| `HTML_NAMESPACE` | HTML namespace URI (`"http://www.w3.org/1999/xhtml"`). | 0.x |
| `SVG_NAMESPACE` | SVG namespace URI (`"http://www.w3.org/2000/svg"`). | 0.x |
| `MATHML_NAMESPACE` | MathML namespace URI (`"http://www.w3.org/1998/Math/MathML"`). | 0.x |
| `XLINK_NAMESPACE` | XLink namespace URI (`"http://www.w3.org/1999/xlink"`). | 0.x |
| `XML_NAMESPACE` | XML namespace URI (`"http://www.w3.org/XML/1998/namespace"`). | 0.x |
| `XMLNS_NAMESPACE` | XMLNS namespace URI (`"http://www.w3.org/2000/xmlns/"`). | 0.x |

## `fastenough.css`

| Name | Description | Stability |
| --- | --- | --- |
| `parse_stylesheet` | Parse CSS text or bytes into a `StyleSheet` with compiled selectors, `@import` resolution, and optional `document_mode=`. | 0.x |
| `default_stylesheet` | Return the cached WHATWG user-agent `StyleSheet`. | 0.x |
| `document_stylesheets` | Collect `<style>` and `<link rel="stylesheet">` sheets from a document. | 0.x |
| `StyleResolver` | Match rules, cascade declarations, and compute styles for elements. `document_mode="quirks"` adds the quirks-mode user-agent rules; `"limited-quirks"` and `"no-quirks"` (default) do not. `container_sizes=` supplies content-box `(width, height)` per container element, and `invalidate_container(element)` resets one container's subtree caches when its size changes (ADR 0027). | 0.x |
| `ComputedStyle` | Read-only mapping of computed CSS property values for an element. | 0.x |
| `StyleSheet` | Parsed CSS stylesheet with rules, origin, media, and metadata. | 0.x |
| `Origin` | Cascade origin enum (`USER_AGENT`, `USER`, `AUTHOR`). | 0.x |
| `StyleRule` | Style rule with compiled selector, declarations, and nested rules. | 0.x |
| `NestedDeclarationsRule` | Trailing declarations inside a nested style rule. | 0.x |
| `MediaRule` | `@media` conditional group rule. | 0.x |
| `SupportsRule` | `@supports` conditional group rule. | 0.x |
| `LayerBlockRule` | `@layer name { ... }` block rule. | 0.x |
| `LayerStatementRule` | `@layer a, b;` ordering statement rule. | 0.x |
| `ScopeRule` | `@scope (start) to (end) { ... }` scoping rule (step 11g). | 0.x |
| `ContainerRule` | `@container ... { ... }` conditional group rule (step 11c-1). | 0.x |
| `NamespaceRule` | An `@namespace` declaration: `prefix` (`None` for the default) and `uri`. | 0.x |
| `AnonymousLayer` | Marker object identifying an unnamed `@layer`. | 0.x |
| `KeyframeRule` | Individual keyframe stop inside `@keyframes`. | 0.x |
| `KeyframesRule` | `@keyframes` animation rule. | 0.x |
| `PropertyRule` | `@property` registration of a custom property; `StyleResolver.registered_property(name)` returns the one that applies. | 0.x |
| `ImportRule` | `@import` rule with resolved URL, conditions, and imported `StyleSheet`. | 0.x |
| `IMPORT_REPEAT_ALLOWANCE` | Maximum times a single `@import` URL may repeat in one load graph. | 0.x |
| `MAX_IMPORTS` | Maximum total `@import` fetches per stylesheet load graph. | 0.x |
| `MAX_LAYER_DEPTH` | Maximum nested `@layer` depth. | 0.x |
| `ImageSet`, `ImageSetOption` | A parsed or computed `image-set()` and one of its options. | 0.x |
| `select_image_option` | Pick an `ImageSet` option for a resolution and a set of supported MIME types: the lowest sufficient resolution, else the highest. | 0.x |
| `serialize` | Re-export of `fastenough.css.serialize`. | 0.x |
| `supports` | Re-export of `fastenough.css.supports`. | 0.x |

Additional submodule exports: `fastenough.css.cascade.MatchedRule` (matched rule record returned by `StyleResolver.matched_rules`, carrying `proximity: int | None` for `@scope` proximity since step 11g) and `fastenough.css.stylesheet.normalize_property_name` (ASCII-lowercases standard property names while preserving `--custom` case).

## `fastenough.css.protocols`

| Name | Description | Stability |
| --- | --- | --- |
| `SelectableElement` | Structural protocol for elements matched by selectors and the cascade. Optional `text_and_element_children()` (child text and elements in order, for `dir="auto"`; `dom.Element` has it). | 0.x |
| `SelectableRoot` | Structural protocol for a tree root passed to `Selector.select`. | 0.x |
| `DocumentProtocol` | Structural protocol for a document passed to `document_stylesheets`. | 0.x |
| `StylesheetLoader` | Type alias `Callable[[str], str | bytes | tuple[bytes, str | None] | Resource | None]` for stylesheet loaders. | 0.x |

## `fastenough.css.selectors`

| Name | Description | Stability |
| --- | --- | --- |
| `compile` | Compile a CSS selector list string into a `Selector`; `namespaces=` reads a sheet's `@namespace` declarations. | 0.x |
| `Namespaces` | The default namespace and prefixes a selector is compiled with. | 0.x |
| `compile_relative` | Compile a nested/relative selector list against a parent `Selector`. | 0.x |
| `Selector` | Compiled selector list with `.matches(..., quirks=)`, `.select(..., quirks=)`, and `.specificity`. | 0.x |
| `ComplexSelector` | Single parsed complex selector within a `Selector`, with `.matches(..., quirks=)`. | 0.x |
| `SelectorError` | `ValueError` raised on invalid selector syntax. | 0.x |
| `split_ascii_whitespace` | Split a string on HTML/CSS ASCII whitespace. | 0.x |

## `fastenough.css.values`

| Name | Description | Stability |
| --- | --- | --- |
| `URL`, `Angle`, `AttrValue`, `Calc`, `Color`, `ColorFunction`, `ColorHint`, `ColorMix`, `ColorStop`, `ConicGradient`, `CubicBezier`, `Flex`, `GenericFamily`, `GridLine`, `GridSubgrid`, `GridTrackList`, `ImageSet`, `ImageSetOption`, `Length`, `LightDark`, `LinearEasing`, `LinearGradient`, `Number`, `Percentage`, `Position`, `QuoteKeyword`, `RadialGradient`, `RelativeColor`, `Steps`, `Time`, `TrackFitContent`, `TrackMinMax`, `TrackRepeat`, `TransformFunction` | Immutable CSS value types produced by property parsing and the cascade. | 0.x |
| `parse_angle`, `parse_angle_percentage`, `parse_color`, `parse_easing_function`, `parse_image`, `parse_length`, `parse_length_percentage`, `parse_number`, `parse_position`, `parse_time`, `parse_transform_function`, `parse_transform_list`, `parse_transform_origin` | Parse component values into typed CSS value objects (or `None`); `parse_length`, `parse_length_percentage`, `parse_color` and `parse_position` take `quirks=False`. | 0.x |
| `angle_to_degrees`, `time_to_seconds` | Convert `Angle` / `Time` values to canonical degrees / seconds. | 0.x |
| `select_image_option` | Choose an `image-set()` option (also exported from `fastenough.css`). | 0.x |
| `SystemColor` | A system color keyword's specified value: a `Color` (the light value) with `dark`; computed values are plain `Color`s. | 0.x |
| `IMAGE_TYPES` | The classes `parse_image` returns, for `isinstance` tests. | 0.x |
| `is_color`, `convert_color`, `mix_colors`, `resolve_color`, `serialize_color` | Inspect, convert, mix, resolve (`dark=` picks `light-dark()`'s second color), and serialize CSS color values. | 0.x |

## `fastenough.css.properties`

| Name | Description | Stability |
| --- | --- | --- |
| `is_supported` | Return whether a CSS property name (or `--custom`) is supported. | 0.x |
| `parse_declaration` | Parse a CSS property declaration into a `{longhand: value}` dict or `None`, with optional `quirks=False`. | 0.x |
| `declaration_status` | Validate a declaration and return its status (`"ok"`, `"invalid"`, `"unsupported"`, `"pending"`). | 0.x |
| `Property` | Metadata and parser/computer definition for a CSS longhand property. | 0.x |
| `Shorthand` | Metadata and expansion definition for a CSS shorthand property. | 0.x |
| `LonghandDeclaration` | Parsed longhand entry with value, `!important` flag, and source metadata. | 0.x |
| `PendingSubstitution` | Declaration whose value depends on `var()` substitution. | 0.x |
| `ComputeContext` | Context passed to property value computation (viewport, font, parent styles); `legacy_bitmap_font_sizes` preserves the bitmap page's prior monospace default. | 0.x |
| `LONGHANDS` | Mapping of supported CSS longhand property names to `Property` definitions. | 0.x |
| `SHORTHANDS` | Mapping of supported CSS shorthand property names to `Shorthand` definitions. | 0.x |
| `PROPERTY_ALIASES` | Mapping of legacy property aliases to canonical property names. | 0.x |
| `LOGICAL_GROUP`, `LOGICAL_LONGHANDS`, `LOGICAL_TO_PHYSICAL` | Logical/physical property mapping tables. | 0.x |
| `MAX_SUBSTITUTION_LENGTH` | Maximum expanded token length for `var()` substitution. | 0.x |

## `fastenough.css.media`

| Name | Description | Stability |
| --- | --- | --- |
| `parse_media_query_list` | Parse a media query list string into a `MediaQueryList`. | 0.x |
| `MediaQueryList` | Parsed media query list with `.matches(context)`. | 0.x |
| `MediaContext` | Viewport and environment features used to evaluate media queries. | 0.x |
| `parse_media_condition` | Parse one media condition (a query without a media type) into an object with `.matches(context)`, or `None`. | 0.x |
| `resolve_media_length` | The pixels of one `<length>` as a media query reads it, or `None`; a math function is clamped at zero. | 0.x |

## `fastenough.css.supports`

| Name | Description | Stability |
| --- | --- | --- |
| `supports` | Evaluate a CSS `@supports` condition or `(property, value)` pair. | 0.x |
| `parse_supports_condition` | Parse a `@supports` condition into a `SupportsCondition`. | 0.x |
| `SupportsCondition` | Parsed `@supports` condition with `.matches` and `str()` serialization. | 0.x |
| `MAX_CONDITION_DEPTH` | Maximum nesting depth for `@supports` conditions. | 0.x |

## `fastenough.css.serialize`

| Name | Description | Stability |
| --- | --- | --- |
| `serialize_identifier` | Escape and serialize a CSS identifier. | 0.x |
| `serialize_string` | Escape and serialize a CSS string literal. | 0.x |
| `serialize_url` | Serialize a CSS `url(...)` token. | 0.x |
| `serialize_number` | Serialize a CSS number without trailing `.0`. | 0.x |
| `serialize_math_function` | Serialize a `Calc` math expression. | 0.x |
| `serialize_specified` | Serialize a specified property value. | 0.x |
| `serialize_computed` | Serialize a computed property value. | 0.x |
| `serialize_shorthand` | Reconstruct a shorthand declaration value from longhands if possible. | 0.x |
| `serialize_declaration_block` | Serialize a mapping of longhand declarations or computed values. | 0.x |
| `serialize_declaration_list` | Serialize a list of raw/parsed declarations. | 0.x |
| `serialize_selector` | Serialize a `Selector` or `ComplexSelector` per CSSOM. | 0.x |
| `serialize_rule` | Serialize a CSS rule object. | 0.x |
| `serialize_stylesheet` | Serialize a `StyleSheet` back to CSS text. | 0.x |

## `fastenough.utils.encoding`

| Name | Description | Stability |
| --- | --- | --- |
| `get_encoding` | Map a WHATWG encoding label to its canonical encoding name, or `None`. | 0.x |
| `bom_sniff` | Sniff a UTF-8, UTF-16BE, or UTF-16LE BOM from bytes, or `None`. | 0.x |
| `decode` | Decode bytes with a WHATWG encoding name or label using replacement mode. | 0.x |
| `decode_with_bom` | Decode bytes, honoring any BOM before falling back to a given encoding. | 0.x |
| `IncrementalDecoder` | Protocol of what `incremental_decoder` returns: `decode(data, final=False)`. | 0.x |
| `incremental_decoder` | A decoder for input that comes in chunks, matching `decode`. | 0.x |
| `utf8_decode` | Decode UTF-8 bytes, stripping a leading UTF-8 BOM if present. | 0.x |
| `utf8_decode_without_bom` | Decode UTF-8 bytes without stripping a leading BOM. | 0.x |

## `fastenough.utils.microsyntax`

| Name | Description | Stability |
| --- | --- | --- |
| `parse_integer`, `parse_non_negative_integer` | HTML's rules for parsing (non-negative) integers, or `None`. | 0.x |
| `parse_dimension`, `parse_nonzero_dimension` | HTML's rules for parsing (nonzero) dimension values: `(number, is_percentage)` or `None`. | 0.x |
| `parse_legacy_color` | HTML's rules for parsing a legacy color value: `(r, g, b)` or `None`, given a named-color table. | 0.x |
| `parse_floating_point`, `is_valid_floating_point` | HTML's rules for parsing floating-point number values and validating floating-point number strings. | 0.x |
| `parse_date`, `parse_month`, `parse_week`, `parse_time`, `parse_local_datetime` | HTML microsyntax parsers for date, month, week, time and local date-time strings (returning plain tuples or `None`). | 0.x |
| `date_to_ms`, `month_to_number`, `week_to_ms`, `time_to_ms`, `local_datetime_to_ms` | Canonical numeric conversions (milliseconds / months from epoch) for parsed HTML temporal tuples. | 0.x |
| `parse_step`, `snap_to_step`, `has_step_mismatch` | Decimal `step` parsing, range value snapping (`renderer/forms.py`) and step-mismatch checks (`css/_states.py`). | 0.x |

## `fastenough.net`

Fetching documents and subresources ([ADR 0035](adr/0035-fetching-with-net.md)), with cookies and an HTTP cache ([ADR 0039](adr/0039-cookies-and-the-http-cache.md)). The API is synchronous.

| Name | Description | Stability |
| --- | --- | --- |
| `Session` | `Session(user_agent=..., accept_language=..., ssl_context=None, timeouts=None, max_body=..., cookies=..., third_party_cookies=False, cache=...)`: `fetch(request_or_url, progress=None)`, `loader(document_url, progress=None)`, `register_scheme(scheme, handler)`, `cookies`, `cache`. Left out, `cookies` and `cache` are new ones; `None` turns them off. | 0.x |
| `Request` | `Request(url, method="GET", headers=..., body=None, redirect="follow", timeouts=None, max_body=None, navigation=True, document_url=None, cache="default")`. Frozen. | 0.x |
| `Response` | `url`, `status`, `status_text`, `headers`, `body`, `url_list`, `ok`, `redirected`, `content_type`, `charset`, `from_cache`. Frozen. | 0.x |
| `Headers` | A read-only, case-insensitive mapping that keeps order and repeats: `get_all(name)`, `multi_items()`. | 0.x |
| `Timeouts` | `Timeouts(connect=30, idle=60, total=300)`, in seconds. | 0.x |
| `SchemeHandler`, `FetchContext` | A handler is `handler(request, context) -> Response`; the context has `timeouts`, `max_body`, `remaining()`, `check_size()`, `headers_received(status, headers)`, `expect()`, `received()`, `tick()`. | 0.x |
| `CookieJar` | `CookieJar(clock=time.time)`: `cookies(domain=None)`, `add(cookie)`, `remove(cookie)`, `clear(domain=None)`, `document_cookie(url)`, and the `CookieStore` methods. | 0.x |
| `Cookie` | `Cookie(name, value, domain, path="/", host_only=True, secure=False, http_only=False, same_site=None, expires=None, created=0, last_access=0, partition_key=None)`. Frozen. | 0.x |
| `CookieStore`, `CookieContext` | The protocol a jar implements: `cookie_header(url, context)` and `set_cookies(url, headers, context, server_time=None)`. The context says what the request is, for `SameSite` and third parties. | 0.x |
| `MemoryCache` | `MemoryCache(max_bytes=32 MiB, max_entry_bytes=None)`, least recently used; `size`, `len()`. | 0.x |
| `CacheStore`, `StoredResponse`, `CacheKey` | The protocol a cache implements: `get(key)`, `put(key, entry)`, `remove(key)`, `remove_url(url)`, `clear()`. A key is `(partition, url)`. | 0.x |
| `NetworkError` | The base of `FetchTimeoutError`, `TooManyRedirectsError`, `TooLargeError`, `TLSError`, `RefusedError`, `DecodeError` and `HTTPStatusError`. `url` is the URL that failed. | 0.x |
| `DEFAULT_USER_AGENT`, `DEFAULT_ACCEPT`, `DEFAULT_MAX_BODY`, `MAX_REDIRECTS` | The defaults and limits. | 0.x |

## `fastenough.dom.forms`, `fastenough.utils.forms`

`dom.forms` reads and changes the state of form controls and builds a submission (`value`, `set_value`, `set_checked`, `options`, `reset`, `implicit_submission`, `entry_list`, `invalid_controls`, `submission`, `FormSubmission`). `utils.forms` has the three form encodings (`encode_urlencoded`, `encode_multipart`, `encode_text_plain`, `FileEntry`). `dom.set_focused_element` and `dom.set_target_element` record the focused element and `:target`. 0.x.

## `fastenough.utils.fontfiles`

`FontIndex(directories=None, *, progress=None)` indexes the system's fonts as plain data (`data()`) and reads a file by its number (`read(n)`); the sandbox sends it to the engine. `scan_fonts` and `default_directories` are what `renderer.SystemFontSource` uses. `FontError` is the renderer's. 0.x.

## `fastenough.utils.data_url`

| Name | Description | Stability |
| --- | --- | --- |
| `parse_data_url` | The Fetch Standard's `data:` URL processor; raises `ValueError`. | 0.x |
| `DataURL` | Its result: `mime_type`, `body`, `declared`. | 0.x |

## `fastenough.utils.resource`

| Name | Description | Stability |
| --- | --- | --- |
| `Resource` | A loader result with its `Content-Type`: `Resource(data, content_type=None)`. Also exported by `fastenough.css` and `fastenough.renderer`. | 0.x |
| `mime_essence` | The lowercase `type/subtype` of a `Content-Type`, or `None`. | 0.x |
| `mime_charset` | The `charset` parameter of a `Content-Type`, or `None`. | 0.x |

## `fastenough.utils.url`

| Name | Description | Stability |
| --- | --- | --- |
| `resolve_url` | Resolve an `href` against a base URL when present. | 0.x |
| `document_base_url` | Compute the frozen document base URL from the first `<base href>`. | 0.x |

## `fastenough.utils.progress`

What the engine is doing while a call runs, and a way to stop it ([ADR 0020](adr/0020-progress-reports-and-cancellation.md)).

| Name | Description | Stability |
| --- | --- | --- |
| `ProgressEvent` | One report: `phase` (`"start"`, `"step"`, `"end"`), `work`, `id`, `parent`, `resource`, `done`, `total`, `elapsed`, `error`, `cached` (a `fetch` answered from the HTTP cache). Frozen. | 0.x |
| `ProgressCancelled` | Raised by a callback to stop the call that is running. A `BaseException`. | 0.x |
| `ProgressLog` | A callback that keeps finished work: `ProgressLog(forward=None)`, `entries`, `slowest(count=10)`. Each entry has `work`, `resource`, `id`, `parent`, `elapsed`, `own`, `error`. | 0.x |

The keyword `progress=None` is taken by `dom.parse`, `dom.parse_bytes`, `dom.Parser`, `css.document_stylesheets`, `css.parse_stylesheet`, `renderer.Page`, `net.Session.fetch` and `net.Session.loader`, which pass it a `ProgressEvent`. `renderer.decode_image`, `decode_png`, `decode_jpeg`, `decode_gif`, `decode_webp` and `decode_bmp` take a different function, `progress(done, total)`, and `DecodeRequest.progress` hands it to a decoder.

## `fastenough.renderer`

| Name | Description | Stability |
| --- | --- | --- |
| `Page` | Document prepared with stylesheets, viewport, loader and image decoders; `fonts=` opts into a font matcher or source and web fonts. `font_errors` records failures; `max_font_bytes` and `max_font_fetches` bound loading. Layouts and display lists are cached; `BitmapFontMeasurer` remains the default. | 0.x |
| `BitmapFontMeasurer` | `TextMeasurer` backed by the bundled Spleen bitmap font. | 0.x |
| `FontSource`, `FontFace`, `SystemFontSource`, `WebFontSource`, `FontMatcher`, `FontMatch`, `DEFAULT_GENERIC_FAMILIES`, `MatchingMeasurer` | Replaceable font sources, lazy CSS web-font loading, face matching and text measurement with per-character fallback (ADRs 0030 and 0036). | 0.x |
| `TrueTypeFont`, `parse_truetype`, `TrueTypeMeasurer`, `VectorFont`, `FontError` | Pure Python OpenType parser (`glyf` and CFF version 1 outlines), `TextMeasurer`, replaceable `VectorFont` protocol, and `FontError` (ADR 0028, 0037). | 0.x |
| `DisplayList` | Immutable, backend-independent sequence of drawing commands with `.dump()`. | 0.x |
| `FontSpec` | Font metadata (`size`, `weight`, `style`, `key`, `synthetic_oblique`, `synthetic_bold`, `zoom`) attached to `DrawText`. | 0.x |
| `FillCanvas`, `FillRect`, `DrawBorder`, `DrawText`, `DrawLine`, `DrawImage`, `DrawTiledImage`, `DrawGradient`, `DrawShadow`, `DrawTextClip`, `DrawPath`, `PushClip`, `PopClip`, `PushPathClip`, `PopPathClip`, `PushGroup`, `PopGroup`, `PushTransform`, `PopTransform`, `PushMask`, `PopMask`, `MaskLayer`, `Gradient`, `PathGradient`, `GradientStop`, `TextShadow` | Immutable display list command classes. `DrawText.letter_spacing` (0 by default) is added after every cluster. `PushClip.radii` rounds a clip (an `overflow` box with a `border-radius`), `PushPathClip(paths)` / `PopPathClip` bracket an anti-aliased vector `clip-path` unioned over `(path, transform, fill_rule)` tuples (step 6i-1, ADR 0034), and `PushGroup(opacity)` / `PopGroup` bracket a stacking context or SVG group drawn as one picture and blended with its `opacity` (step 6d-2c, ADR 0025; step 6i-1). `PushTransform(matrix)` / `PopTransform` bracket a transformed stacking context; the commands inside keep untransformed page coordinates (step 6d-2c-2, ADR 0026). `PushMask(layers)` / `PopMask` bracket a group whose alpha is multiplied by its `MaskLayer`s (a `DrawTiledImage` or `DrawGradient`, or `None` for transparent black, with `mode` and `composite`; mask 1, ADR 0052). `FillRect`, `DrawBorder`, `DrawImage` and `DrawTiledImage` have `radii` (`None`, or four `(horizontal, vertical)` pairs from the top left clockwise), `DrawImage` also `clip_rect`; an outline is a `DrawBorder` (ADR 0023). `DrawGradient` tiles a `Gradient`, `DrawPath.gradient` carries an SVG `PathGradient` (ADR 0034), `DrawShadow` is one box shadow, `DrawText.shadows` and `DrawLine.shadows` hold `TextShadow`s, and `DrawTextClip` paints its `content` only inside its `mask` (ADR 0024). | 0.x |
| `RasterBackend` | Deterministic software rasterizer into a straight-alpha RGBA `bytearray`, with `.to_image()`. Accepts `path_rasterizer=` and `fonts=`. | 0.x |
| `Path`, `PathBuilder`, `Transform`, `Stroke`, `Mask`, `PathRasterizer`, `PathRasterizerError`, `BuiltinPathRasterizer` | Vector paths (step 6d, ADR 0022): immutable paths with arcs, the affine `Transform`, SVG 2 strokes, the sparse coverage `Mask`, the replaceable rasterizer protocol and the built-in anti-aliased filler with a mask cache. `RasterBackend(path_rasterizer=...)` replaces it. | 0.x |
| `Image`, `ImageDecodeError`, `scale_image`, `decode_png`, `encode_png`, `write_png` | Pure Python PNG decoder/encoder (`zlib` + `struct`), deterministic integer image scaling, and immutable RGBA `Image`. | 0.x |
| `decode_jpeg` | Pure Python Huffman JPEG decoder, sequential and progressive (SOF0, SOF1 and SOF2, 8-bit), with the EXIF orientation applied. | 0.x |
| `decode_gif` | Pure Python GIF87a/GIF89a decoder returning every frame composited, with durations and the loop count. | 0.x |
| `decode_webp` | Pure Python WebP decoder: lossy, lossless and alpha, every frame of an animation composited (`max_frames=`). Matches `dwebp -nofancy -nodither`. | 0.x |
| `decode_bmp` | Pure Python Windows bitmap decoder: the OS/2 v1 and Windows info headers, 1/4/8/16/24/32-bit pixels, `BI_RGB` and `BI_BITFIELDS` masks, and the RLE8 and RLE4 forms, as one RGBA frame. | 0.x |
| `ImageDecoder`, `decode_image` | Protocol for replaceable image decoders, and the function that picks one (the caller's first, then `BUILTIN_DECODERS`). | 0.x |
| `DecodedImage`, `ImageFrame`, `DecodeRequest` | A decoder's result (composited frames and `loop_count`) and its limits and MIME type. | 0.x |
| `PngDecoder`, `JpegDecoder`, `GifDecoder`, `WebpDecoder`, `BmpDecoder`, `BUILTIN_DECODERS` | The built-in decoders behind the same protocol. | 0.x |
| `UnsupportedImageError`, `ImageLoadError` | No decoder handles an image; an image's data could not be obtained. | 0.x |
| `Resource` | See `fastenough.utils.resource`. | 0.x |
| `TextBackend` | Render a `Page` into a `TextGrid` of styled character cells (`overflow="grow"` or `"wrap"`, `images=`, `max_rows`, `max_width`, `max_cells`, `max_image_cells`). | 0.x |
| `TextGrid`, `ImagePlacement` | 2D grid of `Cell`s with `.to_string(references=...)`, `.to_ansi(depth=...)`, `.images` (each placement's cells and the `source` part of the image they show), `.truncated` and `.canvas` (the root's background colour, `None` for white). | 0.x |
| `Cell` | Immutable character cell with `fg`, `bg`, `bold`, `italic`, `underline`, `strike`, `link`, `reverse`. | 0.x |
| `HitIndex`, `HitResult`, `TextMatch`, `overlay_commands`, `reverse_cells` | What is at a point, where an element was drawn, find in page, and the focus ring and highlights over a frame. From `Page.hit_index()`. | 0.x |
| `image_urls` | The image URLs a document asks for, without laying it out. | 0.x |
| `CellMeasurer` | Character-grid `TextMeasurer` (8×16 px cells, East Asian width, half-up snapping). | 0.x |
| `TextMeasurer` | Protocol for text measurement and layout length snapping. | 0.x |
| `TextMetrics` | Measured text run dimensions (`width`, `height`, `ascent`, `descent`). | 0.x |
| `Point`, `Size`, `Edges`, `Rect` | Immutable CSS-pixel geometry types. | 0.x |
| `NaturalSize` | The natural `width`, `height` and `ratio` of a replaced element, each `None` where it has none. `ReplacedBox.natural` holds one; `ReplacedBox.image` is `None` for an image whose size is known but which cannot be drawn. | 0.x |
| `Box`, `BlockBox`, `InlineBox`, `TextBox`, `LineBreakBox`, `MarkerBox`, `ReplacedBox` | Layout box tree node classes. | 0.x |
| `LineBox`, `InlineBoxFragment`, `InlineFragment` | Laid-out line box, inline box slice, and inline fragment records. | 0.x |

## `fastenough.renderer.terminal`

| Name | Description | Stability |
| --- | --- | --- |
| `encode_kitty` | Encode an `Image` for the kitty graphics protocol (`a=T`/`t`/`p`, zlib RGBA, 4096-byte base64 chunks, `source` crop). | 0.x |
| `encode_iterm2` | Encode an `Image` as an iTerm2 OSC 1337 inline PNG sequence. | 0.x |
| `encode_sixel` | Quantize (median cut, optional 4×4 Bayer dither) and encode an `Image` as a sixel DCS sequence. | 0.x |
| `grid_to_terminal` | Serialize a `TextGrid` and its `ImagePlacement`s into a scrolling terminal byte stream. | 0.x |

### Font sources

`renderer.FontSource` lists `FontFace` objects through `faces()`. A face supplies `family`, `weight`, `width` (OpenType classes), `style`, `open()` and `has_character(code_point)`. `renderer.SystemFontSource(directories=None, *, progress=None)` indexes on the first call, caches the result and reports skipped files and failures as `(path, reason)` pairs in `errors`. Full fonts and character maps are read only on demand. `renderer.FontMatcher(sources, generic=None, fallback=None)` selects a `FontMatch` with `match(style, code_point, *, base=None)`, reports synthesis flags, and records failures in `errors`; `first(style)` selects the first available face for line metrics. `renderer.DEFAULT_GENERIC_FAMILIES` supplies the default generic mapping. `Page(doc, fonts=source_or_matcher)` opts into matching; `Page(..., measurer=MatchingMeasurer(matcher))` is equivalent. For an independently drawn display list, `RasterBackend(..., fonts=measurer)` supplies the live face mapping. `Page.paint` supplies it automatically. The bitmap font remains the default, and text mode keeps its cell measurer.

## `fastenough.sandbox`

| Name | Description | Stability |
| --- | --- | --- |
| `lock` | `lock(*, keep_fds=(), memory_limit=None) -> LockReport`: irreversibly locks the calling process (Linux: closes unkept fds >= 3, applies `resource` limits, sets `PR_SET_NO_NEW_PRIVS`, enforces an empty Landlock ruleset, and installs a seccomp-BPF allow list on x86-64/ARM64). | 0.x |
| `LockReport` | Frozen summary dataclass of applied restrictions, Landlock ABI/rights, seccomp status/arch, limits, `not_applied` reasons, and `sufficient` (true only when files, network, and program execution are all blocked). | 0.x |
| `prepare_engine` | Lazily imports and warms the engine (`dom`, `css`, `renderer`, `driver.page`, every text codec) and the bundled Spleen bitmap fonts before locking. | 0.x |
| `SandboxPages` | `SandboxPages(*, width=1024, height=720, fonts=False, progress=None, call_timeout=300, start_timeout=30, cancel_grace=5, memory_limit=2 GiB)`: a page factory like `driver.InProcessPages` whose pages run in locked engine processes. `report()` gives the engine's `LockReport`; `close()` ends every process. | 0.x |
| `EngineProcess` | One engine process with a non-blocking interface for a `selectors` loop (`fileno()`, `handle()`, `send()`, `ready()`, `close()`). | 0.x |
| `EngineError` | The engine is gone: it died, hung, broke the protocol, ran out of memory or could not start. | 0.x |
| `CallError` | A call failed in the engine, which lives on. | 0.x |

## `fastenough.js`

Running JavaScript ([ADR 0040](adr/0040-javascript-api-and-engines.md), [modules/js.md](modules/js.md)). **Provisional**: `js.api` may change without notice until an adapter for a second engine has been written against it. Scripts and modules run, with `import()` and top-level `await`; some built-ins are not there yet. Every name below is also exported by `fastenough.js.api`.

| Name | Description | Stability |
| --- | --- | --- |
| `available_engines`, `get_engine` | The engines of the `fastenough.js_engines` entry point group; `get_engine(name="python")` loads one (`ValueError` if unknown). | provisional |
| `Engine` | `name`, `version`, `features`, `create_agent(*, limits=None, hooks=None, can_block=False)`. | provisional |
| `Agent` | `create_realm()`, `enqueue_microtask(callable or js.Object)`, `perform_microtask_checkpoint(progress=None)`, `interrupt()` (any thread; with nothing running it stops the next run), `set_error_reporter()` (default: the `fastenough.js` logger). Not thread-safe otherwise. | provisional |
| `Realm` | `global_object`, `host_function(fn, name=None, length=0)` (`fn` gets the arguments without `this`), `call(function, this=None, *args, progress=None)`, `evaluate_script(source, *, url=None, progress=None)` (the script's completion value; a syntax error or uncaught exception is a `ThrownError`), `compile_function(parameters, body, *, url=None)` (a function, not called, whose *FunctionBody* `body` is parsed by itself, as CommonJS wrappers are; sloppy unless it says `"use strict"`; lines and columns are `body`'s; a `ThrownError` `SyntaxError` if it does not parse), `compile_module(source, *, url=None)` (a `Module`; a `ThrownError` `SyntaxError` if it does not parse), `create_json_module(source, *, url=None)` and `create_synthetic_module(export_names, evaluate=None, *, url=None)`. | provisional |
| `Realm` (promises) | `create_promise()` returns `(promise, resolve, reject)`; `resolve(value=None)` and `reject(reason=None)` (also takes a `ThrowError`) settle it without running the microtask queue. `promise_state(promise)` is `"pending"`, `"fulfilled"` or `"rejected"`, `promise_result(promise)` the value or reason (`Undefined` while pending); `TypeError` for a non-promise. | provisional |
| `Realm` (binary data) | `create_array_buffer(data=b"", *, max_byte_length=None)` copies bytes into a new `ArrayBuffer` (`RangeError` past the memory limit). `buffer_view(value)` is a writable `memoryview`, without a copy, of an `ArrayBuffer`, typed array or `DataView`; take a new one after a resize, and one taken before a detach keeps the old bytes. `detach_array_buffer(buffer)`, `is_detached_buffer(buffer)`. `TypeError` for anything else, or a detached or out of bounds buffer in `buffer_view`. | provisional |
| `Module`, `ModuleRequest` | A module: `url`, `requests` (specifier and attributes), `status`, `load(host_value=None)` and `evaluate(progress=None)` (each gives a promise; `error` and `load_error` are the `ThrownError` of a failure), `link()` (throws `ThrownError`), `namespace`, for a synthetic module `set_export(name, value)`, and `is_graph_async()` (after `link()`, whether it or a module it imports, directly or not, has top-level `await`; `ValueError` before). | provisional |
| `Script` | The referrer the load hook gets for an `import()` outside module code: `url` (what `evaluate_script` was given, the caller's for `eval` code, or `None` when no script is running) and `realm`, where the host makes the module. Handles of one script are equal. | provisional |
| `Object` | A handle: `get`, `set` (strict: a refused write throws), `has`, `delete`, `keys` (as `Object.keys`), `call(this=None, *args)`, `construct`, `is_callable`. Valid in its agent only; handles of one object are equal. | provisional |
| `Symbol` | A symbol's handle, with `description`. | provisional |
| `Undefined`, `Null`, `BigInt` | `undefined` and `null` (both falsy; `None` is accepted as `undefined` going in), and an `int` subclass for BigInts. A Number comes out as `float`; strings cross as `str`, lone surrogates kept. | provisional |
| `ThrownError`, `StackFrame` | A JS exception reaching Python: `value`, `name`, `message`, `frames` (innermost call first). | provisional |
| `ThrowError`, `TypeError`, `RangeError`, `SyntaxError`, `ReferenceError`, `EvalError`, `URIError`, `AggregateError` | Raised by a host function to throw into JS. Any other exception goes to the error reporter and the script sees a plain `Error` without the Python text. | provisional |
| `Terminated` | The step budget ran out or `interrupt()` was called. A `BaseException`, so `except Exception` does not catch it. | provisional |
| `Limits` | `steps` (per outermost run), `memory` (bounds the bytes of `ArrayBuffer`s; otherwise not enforced yet), `call_depth=10_000`, `nested_runs=32`. | provisional |
| `HostHooks` | ECMA-262's host hooks as optional callables. The reference engine calls `make_job_callback`, `call_job_callback`, `promise_rejection_tracker` and the module hooks; see `js/api/hooks.py`. | provisional |

`python -m fastenough.js` runs `-e CODE`, `-p CODE` (print the value), `FILE` or `-` (standard input), with `--engine NAME`, and `--test262 DIR [PATH ...]` runs test262. The program runs in `js.node`, with Node's `console`, `process`, timers and event loop; an uncaught exception, or an unhandled rejection, is written as Node writes it and exits with status 1.

Modules are loaded, linked and evaluated in three steps, and the host resolves imports with `HostHooks(load_imported_module=...)`. The hook is `load_imported_module(referrer, specifier, attributes, host_value, finish)`: return the `Module`, or return `None` and later call `finish(module_or_exception)` on the agent's thread. It keeps its own module map (the same request must give the same module). `referrer` is the importing `Module`, or a `Script` for an `import()` in a script or in `eval` code; resolve a relative specifier against `referrer.url`. `import()` calls the hook each time, and a failure (raised or passed to `finish`) rejects its promise; without a hook it rejects with `TypeError: Cannot find module 'x' imported from URL (there is no module loader)`, Node's wording. `get_supported_import_attributes()` lists the `with` keys (default none), and `get_import_meta_properties(module)` and `finalize_import_meta(meta, module)` fill `import.meta`.

```python
import fastenough.js as js

sources = {"lib": "export const answer = 42"}
modules = {}


def load(referrer, specifier, attributes, host_value, finish):
    if specifier not in modules:
        modules[specifier] = realm.compile_module(sources[specifier], url=specifier)
    return modules[specifier]


agent = js.get_engine().create_agent(hooks=js.HostHooks(load_imported_module=load))
realm = agent.create_realm()
module = realm.compile_module("export {answer} from 'lib'")
module.load()
module.link()
module.evaluate()
assert module.namespace.get("answer") == 42
```

`progress=` reports `"script"` work (see `fastenough.utils.progress`); raising `ProgressCancelled` from the callback stops the run.
