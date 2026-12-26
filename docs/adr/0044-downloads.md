# 0044. Downloads: streaming bodies and a download manager

- Status: Accepted
- Date: 2026-12-26

## Context

`net.Session.fetch` returns a body complete in memory, at most 64 MiB (`DEFAULT_MAX_BODY`), under a deadline of 300 s for the whole fetch ([ADR 0035](0035-fetching-with-net.md)). The navigator saved what it could not show from that body, inside the navigation: a larger file failed, nothing showed progress, nothing could cancel it, and the tab was busy until it was done. `<a download>` was not read.

Pages run in locked engine processes that cannot write files ([ADR 0021](0021-sandboxed-engine-process.md)), so downloading is the browser process's work, in `net` and `driver`.

## Decision

### `Session.open`: the head first, then the body

`Session.open(request)` does everything `fetch` does up to the final response's headers (redirects, cookies, cache) and returns a `ResponseStream`. The caller reads `stream.response` (status, headers, final URL) and then takes the body once:

- `stream.read()` returns the `Response` that `fetch` would have returned, under the same limits and time limits, and stored by the cache. `fetch` is `open` and `read`.
- `stream.save(sink)` writes the decoded body to `sink.write` a piece at a time.

A `sink=` argument to `fetch` was the other choice. It would have made the caller decide where a body goes before it has seen the headers, or take a callback from inside `net` to choose, and the decision to download is taken on another thread from the one that does the writing. A stream is an object that can be handed over.

For a streamed body:

- **No total deadline.** `connect` and `total` still bound the way to the headers; after them only `idle` (60 s without a byte) applies, so a slow but alive transfer of any length finishes. A server that sends a byte a minute holds a connection until the user cancels.
- **No size limit**, unless `save(limit=)` gives one.
- **Never cached**, and what the cache held for the URL is dropped. A body that came from the cache can be saved from memory.
- Progress is one `fetch` work of its own, with `done` in bytes as sent, from the start of the resource, and `total` from `Content-Length`. The callback stops it, at most 0.1 s after the last report; the sink may also raise at any piece, and its exception is passed on unchanged.
- Cookies are stored when the headers arrive, as for any response.

`data:` URLs, and the schemes a program registers, are read whole under the normal limit and then saved from memory. `file:` was too at first; see "Downloads 3".

### `Content-Encoding`

`save` decodes `gzip` and `deflate`, with one exception: a body whose only coding is `gzip` or `x-gzip` and whose type is `application/gzip` or `application/x-gzip` is kept as sent, since that is the file (a server that sets both headers for a `.tar.gz` on disk). Chrome 158 has no such rule: measured on 2026-12-26 with headless Chrome against a local server, it decodes every gzip-coded download, with these types and `.gz` or `.tgz` names too, and leaves a file named `.tar.gz` that is a tar. We depart from it because the bytes that match the name and the published checksum are the more useful ones. `read` is unchanged and decodes.

### Resuming

`Session.open(request, offset=N, validator=V)` sends `Range: bytes=N-`, `If-Range: V` and `Accept-Encoding: identity`. A `206` whose `Content-Range` starts at N and reaches the end gives a stream with `offset == N`; a `200` gives `offset == 0` and the whole resource; anything else is a `NetworkError`. `stream.validator` is the strong `ETag`, else `Last-Modified`, and `None` when the body is decoded or the server says `Accept-Ranges: none`.

### The download manager

`driver.Downloads` is one object for the browser, in the browser process, importing `utils` and `net`. Each running download has its own thread (at most 4; more wait), and events reach the caller's `selectors` loop through a wake-up pipe, as the navigator's do. A separate object, not part of the navigator, because a download outlives the page and the tab that started it.

- The navigator opens every document with `Session.open`, decides from the headers (the types it shows, `Content-Disposition: attachment`, a `download` request) and hands the stream over. No second request. `Navigator(downloads=)` still means the directory of its own saving, which remains for callers without a manager: read whole, then saved (`--dump` passes `save=False` and saves nothing).
- Files are written to `NAME.part` and given their name with `link`, which never replaces (where hard links are not possible, an exclusively made empty file is renamed over). No execute bit.
- `retry` resumes with the range request above when the partial file and a validator are there; a `416` or a `200` starts over. A download answering a `POST` is not retried, as a form is not sent twice.
- `<a download>` counts only for `data:` URLs and the document's origin, as in browsers. The page says so in its navigation request (`download`, optional in the sandbox's `REQUEST`), and the navigator checks the origin again after redirects.
- A download not asked for by the user (a refresh, or `load(user=False)`) counts against 3 in a row for each tab. Chrome asks before "multiple downloads"; we refuse, as a prompt per tab is more interface than a backstop is worth while there are no scripts.

## Downloads 3

### `file:` bodies stream

`Session.open` leaves a `file:` body in the open file, so `save` copies a file of any size in 64 KiB pieces, with no time limit, `total` from the file's size, and the progress callback and the sink able to stop it at a piece (the callback at most every 0.1 s). `read` and `fetch` keep the body limit. A `file:` handler that a program registered is called as before. The policy did not move: `Session.loader` refuses a `file:` URL to any document that is not one, a redirect to `file:` is refused, and the navigator refuses a web page's request for one; `open`, like `fetch`, is the program's own call and reads what it is given.

