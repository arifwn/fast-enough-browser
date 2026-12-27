from types import GeneratorType

import pytest

from fastenough.js.python.runtime import surrounding
from fastenough.js.python.runtime.realm import create_realm


class Context:
    def __init__(self, function, realm):
        self.function = function
        self.realm = realm


class Agent:
    """What the object model needs of an agent, without limits or a driver."""

    def __init__(self):
        self.contexts = []

    def push_context(self, function, realm):
        self.contexts.append(Context(function, realm))

    def pop_context(self):
        self.contexts.pop()


def trampoline(generator):
    """Run engine generators, a yield being a call."""
    stack = [generator]
    value = None
    error = None
    while True:
        try:
            if error is None:
                request = stack[-1].send(value)
            else:
                pending, error = error, None
                request = stack[-1].throw(pending)
        except StopIteration as stop:
            stack.pop()
            value = stop.value
        except Exception as raised:
            stack.pop()
            if not stack:
                raise
            error = raised
        else:
            assert isinstance(request, GeneratorType)
            stack.append(request)
            value = None
            continue
        if not stack:
            return value


@pytest.fixture
def realm():
    agent = Agent()
    previous, surrounding.local.agent = surrounding.local.agent, agent
    try:
        realm = create_realm(agent)
        agent.push_context(None, realm)
        yield realm
    finally:
        surrounding.local.agent = previous


@pytest.fixture
def run(realm):
    return trampoline
