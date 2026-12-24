# 0039. Cookies and the HTTP cache

- Status: Accepted
- Date: 2026-12-24

## Context

[ADR 0035](0035-fetching-with-net.md) left out cookies and caching. Without cookies most sites forget the user between two requests, and without a cache every page fetches the same style sheets, images and fonts again. Both are state shared by many fetches, both are driven by a server that may be hostile, and both decide what one site can learn about the user on another. The rules are RFC 6265bis and RFC 9111; where Chrome 158 differs, we follow Chrome, and say so. Chrome's rules and numbers were read in the sources of 158.0.8127.138, not measured.

## Decision

### Where state lives

A `Session` owns a cookie jar and a cache. Both are replaceable components ([ADR 0019](0019-replaceable-components-and-image-decoders.md)) behind small protocols, `CookieStore` and `CacheStore`, and both are optional: `Session(cookies=None)` sends and stores nothing, as net 1 did, and `Session(cache=None)` stores nothing. Left out, a new `CookieJar()` and `MemoryCache()` are made. A failure in a replacement is a `NetworkError`; no built-in one is tried after it. This replaces ADR 0035's "a `Session` holds only settings and the scheme registry": the two stores are thread-safe on their own, and no lock is held while a handler or a progress callback runs.

`CacheStore` only keeps responses. The rules of RFC 9111 stay in `net`, so a disk cache does not have to repeat them.

Cookies and the cache apply to `http:` and `https:` URLs, per redirect hop, whatever handler answers them. A handler reports the headers with `FetchContext.headers_received` before it reads the body, so a body that fails or is cancelled loses no cookie and still invalidates.

### The request context cookies need

`Request` gets two fields, so net 1's callers are unchanged:

| Field | Meaning | Default |
| --- | --- | --- |
| `navigation` | A top-level navigation, not a subresource. | `True` |
| `document_url` | The document that made the request: the page that was navigated from, or the top-level document of a subresource. | `None` |

`session.fetch(url)` is therefore an address typed by the user: same-site, with `Strict` cookies. `Session.loader(document_url)` makes subresource requests for that document, and the browser process binds that URL itself ([ADR 0021](0021-sandboxed-engine-process.md): the engine process is not trusted to name it). A subresource with no document URL, and one of a `file:` or `data:` document, is cross-site to everything.

A site is the scheme and the registrable domain (the host itself for IP addresses, single-label hosts and public suffixes), so `http:` and `https:` are different sites, as in Chrome. A navigation's top-level site is the site of the URL being asked, recomputed at every redirect hop; a subresource's is its document's. As in Chrome, the earlier URLs of a redirect chain do not count.

### Cookies

- `SameSite` applies when a cookie is sent and when it is set. A cross-site subresource sends only `SameSite=None` cookies and may set only those. A navigation may set any.
- A cross-site navigation sends `Lax` cookies for safe methods (`GET`, `HEAD`, `OPTIONS`, `TRACE`) and no `Strict` ones. A cookie that named no `SameSite` is `Lax`, except that, as in Chrome ("Lax+POST"), it is also sent with a cross-site top-level `POST` in the first two minutes of its life.
- `Secure` cookies are sent only over `https:` and cannot be set over `http:`. Chrome also treats `http://localhost` as secure; we do not.
- Cookie prefixes: `__Secure-`, `__Host-`, and Chrome's `__Http-` and `__Host-Http-`, matched without case.
- Limits, as in Chrome: 4096 bytes of name and value, 1024 of an attribute value, a life of at most 400 days, 180 cookies for a site (150 are kept when it is passed) and 3,300 in all (3,000 kept). Excess cookies go expired first, then the least recently used ones without `Secure`, then those with it; Chrome's `Priority` attribute is ignored, and the 50 most recently used of a site are kept. Chrome's global limit is soft (cookies used in the last 30 days stay); ours is hard, because memory must be bounded.
- A cookie that replaces one of the same name, domain and path keeps the creation time if its value is the same (Chrome), so its place in the header stays.
- `Expires` follows the RFC's date algorithm and is corrected by the server's `Date`, as in Chrome.
- Ours, not Chrome's: a cookie whose host is over 255 characters or whose default path is over 1024 is refused, to bound memory.

### Third-party cookies are blocked by default

