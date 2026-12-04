"""Read-only GitHub artifact metadata reconciliation; never admits runtime inputs."""
import json
import re
import sys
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


def main():
    with open(sys.argv[1], encoding='utf-8') as f:
        lanes = json.load(f)
    with open(sys.argv[3], encoding='utf-8') as f:
        response = json.load(f)
    lane = lanes[sys.argv[2]]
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
    print(json.dumps({'scope': 'METADATA_ONLY', 'build_authorized': False,
                      'release_authorized': False, 'results': rows}, indent=2))
    for row in rows:
        if row['status'] == 'EXPIRING':
            print('::warning::Artifact %d expires within 48 hours' % row['id'])
    return int(any(r['status'] not in ('AVAILABLE', 'EXPIRING') for r in rows))


if __name__ == '__main__':
    raise SystemExit(main())
