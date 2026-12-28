"""An in-memory module host: URL to source, one module map."""

from __future__ import annotations

import pytest

from fastenough.js.api.strings import from_code_units, to_code_units
from fastenough.js.python.interpreter.agent import Agent
from fastenough.js.python.interpreter.core import ScriptRecord
from fastenough.js.python.interpreter.modules import (
    parse_json_module,
    parse_source_text_module,
)
from fastenough.js.python.interpreter.script import script_evaluation
from fastenough.js.python.parser import parse_script
from fastenough.js.python.runtime.completion import JSThrow
from fastenough.js.python.runtime.modules import (
    ModuleHost,
    evaluate_module,
    get_module_namespace,
    link,
    load_requested_modules,
)
from fastenough.js.python.runtime.realm import create_realm


class Loader(ModuleHost):
    """``sources`` by name; a specifier is the name, with any ``./`` cut.
    With ``deferred`` set, loads wait for :meth:`flush`.
    """

    def __init__(self, sources, *, deferred=False, attributes=("type",)):
        self.sources = sources
        self.deferred = deferred
        self.attributes = attributes
        self.agent = Agent()
        self.realm = create_realm(self.agent)
        self.modules = {}
        self.pending = []
        self.calls = []
        self.script("globalThis.log = []")

    def supported_attributes(self):
        return self.attributes

    def run(self, fn, *args):
        def steps():
            yield from ()
            return fn(*args)

        return self.agent.run(steps(), realm=self.realm)

    def module(self, name, kind=None):
        found = self.modules.get((name, kind))
        if found is None:
            source = to_code_units(self.sources[name])
            if kind == "json":
                found = self.run(parse_json_module, source, self.realm, name)
            else:
                found = parse_source_text_module(source, self.realm, name, self)
            self.modules[name, kind] = found
        return found

    def load(self, referrer, request, host_defined, finish):
        name = from_code_units(request.specifier).removeprefix("./")
        self.calls.append((referrer.url, name, host_defined))
        attributes = {
            from_code_units(k): from_code_units(v) for k, v in request.attributes
        }

        def complete():
            try:
                module = self.module(name, attributes.get("type"))
            except KeyError:
                finish(JSThrow(to_code_units(f"no module {name}")))
            except JSThrow as thrown:
                finish(thrown)
            else:
                finish(module)

        if self.deferred:
            self.pending.append(complete)
        else:
            complete()

    def flush(self, order=lambda pending: pending.pop(0)):
        while self.pending:
            order(self.pending)()

    def load_all(self, name="main", host_defined=None):
        """The module and the results of its load callback."""
        module = self.module(name)
        results = []
        self.run(load_requested_modules, module, host_defined, results.append)
        return module, results

    def linked(self, name="main"):
        module, results = self.load_all(name)
        assert results == [None], results and results[0].value
        self.run(link, module)
        return module

    def script(self, source):
        """Evaluate a script in the same realm; strings come out as ``str``."""
        record = ScriptRecord(self.realm, to_code_units(source), "script")
        program = parse_script(record.source)
        result = self.agent.run(script_evaluation(program, record), realm=self.realm)
        return from_code_units(result) if type(result) is str else result

    def evaluate(self, module):
        """The promise of ``module.Evaluate()``."""
        return self.agent.run(evaluate_module(module), realm=self.realm)

    def log(self):
        """The strings modules pushed to ``globalThis.log``, joined."""
        return self.script("globalThis.log.join(' ')")

    def namespace(self, module):
        return self.run(get_module_namespace, module)


def error_text(thrown):
    """``name: message`` of a thrown error object."""
    value = thrown.value
    name = value.prototype.properties["name"].value
    message = value.properties["message"].value
    return f"{from_code_units(name)}: {from_code_units(message)}"


@pytest.fixture
def make_loader():
    return Loader


@pytest.fixture
def describe():
    return error_text
