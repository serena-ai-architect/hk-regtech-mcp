"""Runs every Trust Broker scenario as its own test."""

import pytest

from evals.scenarios import SCENARIOS, Lab


@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s.id for s in SCENARIOS])
async def test_scenario(scenario):
    await scenario.run(Lab())


def test_scenario_ids_are_unique():
    ids = [s.id for s in SCENARIOS]
    assert len(ids) == len(set(ids))
