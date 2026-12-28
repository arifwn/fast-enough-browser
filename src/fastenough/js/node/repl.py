"""Node-compatible interactive REPL (``python -m fastenough.js`` / ``-i``)."""

from __future__ import annotations

import heapq
import os
import re
import selectors
import signal
import sys
import threading
from collections.abc import Sequence
from typing import Any

import fastenough.js.api as js

from .runtime import NODE_VERSION, ProcessExit, Runtime

try:
    import readline as _readline
except ImportError:
    _readline = None  # type: ignore[assignment]

__all__ = [
    "HELP_TEXT",
    "ReplSession",
    "is_incomplete_input",
    "start_repl",
]

PROMPT = "> "
CONTINUATION_PROMPT = "... "
CTRL_C_EXIT_HINT = "(To exit, press Ctrl+C again or Ctrl+D or type .exit)"

HELP_TEXT = """\
.break    Sometimes you get stuck, this gets you out
.clear    Alias for .break
.editor   Enter editor mode
.exit     Exit the REPL
.help     Print this help message
.load     Load JS from a file into the REPL session
.save     Save all evaluated commands in this REPL session to a file

Press Ctrl+C to abort current expression, Ctrl+D to exit the REPL"""

_AWAIT_WORD = re.compile(r"\bawait\b")
_STMT_STARTERS = (
    "const ",
    "let ",
    "var ",
    "function ",
    "function*",
    "async ",
    "class ",
    "if ",
    "if(",
    "for ",
    "for(",
    "while ",
    "while(",
    "do ",
    "do{",
    "switch ",
    "switch(",
    "try ",
    "try{",
    "throw ",
    "return ",
    "return;",
    "break",
    "continue",
    "debugger",
    "{",
)
_REGEX_PREV_CHARS = set("([{:;,=?&|^~!+-*%<>")
_REGEX_PREV_WORDS = {
    "return",
    "throw",
    "case",
    "in",
    "of",
    "typeof",
    "void",
    "delete",
    "await",
    "yield",
    "else",
    "do",
    "new",
}


_REPL_SETUP_JS = """(requireBuiltin, builtinModules, warn) => {
  const define = Object.defineProperty;
  let last = undefined;
  let lastError = undefined;
  let lockedLast = false;
  let lockedError = false;

  define(globalThis, '_', {
    configurable: true,
    enumerable: false,
    get() { return last; },
    set(value) {
      if (!lockedLast) {
        lockedLast = true;
        warn('Expression assignment to _ now disabled.');
      }
      define(globalThis, '_', {
        configurable: true, enumerable: false, writable: true, value,
      });
    },
  });

  define(globalThis, '_error', {
    configurable: true,
    enumerable: false,
    get() { return lastError; },
    set(value) {
      if (!lockedError) {
        lockedError = true;
        warn('Expression assignment to _error now disabled.');
      }
      define(globalThis, '_error', {
        configurable: true, enumerable: false, writable: true, value,
      });
    },
  });

  for (const name of builtinModules) {
    if (name.includes('/') || name === 'module' ||
        name === 'process' || name === 'console') {
      continue;
    }
    define(globalThis, name, {
      configurable: true,
      enumerable: false,
      get() {
        const value = requireBuiltin(name);
        define(globalThis, name, {
          configurable: true, enumerable: false, writable: true, value,
        });
        return value;
      },
      set(value) {
        define(globalThis, name, {
          configurable: true, enumerable: false, writable: true, value,
        });
      },
    });
  }

  return {
    setLast(value) { if (!lockedLast) last = value; },
    setLastError(value) { if (!lockedError) lastError = value; },
  };
}
"""


def _write_line(stream: Any, text: str = "") -> None:
    safe = text.encode("utf-8", "replace").decode("utf-8")
    stream.write(f"{safe}\n")
    stream.flush()


def _is_tty(stream: Any) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _should_color(runtime: Runtime) -> bool:
    if runtime.env.get("NO_COLOR"):
        return False
    force = runtime.env.get("FORCE_COLOR", "")
    if force and force not in ("0", "false"):
        return True
    return _is_tty(runtime.stdout)


