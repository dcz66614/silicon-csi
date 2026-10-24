"""Independent deterministic random streams for each simulation concern."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np


class RandomStreams(NamedTuple):
    process: np.random.Generator
    fault: np.random.Generator
    observation: np.random.Generator


def create_rng_streams(seed: int) -> RandomStreams:
    """Create process, fault, and observation generators from one seed."""

    process, fault, observation = np.random.SeedSequence(seed).spawn(3)
    return RandomStreams(
        process=np.random.default_rng(process),
        fault=np.random.default_rng(fault),
        observation=np.random.default_rng(observation),
    )
