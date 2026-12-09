"""Compatibility import for old V1 callers; GPIO chip access lives in elo_hal."""

from elo_hal.gpio import open_pi_header_chip

__all__ = ["open_pi_header_chip"]