def is_incomplete_input(realm: js.Realm, source: str) -> bool:
    """Return ``True`` if ``source`` fails to parse only because it hit EOF."""
    stripped = source.strip()
    if not stripped:
        return False
    candidates = [source]
    if stripped.startswith("{") and not stripped.endswith("}"):
        candidates.append(f"({source}")
    for candidate in candidates:
        try:
            realm.compile_module(candidate, url="REPL")
            return False
        except js.ThrownError as error:
            if error.name != "SyntaxError":
                continue
            msg = error.message
            if msg.startswith("unexpected end of input"):
                return True
            if msg in ("unterminated comment", "unterminated template"):
                return True
            if msg in (
                "unterminated string",
                "invalid escape sequence",
            ) and source.rstrip("\r\n").endswith("\\"):
                return True
    return False


def _skip_string(source: str, pos: int, quote: str) -> int:
    n = len(source)
    pos += 1
    while pos < n:
        ch = source[pos]
        if ch == "\\":
            pos += 2
            continue
        if ch == quote:
            return pos + 1
        pos += 1
    return n


def _skip_regex(source: str, pos: int) -> int:
    n = len(source)
    pos += 1
    in_class = False
    while pos < n:
        ch = source[pos]
        if ch == "\\":
            pos += 2
            continue
        if ch == "[":
            in_class = True
        elif ch == "]":
            in_class = False
        elif ch == "/" and not in_class:
            pos += 1
            while pos < n and source[pos].isalpha():
                pos += 1
            return pos
        elif ch in "\n\r":
            return pos
        pos += 1
    return n


def _skip_template(source: str, pos: int) -> int:
    n = len(source)
    pos += 1
    while pos < n:
        ch = source[pos]
        if ch == "\\":
            pos += 2
            continue
        if ch == "`":
            return pos + 1
        if ch == "$" and pos + 1 < n and source[pos + 1] == "{":
            pos += 2
            depth = 1
            while pos < n and depth > 0:
                inner = source[pos]
                if inner in ("'", '"'):
                    pos = _skip_string(source, pos, inner)
                elif inner == "`":
                    pos = _skip_template(source, pos)
                elif inner == "/" and pos + 1 < n and source[pos + 1] in ("/", "*"):
                    pos = _skip_comment(source, pos)
                elif inner == "{":
                    depth += 1
                    pos += 1
                elif inner == "}":
                    depth -= 1
                    pos += 1
                else:
                    pos += 1
            continue
        pos += 1
    return n


def _skip_comment(source: str, pos: int) -> int:
    n = len(source)
    if source[pos + 1] == "/":
        end = source.find("\n", pos + 2)
        return n if end == -1 else end + 1
    end = source.find("*/", pos + 2)
    return n if end == -1 else end + 2


def _split_top_level_statements(source: str) -> list[str]:
    """Split ``source`` on top-level ``;`` and newlines (depth 0)."""
    statements: list[str] = []
    n = len(source)
    pos = 0
    start = 0
    depth = 0
    last_token = ""
    while pos < n:
        ch = source[pos]
        if ch in ("'", '"'):
            pos = _skip_string(source, pos, ch)
            last_token = "str"
            continue
        if ch == "`":
            pos = _skip_template(source, pos)
            last_token = "str"
            continue
        if ch == "/" and pos + 1 < n and source[pos + 1] in ("/", "*"):
            pos = _skip_comment(source, pos)
            continue
        if ch == "/" and (last_token in ("", "op") or last_token in _REGEX_PREV_WORDS):
            pos = _skip_regex(source, pos)
            last_token = "str"
            continue
        if ch in "([{":
            depth += 1
            last_token = "op"
            pos += 1
            continue
        if ch in ")]}":
            depth = max(0, depth - 1)
            last_token = "close"
            pos += 1
            continue
        if ch == ";" and depth == 0:
            statements.append(source[start:pos])
            pos += 1
            start = pos
            last_token = ""
            continue
        if ch == "\n" and depth == 0:
            piece = source[start:pos].strip()
            if piece and last_token not in ("op", "await", "return", "throw"):
                statements.append(source[start:pos])
                pos += 1
                start = pos
                last_token = ""
                continue
            pos += 1
            continue
        if ch.isalpha() or ch in ("_", "$"):
            end = pos + 1
            while end < n and (source[end].isalnum() or source[end] in ("_", "$")):
                end += 1
            last_token = source[pos:end]
            pos = end
            continue
        if ch.isdigit():
            end = pos + 1
            while end < n and (source[end].isalnum() or source[end] in (".", "_")):
                end += 1
            last_token = "num"
            pos = end
            continue
        if not ch.isspace():
            last_token = "op" if ch in _REGEX_PREV_CHARS else "other"
        pos += 1
    if start < n:
        statements.append(source[start:n])
    return statements


