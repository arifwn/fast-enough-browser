# 0035. Fetching with `net`: model, schemes and limits

- Status: Accepted
- Date: 2026-12-24

## Context

The engine can parse and render, but cannot load anything: `renderer.Page` and `css` take a loader callable ([ADR 0003](0003-module-boundaries-and-dependency-direction.md)) and nothing provides one for the web. [modules/net.md](../modules/net.md) left open whether `net` is synchronous or asynchronous. Its input is hostile: a server controls every byte, its speed and the next URL. It runs in the browser process ([ADR 0021](0021-sandboxed-engine-process.md)), so a weakness here is not behind the sandbox.

## Decision

### Synchronous, cancelled through the progress callback

`Session.fetch` blocks and returns a complete `Response`. It is stopped by the progress callback of [ADR 0020](0020-progress-reports-and-cancellation.md) raising `ProgressCancelled`. `asyncio` would make every caller, the engine's loaders included, asynchronous, and `http.client` cannot be used with it.

Step 3 (concurrent loading) puts a thread pool behind this API. What it needs from this design:

- A `Session` holds only settings, the scheme registry and the thread-safe stores of [ADR 0039](0039-cookies-and-the-http-cache.md), so `fetch` may run on several threads at once. A scheme handler has to be thread-safe, and schemes are registered before fetching starts.
- Progress callbacks are then called from worker threads, with event ids unique in the process. Cancelling a group is a shared flag that each fetch's callback reads.
- A loader finds the engine's `fetch` work through a context variable, which a worker thread does not inherit, so the pool has to copy the context (`contextvars.copy_context`) or pass the work on.

### The model

`Request`: URL, method, headers, body, redirect mode (`follow`, `error`, `manual`), `Timeouts` and `max_body`. `Response`: status, status text, final URL, `url_list` (every URL asked), `Headers`, the decoded body, `content_type` and `charset` (from the `Content-Type` header only; `dom.parse_bytes` sniffs). `Headers` is a case-insensitive mapping that keeps order and repeats.

### Scheme handlers

A scheme handler is a callable `handler(request, context) -> Response` that answers one request: redirects, the overall deadline, the progress work and the size limit of the result belong to the session. `Session.register_scheme` adds or replaces one, for `about:` pages or `view-source:`, and replacing a built-in one is allowed. Handlers are replaceable components in the sense of [ADR 0019](0019-replaceable-components-and-image-decoders.md): a failure is reported as a `NetworkError` and no built-in handler is tried after it.

### Errors

One `NetworkError`, with `FetchTimeoutError`, `TooManyRedirectsError`, `TooLargeError`, `TLSError`, `RefusedError` (a rule refused the request, which was not sent), `DecodeError` and `HTTPStatusError`. An HTTP error status is a response. Only the loader turns a status outside 200 to 299 into an error, so that a 404 page is not applied as a style sheet. `ProgressCancelled` and any other exception of the progress callback are never turned into a `NetworkError`.

### URLs

`utils.url` resolves references. `net` cleans a URL up before it uses it, as far as a client needs: it removes outer controls and spaces and all tabs and newlines, lowercases scheme and host, encodes the host with Python's IDNA 2003 codec, percent-encodes what may not be sent, removes dot segments and the default port. A URL with a user name or password is refused. The whole URL Standard parser is not implemented.

### `data:`, `file:` and `about:blank`

`data:` follows the Fetch Standard's processor, including MIME type parsing. It lives in `utils.data_url`; `renderer`, which had its own looser one, now uses it and still reports no type for a URL that names none. A change in behaviour: `data:base64,...` is no longer read as base64, and a malformed type now means `text/plain`. `file:` reads a regular file (symlinks followed; directories, pipes and devices refused) on the local host only and takes its type from the extension with `mimetypes`, without reading the system's type files. `about:blank` is an empty HTML document; every other `about:` URL is an error until a handler is registered.

### HTTP and HTTPS

