"""Configuration values for the paper metadata extractor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

DEFAULT_MIN_YEAR = 1900
DEFAULT_MAX_YEAR = datetime.now().year + 1


@dataclass(frozen=True)
class Config:
    """Validation settings shared throughout one audit run."""

    min_year: int = DEFAULT_MIN_YEAR
    max_year: int = DEFAULT_MAX_YEAR

    def __post_init__(self) -> None:
        """Reject invalid year ranges and non-integer bounds."""
        if (
            isinstance(self.min_year, bool)
            or isinstance(self.max_year, bool)
            or not isinstance(self.min_year, int)
            or not isinstance(self.max_year, int)
        ):
            raise ValueError("min_year and max_year must be integers")
        if self.min_year > self.max_year:
            raise ValueError(
                f"min_year ({self.min_year}) must be less than or equal to "
                f"max_year ({self.max_year})"
            )
