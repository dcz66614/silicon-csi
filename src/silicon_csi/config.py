"""Shared configuration objects and strict model defaults."""

from collections.abc import Mapping
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, StrictInt, model_validator


class StrictModel(BaseModel):
    """Base model that rejects unknown fields and prevents mutation.

    ``model_construct`` and ``model_copy(update=...)`` normally bypass
    validators. Both helpers are overridden here so that every model, including
    the sealed public models, is built only through full validation. Otherwise
    a caller could put a private object (for example a seeded
    ``SimulationConfig``) into a public field, or replace an immutable mapping
    with a mutable ``dict``, after the object had already been validated.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    @classmethod
    def model_construct(cls, _fields_set: set[str] | None = None, **values: Any) -> Self:
        """Validate ``values`` instead of bypassing field and model validators."""

        return cls.model_validate(values)

    def model_copy(self, *, update: Mapping[str, Any] | None = None, deep: bool = False) -> Self:
        """Copy the model, re-validating any updated values."""

        if update is None:
            return super().model_copy(deep=deep)
        data = self.model_dump(mode="python", round_trip=True)
        data.update(update)
        return type(self).model_validate(data)


class PublicModel(StrictModel):
    """Base class for models that may leave the private layer.

    Pydantic accepts a subclass instance wherever the base class is annotated,
    so an unsealed public model lets a subclass add private fields (for example
    a seed) while the object still looks public. Sealing public models removes
    that path entirely: only direct subclasses of ``PublicModel`` can be
    declared, and no public model can be extended.
    """

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if PublicModel not in cls.__bases__:
            raise TypeError(
                "public models are sealed: subclassing would let private fields "
                "travel inside a public type"
            )


def _validate_substrate_start(height: int, substrate_start_z: int) -> None:
    if not 1 <= substrate_start_z <= height:
        raise ValueError("substrate_start_z must be in the range 1..height")


class PublicSimulationConfig(PublicModel):
    """The public part of a simulation world.

    Blueprint 9.2 exposes only width, height, and substrate_start_z. Random
    seeds stay in the private layer and must never travel with a public case.
    """

    width: StrictInt = Field(default=128, gt=0)
    height: StrictInt = Field(default=96, gt=0)
    substrate_start_z: StrictInt = Field(default=64, ge=0)

    @model_validator(mode="after")
    def _validate_substrate_start(self) -> "PublicSimulationConfig":
        _validate_substrate_start(self.height, self.substrate_start_z)
        return self

    @property
    def shape(self) -> tuple[int, int]:
        """Return the array shape as ``(height, width)``."""

        return (self.height, self.width)


class SimulationConfig(StrictModel):
    """Private simulation settings that add the reproducible world seed.

    This deliberately does not subclass ``PublicSimulationConfig``: a private
    config instance must never be accepted where a public config is annotated.
    """

    width: StrictInt = Field(default=128, gt=0)
    height: StrictInt = Field(default=96, gt=0)
    substrate_start_z: StrictInt = Field(default=64, ge=0)
    seed: StrictInt = Field(default=42, ge=0)

    @model_validator(mode="after")
    def _validate_substrate_start(self) -> "SimulationConfig":
        _validate_substrate_start(self.height, self.substrate_start_z)
        return self

    @property
    def shape(self) -> tuple[int, int]:
        """Return the array shape as ``(height, width)``."""

        return (self.height, self.width)
