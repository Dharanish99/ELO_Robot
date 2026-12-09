"""Hardware configuration and low-level capability adapters for ELO."""

from .config import HardwareConfig, HardwareConfigError, load_hardware_config

__all__ = ["HardwareConfig", "HardwareConfigError", "load_hardware_config"]
