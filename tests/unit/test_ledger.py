from decimal import Decimal as D
import pytest
from barge.ledger.trace import pennies, Metric, Node, verify


@pytest.mark.parametrize("sign", [1, -1])
def test_rounding(sign):
    values = {"c": D("5.5") * sign, "a": D("5.5") * sign, "b": D("5.5") * sign}
    expected = {"a": 6 * sign, "b": 6 * sign, "c": 5 * sign}
    assert pennies(values) == pennies(dict(reversed(values.items()))) == expected
    assert pennies({"a": D("0.91") * sign, "b": D("0.89") * sign}) == {"a": sign, "b": sign}
    assert pennies({}) == {}
    with pytest.raises(ValueError):
        pennies({"x": D("NaN")})


def test_reject_unexplained_or_stale_nodes():
    from dataclasses import replace

    root = Metric("billed")
    item = Metric("billed", "2026-01")
    a = Node(root, "rev", "cents", 0, (item,), "sum")
    b = Node(item, "rev", "cents", 0, (), "No matching charges in this period")
    verify({root: a, item: b}, "rev")
    for invalid in [
        replace(a, value=1),
        replace(a, children=(item, item)),
        replace(a, children=(root,)),
    ]:
        with pytest.raises(ValueError):
            verify({root: invalid, item: b}, "rev")
    for invalid in [replace(b, revision="old"), replace(b, unit="tons"), replace(b, reason="")]:
        with pytest.raises(ValueError):
            verify({root: a, item: invalid}, "rev")
    with pytest.raises(ValueError):
        verify({root: a}, "rev")


def test_cannot_relabel_a_source_or_duplicate_it_under_another_invoice():
    root = Metric("face")
    child = Metric("face", "2026-06", invoice="A")
    other = Metric("face", "2026-06", invoice="B")
    leaf = Metric("face", "2026-06", invoice="A", line="row")
    nodes = {
        root: Node(root, "v", "cents", 200, (child, other), "sum"),
        child: Node(child, "v", "cents", 100, (leaf,), "one"),
        other: Node(other, "v", "cents", 100, (leaf,), "two"),
        leaf: Node(leaf, "v", "cents", 100, (), "charge", refs=("source",)),
    }
    with pytest.raises(ValueError):
        verify(nodes, "v")