def _extract_binding_names(pattern: str) -> list[str]:
    """Identifier names bound by a destructuring or simple LHS pattern."""
    names: list[str] = []
    n = len(pattern)
    pos = 0
    depth_assign = 0
    while pos < n:
        ch = pattern[pos]
        if ch in ("'", '"'):
            pos = _skip_string(pattern, pos, ch)
            continue
        if ch == "`":
            pos = _skip_template(pattern, pos)
            continue
        if ch == "=" and depth_assign == 0:
            # Skip default value expression until top-level `,` or closing bracket.
            pos += 1
            bdepth = 0
            while pos < n:
                c = pattern[pos]
                if c in ("'", '"'):
                    pos = _skip_string(pattern, pos, c)
                elif c == "`":
                    pos = _skip_template(pattern, pos)
                elif c in "([{":
                    bdepth += 1
                    pos += 1
                elif c in ")]}":
                    if bdepth == 0:
                        break
                    bdepth -= 1
                    pos += 1
                elif c == "," and bdepth == 0:
                    break
                else:
                    pos += 1
            continue
        if ch.isalpha() or ch in ("_", "$"):
            end = pos + 1
            while end < n and (pattern[end].isalnum() or pattern[end] in ("_", "$")):
                end += 1
            word = pattern[pos:end]
            # Look ahead: if followed by ':', it is a property key `{ a: b }`.
            look = end
            while look < n and pattern[look].isspace():
                look += 1
            if look >= n or pattern[look] != ":":
                names.append(word)
            pos = end
            continue
        pos += 1
    return names


def _find_top_level_equals(stmt: str) -> int:
    """Index of top-level ``=`` (not ``==``/``=>``) in a declaration, or -1."""
    n = len(stmt)
    pos = 0
    depth = 0
    while pos < n:
        ch = stmt[pos]
        if ch in ("'", '"'):
            pos = _skip_string(stmt, pos, ch)
        elif ch == "`":
            pos = _skip_template(stmt, pos)
        elif ch in "([{":
            depth += 1
            pos += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
            pos += 1
        elif ch == "=" and depth == 0:
            nxt = stmt[pos + 1] if pos + 1 < n else ""
            if nxt not in ("=", ">"):
                return pos
            pos += 2
        else:
            pos += 1
    return -1


