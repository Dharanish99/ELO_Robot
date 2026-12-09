"""Live voice owner: stereo ALSA, streaming peer, local reflex and immediate cancel."""
from __future__ import annotations
import time
import wave
from pathlib import Path
from elo_runtime.channels import drain, latest_put, rss_bytes


def voice_worker(commands, events, stop, cancel, hardware_path, uri, token='', replay=False):
    from elo_hal.config import load_hardware_config
    from elo_hal.pcm import PCMDevice
    from elo_hal.replay_devices import ReplayPCM
    from .engine import PlaybackQueue, StereoProcessor
    from .network import NetworkLink
    from .reflex import ReflexSelector
    hw=load_hardware_config(hardware_path)
    factory=ReplayPCM if replay else PCMDevice
    capture=factory(hw.audio.capture_device,48000,2,'S32_LE',capture=True)
    playback=factory(hw.audio.playback_device,48000,2,'S16_LE')
    queue=PlaybackQueue(playback)
    processor=StereoProcessor(hw.audio)
    link=NetworkLink(uri,token)
    reflex=ReflexSelector(hw.path.parent/'assets/reflex')
    settings={'session':False,'muted':True,'auto_vad':True,'state':{}}
    listening=False
    waiting=False
    manual=False
    generation=0
    last_command=time.monotonic()
    last_status=retry_at=speech_at=start_at=0.0
    voice_frames=0
    error=''
    doa=None
    local_clip=False
    text=''
    reply=''
    completed=False
    last_remote_audio=0.0
    last_reflex=-100.0
    capture_pending=b''

    def abort():
        nonlocal generation,listening,waiting,manual,local_clip,completed
        generation=queue.cancel()
        link.command('cancel',generation)
        listening=waiting=manual=local_clip=completed=False

    def begin(is_manual):
        nonlocal listening,manual,start_at,waiting,completed,error,text,reply
        abort()
        # A fresh user turn must not inherit a prior backend terminal error.
        # Otherwise a successful retry looks failed to the Dashboard.
        error=''; text=''; reply=''
        listening=True; manual=is_manual; waiting=False; completed=False
        start_at=time.monotonic()
        if link.connected:
            if not link.command('start',generation,state=settings['state']):
                abort()

    def play_reflex(category):
        nonlocal local_clip,last_reflex,error
        if time.monotonic()-last_reflex<3.0: return
        path=reflex.select(category)
        if path:
            with wave.open(str(path),'rb') as wav:
                if (wav.getframerate(),wav.getnchannels(),wav.getsampwidth())!=(48000,2,2):
                    error=f'invalid reflex format: {path.name}'; return
                pcm=wav.readframes(min(wav.getnframes(),48000*4))
            queue.enqueue(generation,pcm)
            local_clip=True; last_reflex=time.monotonic()

    def finish():
        nonlocal listening,waiting
        listening=False; waiting=True
        if link.connected:
            if not link.command('end',generation): abort()
            play_reflex('thinking')
        else:
            play_reflex('apology')

    link.start()
    try:
        while not stop.is_set():
            now=time.monotonic()
            try:
                if cancel.is_set():
                    cancel.clear(); abort()
                for command in drain(commands):
                    kind=command.get('type')
                    if kind=='state':
                        last_command=now
                        old_muted=settings['muted']
                        settings.update(command)
                        if (settings['muted'] and not old_muted) or not settings['session']:
                            if listening or waiting or queue.size: abort()
                    elif kind=='start' and not settings['muted']:
                        # The parent already checked session/privacy. A start may
                        # overtake its latest state heartbeat in the process
                        # queue, so do not discard the manual turn for that race.
                        settings['session']=True
                        begin(True)
                    elif kind=='end' and listening: finish()
                if now-last_command>3.0: break
                if now<retry_at:
                    stop.wait(0.01)
                    continue
                if not playback.health().available: playback.acquire()
                if settings['muted']:
                    capture.close()
                elif not capture.health().available and now>=retry_at:
                    capture.acquire()
                raw=capture.read(960) if capture.health().available else b''
                capture_pending+=raw
                if len(capture_pending)>=960*8:
                    block,capture_pending=capture_pending[:960*8],capture_pending[960*8:]
                    pcm,estimate,input_rms=processor.process(block)
                    doa={'bearing_rad':estimate.bearing_rad,'confidence':estimate.confidence,
                         'verified':estimate.channel_order_verified,'timestamp':time.time()}
                    # Conservative ego gate: near-field speech must dominate current playback.
                    speech=input_rms>max(0.012,queue.rms*2.5)
                    voice_frames=voice_frames+1 if speech else 0
                    if speech: speech_at=now
                    if settings['session'] and settings['auto_vad'] and not listening and voice_frames>=6:
                        begin(False)  # Barge-in drops queued AND device PCM before network cancel.
                    if listening:
                        if link.connected and not link.send_audio(generation,pcm):
                            abort(); error='capture_network_backpressure'
                        if now-start_at>=20 or (not manual and now-speech_at>=0.7): finish()
                for event in drain(link.events,1 if queue.size<queue.capacity-131072 else 0):
                    if event.get('generation')!=generation: continue
                    kind=event.get('type')
                    if kind=='disconnected': abort(); play_reflex('apology')
                    elif kind=='pcm_output':
                        if local_clip:
                            # Drop the local continuation before the first real clause.
                            queue.chunks.clear(); queue.size=0; playback.drop(); local_clip=False
                        queue.enqueue(generation,event['pcm_s16le'])
                        last_remote_audio=now
                    elif kind=='turn_done':
                        completed=True
                        # The backend uses a terminal turn_done(status=error,
                        # code=...) for recognition/provider failures.  Treating
                        # that as a normal completion made the Dashboard jump
                        # from THINKING to IDLE without explaining why ELO did
                        # not speak.
                        if str(event.get('status','')).lower()=='error':
                            code=str(event.get('code') or 'TURN_FAILED').strip().upper()
                            error=f'backend_{code.lower()}'
                    elif kind=='transcript_partial': text=str(event.get('text',''))[:2000]
                    elif kind=='clause': reply=str(event.get('text',''))[:2000]
                    elif kind in {'emotion','action'}:
                        latest_put(events,{'type':kind,'event':event,'timestamp':time.time()})
                queue.pump()
                if waiting and ((completed and not queue.size and now-last_remote_audio>0.08) or now-start_at>30):
                    if not completed and now-start_at>30: abort()
                    waiting=False
                if now-last_status>=0.05:
                    status='RECORDING' if listening else ('SPEAKING' if queue.size or queue.rms>0.005 else ('THINKING' if waiting else 'IDLE'))
                    latest_put(events,{'type':'status','timestamp':time.time(),'status':status,
                        'backend_connected':link.connected,'capture_ready':capture.health().available,
                        'playback_ready':playback.health().available,'rms':queue.rms,'doa':doa,
                        'last_user_text':text,'last_reply':reply,'last_error':error or link.error,
                        'buffered_bytes':queue.size,'generation':generation,'rss_bytes':rss_bytes(),
                        'protocol':'2.0','evidence':'replay' if replay else 'runtime'})
                    last_status=now
            except Exception as exc:
                error=str(exc)
                try: abort()
                except Exception: pass
                capture.close(); playback.close(); retry_at=now+2.0
                latest_put(events,{'type':'status','timestamp':time.time(),'status':'OFFLINE',
                    'last_error':error,'backend_connected':link.connected,'capture_ready':False,'playback_ready':False})
                stop.wait(0.1)
            stop.wait(0.005)
    finally:
        capture.close(); playback.close(); link.close()
