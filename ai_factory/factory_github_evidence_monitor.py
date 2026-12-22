"""Read-only GitHub artifact metadata reconciliation; never admits runtime inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import re
from datetime import datetime, timedelta, timezone


def inspect_artifacts(expected, artifacts, now):
    rows = []
    for aid, (name, digest, size) in sorted(expected.items()):
        matches = [a for a in artifacts if isinstance(a, dict) and type(a.get('id')) is int and a['id'] == aid]
        row = {'id': aid, 'name': name}
        if len(matches) != 1:
            row['status'] = 'MISSING' if not matches else 'DUPLICATE'
        else:
            a = matches[0]
            if (a.get('name'), a.get('digest'), a.get('size_in_bytes')) != (name, digest, size) or type(a.get('size_in_bytes')) is not int:
                row['status'] = 'MISMATCH'
            else:
                try:
                    expires = datetime.fromisoformat(a['expires_at'].replace('Z', '+00:00'))
                    if expires.tzinfo is None or type(a.get('expired')) is not bool:
                        raise ValueError('invalid expiry metadata')
                    row['expires_at'] = expires.astimezone(timezone.utc).isoformat()
                    row['status'] = ('EXPIRED' if a['expired'] or expires <= now else
                                     'EXPIRING' if expires - now <= timedelta(hours=48) else 'AVAILABLE')
                except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
                    row['status'] = 'INVALID_METADATA'
        rows.append(row)
    return rows


def check_retained_copy(path, digest, size):
    """Compare raw archive bytes without unpacking or executing their contents."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return 'UNREADABLE'
            if info.st_size != size:
                return 'MISMATCH'
            hasher = hashlib.sha256()
            remaining = size
            while remaining:
                chunk = stream.read(min(remaining, 1024 * 1024))
                if not chunk:
                    return 'MISMATCH'
                hasher.update(chunk)
                remaining -= len(chunk)
            if stream.read(1) or 'sha256:' + hasher.hexdigest() != digest:
                return 'MISMATCH'
            return 'VERIFIED'
    except FileNotFoundError:
        return 'MISSING'
    except OSError:
        return 'UNREADABLE'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest')
    parser.add_argument('lane')
    parser.add_argument('response')
    parser.add_argument('--retained-dir', type=Path,
                        help='Check <artifact-id>.zip in a trusted directory alongside remote metadata')
    args = parser.parse_args()
    with open(args.manifest, encoding='utf-8') as f:
        lanes = json.load(f)
    with open(args.response, encoding='utf-8') as f:
        response = json.load(f)
    lane = lanes[args.lane]
    if not isinstance(lane, list) or not lane:
        raise ValueError('expected a nonempty artifact lane')
    expected = {}
    for a in lane:
        if (not isinstance(a, dict) or type(a.get('id')) is not int or a['id'] <= 0
                or a['id'] in expected or not isinstance(a.get('name'), str) or not a['name']
                or not isinstance(a.get('digest'), str)
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', a['digest'])
                or type(a.get('size')) is not int or a['size'] <= 0):
            raise ValueError('invalid or duplicate expected artifact identity')
        expected[a['id']] = (a['name'], a['digest'], a['size'])
    rows = inspect_artifacts(expected, response['artifacts'], datetime.now(timezone.utc))
    scope = 'METADATA_ONLY'
    if args.retained_dir is not None:
        scope = 'METADATA_AND_RETAINED_BYTES'
        for row in rows:
            aid = row['id']
            _, digest, size = expected[aid]
            row['retained_copy'] = check_retained_copy(args.retained_dir / f'{aid}.zip', digest, size)
    print(json.dumps({'scope': scope, 'build_authorized': False,
                      'release_authorized': False, 'results': rows}, indent=2))
    for row in rows:
        if row['status'] == 'EXPIRING':
            print('::warning::Artifact %d expires within 48 hours' % row['id'], file=sys.stderr)
    return int(any(r['status'] not in ('AVAILABLE', 'EXPIRING')
                   or (args.retained_dir is not None and r['retained_copy'] != 'VERIFIED')
                   for r in rows))


if __name__ == '__main__':
    raise SystemExit(main())