def _rewrite_tla_statements(
    realm: js.Realm, source: str, url: str
) -> tuple[str, js.Object] | None:
    """Hoist top-level declarations and wrap ``source`` in an async IIFE."""
    stmts = [s.strip() for s in _split_top_level_statements(source) if s.strip()]
    if not stmts:
        return None
    hoisted: list[str] = []
    body_stmts: list[str] = []
    last_is_decl = False

    for idx, stmt in enumerate(stmts):
        is_last = idx == len(stmts) - 1
        matched_decl = False
        for kw in ("const", "let", "var"):
            if re.match(rf"^{kw}\b", stmt):
                matched_decl = True
                rest = stmt[len(kw) :].lstrip()
                eq = _find_top_level_equals(rest)
                decl_kw = "var" if kw == "var" else "let"
                if eq == -1:
                    names = _extract_binding_names(rest)
                    if names:
                        hoisted.append(f"{decl_kw} {', '.join(names)};")
                    body_stmts.append("void 0;")
                else:
                    lhs = rest[:eq].strip()
                    names = _extract_binding_names(lhs)
                    if names:
                        hoisted.append(f"{decl_kw} {', '.join(names)};")
                    # Rewritten assignment for all declarators in the statement.
                    assign_expr = f"({rest})" if lhs.startswith("{") else rest
                    body_stmts.append(f"{assign_expr};")
                if is_last:
                    last_is_decl = True
                break
        if matched_decl:
            continue

        fn_match = re.match(r"^(async\s+)?function\s*\*?\s+([A-Za-z_$][\w$]*)", stmt)
        if fn_match:
            name = fn_match.group(2)
            hoisted.append(f"var {name};")
            body_stmts.append(f"{name} = {stmt};")
            if is_last:
                last_is_decl = True
            continue

        cls_match = re.match(r"^class\s+([A-Za-z_$][\w$]*)", stmt)
        if cls_match:
            name = cls_match.group(1)
            hoisted.append(f"let {name};")
            body_stmts.append(f"{name} = {stmt};")
            if is_last:
                last_is_decl = True
            continue

        body_stmts.append(stmt)

    if not last_is_decl and body_stmts:
        last_stmt = body_stmts[-1]
        if not any(last_stmt.startswith(p) for p in _STMT_STARTERS):
            prefix = ";\n".join(body_stmts[:-1])
            candidate = (
                f"async () => {{\n{prefix}\nreturn ({last_stmt});\n}}"
                if prefix
                else f"async () => {{\nreturn ({last_stmt});\n}}"
            )
            try:
                fn = realm.evaluate_script(candidate, url=url)
                return ";\n".join(hoisted), fn
            except js.ThrownError:
                pass

    joined = ";\n".join(body_stmts)
    try:
        fn = realm.evaluate_script(f"async () => {{\n{joined}\n}}", url=url)
        return ";\n".join(hoisted), fn
    except js.ThrownError:
        return None


