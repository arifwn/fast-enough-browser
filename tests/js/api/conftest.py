import pytest

from fastenough import js


class Script:
    """A realm of one engine, with shorthands for reaching its built-ins."""

    def __init__(self, engine_name, **limits):
        self.engine = js.get_engine(engine_name)
        self.errors = []
        self.agent = self.engine.create_agent(limits=js.Limits(**limits))
        self.agent.set_error_reporter(self.errors.append)
        self.realm = self.agent.create_realm()

    def __call__(self, path):
        """The value at a dotted path from the global object."""
        value = self.realm.global_object
        for name in path.split("."):
            value = value.get(name)
        return value

    def function(self, fn, **kwargs):
        return self.realm.host_function(fn, **kwargs)

    def array(self, *items):
        return self("Array.of").call(None, *items)

    def object(self, **properties):
        made = self("Object.create").call(None, self("Object.prototype"))
        for key, value in properties.items():
            made.set(key, value)
        return made

    def items(self, array):
        """The elements of a JS array, as a list."""
        return [array.get(i) for i in range(int(array.get("length")))]


@pytest.fixture(params=js.available_engines())
def make(request):
    return lambda **limits: Script(request.param, **limits)


@pytest.fixture
def s(make):
    return make()