A cookie is third-party when the request's site differs from the top-level site. Chrome 158 sends such cookies; Firefox partitions them and Safari blocks them. We block them: neither sent nor stored. Today `net` loads only images, style sheets and fonts across sites, where third-party cookies serve mostly to follow the user around, and nothing on screen depends on them. `Session(third_party_cookies=True)` gives Chrome's behaviour. This must be looked at again when frames and scripts arrive, since some sign-in flows need them.

`Partitioned` cookies (CHIPS) are supported: they are stored under the top-level site, returned only under it, and allowed although third-party cookies are blocked. Chrome's extra "cross-site ancestor" bit is not kept, as there are no frames.

### The public suffix list

A `Domain` attribute must be checked against the public suffix list, or `Domain=co.uk` sets a cookie for every British site. The standard library has no copy, so we ship one: `net/data/public_suffix_list.dat.gz`, made from <https://publicsuffix.org/list/public_suffix_list.dat> by `tools/update_public_suffixes.py`, which keeps the rules of both the ICANN and the private section (as Chrome does for cookies), encodes their labels as `net` encodes host names, and records the version of the list in the first line. It is under the MPL 2.0, named in `THIRD_PARTY_NOTICES` and checked by `tests/test_package.py`. It is updated by running the script and committing the result, at least at each release; `net` never downloads it. A name that no rule matches has its last label as public suffix.

### The HTTP cache

A private cache, following RFC 9111:

- Only responses to `GET` are stored: with a status cacheable by default (200, 203, 204, 300, 301, 308, 404, 405, 410, 414, 501) or with explicit freshness, not `no-store` in the request or the response, and only if they are fresh or have a validator. 206 and `Vary: *` are never stored.
- Requests with an `Authorization` or `Cookie` header of the caller's own are neither answered from the cache nor stored. RFC 9111 restricts this for shared caches only, and Chrome caches them, but our key does not name the credentials and a library user may send different ones for one URL. Cookies of the jar do not have this effect (a response that depends on them says `Vary: Cookie`). Conditional and `Range` headers of the caller's also bypass the cache.
- A `GET` with a body bypasses the cache, since the key does not name it.
- A request's own `no-cache`, `max-age` and (without `Cache-Control`) `Pragma: no-cache` are obeyed as RFC 9111 says.
- Freshness is Chrome's: `no-cache`, `no-store` or `Pragma: no-cache` (even with `immutable`) give none; else `max-age`, else `Expires` minus `Date`, else for 200 and 203 a tenth of `Date` minus `Last-Modified` (not with `must-revalidate`), else for 300, 301, 308 and 410 for ever. An invalid `max-age` is ignored and an invalid `Expires` means stale.
- A stale entry with an `ETag` or `Last-Modified` is revalidated; a `304` updates the headers (not those that describe the stored body) and the stored body is returned. A failed revalidation is an error: nothing stale is served. `stale-while-revalidate` is not done, as nothing runs in the background.
- `Request.cache` is `"default"`, `"no-store"` (bypass), `"reload"` (from the network, then stored) or `"no-cache"` (revalidate, except a fresh `immutable` response: RFC 8246's rule; Chrome 158 has its `immutable` support switched off).
- One response per URL and partition; a `Vary` mismatch is a miss. A response that varies on more than 100 names is not stored. `Set-Cookie` is never stored, so a hit sets no cookie.
- A successful unsafe request removes what is stored for the URL.
- `MemoryCache` holds 32 MiB, counting bodies, headers, URLs and a fixed cost per entry, evicts the least recently used, and takes no entry over an eighth of the budget.

### Cache partitioning

As Chrome does, the key holds the top-level site as well as the URL, so a site cannot learn from timing what another has loaded. Documents without a site (`file:`, `data:`) share one partition.

### Progress

A hit reports a `fetch` like any other, and its events have `cached=True` (`ProgressEvent` gets that field, `False` by default). `Response.from_cache` says the same. A `304` counts as from the cache.

### Persistence

Both stores are in memory. A disk store needs: from the jar, every cookie with all its fields including creation, last access and partition (`cookies()` gives them, `add()` restores them), and knowing which are session cookies (`expires is None`), which are dropped at the end of a session; from the cache, only the `CacheStore` protocol, whose entries are plain data (status, headers, body, request and response times, the `Vary` values).

## Consequences

- Logins and preferences last as long as the `Session`.
- One session is one browser profile. A program that fetches for several users needs a session each.
- The public suffix list goes out of date between releases.
- Blocking third-party cookies departs from Chrome.