class ReplSession:
    """Interactive REPL session over one :class:`Runtime`."""

    def __init__(
        self, runtime: Runtime | None = None, *, colors: bool | None = None
    ) -> None:
        self.runtime = runtime if runtime is not None else Runtime()
        self.use_colors = _should_color(self.runtime) if colors is None else colors
        self.history: list[str] = []
        self.buffer: list[str] = []
        self.editor_mode = False
        self.editor_lines: list[str] = []
        self.ctrl_c_pending = False
        self.finished = False
        self._eval_count = 0
        self._inspect_fn: js.Object | None = None
        self._state_api = self._setup_globals()

    def _setup_globals(self) -> js.Object:
        self.runtime._define_eval_globals("[repl]")
        realm = self.runtime.realm
        setup = realm.evaluate_script(_REPL_SETUP_JS, url="node:internal/repl/setup")
        warn = realm.host_function(
            lambda msg: _write_line(self.runtime.stdout, str(msg)), "warn", 1
        )
        return realm.call(
            setup,
            None,
            self.runtime._internal.get("requireBuiltin"),
            self.runtime._internal.get("builtinModules"),
            warn,
        )

    @property
    def prompt(self) -> str:
        if self.editor_mode:
            return ""
        return CONTINUATION_PROMPT if self.buffer else PROMPT

    def _format_value(self, value: Any) -> str:
        if self._inspect_fn is None:
            inspect_mod = self.runtime.require_builtin("internal/util/inspect")
            self._inspect_fn = inspect_mod.get("inspect")
        realm = self.runtime.realm
        opts = realm.evaluate_script(
            f"({{ colors: {'true' if self.use_colors else 'false'} }})"
        )
        return str(realm.call(self._inspect_fn, None, value, opts))

    def _format_uncaught(self, value: Any) -> str:
        try:
            return f"Uncaught {self._format_value(value)}"
        except js.ThrownError:
            return "Uncaught [object that cannot be shown]"

    def _resolve_path(self, filename: str) -> str:
        return os.path.normpath(os.path.join(self.runtime.cwd, filename))

    def handle_dot_command(self, line: str) -> tuple[bool, str | None]:
        """Handle a ``.`` command. Returns ``(handled, output_text)``."""
        stripped = line.strip()
        if not stripped.startswith("."):
            return False, None
        cmd, _, rest = stripped.partition(" ")
        arg = rest.strip()
        if cmd == ".help":
            return True, HELP_TEXT
        if cmd == ".exit":
            self.finished = True
            return True, None
        if cmd in (".break", ".clear"):
            self.buffer.clear()
            return True, None
        if cmd == ".editor":
            self.editor_mode = True
            self.editor_lines.clear()
            return True, "// Entering editor mode (Ctrl+D to finish, Ctrl+C to cancel)"
        if cmd == ".load":
            if not arg:
                return True, 'The "file" argument must be specified'
            path = self._resolve_path(arg)
            try:
                with open(path, encoding="utf-8") as handle:
                    content = handle.read()
            except (OSError, UnicodeError):
                return True, f"Failed to load: {arg}"
            lines = content.splitlines()
            if lines:
                _write_line(self.runtime.stdout, "\n".join(lines))
            self.history.extend(lines)
            return True, self.eval_source(content)
        if cmd == ".save":
            if not arg:
                return True, 'The "file" argument must be specified'
            path = self._resolve_path(arg)
            try:
                with open(path, "w", encoding="utf-8") as handle:
                    if self.history:
                        handle.write("\n".join(self.history) + "\n")
            except OSError:
                return True, f"Failed to save: {arg}"
            return True, f"Session saved to: {arg}"
        return True, "Invalid REPL keyword"

    def _eval_and_await(self, source: str, url: str) -> Any:
        realm = self.runtime.realm
        stripped = source.strip()
        # Treat `{ ... }` as an object literal when it parses as one.
        if stripped.startswith("{") and stripped.endswith("}"):
            try:
                realm.evaluate_script(f"() => ({source})", url=url)
                return realm.evaluate_script(f"({source})", url=url)
            except js.ThrownError:
                pass

        try:
            return realm.evaluate_script(source, url=url)
        except js.ThrownError as error:
            if error.name != "SyntaxError" or not _AWAIT_WORD.search(source):
                raise
            wrapped = _rewrite_tla_statements(realm, source, url)
            if wrapped is None:
                raise
            hoisted, fn = wrapped
            if hoisted:
                realm.evaluate_script(hoisted, url=url)
            promise = realm.call(fn, None)
            return self._settle_promise(promise)

    def _settle_promise(self, promise: js.Object) -> Any:
        realm = self.runtime.realm
        loop = self.runtime.loop
        # Drain microtasks/nextTicks first, then turn timers until settled.
        while realm.promise_state(promise) == "pending":
            self._drain_without_exit()
            if realm.promise_state(promise) != "pending" or not loop._alive():
                break
            loop._run_timers()
            loop._wait()
            loop._run_immediates()
        self._drain_without_exit()
        state = realm.promise_state(promise)
        if state == "fulfilled":
            return realm.promise_result(promise)
        if state == "rejected":
            reason = realm.promise_result(promise)
            raise js.ThrowError(reason)
        return js.Undefined

    def eval_source(self, source: str) -> str | None:
        """Evaluate complete JS ``source``; return formatted output or ``None``."""
        if not source.strip():
            return None
        self._eval_count += 1
        url = f"REPL{self._eval_count}"
        realm = self.runtime.realm
        loop = self.runtime.loop
        loop.sources[url] = source
        # Run any timers that became due while waiting at the prompt.
        loop._run_timers()
        loop._run_immediates()
        loop.drain()
        try:
            value = self._eval_and_await(source, url)
        except js.ThrownError as error:
            self._drain_without_exit()
            realm.call(self._state_api.get("setLastError"), None, error.value)
            return self._format_uncaught(error.value)
        except js.ThrowError as error:
            self._drain_without_exit()
            realm.call(self._state_api.get("setLastError"), None, error.value)
            return self._format_uncaught(error.value)
        self._drain_without_exit()
        realm.call(self._state_api.get("setLast"), None, value)
        return self._format_value(value)

    def _drain_queues(self) -> None:
        """Run nextTicks and microtasks without killing the REPL."""
        loop = self.runtime.loop
        agent = self.runtime.agent
        realm = self.runtime.realm
        for _ in range(1000):
            if loop.process is not None:
                try:
                    realm.call(loop.process.get("runTicks"), None)
                except js.ThrownError as error:
                    _write_line(self.runtime.stdout, self._format_uncaught(error.value))
                    continue
            agent.perform_microtask_checkpoint()
            if loop.process is not None and realm.call(
                loop.process.get("hasTicks"), None
            ):
                continue
            break
        # Non-awaited background rejections in REPL do not terminate the session.
        self.runtime.unhandled.clear()

    def _call_in_repl(self, function: Any, *args: Any) -> None:
        loop = self.runtime.loop
        try:
            self.runtime.realm.call(function, None, *args)
        except js.ThrownError as error:
            handled = False
            if loop.process is not None:
                try:
                    handled = bool(
                        self.runtime.realm.call(
                            loop.process.get("uncaughtException"),
                            None,
                            error.value,
                            "uncaughtException",
                        )
                    )
                except js.ThrownError as inner:
                    _write_line(self.runtime.stdout, self._format_uncaught(inner.value))
                    handled = True
            if not handled:
                _write_line(self.runtime.stdout, self._format_uncaught(error.value))
        self._drain_queues()

    def run_due_timers(self) -> None:
        """Run due timers and immediates without terminating on JS exceptions."""
        loop = self.runtime.loop
        now = loop.clock()
        first = loop._first_timer()
        due = []
        while first is not None and first.due <= now:
            heapq.heappop(loop._heap)
            due.append(first)
            first = loop._first_timer()
        for timer in due:
            if loop._timers.get(timer.value) is timer:
                del loop._timers[timer.value]
                self._call_in_repl(loop.run_timer, timer.value)
        for value in list(loop._immediates):
            if loop._immediates.pop(value, None) is not None:
                self._call_in_repl(loop.run_immediate, value)

    def _drain_without_exit(self) -> None:
        """Run nextTicks, microtasks, and due 0ms timers without killing REPL."""
        self._drain_queues()
        self.run_due_timers()

    def feed_line(self, line: str) -> str | None:
        """Process one input line (including dot commands and continuations)."""
        self.ctrl_c_pending = False
        if self.editor_mode:
            self.editor_lines.append(line)
            return None

        if not self.buffer:
            if line.lstrip().startswith("."):
                handled, out = self.handle_dot_command(line)
                if handled:
                    return out
        elif line.strip() in (".break", ".clear"):
            self.buffer.clear()
            return None

        self.buffer.append(line)
        combined = "\n".join(self.buffer)
        if is_incomplete_input(self.runtime.realm, combined):
            return None
        self.buffer.clear()
        if combined.strip():
            self.history.append(combined)
        return self.eval_source(combined)

    def finish_editor(self) -> str | None:
        """End ``.editor`` mode and evaluate its accumulated lines."""
        self.editor_mode = False
        source = "\n".join(self.editor_lines)
        self.editor_lines.clear()
        if source.strip():
            self.history.append(source)
        return self.eval_source(source)

    def handle_sigint(self) -> tuple[bool, str | None]:
        """Handle Ctrl+C. Returns ``(should_exit, message_to_print)``."""
        if self.editor_mode:
            self.editor_mode = False
            self.editor_lines.clear()
            self.ctrl_c_pending = False
            return False, ""
        if self.buffer:
            self.buffer.clear()
            self.ctrl_c_pending = False
            return False, ""
        if self.ctrl_c_pending:
            return True, ""
        self.ctrl_c_pending = True
        return False, CTRL_C_EXIT_HINT


