import pytest

from fastenough.js.python.interpreter.agent import Agent, ExecutionContext
from fastenough.js.python.runtime import surrounding
from fastenough.js.python.runtime.realm import create_realm


@pytest.fixture
def agent():
    return Agent()


@pytest.fixture
def realm(agent):
    previous, surrounding.local.agent = surrounding.local.agent, agent
    try:
        realm = create_realm(agent)
        # For plain operations that throw outside a run.
        agent.contexts.append(ExecutionContext(None, realm))
        yield realm
    finally:
        surrounding.local.agent = previous


@pytest.fixture
def run(agent, realm):
    return lambda generator: agent.run(generator, realm=realm)
