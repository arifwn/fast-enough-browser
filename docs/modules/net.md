# `fastenough.net`

See also the [implementation notes](net-notes.md) of each finished step.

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

### Streaming a body

`session.open` stops at the headers ([ADR 0044](../adr/0044-downloads.md)); the stream then reads the body as `fetch` does, or writes it to a file piece by piece, with no total deadline, no size limit and no caching. `http(s):` and `file:` bodies are not read before that; `data:` ones are already in memory. A `file:` response has an `ETag`, so `offset=` resumes it too.

```py
with session.open(url) as stream:
    stream.response.status, stream.response.headers  # the body is not read yet
    stream.total, stream.validator  # Content-Length; ETag or Last-Modified
    with open("out", "xb") as file:
        stream.save(file, progress=None)  # or stream.read() for a Response

# Later, from where it stopped: 206 appends (stream.offset == 1000),
# 200 starts over (stream.offset == 0), anything else raises.
session.open(url, offset=1000, validator=validator)
```

`save` decodes `gzip` and `deflate`, but keeps a body that is only `gzip`-coded and typed `application/gzip` or `application/x-gzip` as sent. Chrome 158 decodes that too.

`NetworkError` is the base of every failure. `renderer` and `css` never import `net`: they take the loader.

## Internal structure

```
fastenough/net/
  __init__.py
  errors.py, headers.py, request.py, response.py
  context.py         limits and progress of one fetch, given to handlers
  session.py         scheme dispatch, redirects, the loader and its policy
  stream.py          ResponseStream: a body not taken yet
  _url.py            cleaning up URLs
  cookies.py         Cookie, CookieContext, CookieStore, CookieJar
  cache.py           StoredResponse, CacheStore, MemoryCache and the RFC 9111 rules
  _dates.py          the cookie date algorithm, which reads HTTP dates too
  _psl.py            the public suffix list; data/ holds it
  schemes/           http.py, _decode.py, file.py, data.py, about.py
```

## Current state

Steps 1 and 2 exist. Step 1 ([ADR 0035](../adr/0035-fetching-with-net.md)): `http:`, `https:`, `file:`, `data:` and `about:blank`, redirects, (a `Referer` or `Origin` the caller set is cut down across origins), `gzip` and `deflate`, limits and time limits, progress and cancellation, and the loader for `renderer.Page`. Step 2 ([ADR 0039](../adr/0039-cookies-and-the-http-cache.md)): cookies with the public suffix list, and an in-memory HTTP cache, both replaceable and optional. `tools/render.py` takes a web URL and loads every subresource through `net`, reporting each failure. `tools/bench_net.py` on the development machine: a 10 MB body at about 1,500 MB/s plain, 750 MB/s chunked and 230 MB/s gzipped; a small request from a local server in about 0.6 ms, 0.75 ms with 50 cookies (5.5 KB), and a 100 KB cache hit in about 0.1 ms.

The public suffix list is updated with `.venv/bin/python tools/update_public_suffixes.py`, at least at each release.

## Roadmap

1. `file:`, `data:` and `http(s):` fetching with redirects and decoding, enough for the headless renderer to load real pages. **Done.**
2. Cookies and in-memory cache. **Done.**
3. Concurrent subresource loading.
4. Disk cache and security policies.

### Step 1 gaps

- No keep-alive. Every request that the cache does not answer costs a TCP and TLS handshake, one after another.
- No proxies, HTTP authentication (a URL with a user name is refused), `Referer`, `br` or `zstd`.
- No CORS, mixed content or private network checks.
- Host names are encoded with IDNA 2003, and URL cleaning is not the whole URL Standard parser (IPv4 in other notations, for one, is left to the resolver).
- At most 100 response header fields (`http.client`), so also at most 100 cookies in a response.
- A name lookup has no time limit of its own (`total` covers it only when there is a progress callback), and the sending of a large request body is only cancelled by its timeout. The progress callback stops a lookup, a connection attempt and a TLS handshake within about 0.1 s.
- An exception of a callback given to `Session.loader` itself, other than `ProgressCancelled`, is recorded by the engine as a failed load.
- A redirected style sheet resolves its relative URLs against the URL that was asked, because `Resource` has no final URL.
- The loader refuses an image with a status outside 200 to 299, where a browser shows its body.
- `file:` on Windows is not tested.
- `tools/render.py` parses a document of any type as HTML.

### Step 2 gaps

- Nothing is kept on disk, and session cookies never end except with the `Session`.
- Third-party cookies are blocked by default, unlike Chrome.
- `http://localhost` is not treated as secure, so it gets and sets no `Secure` cookies.
- Cookies: `Priority` is ignored, `Partitioned` cookies have no cross-site ancestor bit and no limits of their own, and `document.cookie` can only be read (`CookieJar.document_cookie`).
- Cache: one response per URL and partition; no `stale-while-revalidate` or `stale-if-error`; no `Range` requests of its own and no stored 206 (a caller's `Range` bypasses it); a `Vary` mismatch asks again without the validators.
- `tools/render.py` makes one session per run, so cookies and the cache do not outlive it, and nothing sets `Request.cache`.

## Open questions

- HTTP/2 is not available in the standard library. HTTP/1.1 only, at least at first.
- Certificate handling on platforms where the system trust store is not visible to `ssl` (some Android and Windows setups).