def _history_path(env: dict[str, str]) -> str | None:
    if "NODE_REPL_HISTORY" in env:
        value = env["NODE_REPL_HISTORY"]
        return value if value else None
    home = env.get("HOME")
    return os.path.join(home, ".node_repl_history") if home else None


def _load_readline_history(path: str | None) -> None:
    if _readline is None or path is None:
        return
    try:
        _readline.set_history_length(1000)
        _readline.read_history_file(path)
    except OSError:
        pass


def _save_readline_history(path: str | None) -> None:
    if _readline is None or path is None:
        return
    try:
        _readline.write_history_file(path)
    except OSError:
        pass


def _stdin_fd(stdin: Any) -> int | None:
    try:
        return int(stdin.fileno())
    except (AttributeError, OSError, ValueError):
        return None


def _has_buffered_stdin(stdin: Any) -> bool:
    buf = getattr(stdin, "buffer", None)
    if buf is None:
        return False
    peek = getattr(buf, "peek", None)
    if peek is None:
        return False
    try:
        return bool(peek(1))
    except (OSError, ValueError):
        return False


def _next_timer_delay_seconds(session: ReplSession) -> float | None:
    loop = session.runtime.loop
    if loop._immediates:
        return 0.0
    first = loop._first_timer()
    if first is None:
        return None
    return max(0.001, (first.due - loop.clock()) / 1000.0)


