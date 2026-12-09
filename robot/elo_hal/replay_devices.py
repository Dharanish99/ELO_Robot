"""Explicit replay devices; never claim physical authority."""
import time
from .interfaces import HardwareHealth


class ReplayPCM:
    def __init__(self, *args, capture=False, **kwargs):
        self.capture=capture
        self.available=False
        self.writes=[]
        self.drops=0
        self.last_read=0.0
    def acquire(self): self.available=True
    def close(self): self.available=False
    release=close
    def health(self): return HardwareHealth('replay_pcm',self.available,'simulation only')
    def read(self,frames=960):
        now=time.monotonic()
        if now-self.last_read<0.02: return b''
        self.last_read=now
        return bytes(frames*8)
    def write(self,pcm):
        self.writes.append(bytes(pcm))
        self.writes=self.writes[-10:]
        return len(pcm)
    def drop(self): self.drops+=1; self.writes.clear()


class ReplayMotor:
    def __init__(self,*args): self.command=(0.,0.)
    def acquire(self): pass
    def set(self,left,right): self.command=(left,right)
    def stop(self): self.command=(0.,0.)
    close=stop
    release=stop
    def health(self): return HardwareHealth('replay_motor',True,'physical authority disabled')


class ReplayUltrasonic:
    def __init__(self,*args): self.values={'front':None,'left':None,'right':None}
    def start(self): pass
    def stop(self): pass
    def snapshot(self): return dict(self.values)
    def snapshot_readings(self):
        return {key:{'distance_m':None if value is None else value/100.,'timestamp':time.time(),
                     'valid':value is not None} for key,value in self.values.items()}
