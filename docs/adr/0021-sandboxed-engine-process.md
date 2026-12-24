# 0021. The engine runs in a sandboxed process

- Status: Accepted
- Date: 2026-12-14
- Amended by: [0043](0043-page-driver-and-front-ends.md) (the browser process sends font bytes from an index built before locking; the browser's own HTML controls render in a locked controls process; the messages are the API of `fastenough.driver`)

## Context

A browser runs on input written by strangers. The question is what a page can reach when some part of the engine has a hole, and today the answer is everything the user can: files, network, other programs. [architecture.md](../architecture.md) therefore says that the browser is not safe for untrusted sites, and leaves open when to introduce isolation. [modules/ui.md](../modules/ui.md) leaves open whether the engine runs in a thread or in a process. The goal of running Google Search and Gmail needs scripts and logins, so both questions need an answer before the first shell and the first script.

Where code execution could come from:

- **Scripts.** The largest risk by far. A script that gets hold of any ordinary Python object can usually walk from it (`__class__`, `__globals__`) to `os`. Python has no safe way to run hostile code inside a process: restricted `exec`, audit hooks and subinterpreters are not security boundaries.
- **Deserialization.** `pickle.loads` runs code chosen by whoever wrote the data.
- **Native code.** Our parsers are pure Python, so the memory corruption behind most browser exploits does not apply to them. `zlib` and `expat` in the standard library, decoders supplied by the caller ([ADR 0019](0019-replaceable-components-and-image-decoders.md)) and native JavaScript engines ([ADR 0005](0005-pluggable-js-engine-interface.md)) are C or C++.

A prototype on Linux, using only `ctypes` from the standard library, locked a child process with Landlock and seccomp and rendered a saved Hacker News page in it. Opening files, sockets, new programs and forks failed afterwards. Locking took 0.2 ms, starting the child with the engine and its fonts 0.3 s, sending 1024 by 768 pixels back 0.8 ms, and the pixels were the same as without the sandbox.

## Decision

### Two kinds of process

The browser is one trusted process and one or more engine processes.

| | Browser process | Engine process |
| --- | --- | --- |
| Runs | `ui`, `net`, cookies, storage, downloads, settings | `dom`, `css`, `renderer`, `js`, `webapi` |
| Touches page content | never parses it | parses, lays out, paints and runs it |
| Files, network, other programs | yes | none |

The whole engine is isolated, not only the parsers. The parsers are the part least likely to be exploited, and their result, a tree of Python objects, would have to come back into the process we want to protect.

The first version has one engine process per tab, and a new one when the tab moves to another site. This is simpler than one per site, and has a known gap: a frame from another site shares the process of the page around it, so a taken-over engine can read both. One process per site, frames included, is the goal and has to exist before logins are supported.

### Messages

The processes talk over pipes. A message is a length, a JSON object and optionally raw bytes.

- **Never `pickle`**, in either direction, and so not `multiprocessing` queues or `Connection.send` and `recv`.
- The browser process treats every message as hostile. It checks the type, the fields and the sizes against a fixed list, and ends the engine process at the first invalid one. It does not guess what was meant.
- To the engine: the document's bytes and URL, responses to fetches, the viewport, input events, cancel.
- From the engine: fetch requests, pixels as raw RGBA or text cells, titles, links and the like, progress events (with the error as text, since exceptions do not cross).
- Pixels come back decoded. The browser process never decodes an image from a page.
- Text that reaches a terminal is cleaned in the browser process, because a taken-over engine can send anything.

### The browser process decides what is fetched

The `loader=` of the engine sends a request and waits for the answer. The browser process applies the rules, since checks inside the engine mean nothing once it is taken over:

- A page from the web cannot load `file:` URLs.
- The process is bound to the site of its tab when it starts. Cookies and storage are looked up by that site, not by what the engine says it is, and `HttpOnly` cookies are never sent to it. With one process per tab, the browser process cannot tell a frame's requests from the page's, so a frame from another site gets neither cookies nor storage.
- A response that the same-origin rules hide from the page is not handed to the engine for a script to read.

### Locking

The engine process imports what it needs, loads the user-agent sheet and the bundled fonts, locks itself, and only then says that it is ready. No page content is sent before that. It starts with a clean environment, since variables may hold secrets, and inherits no open files but its pipes. Lazy imports and lazy file reads no longer work after locking, so a test runs the whole engine locked.

| System | Means | State |
| --- | --- | --- |
| Linux | Landlock for files, a seccomp filter that allows a list of system calls and refuses the rest, `no_new_privs` | prototype, with a list of refused calls |
| macOS | `sandbox_init` (deprecated, still used by browsers) | not tried |
| Windows | AppContainer, restricted token, job object | not tried, the most work |

All of them are reachable with `ctypes`, so [ADR 0002](0002-pure-python-and-dependency-policy.md) holds. `resource.setrlimit` or a job object limits memory, so that one page cannot take the whole machine.

**No sandbox, no web pages.** The lock reports what it could apply. The minimum is that the engine process cannot open files, use the network or start programs, by whatever means the system has. Without it the browser refuses to open web pages and says why. A setting, off by default, allows them anyway, and while it is on the browser keeps showing that pages run unprotected. It is a setting and not a question on the first page, because a question is clicked away.

### A module of its own

A new top-level module, `fastenough.sandbox`, holds both halves: `lock`, which restricts the current process and needs only `utils`, and the engine host with its client, which speak the messages above. Library users who render pages they do not trust can use it without a browser. Nothing in `dom`, `css`, `renderer` or `js` depends on it, and calling them directly works as before.

The dependency table of [ADR 0003](0003-module-boundaries-and-dependency-direction.md) gains one row: `sandbox` may import `utils`, `css`, `dom`, `renderer`, `js` and `webapi`. The client half must not import the engine, so that the browser process does not load it.

### Rules for scripts

They hold with and without the sandbox, which is the second line of defence and not a replacement:

1. A script never holds a Python object, only values of the engine's own types. A host object exposes the properties listed in its specification and never falls back to `getattr`.
2. Text from a page is never turned into Python source for `exec`, `eval` or `compile`. If compiling scripts to Python is ever wanted for speed, it needs its own ADR.

## Consequences

- The thread-or-process question is settled: a process. The window stays responsive during long work, Stop can end a page that does not react, and a crash takes one tab with it.
- [ADR 0020](0020-progress-reports-and-cancellation.md) stays as it is. Events are turned into messages, and a cancel message is seen by the callback at the next report. After a short wait the process is ended instead.
- Each engine process costs about 0.3 s to start and its own memory. One can be kept ready in advance. The memory per process has to be measured before deciding how many may run.
- The engine's results have to be expressible as messages. Features that reach back into the page (find, selection, form values, accessibility) each need one.
- Image decoders and JavaScript engines supplied by the user run inside the engine process, so they must be named by import path and loaded before locking, instead of being passed as objects.
- The sandbox limits the damage and does not remove it. A taken-over engine still sees the page it shows, and can send requests as that site.
- Debugging gets harder. For development the engine can run inside the browser process, under the same setting as a missing sandbox.
- The browser opens no web pages by default on systems whose sandbox is not written yet, so a shell for macOS or Windows is of little use before its lock exists. Using the modules as a library, and `tools/render.py`, is not affected.
- A hole in the kernel, or in the browser process's handling of messages, defeats all of this. The message code should stay small and be fuzzed.

## Order of work

1. This decision, with the rules for scripts in `docs/modules/js.md`.
2. `sandbox.lock` for Linux, with an allow list for x86-64 and ARM64 and the test that runs the engine locked.
3. The messages, the host and the client, with the first shell.
4. One process per site, before logins are supported.
5. macOS and Windows, together with their shells.

Until step 3 is done, the browser is not safe for untrusted sites, and the documentation keeps saying so.

## Alternatives considered

- **Isolating only the DOM and CSS parsers.** See above: it protects the safest part, and sending trees back costs time and opens a new way in.
- **Threads.** They keep the window responsive, but protect nothing, and the engine would hold the interpreter lock most of the time.
- **Subinterpreters.** They share the process, so any escape reaches everything.
- **Containers, bubblewrap or a virtual machine.** Stronger in places, but they are separate programs that have to be installed, against "`pip install` is enough". Users can still wrap the whole browser in one.
- **Running the engine in WebAssembly.** CPython compiled to WebAssembly would be a strong boundary, but needs a WebAssembly runtime as a dependency and is several times slower.
