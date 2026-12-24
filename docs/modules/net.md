# `fastenough.net`

## Purpose

Load resources for the browser: documents, stylesheets, scripts, images, fonts. It is built on the Python standard library so it works anywhere Python runs, and it is usable on its own as a small browser-like HTTP client (cookies, redirects, caching).

## Scope

In scope:

- A request/response model (method, URL, headers, body, status, final URL after redirects, content type and charset).
- Scheme handlers: `http:` and `https:` (via `http.client` and `ssl`), `file:`, `data:`, and `about:blank`. Handlers can be registered, so `ui` can add internal schemes (for example `about:` pages or `view-source:`).
- Redirect handling with a limit, and the request metadata a browser sends (User-Agent, Accept, Referer policy basics).
- A cookie jar following RFC 6265bis as Chrome behaves ([ADR 0039](../adr/0039-cookies-and-the-http-cache.md); `http.cookiejar` follows older rules and is not used).
- An HTTP cache following RFC 9111, in memory first, on disk optional.
- Content decoding: `gzip` and `deflate` via `zlib`. Brotli and zstd only if a stdlib or pure Python option exists.
- Timeouts and cancellation.

Out of scope:

- Deciding *what* to fetch. `dom` reports subresources, and the page driver asks `net` to load them.
- The `fetch()`/`XMLHttpRequest` JS APIs (`webapi` builds them on top of this module).
- Security policies such as CORS, CSP and mixed content. These need a design of their own once scripts can issue requests, and will live in `net` with enforcement points in `webapi`.

## Dependencies

Python standard library and `fastenough.utils`. Must not import any other module.

## Public API

Decided in [ADR 0035](../adr/0035-fetching-with-net.md) and [ADR 0039](../adr/0039-cookies-and-the-http-cache.md). The API is synchronous.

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

# A link clicked on a page: cookies know who asked.
session.fetch(net.Request(url, document_url=response.url))
session.fetch(net.Request(url, cache="reload"))  # or "no-store", "no-cache"

# Both stores are replaceable, and None turns one off.
net.Session(cookies=None, cache=net.MemoryCache(max_bytes=8 * 1024 * 1024))
net.Session(third_party_cookies=True)  # blocked by default

jar = session.cookies  # a net.CookieJar
jar.cookies()  # every unexpired net.Cookie, for a settings page
jar.add(net.Cookie("theme", "dark", "example.com"))
jar.remove(cookie), jar.clear("example.com"), jar.clear()
jar.document_cookie(url)  # what document.cookie may read: no HttpOnly
session.cache.clear()
```

`NetworkError` is the base of every failure. `renderer` and `css` never import `net`: they take the loader.

## Internal structure

```
fastenough/net/
  __init__.py
  errors.py, headers.py, request.py, response.py
  context.py         limits and progress of one fetch, given to handlers
  session.py         scheme dispatch, redirects, the loader and its policy
  _url.py            cleaning up URLs
  cookies.py         Cookie, CookieContext, CookieStore, CookieJar
  cache.py           StoredResponse, CacheStore, MemoryCache and the RFC 9111 rules
  _dates.py          the cookie date algorithm, which reads HTTP dates too
  _psl.py            the public suffix list; data/ holds it
  schemes/           http.py, _decode.py, file.py, data.py, about.py
```

## Current state

Step 1 exists ([ADR 0035](../adr/0035-fetching-with-net.md)): `http:`, `https:`, `file:`, `data:` and `about:blank`, redirects, `gzip` and `deflate`, limits and time limits, progress and cancellation, and the loader for `renderer.Page`. `tools/render.py` takes a web URL. `tools/bench_net.py` times a 10 MB body from a local server (about 1,500 MB/s plain, 750 MB/s chunked and 230 MB/s gzipped on the development machine).

## Roadmap

1. `file:`, `data:` and `http(s):` fetching with redirects and decoding, enough for the headless renderer to load real pages. **Done.**
2. Cookies and in-memory cache.
3. Concurrent subresource loading.
4. Disk cache and security policies.

### Step 1 gaps

- No cookies, cache or keep-alive. Every subresource costs a TCP and TLS handshake, one after another.
- No proxies, HTTP authentication (a URL with a user name is refused), `Referer`, `br` or `zstd`.
- No CORS, mixed content or private network checks.
- Host names are encoded with IDNA 2003, and URL cleaning is not the whole URL Standard parser (IPv4 in other notations, for one, is left to the resolver).
- At most 100 response header fields (`http.client`).
- A name lookup is not bounded in time, and a connection attempt or the sending of a large request body is only cancelled by its timeout.
- An exception of a callback given to `Session.loader` itself, other than `ProgressCancelled`, is recorded by the engine as a failed load.
- A redirected style sheet resolves its relative URLs against the URL that was asked, because `Resource` has no final URL.
- The loader refuses an image with a status outside 200 to 299, where a browser shows its body.
- `file:` on Windows is not tested.
- `tools/render.py` parses a document of any type as HTML, and loads local files' subresources from disk only.

## Open questions

- HTTP/2 is not available in the standard library. HTTP/1.1 only, at least at first.
- Certificate handling on platforms where the system trust store is not visible to `ssl` (some Android and Windows setups).
