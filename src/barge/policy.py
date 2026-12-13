"""Versioned, immutable vendor terms. Match whole named locations, not substrings."""
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
import re
import tomllib


def normalized(name):
    # Printed river-mile markers are annotations, not alternate dock names.
    text = re.sub(r"\s*\[[^\[\]]+\]\s*$", "", name)
    return " ".join(re.findall(r"\w+", text.casefold()))


def labels(names, city):
    return frozenset(
        normalized(label)
        for name in names
        for label in (name, city + " " + name, name + " " + city)
    )


@dataclass(frozen=True)
class Route:
    origin: str
    dock: str
    origins: frozenset[str]
    docks: frozenset[str]
    contract: str
    job: str
    rate: Decimal
    factor: Decimal


@dataclass(frozen=True)
class Policy:
    version: str
    digest: str
    source: str
    minimum: Decimal
    base: Decimal
    routes: tuple[Route, ...]

    def route(self, origin, destination, contract):
        matches = [
            r
            for r in self.routes
            if r.contract == contract
            and normalized(origin) in r.origins
            and normalized(destination) in r.docks
        ]
        return matches[0] if len(matches) == 1 else None


def load(path):
    raw = path.read_bytes()
    config = tomllib.loads(raw.decode())
    routes = []
    for origin, prices in config["rates"].items():
        o = config["origins"][origin]
        for destination, price in prices.items():
            d = config["docks"][destination]
            routes.append(
                Route(
                    o["names"][0],
                    d["name"],
                    labels(o["names"], o["city"]),
                    labels([d["name"]], d["city"]),
                    d["contract"],
                    d["job"],
                    Decimal(price),
                    Decimal(o["gallons_per_ton"]),
                )
            )
    policy = Policy(
        config["version"],
        sha256(raw).hexdigest(),
        config["source"],
        Decimal(config["minimum_tons"]),
        Decimal(config["base_usd_per_gallon"]),
        tuple(routes),
    )
    if not policy.routes or not all(
        n.is_finite() and n > 0
        for n in [
            policy.minimum,
            policy.base,
            *(r.rate for r in routes),
            *(r.factor for r in routes),
        ]
    ):
        raise ValueError("Invalid vendor policy")
    return policy


POLICY = load(Path(__file__).resolve().parents[2] / "config/contracts.toml")
