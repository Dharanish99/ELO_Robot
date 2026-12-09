#!/usr/bin/env python3
"""Build an isolated Pi test bundle without host state or credentials."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import tarfile

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
NAME = 'ELO_PI_V2_2026-10-09_TEST'
DIRECTORIES = ('elo_core', 'elo_follow', 'elo_brain', 'elo_hal', 'elo_runtime',
               'elo_vision', 'elo_voice', 'assets', 'models', 'config', 'tools',
               'tests', 'deploy')
ROOT_FILES = ('README.md', 'requirements.txt', 'hardware.toml', '.env.example',
              'start.sh', 'run.sh', 'run_core.sh', 'setup_pi.sh',
              'download_model.sh', 'install_service.sh')


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    release = ROOT / 'release'
    destination = release / NAME
    archive = release / (NAME + '.tar.gz')
    if destination.exists() or archive.exists():
        raise SystemExit('Bundle already exists; preserve or rename it before rebuilding.')
    sources = [ROOT / name for name in ROOT_FILES]
    for directory in DIRECTORIES:
        sources.extend(path for path in (ROOT / directory).rglob('*')
                       if path.is_file() and '__pycache__' not in path.parts
                       and path.suffix not in {'.pyc', '.pyo', '.log'}
                       and not path.is_symlink())
    sources.append(ROOT / 'data/golden_scenarios.json')
    destination.mkdir(parents=True)
    for source in sorted(sources):
        target = destination / source.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.suffix == '.sh':
            target.write_bytes(source.read_bytes().replace(b'\r\n', b'\n'))
        elif source.name == '.env.example':
            target.write_bytes(source.read_bytes().replace(b'ELO_AUTO_LISTEN=true', b'ELO_AUTO_LISTEN=false'))
        else:
            shutil.copyfile(source, target)
    shutil.copyfile(REPO_ROOT / 'docs/hardware/validation-runbook.md', destination / 'START_HERE.md')
    info = {
        'package': NAME, 'date': '2026-10-09', 'status': 'TEST_CANDIDATE',
        'start_here': 'START_HERE.md', 'motion_default': 'disabled',
        'template_override': 'automatic listening disabled for the first Pi test',
        'software_suite': {'tests': 78, 'failures': 1,
                           'unresolved': 'integrated voice input/backpressure; previous privacy timing failure'},
        'physical_pi_acceptance': 'not run',
        'source': 'current V2 working tree; preserved Git HEAD is the V1 baseline',
        'excluded': ['Git metadata', 'virtual environments', 'credentials/.env',
                     'local settings and affect state', 'calibration and commissioning records',
                     'generated logs and host test results', 'Python caches'],
    }
    (destination / 'PACKAGE_INFO.json').write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    files = sorted(path for path in destination.rglob('*') if path.is_file())
    manifest = ''.join(f'{sha256(path)}  {path.relative_to(destination).as_posix()}\n' for path in files)
    (destination / 'SHA256SUMS').write_text(manifest, encoding='utf-8')

    def attributes(member):
        member.uid = member.gid = 0
        member.uname = member.gname = ''
        member.mode = 0o755 if member.isdir() or member.name.endswith('.sh') else 0o644
        return member

    with tarfile.open(archive, 'w:gz') as bundle:
        bundle.add(destination, arcname=NAME, filter=attributes)
    expected = {path.relative_to(destination).as_posix(): path.read_bytes()
                for path in destination.rglob('*') if path.is_file()}
    with tarfile.open(archive, 'r:gz') as bundle:
        actual = {}
        for member in bundle.getmembers():
            if member.isfile():
                relative = Path(member.name).relative_to(NAME).as_posix()
                actual[relative] = bundle.extractfile(member).read()
        if actual != expected:
            raise SystemExit('Archive contents failed verification.')
    (release / (NAME + '.tar.gz.sha256')).write_text(
        f'{sha256(archive)}  {archive.name}\n', encoding='utf-8')
    print(json.dumps({'folder': str(destination), 'archive': str(archive),
                      'files': len(expected), 'bytes': archive.stat().st_size,
                      'sha256': sha256(archive), 'archive_verified': True}, indent=2))


if __name__ == '__main__':
    main()
