import pytest
from barge.reconcile.credits import Balance, allocate


@pytest.mark.parametrize(
    "credit,correction,principal,pending",
    [(20000, 20000, 0, 0), (60000, 60000, 0, 0), (80000, 60000, 0, 20000)],
)
def test_repeat(credit, correction, principal, pending):
    result = allocate(Balance(60000, 0), -credit)
    assert (result.correction, result.principal, result.pending) == (correction, principal, pending)
    assert result.remaining.excess == 60000 - correction


def test_cost_reduction_and_cap():
    first = allocate(Balance(300, 500), -400)
    assert (first.correction, first.principal, first.pending) == (300, 100, 0)
    second = allocate(first.remaining, -600)
    assert (second.correction, second.principal, second.pending) == (0, 400, 200)
    assert second.remaining == Balance(0, 0)
    assert allocate(None, -700).pending == 700
    with pytest.raises(ValueError):
        allocate(Balance(0, 1), 1)
    with pytest.raises(ValueError):
        Balance(-1, 1)
