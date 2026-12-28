"""Launch countries and the curated streaming services users can pick (feat-020).

IDs are TMDB watch-provider IDs, from spike 08 Q5 (`docs/spikes/08-tmdb-and-providers.md`),
checked against TMDB's `/watch/providers/movie` list on 2026-12-28 (a `live_tmdb` test
re-checks them). The list is a code constant on purpose: versioned, reviewed in PRs, and
read without a database call (owner, 2026-12-28). Stored availability keeps every flat-rate
provider ID, so a service can be added later without re-ingesting.

Left out on purpose: live-TV bundles (YouTube TV, fuboTV, Philo), Tivify, and ad tiers or
channels sold through another service (e.g. Amazon Channels). Those are not aliased onto a
main service yet (feat-035 measures it): an unaliased offer can only hide a film (P1).
"""

from collections.abc import Mapping
from typing import Final, Literal

Country = Literal["ES", "US", "BO"]

PROVIDERS: Final[Mapping[Country, Mapping[int, str]]] = {
    "ES": {
        8: "Netflix",
        119: "Amazon Prime Video",
        337: "Disney Plus",
        149: "Movistar Plus+ Ficción Total",
        2241: "Movistar Plus+",
        1899: "HBO Max",
        1773: "SkyShowtime",
        63: "Filmin",
        350: "Apple TV+",
        62: "Atres Player",
        393: "FlixOlé",
        11: "MUBI",
    },
    "US": {
        8: "Netflix",
        9: "Amazon Prime Video",
        337: "Disney Plus",
        1899: "HBO Max",
        15: "Hulu",
        386: "Peacock Premium",
        350: "Apple TV+",
        2303: "Paramount Plus Premium",
        2616: "Paramount Plus Essential",
        43: "Starz",
        34: "MGM Plus",
        526: "AMC+",
        258: "Criterion Channel",
        99: "Shudder",
        11: "MUBI",
    },
    "BO": {
        8: "Netflix",
        119: "Amazon Prime Video",
        337: "Disney Plus",
        1899: "HBO Max",
        531: "Paramount Plus",
        350: "Apple TV+",
        11: "MUBI",
    },
}


def streamable_key(country: Country, provider_id: int) -> str:
    """The `"country:provider"` string stored in `Movie.streamable` (architecture §5)."""
    return f"{country}:{provider_id}"


def curated_service_keys() -> list[str]:
    """Every curated service as a `"country:provider"` key, in list order."""
    return [streamable_key(country, p) for country, services in PROVIDERS.items() for p in services]
