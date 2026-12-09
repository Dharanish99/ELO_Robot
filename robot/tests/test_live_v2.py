"""Live orchestration with explicit replay hardware, plus regression fault tests."""
import json
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen, Request

import numpy as np
from elo_brain.contracts import MotionRequest, SensorReading, SensorSnapshot
from elo_brain.motion import SafetyGate, MetricFollowController
from elo_brain.reflex import ReflexLoop
from elo_brain.drive import DriveCalibration
from elo_brain.target_model import CameraCalibration, RangeCalibration, MetricTargetModel
from elo_hal.replay_devices import ReplayPCM, ReplayMotor
from elo_hal.motion_output import MotionOutputBoundary
from elo_hal.config import load_hardware_config
from elo_voice.engine import PlaybackQueue, StereoProcessor
from elo_voice.mock_backend import MockBackend
from elo_vision.flow import SparseOpticalFlow
from elo_vision.preprocess import letterbox


def sensors(front=2.0,left=2.0,right=2.0,now=None):
    stamp=time.time() if now is None else now
    def reading(value): return SensorReading(value,stamp if value is not None else None,value is not None)
    return SensorSnapshot(reading(front),reading(left),reading(right),stamp)


def until(predicate, seconds=5):
    deadline=time.monotonic()+seconds
    while time.monotonic()<deadline:
        value=predicate()
        if value: return value
        time.sleep(.02)
    raise AssertionError('condition did not arrive before timeout')


class SafetyRegressionTests(unittest.TestCase):
    def test_stale_target_does_not_authorize_new_intent(self):
        model=MetricTargetModel(CameraCalibration(635,635),RangeCalibration(1.7,.42,.95))
        target=model.update('1',(.4,.1,.2,.8),(640,480),.9,10,monotonic_time=10)
        result=MetricFollowController().compute(target,now=10.5)
        self.assertEqual((result.linear_mps,result.angular_rps),(0,0))

    def test_left_image_target_commands_left_turn(self):
        model=MetricTargetModel(CameraCalibration(635,635),RangeCalibration())
        target=model.update('1',(.1,.1,.2,.8),(640,480),.9,10,monotonic_time=10)
        self.assertGreater(target.bearing_rad,0)
        self.assertGreater(MetricFollowController().compute(target,now=10).angular_rps,0)

    def test_unknown_side_cannot_slew_through_blocked_turn(self):
        gate=SafetyGate()
        for i in range(10):
            gate.apply(MotionRequest(10,.1,.2,.7,'test','test'),sensors(now=10),now=10)
        output=gate.apply(MotionRequest(10,.1,.2,.7,'test','test'),sensors(left=None,now=10),now=10)
        self.assertEqual((output.linear_mps,output.angular_rps),(0,0))

    def test_unknown_front_stops_rotation_as_well_as_translation(self):
        output=SafetyGate().apply(MotionRequest(10,.1,.2,.7,'test','test'),sensors(front=None,now=10),now=10)
        self.assertEqual((output.linear_mps,output.angular_rps),(0,0))

    def test_independent_reflex_stops_when_brain_intent_expires(self):
        motor=ReplayMotor()
        drive=DriveCalibration(.3,.01,.01,30,.95)
        reflex=ReflexLoop(sensors,MotionOutputBoundary(motor,drive),enabled=True)
        reflex.start()
        try:
            reflex.resume()
            reflex.submit(MotionRequest(time.time(),.1,.2,0,'planner','follow'))
            until(lambda: motor.command[0]>0)
            until(lambda: motor.command==(0,0),seconds=.4)
            self.assertTrue(reflex.thread.is_alive())
        finally: reflex.close()

    def test_stop_latch_cannot_be_overwritten_by_pending_submit(self):
        motor=ReplayMotor()
        reflex=ReflexLoop(sensors,MotionOutputBoundary(motor,DriveCalibration(.3,.01,.01,30,.95)),True)
        reflex.resume(); reflex.halt()
        reflex.submit(MotionRequest(time.time(),.1,.2,0,'planner','follow'))
        self.assertEqual(reflex.tick().linear_mps,0)

    def test_measured_reverse_scale_supports_in_place_turn(self):
        calibration=DriveCalibration(.4,.01,.01,30,.95,.02,.02)
        left,right=calibration.to_motor_percent(0,.5)
        self.assertAlmostEqual(left,-5)
        self.assertAlmostEqual(right,10)

    def test_direction_reversal_has_stop_dwell(self):
        motor=ReplayMotor()
        boundary=MotionOutputBoundary(motor,DriveCalibration(.4,.01,.01,30,.95,.01,.01))
        boundary.apply(MotionRequest(time.time(),.1,0,.5,'plane_r','turn'),True)
        output=boundary.apply(MotionRequest(time.time(),.1,0,-.5,'plane_r','turn'),True)
        self.assertEqual(output,(0,0))


