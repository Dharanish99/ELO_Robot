"""Live camera/model worker. Only this process imports the detector or OpenCV."""
from __future__ import annotations
import time
from elo_runtime.channels import drain, latest_put, rss_bytes


def vision_worker(commands, observations, stop, hardware_path, generation, replay=False):
    from elo_follow.config import load_config
    from elo_hal.config import load_hardware_config
    from dataclasses import replace
    cfg = load_config()
    hw = load_hardware_config(hardware_path)
    cfg = replace(cfg, hardware=hw)
    if replay:
        while not stop.wait(0.03):
            for command in drain(commands):
                if command.get('type') == 'inject':
                    latest_put(observations, {**command['observation'], 'generation': generation})
        return
    import cv2
    import numpy as np
    from elo_hal.camera import CameraSource
    from elo_follow.tracker import LightweightPeopleTracker, appearance_hist
    from .flow import SparseOpticalFlow
    camera = CameraSource(cfg, hw)
    tracker = LightweightPeopleTracker(cfg)
    flow = SparseOpticalFlow()
    detector = None
    settings = {'active': False, 'detect': False, 'preview': False, 'selected': None,
                'stride': 1, 'fovea_only': False, 'yaw_rate': 0.0}
    previous = None
    last_command = time.monotonic()
    last_full = last_fovea = last_preview = 0.0
    last_frame = time.monotonic()
    confirmed = {}
    try:
        while not stop.is_set():
            now = time.monotonic()
            for message in drain(commands):
                settings.update(message)
                last_command = now
            if now-last_command > 3.0:
                break  # Orphaned worker releases hardware.
            if not settings['active']:
                stop.wait(0.02)
                continue
            started = time.monotonic()
            try:
                frame = camera.capture()
                timestamp = time.time()
                now = time.monotonic()
                h,w = frame.shape[:2]
                dt = min(0.2, now-last_frame)
                last_frame = now
                if previous is not None and settings['detect']:
                    for track in tracker.tracks:
                        shift = flow.estimate(previous, frame, track.bbox)
                        dx = shift.dx_px if shift else hw.camera.focal_x_px * settings['yaw_rate'] * dt
                        dy = shift.dy_px if shift else 0.0
                        track.bbox = [float(np.clip(track.bbox[i]+(dx if i%2==0 else dy),0,w if i%2==0 else h)) for i in range(4)]
                        # Flow advances position; detector age/identity remain unchanged.
                previous = frame
                requested = settings['selected']
                if requested != tracker.selected_id:
                    # A None request is an explicit Dashboard clear, not an
                    # instruction to keep reacquiring the prior target.
                    tracker.clear_selection()
                    if requested is not None:
                        tracker.select(requested)
                infer_ms = 0.0
                if settings['detect'] and detector is None:
                    from elo_hal.verify import _model_check
                    check = _model_check(hw)
                    if check.status != 'ok':
                        raise RuntimeError(check.detail)
                    from elo_follow.models import PersonDetector
                    detector = PersonDetector(str(hw.path.parent / hw.camera.detector_model_path),
                        cfg.input_width,cfg.input_height,cfg.person_class_id,cfg.confidence_high,cfg.confidence_low)
                full_due = now-last_full >= 0.5 * settings['stride']
                chosen = next((t for t in tracker.tracks if t.id==tracker.selected_id),None)
                if settings['detect'] and full_due and not settings['fovea_only']:
                    begin = time.monotonic()
                    detections = detector.infer(frame,include_low=True)
                    tracker.update(detections,frame)
                    infer_ms = (time.monotonic()-begin)*1000
                    last_full = now
                    for track in tracker.tracks:
                        if track.misses==0:
                            confirmed[track.id] = now
                elif settings['detect'] and chosen and now-last_fovea>=0.1*settings['stride']:
                    cx,cy=(chosen.bbox[0]+chosen.bbox[2])/(2*w),(chosen.bbox[1]+chosen.bbox[3])/(2*h)
                    begin=time.monotonic()
                    detections=detector.infer_fovea(frame,(cx,cy),include_low=True)
                    candidates=[]
                    for det in detections:
                        box=[v*(w if i%2==0 else h) for i,v in enumerate(det['bbox_norm'])]
                        det={**det,'bbox':box,'appearance':appearance_hist(frame,box,cfg.hist_h_bins,cfg.hist_s_bins)}
                        cost=tracker._cost(chosen,det,frame.shape)
                        if cost is not None:
                            candidates.append((cost,det))
                    candidates.sort(key=lambda c:c[0])
                    if candidates and (len(candidates)==1 or candidates[0][0]+0.12<candidates[1][0]):
                        tracker._update_track(chosen,candidates[0][1])
                        confirmed[chosen.id]=now
                    infer_ms=(time.monotonic()-begin)*1000
                    last_fovea=now
                tracks=[]
                for item in tracker.snapshot(w,h):
                    age=now-confirmed.get(item['id'],0)
                    item['observation_age_s']=age
                    item['misses']=0 if age<=0.6 else max(1,item['misses'])
                    if age<=cfg.reacquire_max_age_s:
                        tracks.append(item)
                jpeg=None
                if settings['preview'] and now-last_preview >= 1.0/max(1,cfg.jpeg_preview_hz):
                    # Pi 5 has no hardware JPEG encoder; encode only subscribed frames.
                    ok,data=cv2.imencode('.jpg',cv2.cvtColor(frame,cv2.COLOR_RGB2BGR),[cv2.IMWRITE_JPEG_QUALITY,72])
                    jpeg=data.tobytes() if ok else None
                    last_preview=now
                latest_put(observations,{'generation':generation,'timestamp':timestamp,'monotonic':now,
                    'tracks':tracks,'selected':tracker.selected_id,'width':w,'height':h,
                    'jpeg':jpeg,'inference_ms':infer_ms,'detector_loaded':detector is not None,
                    'rss_bytes':rss_bytes(),'error':'','frame_period_s':max(0.001,dt)})
            except Exception as exc:
                latest_put(observations,{'generation':generation,'timestamp':time.time(),'error':str(exc),'tracks':[]})
                camera.close(); detector=None; previous=None
                stop.wait(1.0)
            stop.wait(max(0,1.0/30-(time.monotonic()-started)))
    finally:
        camera.close()