- `http.client` over our own socket, with `ssl.create_default_context()` (system trust store, hostname checks). `Session(ssl_context=...)` replaces it.
- One connection per request (`Connection: close`). Keep-alive is not done: it saves round trips but needs stale-connection retries and a pool, which step 3 will design.
- Redirects follow the Fetch Standard: at most 20; 301 and 302 turn a `POST` into a `GET`, 303 everything but `GET` and `HEAD`; the body and its headers go with it; `Authorization` and a caller's `Cookie` are dropped when the origin changes (the jar of ADR 0039 adds its own at every hop); `Location` is resolved against the current URL; a fragment is carried over; only `http:` and `https:` may be redirected to.
- Ports that the Fetch Standard blocks are refused.
- Requests send `User-Agent`, `Accept`, `Accept-Language` and `Accept-Encoding: gzip, deflate`. The default `User-Agent` is `fastenough/<version>`: a product token with no system details. See "User-Agent" below.
- Bodies may be chunked, have a `Content-Length` or end when the server closes. `gzip`, `x-gzip` and `deflate` (zlib or raw) are decoded as they arrive; `br`, `zstd` and `compress` are errors, and other values are ignored. A body cut short is an error. A `gzip` body may have up to 1,000 members, and bytes after the last one are ignored.
- `max_body` (64 MiB by default) bounds the body as sent and as decoded, so a compression bomb stops at the limit. A larger `Content-Length` is refused before anything is read.
- Headers are bounded by the limits of `http.client` (64 KiB a line, 100 fields).
- Each address a name resolves to is tried in turn, and the failure of the first one is reported.
- Three time limits: connecting (30 s), waiting for the next bytes (60 s) and the whole fetch with its redirects (300 s). The socket is waited on in slices of a tenth of a second, so a server that sends a byte a second meets the overall limit and a silent one can still be cancelled.

### Progress

A fetch is one `fetch` work item naming the URL. It advances by the bytes of each chunk received (as sent, before decoding), with `Content-Length` as total. A loader called inside a `fetch` work of the engine (`css` and `renderer` report one around each loader call) adds its bytes to that work and starts none of its own, so each fetch appears once.

### The loader and its policy

`Session.loader(document_url)` returns the callable that `renderer.Page` and `css.document_stylesheets` take; it returns a `utils.resource.Resource`. It refuses a `file:` URL unless the document itself is a `file:` URL, so a web page cannot read local files through `<img>` or `<link>`. A document may load `http:`, `https:`, `data:`, `about:blank` and its own scheme. The document URL is the one it was loaded from after redirects, never `<base href>`.

### Out of scope

| Left out | Why |
| --- | --- |
| Cookies, cache | Added by roadmap step 2 ([ADR 0039](0039-cookies-and-the-http-cache.md)). Requests now carry cookies, except third-party ones. |
| CORS, CSP | They protect one origin's data from another's scripts. There are no scripts that can fetch yet. |
| Mixed content | An `https:` page can load `http:` images and style sheets. It belongs with the security policy design. |
| Private network access | A web page can make the client request addresses of the local network (`<img src="http://192.168.0.1/...">`). It cannot read the answer without scripts. It needs the resolved address checked at connection time. |
| `Referer` | No policy yet, so it is not sent. |
| Proxies | `HTTP_PROXY` and the system settings are ignored. |
| HTTP/2 and HTTP/3 | Not in the standard library. |

## User-Agent

Measured on 2026-12-24, one fetch each, the default `fastenough/0.5.0` against a Chrome 158 on Linux string:

| Page | Default | Chrome |
| --- | --- | --- |
| Google Search (`/search?q=web+browser`) | 200, 94,860 bytes, a page that asks for JavaScript, no results | 200, 96,071 bytes, the same |
| Wikipedia main page | 200, 263,400 bytes, 681 links | identical |
| YouTube | 200, 911,775 bytes, a script application | 200, 917,635 bytes, the same |

Claiming to be Chrome changes nothing on these, and it would promise what the engine cannot do. The honest product token stays the default. Google Search needs scripts either way.

## Consequences

- The command line renderer can load live pages, and library users get a small fetching client with limits that hold against hostile servers.
- Looking up a host name cannot be bounded or cancelled with the standard library, and neither can a single connection attempt be cancelled before its timeout.
- With `http.client`'s limit of 100 header fields, a response that a browser accepts can be refused.
- A page with many subresources loads one at a time, with a TCP and TLS handshake each, until step 3.
- `Resource` carries no final URL, so relative URLs in a redirected style sheet resolve against the URL that was asked.
