"""Immutable contribution trees and exact display allocations."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN
from typing import Mapping
from barge.models import SourceReference


def pennies(exact: Mapping[str, Decimal]) -> dict[str, int]:
    """Allocate fractional cents once, rounding the category, never each child."""
    if any(not v.is_finite() for v in exact.values()):
        raise ValueError("Nonfinite contribution")
    result = {k: int(v.to_integral_value(rounding=ROUND_DOWN)) for k, v in exact.items()}
    delta = int(sum(exact.values(), Decimal(0)).to_integral_value(rounding=ROUND_HALF_UP)) - sum(
        result.values()
    )
    direction = 1 if delta > 0 else -1
    ranked = sorted(exact, key=lambda k: (-direction * (exact[k] - result[k]), k))
    for k in ranked[: abs(delta)]:
        result[k] += direction
    return result


@dataclass(frozen=True, order=True)
class Metric:
    name: str
    month: str = ""
    job: str = ""
    invoice: str = ""
    line: str = ""
    token: str = ""


@dataclass(frozen=True)
class Node:
    key: Metric
    revision: str
    unit: str
    value: int | Decimal | None
    children: tuple[Metric, ...]
    reason: str
    source: SourceReference | None = None
    refs: tuple[str, ...] = ()
    residual: int | None = 0
    exact: Decimal | None = None
    rule: str = ""


def total(values, unit):
    value = Decimal(0) if unit == "tons" else 0
    for v in values:
        if v is None:
            return None
        value += v
    return value


def verify(nodes, revision):
    """Every edge is local to a revision and every nonempty path ends in evidence."""
    active = set()
    done = set()

    def walk(k):
        if k in done:
            return
        if k not in nodes or k in active:
            raise ValueError("Broken or cyclic contribution")
        n = nodes[k]
        if n.key != k or n.revision != revision or not n.reason:
            raise ValueError("Stale or unexplained contribution")
        if n.unit not in ("tons", "cents", "count"):
            raise ValueError("Invalid metric unit")
        if n.value is not None and (
            type(n.value) is not int
            if n.unit != "tons"
            else not isinstance(n.value, Decimal) or not n.value.is_finite()
        ):
            raise ValueError("Invalid metric value")
        active.add(k)
        if n.children:
            if len(set(n.children)) != len(n.children):
                raise ValueError("Repeated child")
            for child in n.children:
                if child.name != k.name or any(
                    parent and parent != part
                    for parent, part in (
                        (k.month, child.month),
                        (k.job, child.job),
                        (k.invoice, child.invoice),
                    )
                ):
                    raise ValueError("Misattributed metric contribution")
                walk(child)
                if nodes[child].unit != n.unit:
                    raise ValueError("Mixed units")
            if total((nodes[c].value for c in n.children), n.unit) != n.value:
                raise ValueError("Contribution mismatch")
        elif not n.source and not n.refs and (n.value != 0 or k.line or k.token):
            raise ValueError("Missing evidence")
        active.remove(k)
        done.add(k)

    for k in nodes:
        if not any((k.job, k.invoice, k.line, k.token)) and (
            not k.month or k.name.startswith("client_")
        ):
            walk(k)
    if len(done) != len(nodes):
        raise ValueError("Orphan trace")


def leaves(nodes, node):
    if nodes.get(node.key) != node:
        raise ValueError("Trace belongs to another revision")

    def walk(n):
        if n.children:
            for child in n.children:
                yield from walk(nodes[child])
        elif n.key.line or n.key.token:
            yield n

    return tuple(walk(node))


@dataclass(frozen=True)
class PathView:
    """Selection is by revision and key, independent of the visible sort order."""

    revision: str
    trail: tuple[Metric, ...]
    filters: tuple[tuple[str, str], ...]

    @classmethod
    def start(cls, node, filters=()):
        return cls(node.revision, (node.key,), tuple(filters))

    def node(self, ledger):
        return ledger.resolve(self.trail[-1], self.revision)

    def select(self, ledger, key):
        if key not in self.node(ledger).children:
            raise ValueError("Selection outside this metric")
        return PathView(self.revision, (*self.trail, key), self.filters)

    def back(self):
        return (
            PathView(self.revision, self.trail[:-1], self.filters) if len(self.trail) > 1 else self
        )
