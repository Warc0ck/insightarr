"""Rehearse a completed Insightarr snapshot on a fresh, disconnected Docker volume."""
import argparse
import json
from pathlib import Path
import re
import secrets
import subprocess
import sys
import time

# Run inside the matching application image, before starting its workers.
COPY = """
from pathlib import Path
import os, shutil, sys
from app import admin, store, users

source = Path('/source')
target = store.ROOT
if target != Path('/config') or any(target.iterdir()) or os.getuid() != 10001:
    sys.exit('Expected an empty application volume and the application user.')
os.umask(0o077)
try:
    for name, dest in [('secret.key', target/'secret.key'), (sys.argv[1], store.DB)]:
        path = source/name
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            sys.exit('Missing or unsafe snapshot or key.')
        with path.open('rb') as src, dest.open('xb') as dst:
            shutil.copyfileobj(src, dst)
    with store.db() as c:
        if not store.get(c, 'password'):
            sys.exit('Unexpected setup state. Stop and check the backup.')
        users.assert_admin(c)
        if not c.execute('SELECT 1 FROM services LIMIT 1').fetchone():
            sys.exit('No saved service to verify the key against. Check the pair independently.')
    admin._verify()
except Exception:
    sys.exit('Restore rejected. Check permissions, snapshot integrity and matching key.')
"""
READY = """
import json, urllib.request, sys
try:
    with urllib.request.urlopen('http://127.0.0.1:18374/api/setup', timeout=2) as r:
        if json.load(r).get('setup') is not False:
            sys.exit(2)
except OSError:
    sys.exit(1)
"""


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True).strip()


def rehearse(args):
    folder = args.directory.resolve(strict=True)
    if not folder.is_dir() or ',' in str(folder) or not re.fullmatch(r'snapshot-[0-9]+\.db', args.snapshot):
        sys.exit('Use a protected directory and an exact snapshot filename.')
    if not re.fullmatch(r'[a-z0-9][a-z0-9_-]*', args.project):
        sys.exit('Check the Compose project name.')
    image = docker('image', 'inspect', '--format', '{{.Id}}', '--', args.image)
    name = 'restore-' + secrets.token_hex(8)
    volume = name + '-data'
    print('Disposable rehearsal volume:', volume, flush=True)
    label = 'insightarr.rehearsal'
    docker('volume', 'create', '--label', label+'='+name, volume)
    info = json.loads(docker('volume', 'inspect', volume))[0]
    if (info['Name'] != volume or info['Driver'] != 'local' or info.get('Options')
            or info['Labels'] != {label: name} or name == args.project):
        sys.exit('Volume check failed. Do not start the application.')
    options = ['--pull=never', '--network', 'none', '--read-only', '--cap-drop=ALL',
               '--security-opt=no-new-privileges', '--tmpfs', '/tmp:rw,noexec,nosuid,size=32m',
               '--env', 'TZ='+args.zone, '--mount', f'type=volume,src={volume},dst=/config']
    docker('run', '--rm', *options, '--mount', f'type=bind,src={folder},dst=/source,readonly',
           image, 'python', '-c', COPY, args.snapshot)
    container = docker('run', '-d', '--name', name, '--log-driver=none', *options, image)
    try:
        for _ in range(30):
            code = subprocess.call(['docker', 'exec', container, 'python', '-c', READY])
            if code == 0:
                break
            if code != 1:
                sys.exit('Unexpected setup or startup failure. Check the backup.')
            time.sleep(1)
        else:
            sys.exit('Startup timed out. Check the backup and image.')
        docker('exec', container, 'python', '-m', 'app.setup', 'verify')
    finally:
        docker('stop', container)
        docker('rm', container)
    print('Offline verification passed. Keep the original backup for a separate restore.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('project', help='Original Compose project name')
    parser.add_argument('image', help='Verified local image matching the backup')
    parser.add_argument('zone', help='Original IANA time zone')
    parser.add_argument('directory', type=Path)
    parser.add_argument('snapshot', help='Exact completed snapshot filename')
    try:
        rehearse(parser.parse_args())
    except (OSError, subprocess.CalledProcessError):
        sys.exit('Rehearsal failed. Do not connect this copy to any service.')
