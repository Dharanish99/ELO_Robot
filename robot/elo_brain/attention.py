"""Local event attention, bounded remote requests and character persistence."""
from __future__ import annotations
import json
import math
import time
from pathlib import Path


class Attention:
    def __init__(self):
        self.bearing=None
        self.until=0.0
        self.source='idle'
        self.last_sound=0.0

    def observe(self, targets, selected, now):
        target=targets.get(str(selected)) if selected is not None else None
        if target is None and targets: target=max(targets.values(),key=lambda t:t.confidence)
        if target and -0.05<=time.time()-target.timestamp<0.35:
            self.bearing=target.bearing_rad; self.until=now+0.3; self.source='vision'

    def sound(self, doa, now):
        if not doa or not doa.get('verified') or doa.get('confidence',0)<0.5: return False
        bearing=doa.get('bearing_rad')
        if bearing is None or not math.isfinite(bearing): return False
        if not -0.05<=time.time()-doa.get('timestamp',0)<=0.3: return False
        if now<self.until and self.source=='vision': return False
        self.bearing=bearing; self.until=now+1.5; self.source='sound'; self.last_sound=now
        return True

    def gaze(self, now):
        return self.bearing if now<self.until else 0.10*math.sin(now*0.45)


def load_drives(path):
    try:
        value=json.loads(Path(path).read_text())
        return value if isinstance(value,dict) else None
    except (OSError,ValueError): return None


def save_drives(path, affect):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_suffix('.tmp')
    temporary.write_text(json.dumps(affect.export_state(),allow_nan=False),encoding='utf-8')
    temporary.replace(path)


def apply_action(request, display):
    """Requests have a bounded face/gaze scope; body actions go through follow/planner."""
    name=str(request.get('action',request.get('value','')))
    if name in {'look:left','look:right'}:
        display.director.request('curious','transient','backend-action',ttl_s=0.8,
                                 gaze_bearing_rad=0.5 if name=='look:left' else -0.5)
        return True
    if name=='nod':
        display.director.request('happy','transient','backend-action',ttl_s=0.6)
        return True
    # spin/approach/back_off are deliberately declined without a separate safe goal.
    return False
