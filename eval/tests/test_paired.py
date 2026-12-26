import pytest

from devsupport_eval.paired import compare


def test_paired():
    a = {"a": {"ndcg@10": 0.25}, "b": {"ndcg@10": 0.5}}
    b = {"b": {"ndcg@10": 0.75}, "a": {"ndcg@10": 0.5}}
    assert compare(a, b)["ci95"] == (0.25, 0.25)
    with pytest.raises(ValueError):
        compare(a, {"a": b["a"]})