Resuming is supported, as seeking is all it takes. A `file:` response has an `ETag` of the inode, size and modification time, and a request with `Range: bytes=N-` whose `If-Range` is that value is answered with a `206` (a `416` when N is at or past the end); a file that changed is answered from the start. So `retry` resumes a copy. A file that says it is empty, as some in `/proc` do although they are not, is still read whole and cannot be resumed.

`data:` stays read whole: its body is already in memory in the URL, whose size bounds it.

### Error statuses without a manager

A navigator without a manager saved a response it did not show whatever its status. An error status is now a `failed` event (`HTTP status 404`) and no file, as the manager does. `--dump` never saved (`save=False`); it now names the status.

### A download link opened in a new tab

Measured on 2026-12-26 in headless Chrome 158 (DevTools `Input.dispatchMouseEvent`, a local server): a middle click or Ctrl+click on a same-origin `<a download>` downloads the file under the suggested name and opens no tab; on a cross-origin one it opens a tab; one that redirects to another origin navigates the tab the link is in; an error status cancels the download and leaves the page. So the shells do not open a tab for such a link: they load a request with `download` in the current tab's navigator, as a plain click does. The page tells them with `hover_download` (the pointer's reaction) and `focus["download"]` (for Ctrl+Enter), both optional in the sandbox's messages and given only for `data:` and same-origin links.

Unlike Chrome, this load replaces a navigation still in progress in that tab, as a click on a download link already did (measured: with a navigation pending, Chrome downloads and the navigation still commits).

## Downloads 2

### Pause and resume

`Downloads.pause(id)` stops the attempt, drops the connection and keeps the partial file and its validator; `resume(id)` asks for the rest with the same range request as `retry`, and starts over on a `200` or without a validator. A new attempt never begins before the old one's thread has ended, since that thread may still be writing to the file.

Chromium's `DownloadItemImpl::Pause` only pauses the running job, from which we infer (not measured) that it keeps the connection and needs a range request only when that is lost. We close it, so that a paused download holds no thread and no server and behaves the same before and after a restart. The price is that a download without a validator starts over, which the list says (`resumable`, "will start over"). Pausing is allowed for it anyway: the user asked for the transfer to stop. A download answering a `POST` is not paused: the form is not sent twice, so it could never go on.

Resuming posts `download_started` again, as `retry` does.

### A quit that does not wait

`net` connects a non-blocking socket and runs the TLS handshake without blocking, waiting in steps of 0.1 s that ask the progress callback, under the one `connect` limit for both. A host name is looked up on a thread of its own when there is a callback, and left behind if the fetch is stopped (`getaddrinfo` cannot be interrupted). So `cancel`, `pause` and `close` end a download within about a tenth of a second wherever it is. The thread costs about 0.15 ms for each new connection to a named host; IP addresses need none.

### The list is kept

`Downloads(state=PATH)` saves the list as JSON after each change of state, not on progress: written to a temporary file beside it and renamed over, mode `0600`, in a directory made `0700`, at most 100 entries (the oldest finished ones go first) and 1 MiB. The shells use `$XDG_STATE_HOME/fastenough/downloads.json` (else `~/.local/state`). Without a path the list is in memory, as before. A `data:` URL or one over 4,096 characters is not kept whole, so that entry cannot be retried.

The file is input. One that is over 1 MiB, not JSON or not the expected shape is renamed with `.bad` added, with a warning, and the list starts empty. A download's file is a plain name in a recorded directory; the partial file is that name with `.part`, never a path read from the file, and is taken up only by an entry that was saved as having one, the first to claim it. Appending opens it with `O_NOFOLLOW` and requires a plain file of the expected size.

**Two browsers** share one file. With last writer wins, the second would offer the first one's running downloads as paused, and both could append to one file. So the first holds an `flock` on `downloads.json.lock` (a file of its own, as saving replaces the list), and the second keeps its list in memory and says so. On Windows there is no lock and the last writer wins.

`close` keeps the partial file of a running or paused download that is resumable (a validator, not a `POST`) and saves it as `paused`; the others are cancelled and their partial files deleted, and so are those of failed ones. Nothing starts by itself at the next start. There, a `paused` entry whose partial file is gone has `failed`, a finished one whose file is gone is `deleted`, and one saved as running (the browser was killed) is `paused` if it can be, else `failed`.

### Where a file came from

A finished file gets the extended attributes `user.xdg.origin.url` (the URL after redirects) and `user.xdg.referrer.url` (cut as the `Referer` header is), where the file system has them. A URL with credentials or a `data:` URL is left out. Chrome does not: a download by headless Chrome 158.0.8127.107 on 2026-12-26, on a file system that takes user attributes, had none, and `QuarantineFile` in Chromium's `components/services/quarantine/quarantine.cc` (main) does nothing on Linux. We write them as freedesktop's convention has it. They carry addresses along with the file, secrets in a query string included.
