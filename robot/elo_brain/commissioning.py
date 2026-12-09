"""Local deployment record binds motion approval to measured configuration files."""
import hashlib
import json
from pathlib import Path

CHECKS=('existing_wiring_checked','power_cutoff_reachable','wheels_lifted_stop_passed',
        'sensor_dropouts_stop_passed','motor_limits_checked','plane_r_reviewed')


def configuration_digest(hardware):
    paths=[hardware.path]
    paths.extend(hardware.path.parent / getattr(hardware.calibration,name)
                 for name in ('camera_path','range_path','drive_path'))
    digest=hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode()); digest.update(Path(path).read_bytes())
    return digest.hexdigest()


def motion_readiness(hardware, calibration_status):
    if any(calibration_status.get(key,{}).get('status')!='measured' for key in ('camera','range','drive')):
        return False,'measured_camera_range_drive_required'
    from .calibration import load_drive_calibration
    drive=load_drive_calibration(hardware.path.parent/hardware.calibration.drive_path).value
    if drive is None or drive.left_reverse_mps_per_pwm_percent is None or drive.right_reverse_mps_per_pwm_percent is None:
        return False,'measured_turn_wheel_reverse_scales_required'
    try:
        record=json.loads((hardware.path.parent/'data/motion_acceptance.json').read_text())
        if not all(record.get('checks',{}).get(name) is True for name in CHECKS):
            return False,'local_acceptance_checks_incomplete'
        if not record.get('operator') or not record.get('measured_at'):
            return False,'acceptance_provenance_missing'
        if record.get('configuration_sha256')!=configuration_digest(hardware):
            return False,'configuration_changed_since_acceptance'
        return True,'local_acceptance_recorded'
    except (OSError,ValueError,TypeError):
        return False,'local_acceptance_record_missing_or_invalid'
