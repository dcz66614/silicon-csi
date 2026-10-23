"""Shared configuration objects and strict model defaults."""

from collections.abc import Iterator, Mapping
from typing import Any, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictInt,
    model_serializer,
    model_validator,
)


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

    def copy(
        self,
        *,
        include: Any = None,
        exclude: Any = None,
        update: Mapping[str, Any] | None = None,
        deep: bool = False,
    ) -> Self:
        """Deprecated Pydantic v1 copy, routed through full validation.

        ``BaseModel.copy(update=...)`` bypasses field and model validators, which
        would let a seeded ``SimulationConfig`` enter a public case or replace an
        immutable parameter mapping with a plain ``dict``. Rebuilding through
        ``model_validate`` closes that path while keeping normal copies working.
        """

        dump_kwargs: dict[str, Any] = {"mode": "python", "round_trip": True}
        if include is not None:
            dump_kwargs["include"] = include
        if exclude is not None:
            dump_kwargs["exclude"] = exclude
        data = self.model_dump(**dump_kwargs)
        if update is not None:
            data.update(update)
        return type(self).model_validate(data)


class PublicModel(StrictModel):
    """Base class for models that may leave the private layer.

    Pydantic accepts a subclass instance wherever the base class is annotated,
    so an unsealed public model lets a subclass add private fields (for example
    a seed) while the object still looks public. Sealing public models removes
    that path entirely: only direct subclasses of ``PublicModel`` can be
    declared, and no public model can be extended.

    Multiple inheritance can still mention ``PublicModel`` explicitly (for
    example ``class Leaky(PublicCase, PublicModel)``), which would add fields to
    the subclass. Validation, dumping, and pickling therefore never trust the
    runtime type: they always identify the sealed declaration, rebuild an exact
    instance of it from its declared fields, and reject any value that does not
    validate against that declaration. Extra subclass fields are never emitted.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    def __init_subclass__(cls, **kwargs: object) -> None:
        super().__init_subclass__(**kwargs)
        if PublicModel not in cls.__bases__:
            raise TypeError(
                "public models are sealed: subclassing would let private fields "
                "travel inside a public type"
            )

    @classmethod
    def _sealed_class(cls) -> type["PublicModel"]:
        """Return the direct ``PublicModel`` subclass that declares ``cls``."""

        for base in cls.__mro__:
            if base is not PublicModel and base.__bases__ == (PublicModel,):
                return base
        return cls

    def _declared_values(self) -> dict[str, Any]:
        """Return only the sealed declaration's fields from current state.

        A multiple-inheritance subclass may carry additional attributes. They
        are deliberately dropped here so that no declaration can smuggle a
        private field into an export. For an exact sealed instance every key is
        kept, so an injected extra ``__dict__`` entry still fails validation.
        """

        sealed_cls = type(self)._sealed_class()
        if type(self) is sealed_cls:
            return dict(self.__dict__)
        return {
            name: self.__dict__[name] for name in sealed_cls.model_fields if name in self.__dict__
        }

    def _sealed_copy(self) -> "PublicModel":
        """Re-validate current state into an exact instance of the declaration."""

        sealed_cls = type(self)._sealed_class()
        return sealed_cls.model_validate(self._declared_values())

    @classmethod
    def _sealed_input(cls, value: Any) -> Any:
        """Rebuild a public model input from the declared field set only.

        Validation normally keeps an instance whose runtime type is a subclass
        of the annotated model. Converting such an instance to a mapping of the
        declared fields makes Pydantic construct the exact declared class, so
        ``PublicCase.model_validate(leaky)`` cannot retain ``leaky`` or any
        field the subclass added.
        """

        return seal_public_input(cls, value)

    @classmethod
    def model_validate(
        cls,
        obj: Any,
        *,
        strict: bool | None = None,
        extra: Any | None = None,
        from_attributes: bool | None = None,
        context: Any | None = None,
        by_alias: bool | None = None,
        by_name: bool | None = None,
    ) -> Self:
        """Validate into the exact declared class, never a subclass instance.

        Pydantic's core keeps a subclass instance for an annotated base type
        before Python-level model validators run. Converting here guarantees
        that ``PublicCase.model_validate(leaky)`` rebuilds a ``PublicCase`` from
        the declared fields only.
        """

        obj = cls._sealed_input(obj)
        return super().model_validate(
            obj,
            strict=strict,
            extra=extra,
            from_attributes=from_attributes,
            context=context,
            by_alias=by_alias,
            by_name=by_name,
        )

    def __iter__(self) -> Iterator[tuple[str, Any]]:
        """Iterate over re-validated declared fields only.

        Pydantic's default iterator yields raw ``__dict__`` values, so
        ``dict(public_case)`` followed by generic serialization could carry a
        tampered nested simulation (for example one with a seed). Iterating the
        sealed copy applies the same re-validation as ``model_dump`` before any
        value is exposed.
        """

        sealed = self._sealed_copy()
        yield from BaseModel.__iter__(sealed)

    def model_dump(self, *args: Any, **kwargs: Any) -> Any:
        """Validate current state and export only the declared public fields."""

        return BaseModel.model_dump(self._sealed_copy(), *args, **kwargs)

    def model_dump_json(self, *args: Any, **kwargs: Any) -> str:
        """Validate current state and export only the declared public fields."""

        return BaseModel.model_dump_json(self._sealed_copy(), *args, **kwargs)

    def __reduce__(self) -> tuple[Any, ...]:
        """Pickle through validation, never through raw instance state.

        ``pickle`` normally serializes ``__dict__`` directly, which would carry
        a seeded simulation or a private field injected with
        ``object.__setattr__``. Routing through ``_sealed_copy`` applies the
        same re-validation as ``model_dump`` and restores an exact sealed
        instance on load. The in-memory object may still be tampered with; the
        serialization boundary is what refuses it.
        """

        sealed = self._sealed_copy()
        return (_restore_public_model, (type(sealed), sealed.model_dump(mode="python")))

    @model_serializer(mode="wrap")
    def _revalidate_before_serialization(self, handler: SerializerFunctionWrapHandler) -> Any:
        """Refuse to serialize a public model whose state was tampered with.

        ``object.__setattr__`` and direct ``__dict__`` writes can still bypass
        Pydantic's frozen guard at the Python level. Re-validating the current
        field values before every dump ensures a tampered public case (for
        example one carrying a seeded ``SimulationConfig``) can never be
        exported, whether through ``model_dump``, ``model_dump_json``, or a
        nested serializer.
        """

        return handler(self._sealed_copy())


def _restore_public_model(model_type: type[BaseModel], values: dict[str, Any]) -> BaseModel:
    """Rebuild a sealed public model during unpickling through validation."""

    return model_type.model_validate(values)


def seal_public_input(model_type: type[PublicModel], value: Any) -> Any:
    """Convert a public-model instance into its declared fields.

    Nested public fields use this in ``mode="before"`` field validators so a
    subclass instance is rebuilt as the exact declared class instead of being
    kept with extra subclass fields.
    """

    if isinstance(value, PublicModel) and isinstance(value, model_type):
        return {name: getattr(value, name) for name in model_type.model_fields}
    return value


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