class AudioVisionRegressionTests(unittest.TestCase):
    def test_cancellation_drops_device_pcm_and_rejects_late_audio(self):
        device=ReplayPCM(); device.acquire()
        playback=PlaybackQueue(device)
        playback.enqueue(0,b'\x20\0'*1920); playback.pump()
        self.assertTrue(device.writes)
        old=playback.generation
        playback.cancel()
        self.assertFalse(playback.enqueue(old,b'\0'*400))
        self.assertEqual(playback.size,0)
        self.assertEqual(device.drops,1)
        self.assertFalse(device.writes)

    def test_partial_pcm_write_preserves_unsent_frames(self):
        class Partial(ReplayPCM):
            def write(self,pcm): return min(40,len(pcm))
        playback=PlaybackQueue(Partial())
        playback.enqueue(0,b'\1\0'*100)
        playback.pump()
        self.assertEqual(playback.size,160)
        for _ in range(4): playback.pump()
        self.assertEqual(playback.size,0)

    def test_stereo_pcm_filters_and_decimates_in_bounded_chunks(self):
        processor=StereoProcessor(load_hardware_config().audio)
        rng=np.random.default_rng(7)
        stereo=rng.integers(-1000000,1000000,(960,2),dtype=np.int32)
        pcm,doa,rms=processor.process(stereo.astype('<i4').tobytes())
        self.assertEqual(len(pcm),640)
        self.assertIsNone(doa.bearing_rad)
        self.assertGreater(rms,0)

    def test_flow_tracks_known_translation(self):
        import cv2
        rng=np.random.default_rng(3)
        frame=rng.integers(0,256,(100,160,3),dtype=np.uint8)
        shifted=cv2.warpAffine(frame,np.float32([[1,0,3],[0,1,2]]),(160,100))
        flow=SparseOpticalFlow().estimate(frame,shifted,(20,20,120,80))
        self.assertIsNotNone(flow)
        self.assertAlmostEqual(flow.dx_px,3,delta=.3)
        self.assertAlmostEqual(flow.dy_px,2,delta=.3)

    def test_letterbox_clips_padding_without_expanding_box(self):
        _,transform=letterbox(np.zeros((100,200,3),np.uint8),(200,200))
        self.assertEqual(transform.box_to_original((0,0,200,75)),(0,0,200,25))

    def test_reflex_assets_are_valid_and_fit_bounded_playback(self):
        import wave
        root=Path(__file__).resolve().parents[1]/'assets/reflex'
        manifest=json.loads((root/'manifest.json').read_text())
        self.assertGreaterEqual(len(manifest['clips']),12)
        for clip in manifest['clips']:
            with wave.open(str(root/clip['path']),'rb') as wav:
                self.assertEqual((wav.getframerate(),wav.getnchannels(),wav.getsampwidth()),(48000,2,2))
                self.assertLessEqual(wav.getnframes(),4*48000)


class LiveOrchestrationTests(unittest.TestCase):
    def test_actual_core_workers_stream_turn_privacy_stop_and_shutdown(self):
        import elo_core.core as module
        from websockets.sync.client import connect
        with tempfile.TemporaryDirectory() as folder, MockBackend() as peer:
            cfg=replace(module.CORE_CONFIG,api_host='127.0.0.1',api_port=0,storage_dir=folder,
                        backend_ws_url=peer.uri,backend_http_url='http://127.0.0.1:1',
                        robot_device_token='test-token')
            with patch.object(module,'CORE_CONFIG',cfg):
                app=module.ELOCore(replay_mode=True)
            try:
                app.ws_api.host='127.0.0.1'; app.ws_api.port=0
                app.start()
                until(lambda: app.audio.status.get('capture_ready') and app.state.backend_connected,8)
                self.assertIsNotNone(app.audio.process.pid)
                until(lambda: app.camera.process and app.camera.process.is_alive())
                self.assertNotEqual(app.audio.process.pid,app.camera.process.pid)
                self.assertFalse(app.motion_output_enabled)
                self.assertTrue(app.start_interaction()[0])
                recording=app.start_recording()
                self.assertTrue(recording[0],f"{recording[1]}; status={app.audio.status}; "
                                f"process={app.audio.process}; peer_errors={peer.errors}")
                try:
                    until(lambda: peer.received_audio_bytes>0)
                except AssertionError:
                    self.fail(f"no audio; status={app.audio.status}; "
                              f"process={app.audio.process}; peer_errors={peer.errors}; "
                              f"turns={peer.turn_starts}; voice_thread_alive={app.voice_thread.is_alive()}; "
                              f"parent_error={app.state.ai_last_error}; "
                              f"last_heartbeat={time.monotonic()-app.audio._last_heartbeat:.2f}s; "
                              f"last_receive={time.monotonic()-app.audio._last_receive:.2f}s")
                app.stop_recording()
                until(lambda: bool(app.audio.status.get('last_reply')),5)
                port=app.api.server.server_address[1]
                with urlopen(f'http://127.0.0.1:{port}/v2/state') as response:
                    self.assertEqual(json.load(response)['schema_version'],2)
                ws_port=app.ws_api.server.socket.getsockname()[1]
                with connect(f'ws://127.0.0.1:{ws_port}/ws/app',proxy=None) as socket:
                    socket.send(json.dumps({'type':'select_target','x':'bad','frame_ts':time.time()}))
                    until_result=None
                    for _ in range(5):
                        message=json.loads(socket.recv(timeout=2))
                        if message['type']=='command_result': until_result=message; break
                    self.assertFalse(until_result['success'])
                    socket.send('{"type":"stop"}')
                    until(lambda: not app.conversation_active)
                request=Request(f'http://127.0.0.1:{port}/api/privacy/mute',
                                data=b'{"enabled":true}',headers={'Content-Type':'application/json'})
                started=time.monotonic()
                with urlopen(request,timeout=2) as response: self.assertTrue(json.load(response)['enabled'])
                self.assertLess(time.monotonic()-started,1)
                until(lambda: not app.audio.status.get('capture_ready',True))
                self.assertFalse(app.select_target(1)[0])
                self.assertEqual(app.motors.command,(0,0))
            finally: app.stop()
            self.assertIsNone(app.audio.process)
            self.assertIsNone(app.camera.process)
            self.assertFalse(app.reflex.thread.is_alive())


if __name__=='__main__': unittest.main()
