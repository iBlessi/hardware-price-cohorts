# SPDX-License-Identifier: MIT
"""Dependency-free matched-cohort hardware price indexing and inflection detection."""

from .cohort import (
    FAMILY_SPECS,
    MATCHED_FIELDS,
    PINNED_BASKETS,
    build_all,
    build_family_matched_rows,
    load_min_observations,
)
from .inflection import (
    COMPOSITION_PCT,
    CONFIRMED_PCT,
    FAMILY_METRICS,
    MAD_FLOOR_PCT,
    ROBUST_Z_CONFIRMED,
    detect_all,
    evaluate_series,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "FAMILY_SPECS",
    "MATCHED_FIELDS",
    "PINNED_BASKETS",
    "build_all",
    "build_family_matched_rows",
    "load_min_observations",
    "FAMILY_METRICS",
    "CONFIRMED_PCT",
    "COMPOSITION_PCT",
    "ROBUST_Z_CONFIRMED",
    "MAD_FLOOR_PCT",
    "evaluate_series",
    "detect_all",
]
