"""Allocate a signed credit only within a verified target's remaining balance."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Balance:
    excess: int
    principal: int

    def __post_init__(self):
        if any(type(x) is not int or x < 0 for x in (self.excess, self.principal)):
            raise ValueError("Expected nonnegative cents")


@dataclass(frozen=True)
class Allocation:
    correction: int
    principal: int
    pending: int
    remaining: Balance | None


def allocate(balance: Balance | None, signed: int) -> Allocation:
    if type(signed) is not int or signed >= 0:
        raise ValueError("Expected negative credit cents")
    if balance is None:
        return Allocation(0, 0, -signed, None)
    correction = min(-signed, balance.excess)
    principal = min(-signed - correction, balance.principal)
    return Allocation(
        correction,
        principal,
        -signed - correction - principal,
        Balance(balance.excess - correction, balance.principal - principal),
    )
