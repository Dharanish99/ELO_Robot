import unittest
import copy

from elo_hal.config import load_hardware_config, validate_hardware_config


class HardwareConfigTests(unittest.TestCase):
    def test_supplied_hardware_map_loads_and_preserves_known_facts(self):
        config = load_hardware_config()
        self.assertEqual(config.motors.stby_gpio, 7)
        self.assertEqual(config.display.uart_port, "/dev/ttyAMA0")
        self.assertEqual(config.audio.playback_rate_hz, 48000)
        self.assertEqual(config.camera.width, 640)
        self.assertEqual(config.validate(), ())

    def test_pin_collision_with_reserved_i2s_is_rejected(self):
        raw = copy.deepcopy(load_hardware_config().raw)
        raw["motors"]["stby_gpio"] = 21
        errors = validate_hardware_config(raw)
        self.assertTrue(any("reserved" in error.lower() for error in errors))


if __name__ == "__main__":
    unittest.main()
