"""Shared configuration objects and strict model defaults."""

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class StrictModel(BaseModel):
    """Base model that rejects unknown fields and prevents mutation."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class PublicSimulationConfig(StrictModel):
    """The public part of a simulation world.

    Blueprint 9.2 exposes only width, height, and substrate_start_z. Random
    seeds stay in the private layer and must never travel with a public case.
    """

    width: StrictInt = Field(default=128, gt=0)
    height: StrictInt = Field(default=96, gt=0)
    substrate_start_z: StrictInt = Field(default=64, ge=0)

    @model_validator(mode="after")
    def _validate_substrate_start(self) -> "PublicSimulationConfig":
        if not 1 <= self.substrate_start_z <= self.height:
            raise ValueError("substrate_start_z must be in the range 1..height")
        return self

    @property
    def shape(self) -> tuple[int, int]:
        """Return the array shape as ``(height, width)``."""

        return (self.height, self.width)


class SimulationConfig(PublicSimulationConfig):
    """Private simulation settings that add the reproducible world seed."""

    seed: StrictInt = Field(default=42, ge=0)
