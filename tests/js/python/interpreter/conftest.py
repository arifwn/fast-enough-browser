"""Scripts run through ``js.api``."""

import pytest

from fastenough import js


class Script:
    def __init__(self, **limits):
        self.agent = js.get_engine().create_agent(limits=js.Limits(**limits))
        self.realm = self.agent.create_realm()

    def __call__(self, source):
        return self.realm.evaluate_script(source)

    def throws(self, source):
        """``"Name: message"`` of the exception ``source`` throws."""
        with pytest.raises(js.ThrownError) as caught:
            self(source)
        return f"{caught.value.name}: {caught.value.message}"


@pytest.fixture
def run():
    return Script()


@pytest.fixture
def make_run():
    return Script
