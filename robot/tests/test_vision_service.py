import unittest

from elo_vision.service import VisionLifecycleService


class FakeCamera:
    def __init__(self):
        self.acquires = 0
        self.closes = 0
        self.captures = 0

    def acquire(self):
        self.acquires += 1

    def close(self):
        self.closes += 1

    def capture(self):
        self.captures += 1
        return "synthetic-frame"


class FakeDetector:
    def __init__(self):
        self.acquires = 0
        self.releases = 0

    def acquire(self):
        self.acquires += 1

    def release(self):
        self.releases += 1


class VisionServiceTests(unittest.TestCase):
    def test_zero_references_release_camera_detector_and_skip_preview_encoder(self):
        camera, detector, encoded = FakeCamera(), FakeDetector(), []
        service = VisionLifecycleService(camera, detector, encoded.append, shutdown_grace_s=1.0)
        idle = service.tick(now=0.0)
        self.assertFalse(idle["running"])
        self.assertEqual(encoded, [])
        service.acquire("vision", "follow", now=1.0)
        active = service.tick(detections=[{"track_id": "a"}], now=1.0)
        self.assertTrue(active["camera_active"])
        self.assertTrue(active["detector_active"])
        self.assertEqual(camera.acquires, 1)
        self.assertEqual(detector.acquires, 1)
        self.assertEqual(encoded, [])
        service.release("vision", "follow", now=2.0)
        grace = service.tick(now=2.5)
        self.assertTrue(grace["running"])
        self.assertEqual(camera.closes, 0)
        service.tick(now=3.0)
        self.assertFalse(service.running)
        self.assertEqual(camera.closes, 1)
        self.assertEqual(detector.releases, 1)

    def test_follow_acquires_vision_and_preview_runs_only_for_subscriber(self):
        camera, detector, encoded = FakeCamera(), FakeDetector(), []
        service = VisionLifecycleService(camera, detector, lambda frame: encoded.append(frame) or b"jpeg",
                                          shutdown_grace_s=0.0)
        service.set_follow_requested(True, now=1.0)
        status = service.tick(detections=[{"track_id": "a"}], now=1.0)
        self.assertTrue(status["detector_active"])
        self.assertEqual(encoded, [])
        service.set_preview_requested(True, now=1.1)
        preview = service.tick(detections=[], now=1.1)
        self.assertEqual(preview["preview"], b"jpeg")
        self.assertEqual(encoded, ["synthetic-frame"])
        service.set_preview_requested(False, now=1.2)
        self.assertIsNone(service.tick(detections=[], now=1.2)["preview"])
        service.set_follow_requested(False, now=1.3)
        service.tick(now=1.3)
        self.assertFalse(service.running)
        self.assertEqual(camera.closes, 1)


if __name__ == "__main__":
    unittest.main()
