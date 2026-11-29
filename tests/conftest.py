import copy

import pytest

from swissnc.verify import load_machine

MACHINE_ID = "star_sv32jii_fanuc18itb"


@pytest.fixture
def verified_machine():
    """The shipped profile with its facts marked confirmed. For tests only: it isolates what the
    checks catch from the standing question that the real machine has not been verified."""
    machine = copy.deepcopy(load_machine(MACHINE_ID))
    machine["verified"] = True
    for material in machine["materials"].values():
        material["verified"] = True
    return machine
