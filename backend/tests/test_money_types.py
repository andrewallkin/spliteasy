"""Unit tests for the validated money/percentage input types."""

from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from app.schemas.money import Money, Percent, Weight, validate_money


class MoneyModel(BaseModel):
    amount: Money


class PercentModel(BaseModel):
    value: Percent


class WeightModel(BaseModel):
    weight: Weight


@pytest.mark.parametrize("accepted", ["10", "10.5", "10.50", "10.500", "0", "-3.99"])
def test_money_accepts_exact_cents(accepted: str) -> None:
    assert MoneyModel.model_validate({"amount": accepted}).amount == Decimal(accepted)


@pytest.mark.parametrize("rejected", ["10.005", "NaN", "Infinity", "-Infinity", "100000000.00"])
def test_money_rejects(rejected: str) -> None:
    with pytest.raises(ValidationError):
        MoneyModel.model_validate({"amount": rejected})


def test_money_rejects_python_float_nan() -> None:
    with pytest.raises(ValidationError):
        MoneyModel.model_validate({"amount": Decimal("NaN")})


@pytest.mark.parametrize("accepted", ["0", "0.01", "50", "99.99", "100"])
def test_percent_bounds(accepted: str) -> None:
    assert PercentModel.model_validate({"value": accepted}).value == Decimal(accepted)


@pytest.mark.parametrize("rejected", ["-0.01", "100.01", "1.001"])
def test_percent_rejected(rejected: str) -> None:
    with pytest.raises(ValidationError):
        PercentModel.model_validate({"value": rejected})


@pytest.mark.parametrize("accepted", ["0.01", "1", "2.5", "1000"])
def test_weight_bounds(accepted: str) -> None:
    assert WeightModel.model_validate({"weight": accepted}).weight == Decimal(accepted)


@pytest.mark.parametrize("rejected", ["0", "-1", "1000.01", "1.001"])
def test_weight_rejected(rejected: str) -> None:
    with pytest.raises(ValidationError):
        WeightModel.model_validate({"weight": rejected})


def test_validate_money_messages() -> None:
    with pytest.raises(ValueError) as too_many:
        validate_money(Decimal("10.005"))
    assert "at most 2 decimal places" in str(too_many.value)
