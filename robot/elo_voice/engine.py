"""Bounded playback and stereo processing, independently testable without ALSA."""
from __future__ import annotations
from collections import deque
import math
import numpy as np
from .gcc_phat import gcc_phat, delay_and_sum


class PlaybackQueue:
    def __init__(self, device, capacity_bytes=48000*4*4):
        self.device=device
        self.capacity=capacity_bytes
        self.chunks=deque()
        self.size=0
        self.generation=0
        self.rms=0.0

    def cancel(self):
        self.generation+=1
        self.chunks.clear(); self.size=0; self.rms=0.0
        self.device.drop()
        return self.generation

    def enqueue(self, generation, pcm):
        if generation!=self.generation: return False
        if len(pcm)%4: raise ValueError('backend PCM must be 48 kHz S16 stereo frames')
        if self.size+len(pcm)>self.capacity: raise BufferError('playback queue overflow')
        if pcm: self.chunks.append(bytes(pcm)); self.size+=len(pcm)
        return True

    def pump(self):
        if not self.chunks:
            self.rms*=0.8
            return
        chunk=self.chunks[0][:3840]  # Never hold more than 20 ms per device write.
        count=self.device.write(chunk)
        if count<=0: return
        data=np.frombuffer(chunk[:count],dtype='<i2').astype(np.float32)/32768.0
        self.rms=float(np.sqrt(np.mean(data*data))) if data.size else 0.0
        head=self.chunks.popleft()
        if count<len(head): self.chunks.appendleft(head[count:])
        self.size-=count


class StereoProcessor:
    def __init__(self, hardware):
        self.hardware=hardware
        # FIR anti-alias filtering before exact 48 -> 16 kHz decimation.
        x=np.arange(63)-31
        taps=np.sinc(2*(7200/48000)*x)*np.hamming(63)
        self.taps=taps/taps.sum()
        self.history=np.zeros(62)
        self.phase=0

    def process(self, raw):
        audio=self.hardware
        stereo=np.frombuffer(raw,dtype='<i4').reshape(-1,2).astype(np.float64)/2147483648.0
        left,right=stereo[:,0],stereo[:,1]
        if audio.microphone_channel_order=='right_left': left,right=right,left
        verified=audio.microphone_channel_order in {'left_right','right_left'}
        estimate=gcc_phat(left,right,48000,audio.microphone_spacing_m,verified)
        mono=delay_and_sum(left,right,estimate.delay_samples)
        joined=np.concatenate((self.history,mono))
        filtered=np.convolve(joined,self.taps,mode='valid')
        self.history=joined[-62:]
        down=filtered[self.phase::3]
        self.phase=(self.phase-len(filtered))%3
        pcm=(np.clip(down,-1,1)*32767).astype('<i2').tobytes()
        rms=float(math.sqrt(float(np.mean(mono*mono)))) if mono.size else 0.0
        return pcm,estimate,rms
