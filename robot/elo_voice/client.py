"""Brain-side facade. No microphone, speaker, PCM or network blocking here."""
from __future__ import annotations
import multiprocessing as mp
import threading
import time
import uuid
import queue
from elo_runtime.channels import drain, latest_put
from .worker import voice_worker


class VoiceProcess:
    def __init__(self, cfg, state, display, settings, event_submitter, replay=False):
        self.cfg,self.state,self.display,self.settings=cfg,state,display,settings
        self.event_submitter=event_submitter
        self.replay=replay
        self.ctx=mp.get_context('spawn')
        self._lock=threading.RLock()
        self.process=None
        self.session_id=None
        self.started_at=None
        self.status={'status':'OFF','protocol':'2.0','backend_connected':False}
        self._last_heartbeat=0.0
        self._last_receive=time.monotonic()
        self._retry_at=0.0
        self.restarts=0

    def start(self):
        self.commands=self.ctx.Queue(32); self.events=self.ctx.Queue(64)
        self.stop_event=self.ctx.Event(); self.cancel_event=self.ctx.Event()
        self.process=self.ctx.Process(target=voice_worker,args=(self.commands,self.events,self.stop_event,
            self.cancel_event,str(self.cfg.hardware.path),self.cfg.backend_ws_url,self.cfg.robot_device_token,self.replay),
            name='elo-voice',daemon=True)
        self.process.start(); self._last_receive=time.monotonic()

    def poll(self, physical_state=None):
        with self._lock:
            return self._poll_locked(physical_state)

    def _poll_locked(self, physical_state=None):
        now=time.monotonic()
        if (not self.process or not self.process.is_alive()) and now>=self._retry_at:
            self._close_process(); self.start()
        if not self.process: return []
        if now-self._last_heartbeat>=0.1:
            latest_put(self.commands,{'type':'state','session':bool(self.session_id),
                'muted':bool(self.settings.snapshot().get('microphoneMuted',False)),
                'auto_vad':True,'state':physical_state or {}})
            self._last_heartbeat=now
        events=drain(self.events)
        for event in events:
            self._last_receive=now
            if event.get('type')=='status':
                self.status=event
                with self.state.lock:
                    self.state.audio_status=event.get('status','OFF')
                    self.state.backend_connected=event.get('backend_connected',False)
                self.display.speech_rms=float(event.get('rms',0))
                phase=event.get('status')
                if phase in {'RECORDING','THINKING','SPEAKING'}:
                    self.display.director.request('thinking' if phase=='THINKING' else 'curious',
                        'conversation','voice',ttl_s=0.3)
                else: self.display.director.clear('voice')
            elif event.get('type')=='emotion':
                payload=event['event']
                self.display.set_emotion(payload.get('emotion',payload.get('value','neutral')),source='backend',ttl_s=2)
        if now-self._last_receive>8:
            self._close_process(); self.restarts+=1
            self._retry_at=now+min(30,2**min(5,self.restarts))
            self.status={'status':'OFFLINE','last_error':'voice_worker_watchdog','backend_connected':False}
        return events

    def _command(self, kind):
        if not self.process or not self.process.is_alive(): raise RuntimeError('voice unavailable')
        try: self.commands.put_nowait({'type':kind})
        except queue.Full: raise RuntimeError('voice command queue full')

    def start_session(self):
        with self._lock:
            if not self.session_id:
                self.session_id=str(uuid.uuid4()); self.started_at=time.time()
                self.event_submitter('session_started',self.session_id,{})
            self._last_heartbeat=0.0
            return self.session_id

    def end_session(self):
        with self._lock:
            if self.process: self.cancel_event.set()
            if self.session_id:
                duration=max(0,time.time()-(self.started_at or time.time()))
                self.settings.add_usage(duration/60)
                self.event_submitter('session_ended',self.session_id,{'duration_seconds':duration})
            self.session_id=None; self.started_at=None; self._last_heartbeat=0.0

    def start_recording(self):
        with self._lock:
            if self.settings.snapshot().get('microphoneMuted'): raise RuntimeError('microphone muted')
            self.start_session()
            # Preserve ordering on the worker queue: the explicit unmuted state
            # must arrive before the start command. Without this, a Dashboard
            # unmute followed immediately by /audio/start can be discarded by a
            # worker that still has the previous muted heartbeat.
            latest_put(self.commands, {'type': 'state', 'session': True,
                                       'muted': False, 'auto_vad': True, 'state': {}})
            self._last_heartbeat = time.monotonic()
            self._command('start')

    def stop_recording(self):
        with self._lock:
            self._command('end')
            return {'success':True,'status':'processing','protocol':'2.0'}

    def snapshot(self): return {**self.status,'session_id':self.session_id,'processing':self.status.get('status') in {'THINKING','SPEAKING'}}

    def _close_process(self):
        if self.process:
            self.cancel_event.set(); self.stop_event.set(); self.process.join(0.7)
            if self.process.is_alive(): self.process.terminate(); self.process.join(1.0)
            self.process.close(); self.process=None
            for channel in (self.commands,self.events): channel.cancel_join_thread(); channel.close()

    def shutdown(self):
        with self._lock:
            self.end_session()
            self._close_process()
