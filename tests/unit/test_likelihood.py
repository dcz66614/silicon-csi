"""T13-T14: hypothesis grid, sensor likelihood, and normalised posterior."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from silicon_csi.cases.recipes import load_recipe
from silicon_csi.cases.schema import (
    MASK_SHIFT_VALUES,
    OVERETCH_EXTRA_DEPTHS,
    UNDERDEPOSIT_DELTAS,
    DepositStep,
    EtchStep,
    FaultSpec,
    ObservationProfile,
    PatternStep,
    PublicCase,
    Recipe,
)
from silicon_csi.config import PublicSimulationConfig
from silicon_csi.core.simulator import simulate
from silicon_csi.diagnostics.hypotheses import (
    H0_PRIOR,
    PARTICLE_BLOCK_WIDTHS,
    enumerate_hypotheses,
)
from silicon_csi.diagnostics.infer import evaluate_posterior, posterior_weights
from silicon_csi.diagnostics.likelihood import (
    PredictedObservations,
    negative_log_likelihood,
    predict_expected,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
RECIPE_PATH = PROJECT_ROOT / "recipes" / "via_basic_v1.json"
VALID_HASH = "sha256:" + "ab" * 32


@pytest.fixture
def recipe() -> Recipe:
    return load_recipe(RECIPE_PATH)


def _profile(**overrides: object) -> ObservationProfile:
    payload: dict[str, object] = {
        "image_shape": (48, 64),
        "label_flip_probability": 0.02,
        "height_sigma": 1.0,
        "public_height_probe_x": (16, 32, 48, 64, 80, 96),
    }
    payload.update(overrides)
    return ObservationProfile.model_validate(payload)


def _public_case(recipe: Recipe, profile: ObservationProfile) -> PublicCase:
    return PublicCase(
        case_id="CASE-UNIT",
        recipe_id=recipe.recipe_id,
        recipe_hash=VALID_HASH,
        simulation=PublicSimulationConfig(
            width=recipe.simulation.width,
            height=recipe.simulation.height,
            substrate_start_z=recipe.simulation.substrate_start_z,
        ),
        observation_profile=profile,
        allowed_probes=("WINDOW_SCAN", "HEIGHT_PROBE", "MATERIAL_PROBE"),
        public_image_file="observed_lowres.png",
        published_observations_file="observations.jsonl",
    )


def _edge_recipe() -> Recipe:
    """A narrow recipe whose mask and thin metal make some parameters illegal."""

    return Recipe.model_validate(
        {
            "recipe_id": "edge_v1",
            "simulation": {"width": 32, "height": 16, "substrate_start_z": 8, "seed": 1},
            "steps": [
                {"id": "S00", "type": "INIT", "substrate_z": 8},
                {"id": "S01", "type": "DEPOSIT", "material": "OXIDE", "thickness": 4},
                {"id": "S02", "type": "COAT", "thickness": 2},
                {"id": "S03", "type": "PATTERN", "open_intervals": [[2, 8]], "mask_shift": 0},
                {"id": "S04", "type": "ETCH", "etchable_materials": ["OXIDE"], "depth": 2},
                {"id": "S05", "type": "STRIP"},
                {"id": "S06", "type": "DEPOSIT", "material": "METAL", "thickness": 5},
            ],
        }
    )


def _height_records(surface: np.ndarray, columns: tuple[int, ...]) -> list[dict[str, object]]:
    return [
        {"probe": "HEIGHT_PROBE", "x": column, "value": int(surface[column])} for column in columns
    ]


class TestHypothesisGrid:
    def test_golden_recipe_enumerates_h0_and_the_four_families(self, recipe: Recipe) -> None:
        pattern = next(step for step in recipe.steps if isinstance(step, PatternStep))
        etch_steps = [step for step in recipe.steps if isinstance(step, EtchStep)]
        metal_steps = [
            step
            for step in recipe.steps
            if isinstance(step, DepositStep) and step.material == "METAL"
        ]
        start, end = pattern.open_intervals[0]
        assert len(etch_steps) == 1
        assert len(metal_steps) == 1
        assert metal_steps[0].thickness - max(UNDERDEPOSIT_DELTAS) >= 1
        assert all(
            0 <= start + delta and end + delta <= recipe.simulation.width
            for delta in MASK_SHIFT_VALUES
        )

        particle_count = sum(end - start - width + 1 for width in PARTICLE_BLOCK_WIDTHS)
        expected = (
            1
            + len(MASK_SHIFT_VALUES)
            + len(OVERETCH_EXTRA_DEPTHS)
            + len(UNDERDEPOSIT_DELTAS)
            + particle_count
        )
        space = enumerate_hypotheses(recipe)

        assert not space.search_truncated
        assert space.enumerated_count == expected
        assert len(space.hypotheses) == expected
        assert space.hypotheses[0].fault is None
        assert space.hypotheses[0].family == "H0"
        families = {hypothesis.family for hypothesis in space.hypotheses}
        assert families == {"H0", "MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK"}
        assert {h.fault.step_id for h in space.hypotheses if h.family == "UNDERDEPOSIT"} == {"S06"}
        assert {h.fault.step_id for h in space.hypotheses if h.family == "MASK_SHIFT"} == {"S03"}

    def test_priors_are_balanced_across_families(self, recipe: Recipe) -> None:
        space = enumerate_hypotheses(recipe)
        totals: dict[str, float] = {}
        counts: dict[str, int] = {}
        for hypothesis, prior in zip(space.hypotheses, space.priors, strict=True):
            totals[hypothesis.family] = totals.get(hypothesis.family, 0.0) + prior
            counts[hypothesis.family] = counts.get(hypothesis.family, 0) + 1

        assert totals["H0"] == pytest.approx(H0_PRIOR)
        for family in ("MASK_SHIFT", "OVERETCH", "UNDERDEPOSIT", "PARTICLE_BLOCK"):
            assert totals[family] == pytest.approx((1.0 - H0_PRIOR) / 4)
            members = [
                prior
                for hypothesis, prior in zip(space.hypotheses, space.priors, strict=True)
                if hypothesis.family == family
            ]
            assert members == pytest.approx([totals[family] / counts[family]] * counts[family])
        assert counts["PARTICLE_BLOCK"] > counts["MASK_SHIFT"]
        particle_prior = next(
            prior
            for hypothesis, prior in zip(space.hypotheses, space.priors, strict=True)
            if hypothesis.family == "PARTICLE_BLOCK"
        )
        mask_prior = next(
            prior
            for hypothesis, prior in zip(space.hypotheses, space.priors, strict=True)
            if hypothesis.family == "MASK_SHIFT"
        )
        assert particle_prior < mask_prior
        assert sum(space.priors) == pytest.approx(1.0)

    def test_illegal_shift_and_thickness_are_omitted(self) -> None:
        recipe = _edge_recipe()
        legal_shifts = [
            delta
            for delta in sorted(MASK_SHIFT_VALUES)
            if 0 <= 2 + delta and 8 + delta <= recipe.simulation.width
        ]
        legal_thickness = [delta for delta in sorted(UNDERDEPOSIT_DELTAS) if 5 - delta >= 1]
        space = enumerate_hypotheses(recipe)
        shifts = [
            hypothesis.fault.parameters["mask_shift"]
            for hypothesis in space.hypotheses
            if hypothesis.family == "MASK_SHIFT"
        ]
        thicknesses = [
            hypothesis.fault.parameters["delta"]
            for hypothesis in space.hypotheses
            if hypothesis.family == "UNDERDEPOSIT"
        ]
        blocks = [
            (
                hypothesis.fault.parameters["x_start"],
                hypothesis.fault.parameters["x_end"],
            )
            for hypothesis in space.hypotheses
            if hypothesis.family == "PARTICLE_BLOCK"
        ]

        assert shifts == legal_shifts
        assert legal_shifts == [3, 4, 5, 6]
        assert thicknesses == legal_thickness
        assert legal_thickness == [4]
        assert blocks
        assert all(2 <= start and end <= 8 for start, end in blocks)
        assert all(end - start in PARTICLE_BLOCK_WIDTHS for start, end in blocks)

    def test_budget_truncates_and_coarsens_the_particle_grid(self) -> None:
        recipe = _edge_recipe()
        full = enumerate_hypotheses(recipe)
        truncated = enumerate_hypotheses(recipe, max_simulations=6)
        coarsened = enumerate_hypotheses(recipe, max_simulations=len(full.hypotheses) - 6)

        assert truncated.search_truncated
        assert truncated.enumerated_count == len(full.hypotheses)
        assert len(truncated.hypotheses) == 6
        assert truncated.hypotheses[0].fault is None
        assert "PARTICLE_BLOCK" not in {hypothesis.family for hypothesis in truncated.hypotheses}

        full_blocks = [
            (
                hypothesis.fault.parameters["x_start"],
                hypothesis.fault.parameters["x_end"],
            )
            for hypothesis in full.hypotheses
            if hypothesis.family == "PARTICLE_BLOCK"
        ]
        kept_blocks = [
            (
                hypothesis.fault.parameters["x_start"],
                hypothesis.fault.parameters["x_end"],
            )
            for hypothesis in coarsened.hypotheses
            if hypothesis.family == "PARTICLE_BLOCK"
        ]
        assert coarsened.search_truncated
        assert len(kept_blocks) < len(full_blocks)
        assert kept_blocks != full_blocks[: len(kept_blocks)]
        assert full_blocks[0] in kept_blocks
        assert full_blocks[-1] in kept_blocks

    def test_budget_must_be_a_non_negative_integer(self, recipe: Recipe) -> None:
        with pytest.raises(ValueError, match="non-negative"):
            enumerate_hypotheses(recipe, max_simulations=-1)
        with pytest.raises(ValueError, match="non-negative"):
            enumerate_hypotheses(recipe, max_simulations=True)


class TestLikelihood:
    def test_image_term_uses_the_spec_noise_model(self) -> None:
        predicted_image = np.zeros((2, 2), dtype=np.uint8)
        surface = np.zeros(4, dtype=np.int64)
        predicted = PredictedObservations(image=predicted_image, surface=surface)
        profile = _profile(
            image_shape=(2, 2),
            label_flip_probability=0.02,
            public_height_probe_x=(0,),
        )
        p_correct = 1.0 - profile.label_flip_probability
        p_wrong = profile.label_flip_probability / 4
        assert p_correct == pytest.approx(0.98)
        assert p_wrong == pytest.approx(0.005)

        clean = negative_log_likelihood(predicted, predicted_image, [], profile)
        assert clean.image == pytest.approx(-4 * math.log(p_correct))
        assert clean.measurement == 0.0

        flipped = predicted_image.copy()
        flipped[0, 0] = 1
        dirty = negative_log_likelihood(predicted, flipped, [], profile)
        assert dirty.image == pytest.approx(-3 * math.log(p_correct) - math.log(p_wrong))

    def test_missing_heights_are_skipped_and_zero_is_a_real_measurement(self) -> None:
        image = np.zeros((1, 2), dtype=np.uint8)
        predicted = PredictedObservations(image=image, surface=np.full(4, 10, dtype=np.int64))
        profile = _profile(image_shape=(1, 2), height_sigma=1.0, public_height_probe_x=(0, 1))
        absent = negative_log_likelihood(predicted, image, [], profile)
        unavailable = negative_log_likelihood(
            predicted,
            image,
            [{"probe": "HEIGHT_PROBE", "x": 0, "value": "unavailable"}],
            profile,
        )
        omitted_value = negative_log_likelihood(
            predicted,
            image,
            [{"probe": "HEIGHT_PROBE", "x": 0}],
            profile,
        )
        window = negative_log_likelihood(
            predicted,
            image,
            [{"probe": "WINDOW_SCAN", "x": 0, "value": ((0, 0),)}],
            profile,
        )
        zero = negative_log_likelihood(
            predicted,
            image,
            [{"probe": "HEIGHT_PROBE", "x": 0, "value": 0}],
            profile,
        )

        assert absent.measurement == 0.0
        assert unavailable.measurement == 0.0
        assert omitted_value.measurement == 0.0
        assert window.measurement == 0.0
        assert zero.measurement == pytest.approx((0 - 10) ** 2 / 2.0)
        assert zero.measurement != unavailable.measurement

    def test_loss_subtracts_log_prior_and_uses_sigma(self) -> None:
        image = np.zeros((1, 1), dtype=np.uint8)
        predicted = PredictedObservations(image=image, surface=np.zeros(2, dtype=np.int64))
        profile = _profile(
            image_shape=(1, 1),
            height_sigma=2.0,
            public_height_probe_x=(0,),
        )
        fit = negative_log_likelihood(
            predicted,
            image,
            [{"probe": "HEIGHT_PROBE", "x": 0, "value": 2}],
            profile,
            prior=0.10,
        )

        assert fit.measurement == pytest.approx((2 - 0) ** 2 / (2.0 * 2.0**2))
        assert fit.loss == pytest.approx(fit.negative_log_likelihood - math.log(0.10))
        with pytest.raises(ValueError, match="prior"):
            negative_log_likelihood(predicted, image, [], profile, prior=0.0)

    def test_nominal_prediction_matches_the_public_sensors(self, recipe: Recipe) -> None:
        profile = _profile()
        nominal = simulate(recipe)
        predicted = predict_expected(nominal, profile)
        records = _height_records(predicted.surface, profile.public_height_probe_x)
        original = recipe.model_dump()

        h0 = negative_log_likelihood(predicted, predicted.image, records, profile, prior=H0_PRIOR)
        shifted = predict_expected(
            simulate(
                recipe,
                overrides=FaultSpec(
                    step_id="S03",
                    fault_type="MASK_SHIFT",
                    parameters={"mask_shift": 4},
                ),
            ),
            profile,
        )
        far = predict_expected(
            simulate(
                recipe,
                overrides=FaultSpec(
                    step_id="S03",
                    fault_type="MASK_SHIFT",
                    parameters={"mask_shift": 6},
                ),
            ),
            profile,
        )
        near_loss = negative_log_likelihood(
            shifted, predicted.image, records, profile, prior=0.02
        ).negative_log_likelihood
        far_loss = negative_log_likelihood(
            far, predicted.image, records, profile, prior=0.02
        ).negative_log_likelihood

        assert h0.negative_log_likelihood < near_loss
        assert near_loss != far_loss
        assert recipe.model_dump() == original

    def test_unknown_probe_is_rejected(self) -> None:
        image = np.zeros((1, 1), dtype=np.uint8)
        predicted = PredictedObservations(image=image, surface=np.zeros(1, dtype=np.int64))
        profile = _profile(image_shape=(1, 1), public_height_probe_x=(0,))
        with pytest.raises(ValueError, match="unsupported"):
            negative_log_likelihood(
                predicted,
                image,
                [{"probe": "SECRET_PROBE", "x": 0, "value": 1}],
                profile,
            )


class TestPosterior:
    def test_weights_are_prior_times_likelihood_and_stay_finite(self) -> None:
        priors = np.array([0.25, 0.25, 0.50])
        log_likelihoods = np.array([-2.0, -1.0, -1.0])
        weights = posterior_weights(priors, log_likelihoods)
        raw = priors * np.exp(log_likelihoods)

        assert weights == pytest.approx(raw / raw.sum())
        assert weights.sum() == pytest.approx(1.0)

        extreme = posterior_weights([0.10, 0.45, 0.45], [-1000.0, -1000.0, -1003.0])
        assert np.all(np.isfinite(extreme))
        assert extreme.sum() == pytest.approx(1.0)
        assert np.all(np.asarray([0.10, 0.45, 0.45]) * np.exp([-1000.0, -1000.0, -1003.0]) == 0.0)
        assert extreme[0] / extreme[1] == pytest.approx(0.10 / 0.45)

    def test_equal_likelihoods_preserve_the_prior(self) -> None:
        weights = posterior_weights([0.10, 0.20, 0.70], [0.0, 0.0, 0.0])
        assert weights == pytest.approx([0.10, 0.20, 0.70])

    def test_zero_likelihood_everywhere_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="zero for every"):
            posterior_weights([0.5, 0.5], [-math.inf, -math.inf])

    def test_clean_nominal_case_gives_h0_the_posterior_mode(self, recipe: Recipe) -> None:
        profile = _profile()
        nominal = simulate(recipe)
        predicted = predict_expected(nominal, profile)
        records = _height_records(predicted.surface, profile.public_height_probe_x)
        original = recipe.model_dump()

        result = evaluate_posterior(recipe, _public_case(recipe, profile), predicted.image, records)
        again = evaluate_posterior(recipe, _public_case(recipe, profile), predicted.image, records)

        assert not result.search_truncated
        assert result.enumerated_count == len(result.scores)
        assert result.scores[0].hypothesis.fault is None
        assert sum(score.posterior for score in result.scores) == pytest.approx(1.0)
        h0 = result.scores[0]
        assert all(h0.posterior >= score.posterior for score in result.scores)
        assert [score.posterior for score in result.scores] == pytest.approx(
            [score.posterior for score in again.scores]
        )
        losses = np.array([score.loss for score in result.scores])
        softmax = np.exp(-losses - np.max(-losses))
        softmax /= softmax.sum()
        assert [score.posterior for score in result.scores] == pytest.approx(softmax)
        assert recipe.model_dump() == original

    def test_budget_of_one_returns_only_h0(self, recipe: Recipe) -> None:
        profile = _profile()
        nominal = simulate(recipe)
        predicted = predict_expected(nominal, profile)
        result = evaluate_posterior(
            recipe,
            _public_case(recipe, profile),
            predicted.image,
            [],
            max_simulations=1,
        )

        assert result.search_truncated
        assert result.enumerated_count > 1
        assert len(result.scores) == 1
        assert result.scores[0].hypothesis.fault is None
        assert result.scores[0].posterior == pytest.approx(1.0)

    def test_empty_budget_is_rejected(self, recipe: Recipe) -> None:
        profile = _profile()
        image = np.zeros(profile.image_shape, dtype=np.uint8)
        with pytest.raises(ValueError, match="no hypotheses"):
            evaluate_posterior(recipe, _public_case(recipe, profile), image, [], max_simulations=0)

    def test_recipe_identity_must_match_the_public_case(self, recipe: Recipe) -> None:
        profile = _profile()
        case = _public_case(recipe, profile).model_copy(update={"recipe_id": "other_recipe"})
        image = np.zeros(profile.image_shape, dtype=np.uint8)
        with pytest.raises(ValueError, match="recipe_id"):
            evaluate_posterior(recipe, case, image, [])
