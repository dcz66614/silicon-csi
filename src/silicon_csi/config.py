"""Shared configuration objects and strict model defaults."""

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class StrictModel(BaseModel):
    """Base model that rejects unknown fields and prevents mutation."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class SimulationConfig(StrictModel):
    """Grid and reproducibility settings for one simulation world."""

    width: StrictInt = Field(default=128, gt=0)
    height: StrictInt = Field(default=96, gt=0)
    substrate_start_z: StrictInt = Field(default=64, ge=0)
    seed: StrictInt = Field(default=42, ge=0)

    @model_validator(mode="after")
    def _validate_substrate_start(self) -> "SimulationConfig":
        if not 1 <= self.substrate_start_z <= self.height:
            raise ValueError("substrate_start_z must be in the range 1..height")
        return self

    @property
    def shape(self) -> tuple[int, int]:
        """Return the array shape as ``(height, width)``."""

        return (self.height, self.width)
