#!/usr/bin/env python3
"""Record completed local motion checks; never run motors or invent measurements."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from elo_hal.config import load_hardware_config
from elo_brain.commissioning import CHECKS, configuration_digest


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--operator',required=True)
    parser.add_argument('--evidence',required=True,help='Path to your actual Pi acceptance report JSON')
    args=parser.parse_args()
    hw=load_hardware_config()
    evidence=json.loads(Path(args.evidence).read_text())
    if not all(evidence.get('checks',{}).get(name) is True for name in CHECKS):
        parser.error('Evidence must record all completed checks: '+', '.join(CHECKS))
    if evidence.get('evidence')!='physical_robot': parser.error('requires physical_robot evidence')
    digest=configuration_digest(hw)
    record={'operator':args.operator,'measured_at':datetime.now(timezone.utc).isoformat(),
        'checks':evidence['checks'],'evidence_path':str(Path(args.evidence).resolve()),
        'configuration_sha256':digest}
    path=ROOT/'data/motion_acceptance.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(record,indent=2))
    print('Recorded completed checks. Motion is requested locally with ELO_MOTION_ENABLED=1 at next startup.')


if __name__=='__main__': main()
