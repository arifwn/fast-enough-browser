# `fastenough.net`

## Purpose

Load resources for the browser: documents, stylesheets, scripts, images, fonts. It is built on the Python standard library so it works anywhere Python runs, and it is usable on its own as a small browser-like HTTP client (cookies, redirects, caching).

## Scope

In scope:

- A request/response model (method, URL, headers, body, status, final URL after redirects, content type and charset).
- Scheme handlers: `http:` and `https:` (via `http.client` and `ssl`), `file:`, `data:`, and `about:blank`. Handlers can be registered, so `ui` can add internal schemes (for example `about:` pages or `view-source:`).
- Redirect handling with a limit, and the request metadata a browser sends (User-Agent, Accept, Referer policy basics).
- A cookie jar (start from `http.cookiejar`, check it against browser behaviour).
- An HTTP cache honouring `Cache-Control`, `ETag` and `Last-Modified`, in memory first, on disk optional.
- Content decoding: `gzip` and `deflate` via `zlib`. Brotli and zstd only if a stdlib or pure Python option exists.
- Timeouts and cancellation.

Out of scope:

- Deciding *what* to fetch. `dom` reports subresources, and the page driver asks `net` to load them.
- The `fetch()`/`XMLHttpRequest` JS APIs (`webapi` builds them on top of this module).
- Security policies such as CORS, CSP and mixed content. These need a design of their own once scripts can issue requests, and will live in `net` with enforcement points in `webapi`.

## Dependencies

Python standard library and `fastenough.utils`. Must not import any other module.

## Public API

Decided in [ADR 0035](../adr/0035-fetching-with-net.md). The API is synchronous.

```py
from fastenough import net

session = net.Session(user_agent="...", accept_language="en", timeouts=net.Timeouts())
response = session.fetch("https://example.com/", progress=None)
response.status, response.url, response.url_list, response.headers["content-type"]
response.body  # bytes, decoded
response.charset  # from the header only; dom.parse_bytes does the sniffing

session.fetch(net.Request("https://example.com/", method="POST", body=b"..."))
session.register_scheme("about", my_about_handler)  # handler(request, context)

loader = session.loader(response.url)  # for renderer.Page and css
```

`NetworkError` is the base of every failure. `renderer` and `css` never import `net`: they take the loader.

## Internal structure (planned)

```
fastenough/net/
  __init__.py
  request.py, response.py
  session.py         redirects, cookies, cache, scheme dispatch
  schemes/           http.py, file.py, data.py, about.py
  cookies.py
  cache.py
```

## Current state

Does not exist.

## Roadmap

1. `file:`, `data:` and `http(s):` fetching with redirects and decoding, enough for the headless renderer to load real pages.
2. Cookies and in-memory cache.
3. Concurrent subresource loading.
4. Disk cache and security policies.

## Open questions

- HTTP/2 is not available in the standard library. HTTP/1.1 only, at least at first.
- Certificate handling on platforms where the system trust store is not visible to `ssl` (some Android and Windows setups).
