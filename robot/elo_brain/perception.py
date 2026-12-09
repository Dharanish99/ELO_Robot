"""Brain-side observation ingestion and capability-based vision supervision."""
import time


class PerceptionMixin:
    def _vision_loop(self):
        last_generation=0
        last_clear=False
        next_scan=0.0
        while not self.stop_evt.is_set():
            now=time.monotonic()
            self._expire_capability_leases(now)
            visible=self.settings.snapshot().get('visibilityEnabled',True)
            if visible and self.autonomy_level!='parked' and now>=next_scan:
                # Local observation continues with the app closed; camera rests between scans.
                self.acquire_capability('vision','idle-observe',ttl_s=2.0)
                next_scan=now+30.0
            with self.capability_lock:
                self.capabilities.expire(now)
                retained=self.capabilities.is_active('camera') and not self._vision_suspended_by_resources and visible
                active=self.capabilities.is_requested('camera') and not self._vision_suspended_by_resources and visible
                detect=self.capabilities.is_requested('detector')
                preview=self.capabilities.is_requested('camera_preview') and not self._drop_preview
            if not retained and not last_clear:
                self.stop_robot(clear_audio=False)
                with self.target_lock:
                    self.target_states.clear(); self.target_model.discard(())
                    self.target_history.frames.clear(); self.target_history.current_ids.clear()
                    self.target_history.selected_id=None
                    self.selected_target_source='none'
                with self.state.lock:
                    self.state.tracks=[]; self.state.selected_id=None; self.state.requested_selected_id=None
                    self.state.camera_jpeg=None; self.state.preview_jpeg=None
                last_clear=True
            elif retained: last_clear=False
            with self.state.lock:
                selected=self.state.requested_selected_id
                if not preview: self.state.camera_jpeg=None; self.state.preview_jpeg=None
            settings={'active':active,'detect':detect,'preview':preview,'selected':selected,
                'stride':self._vision_stride,'fovea_only':self._vision_fovea_only,
                'yaw_rate':self.reflex.last_output.angular_rps if self.motion_output_enabled else 0.0}
            for observation in self.camera.update(retained,settings):
                generation=observation['generation']
                if last_generation and generation!=last_generation:
                    self.stop_robot(clear_audio=False)
                    with self.target_lock:
                        self.target_states.clear(); self.target_history.frames.clear()
                        self.target_history.selected_id=None; self.target_model.discard(())
                    with self.state.lock:
                        self.state.selected_id=None; self.state.requested_selected_id=None
                last_generation=generation
                self._vision_error=observation.get('error','')
                if self._vision_error: continue
                self._ingest_observation(observation)
            self.stop_evt.wait(0.01)

    def _ingest_observation(self, observation):
        frame_ts=observation['timestamp']
        if not -0.05<=time.time()-frame_ts<=0.35: return
        width,height=observation['width'],observation['height']
        tracks=observation['tracks']
        current={}
        sensors=self._sensor_snapshot()
        with self.target_lock:
            for track in tracks:
                if track.get('misses',0): continue
                x1,y1,x2,y2=track['bbox']
                if x2<=x1 or y2<=y1: continue
                bbox=(x1/width,y1/height,(x2-x1)/width,(y2-y1)/height)
                if len([t for t in tracks if not t.get('misses')]) == 1 and sensors.front.is_fresh(time.time()):
                    # With a measured global range cue, reject an echo that
                    # disagrees materially.  Without one, an aligned, single
                    # person may build only a low-confidence personal cue.
                    estimate = self.target_model.estimate_range(bbox, (width, height))
                    consistent = (estimate is None or abs(estimate.range_m - sensors.front.distance_m)
                                  <= 0.15 * estimate.range_m)
                    self.target_model.anchor(str(track['id']),bbox,(width,height),sensors.front.distance_m,
                        min(float(track['score']),track.get('hits',1)/8),
                        stationary=abs(self.reflex.last_output.linear_mps)+abs(self.reflex.last_output.angular_rps)<0.01,
                        unambiguous=consistent)
                target=self.target_model.update(str(track['id']),bbox,(width,height),float(track['score']),
                    frame_ts,monotonic_time=observation['monotonic'],
                    yaw_rate_rad_s=self.reflex.last_output.angular_rps if self.motion_output_enabled else 0.0,
                    identity_confidence=min(0.95,track.get('hits',1)/8))
                current[target.track_id]=target
            if current:
                # A visible person is an active local attention consumer.  The
                # lease is renewed by observations and naturally releases a few
                # seconds after the person is lost, so the camera does not run
                # merely because the dashboard happens to be closed.
                self.acquire_capability('vision', 'attention-track', ttl_s=5.0)
            self.target_model.discard(str(t['id']) for t in tracks)
            self.target_states=current
            self.target_history.record(frame_ts,current.values())
        with self.state.lock:
            self.state.tracks=tracks
            selected=observation.get('selected')
            if selected is not None: self.state.selected_id=selected
            if self.state.selected_id is not None and str(self.state.selected_id) in current:
                target=current[str(self.state.selected_id)]
                self.state.target_last_seen=time.monotonic()
                self.state.last_target={'id':self.state.selected_id,'bbox':list(target.bbox),'score':target.confidence}
            if observation.get('jpeg'):
                self.state.camera_jpeg=observation['jpeg']; self.state.preview_jpeg=observation['jpeg']
                self.state.camera_frame_at=frame_ts
            self.state.vision_fps=round(1/max(0.001,observation.get('frame_period_s',1)),1)
            self.state.tflite_ms=observation.get('inference_ms',0)
        self.detector=bool(observation.get('detector_loaded')) or None
        self.latest_observation_ts=frame_ts
        self.replay.record('observation',{'tracks':tracks,'frame_size':[width,height],
            'targets':[{'metric_state':t.to_dict()} for t in current.values()],
            'selected_id':str(self.state.selected_id) if self.state.selected_id is not None else None,
            'follow':self.follow_active,'conversation':self.conversation_active,
            'sensors':{name:{'distance_m':getattr(sensors,name).distance_m,
                'timestamp':getattr(sensors,name).timestamp,'valid':getattr(sensors,name).valid}
                for name in ('front','left','right')}},timestamp=frame_ts)
