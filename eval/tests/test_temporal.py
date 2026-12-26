import importlib.util
from pathlib import Path

import numpy as np
import pytest

spec = importlib.util.spec_from_file_location("temporal", Path(__file__).parents[1] / "temporal.py")
temporal = importlib.util.module_from_spec(spec)
spec.loader.exec_module(temporal)


def test_exact_merge_obeys_cutoff(tmp_path):
    np.savez(
        tmp_path / "unix-1.npz",
        labels=np.array([11, 8, 2]),
        vectors=np.array([[1.0, 0.0], [0.5, 0.0], [0.5, 0.0]]),
    )
    np.savez(tmp_path / "unix-2.npz", labels=np.array([3]), vectors=np.array([[0.75, 0.0]]))
    assert temporal.dense(tmp_path, np.array([[1.0, 0.0]]), {2, 3, 8}) == [
        [(3, 0.75), (2, 0.5), (8, 0.5)]
    ]
    with pytest.raises(ValueError, match="Incomplete"):
        temporal.dense(tmp_path, np.array([[1.0, 0.0]]), {2, 3, 8, 10})
