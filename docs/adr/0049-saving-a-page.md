# 0049. Saving a page

- Status: Accepted
- Date: 2026-12-27

## Context

Neither shell could keep a page. The engine process cannot write files (ADR 0021, `RLIMIT_FSIZE=0`), and the page driver does not navigate or fetch (ADR 0043).

What Chrome 158 on Linux does was measured by saving local test pages with its own save dialog answered by a stand-in file chooser portal on a private D-Bus:

- Ctrl+S offers "Webpage, HTML Only", "Webpage, Single File" (MHTML) and "Webpage, Complete".
- **HTML only** writes the bytes the server sent, unchanged.
- **The default name** of an HTML page is its title with `/ : ? * " < > |` as `_`, white space collapsed and a leading dot as `_`, plus `.html`, at most 255 bytes. Without a title it is the last part of the URL without its ending (`notitle.php?a=1` gives `notitle.html`), else the host. An image or a text file keeps the URL's name (`img.php`).
- **Complete** writes `NAME.html`, serialized from the DOM in the document's own encoding, and a folder `NAME_files`. It adds `<!-- saved from url=(NNNN)URL -->` after the doctype and a `<meta http-equiv="Content-Type">` at the start of `<head>`, comments out `<base>` and writes `<base href=".">`.
- It saves and rewrites to `./NAME_files/...`: `img src`, `input type=image`, `body background`, `link rel=stylesheet` and `rel=preload`, `script src`, `iframe src` (the frame's document is saved and rewritten too), `object data`. Lazy images are included.
- It makes links absolute: `a href`, `form action`, `link rel=icon`, `canonical` and alternate style sheets.
- It leaves as written, so that they no longer work in the copy: `srcset` (on `img` and `source`, so an image shown through it is broken), `video poster` and `src`, SVG `image href`, `style` attributes, `<style>` text, and **everything inside saved style sheets**: `url()`, `@import` and fonts are neither rewritten nor saved.
- Names in the folder are the URL's last path part without the query, percent-decoded, `saved_resource` when empty, the `Content-Disposition` name when there is one, and `name(1)` for a second one, compared without case. No ending is added for the type (only frames get `.html`), so a `load.php` or extensionless style sheet does not apply when the copy is opened from disk (checked).
- A resource that failed to load is rewritten to a local file that is not there.

## Decision

### Two kinds, no MHTML

"HTML only" and "complete". A page that is not HTML (an image, a text file) saves as its own file, whichever is chosen.

### The document is not asked for again

The navigator holds the response of the page shown, and `Navigator.page_source()` gives its bytes, URL, type and title to the browser process. A `POST` result or a `no-store` page is saved as it was received. The bound is the session's `max_body` (64 MiB): a larger page does not load at all. There is nothing to save without a page, for an error page or for `about:`; a page with an error status that came with its own body is saved, and a `file:` page is copied.

### A save is a download

`driver.Downloads.save()` writes on a download thread into the downloads folder, under the rules of ADR 0044: never over a file, `NAME.part` until done, one entry in the list, which can be cancelled. Its method is `"SAVE"`, so it is never requested, paused, resumed or retried, also after a restart, when an unfinished one is listed as failed. A save that fails or is cancelled deletes what it made. A complete save makes `NAME_files` itself with an exclusive `mkdir`, so it never writes into a folder or through a link that was there, and writes the document last.

### The engine describes, the browser process fetches and names

`PageSession.describe_for_saving()` returns the document and each style sheet as text with every reference to a file left out, the position of each, and the list of URLs. The engine writes everything else, absolute URLs for plain links included, so there is no placeholder that page content could imitate. The browser process (`driver/save.py`, which loads no engine module) fetches, names the files and puts the names in.

The engine is not trusted. Each URL is fetched only as the page itself may load it: the navigator's `check` and `Session.loader()` for the page's own URL, so a web page cannot have `file:` copied, cookies and referrer are those of the page's own subresources, and only `http:`, `https:` and `file:` are fetched. What the page was already given is not asked for again. Every file name is made in the browser process from the URL and the type: no separators, control or reserved characters, hidden files or device names, at most 100 bytes. The sandbox client bounds the answer (192 MiB of text), and at most 2000 files and 256 MiB are saved.

### What the complete copy holds, and where it differs from Chrome

As Chrome: the same elements are saved, links are made absolute, scripts are saved although this browser does not run them, fonts are not saved, and files are named from the URL.

Different, each because Chrome's copy would not work:

- Style sheets are rewritten: `@import` sheets are saved, and `url()` images that the page loaded are saved. Other `url()`s, fonts included, become absolute. The same is done for `<style>` and `style`.
- `srcset`, `sizes` and `<picture>` sources are replaced by the one image shown (`srcset` keeps its density when it is not 1).
- A file gets the ending of its type when its name lacks it (`load.php.css`).
- What could not be saved stays a link to the web, and the download says how many (`missing`).
- `video poster` and `src`, SVG references and other unsaved references become absolute.
- `<base>` loses its `href`; no comment is kept. `integrity` and `crossorigin` go from saved references, and a `content-security-policy` `meta` is dropped, since either can keep a copy from its own files.
- The copy is UTF-8, and local links are percent-encoded.

Short of Chrome: **frames are not saved** (`iframe src` stays a link; this engine does not load frames), `object` is saved only when its `type` says it is an image, and `Content-Disposition` names of subresources are not used.

### Shells

Ctrl+S in the window, or "Save page as" in the menu; `s` or Ctrl+S in the terminal browser, or "Save page as" in its menu. There is no file chooser yet (a portal chooser is a later step): a small choice asks HTML only or complete, with the last answer of the session chosen. The file goes to the downloads folder and the shell says where.

## Consequences

Saving a page costs one engine call and no request for the document. Saving while a page still loads leaves what has not arrived as links. A browser killed during a complete save leaves its folder behind (the entry is listed as failed, and removing it deletes only the `.part` file). The saved document is what the DOM holds, so text typed into fields is not in it, as in Chrome.

## Checked

A local test page and the English Wikipedia article on Python were saved both ways from the window and the terminal (2026-12-27).

- Our screenshot (the first 1280x768) of each complete copy was the same as of the original.
- Chrome 158 with no network (`--host-resolver-rules="MAP * ~NOTFOUND"`) showed the complete Wikipedia copy with its style and images. Missing in the top 2000 px were the icons that the style sheets name (left on the web, as decided above) and parts that scripts build, such as the choices under "Appearance".
- The HTML-only Wikipedia copy opened from disk has no style and lacks images: its addresses are relative to the server. That is what "the document as it came" means.
- On the test page Chrome used a fallback font in the copy (fonts are not saved, and a `file:` page may not load them from a server without CORS headers). It also applied a style sheet that it had ignored in the original for its `Content-Type`: we apply such a sheet and save it as `NAME.css`.