def _read_line(session: ReplSession, prompt: str, use_readline: bool) -> str:
    runtime = session.runtime
    if (
        use_readline
        and hasattr(signal, "setitimer")
        and hasattr(signal, "SIGALRM")
        and threading.current_thread() is threading.main_thread()
    ):
        prev_handler = signal.getsignal(signal.SIGALRM)

        def _arm() -> None:
            delay = _next_timer_delay_seconds(session)
            if delay is not None:
                signal.setitimer(signal.ITIMER_REAL, delay)

        def _on_alarm(_signum: int, _frame: Any) -> None:
            session.run_due_timers()
            _arm()

        signal.signal(signal.SIGALRM, _on_alarm)
        try:
            session.run_due_timers()
            _arm()
            return input(prompt)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, prev_handler)

    if use_readline:
        return input(prompt)

    if prompt:
        runtime.stdout.write(prompt)
        runtime.stdout.flush()

    fd = _stdin_fd(runtime.stdin)
    if fd is not None and not _has_buffered_stdin(runtime.stdin):
        try:
            with selectors.SelectSelector() as selector:
                selector.register(fd, selectors.EVENT_READ)
                while not _has_buffered_stdin(runtime.stdin):
                    session.run_due_timers()
                    delay = _next_timer_delay_seconds(session)
                    if selector.select(delay):
                        break
        except (OSError, ValueError):
            pass

    line = runtime.stdin.readline()
    if line == "":
        raise EOFError
    return line.rstrip("\r\n")


def start_repl(
    *,
    engine: str = "python",
    exec_argv: Sequence[str] = (),
    runtime: Runtime | None = None,
) -> int:
    """Run the interactive Node REPL; return the exit status."""
    if runtime is None:
        runtime = Runtime(engine=engine, exec_argv=exec_argv)
    session = ReplSession(runtime)
    use_readline = (
        _readline is not None
        and runtime.stdin is sys.stdin
        and runtime.stdout is sys.stdout
        and _is_tty(runtime.stdin)
    )
    hist_path = _history_path(runtime.env) if use_readline else None
    _load_readline_history(hist_path)

    _write_line(runtime.stdout, f"Welcome to Node.js v{NODE_VERSION}.")
    _write_line(runtime.stdout, 'Type ".help" for more information.')

    try:
        while not session.finished:
            try:
                line = _read_line(session, session.prompt, use_readline)
            except EOFError:
                if session.editor_mode:
                    _write_line(runtime.stdout)
                    out = session.finish_editor()
                    if out is not None:
                        _write_line(runtime.stdout, out)
                    continue
                if use_readline or _is_tty(runtime.stdout):
                    _write_line(runtime.stdout)
                break
            except KeyboardInterrupt:
                should_exit, msg = session.handle_sigint()
                _write_line(runtime.stdout)
                if msg:
                    _write_line(runtime.stdout, msg)
                if should_exit:
                    break
                continue

            try:
                out = session.feed_line(line)
            except KeyboardInterrupt:
                _write_line(runtime.stdout, "\nInterrupted")
                session.buffer.clear()
                session.ctrl_c_pending = False
                continue
            if out is not None:
                _write_line(runtime.stdout, out)
    except ProcessExit as exit_:
        _save_readline_history(hist_path)
        return exit_.code

    _save_readline_history(hist_path)
    return 0