class VisionProcess:
    """Spawn only on demand; close process and its native libraries after grace."""
    def __init__(self, hardware_path, replay=False):
        import multiprocessing as mp
        self.ctx=mp.get_context('spawn')
        self.hardware_path=str(hardware_path)
        self.replay=replay
        self.process=None
        self.generation=0
        self.last_observation={}
        self._last_send=0.0
        self._last_receive=0.0
        self._retry_at=0.0
        self.restarts=0

    def acquire(self):
        if self.process and self.process.is_alive():
            return
        self.close()
        self.generation+=1
        self.commands=self.ctx.Queue(maxsize=4)
        self.observations=self.ctx.Queue(maxsize=2)
        self.stop_event=self.ctx.Event()
        self.process=self.ctx.Process(target=vision_worker,args=(self.commands,self.observations,self.stop_event,
            self.hardware_path,self.generation,self.replay),name='elo-vision',daemon=True)
        self.process.start()
        self._last_receive=time.monotonic()

    def update(self, retained, settings):
        now=time.monotonic()
        if not retained:
            self.close()
            return []
        if now<self._retry_at:
            return []
        if not self.process or not self.process.is_alive():
            self.acquire()
        if now-self._last_send>=0.1:
            latest_put(self.commands,settings)
            self._last_send=now
        messages=drain(self.observations,4)
        if messages:
            self.last_observation=messages[-1]
            self._last_receive=now
        if settings.get('active') and now-self._last_receive>8.0:
            self.close(); self.restarts+=1; self._retry_at=now+min(30,2**min(5,self.restarts))
        return [m for m in messages if m.get('generation')==self.generation]

    def health(self):
        from elo_hal.interfaces import HardwareHealth
        return HardwareHealth('camera', bool(self.process and self.process.is_alive()) and not self.last_observation.get('error'),
                              self.last_observation.get('error','worker idle'))

    def close(self):
        if self.process:
            self.stop_event.set()
            self.process.join(0.7)
            if self.process.is_alive():
                self.process.terminate(); self.process.join(1.0)
            self.process.close(); self.process=None
            for channel in (self.commands,self.observations):
                channel.cancel_join_thread(); channel.close()
            self.last_observation={}

    release=close
