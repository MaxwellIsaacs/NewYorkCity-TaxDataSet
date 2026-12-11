"""Tests for _sanitize() — NaN/numpy type cleanup for JSON serialization."""

import json

import numpy as np

from pipeline.stage5_output import _sanitize


def test_float_nan_becomes_none():
    assert _sanitize(float("nan")) is None


def test_float_inf_becomes_none():
    assert _sanitize(float("inf")) is None
    assert _sanitize(float("-inf")) is None


def test_numpy_nan_becomes_none():
    assert _sanitize(np.nan) is None


def test_numpy_integer_becomes_int():
    result = _sanitize(np.int64(42))
    assert result == 42
    assert isinstance(result, int)


def test_numpy_float_becomes_float():
    result = _sanitize(np.float64(3.14))
    assert abs(result - 3.14) < 1e-6
    assert isinstance(result, float)


def test_numpy_float_nan_becomes_none():
    assert _sanitize(np.float64("nan")) is None


def test_numpy_bool_becomes_bool():
    assert _sanitize(np.bool_(True)) is True
    assert isinstance(_sanitize(np.bool_(False)), bool)


def test_nested_dict():
    data = {"a": float("nan"), "b": {"c": np.int64(5)}, "d": "hello"}
    result = _sanitize(data)
    assert result == {"a": None, "b": {"c": 5}, "d": "hello"}


def test_nested_list():
    data = [float("nan"), np.float64(1.5), "text", [np.int64(3)]]
    result = _sanitize(data)
    assert result == [None, 1.5, "text", [3]]


def test_sanitized_output_is_json_serializable():
    """The whole point: _sanitize output must survive json.dumps/loads."""
    data = {
        "name": None,
        "value": np.float64("nan"),
        "items": [np.int64(1), float("inf"), {"nested": np.bool_(True)}],
    }
    result = _sanitize(data)
    # Should not raise
    text = json.dumps(result)
    parsed = json.loads(text)
    assert parsed["value"] is None
    assert parsed["items"][1] is None
    assert parsed["items"][2]["nested"] is True


def test_regular_values_pass_through():
    """Normal Python values should not be modified."""
    assert _sanitize(42) == 42
    assert _sanitize(3.14) == 3.14
    assert _sanitize("hello") == "hello"
    assert _sanitize(None) is None
    assert _sanitize(True) is True
