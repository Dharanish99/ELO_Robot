#!/usr/bin/env python3
"""Pre-render Piper clips once; the robot only reads prepared 48 kHz stereo PCM."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import wave

PHRASES={
    'acknowledgement':['Mm-hm.','Okay.','Got it.'],
    'thinking':['Hmm.','Let me think.','One moment.'],
    'delight':['Ooh!','That is fun!'],
    'confusion':['Hmm?','I am stuck.'],
    'apology':['I am offline.','I cannot connect right now.'],
    'backchannel':['I see.','Go on.'],
}


def build(model, output):
    import numpy as np
    from piper import PiperVoice
    voice=PiperVoice.load(str(model))
    output=Path(output)
    manifest={'engine':'Piper','voice':Path(model).stem,'encoding':'pcm_s16le',
              'sample_rate_hz':48000,'channels':2,'clips':[]}
    for category,phrases in PHRASES.items():
        directory=output/category; directory.mkdir(parents=True,exist_ok=True)
        for index,phrase in enumerate(phrases):
            buffer=io.BytesIO()
            with wave.open(buffer,'wb') as wav: voice.synthesize_wav(phrase,wav)
            buffer.seek(0)
            with wave.open(buffer,'rb') as wav:
                rate=wav.getframerate(); samples=np.frombuffer(wav.readframes(wav.getnframes()),dtype='<i2').astype(float)
            # Resample at build time; no whole-response DSP in the runtime.
            count=round(len(samples)*48000/rate)
            resampled=np.interp(np.arange(count)*rate/48000,np.arange(len(samples)),samples)
            if count>4*48000: raise ValueError('reflex must be shorter than four seconds')
            fade=min(480,count//2)
            resampled[:fade]*=np.linspace(0,1,fade); resampled[-fade:]*=np.linspace(1,0,fade)
            pcm=np.repeat(np.clip(resampled*.7,-32768,32767).astype('<i2')[:,None],2,axis=1).tobytes()
            path=directory/f'{index+1:02}.wav'
            with wave.open(str(path),'wb') as wav:
                wav.setnchannels(2); wav.setsampwidth(2); wav.setframerate(48000); wav.writeframes(pcm)
            manifest['clips'].append({'path':str(path.relative_to(output)).replace('\\','/'),'text':phrase,
                'duration_s':round(count/48000,3),'sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
    (output/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(f'Generated {len(manifest["clips"])} Piper reflex clips in {output}')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model',required=True)
    parser.add_argument('--output',default='assets/reflex')
    args=parser.parse_args(); build(args.model,args.output)
