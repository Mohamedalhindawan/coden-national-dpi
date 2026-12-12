"""Group read-only reviews of a selected GitHub PR snapshot by changed paths."""
import argparse
import json
from pathlib import Path
import re

from .review_queue import unique_fields


def sha(value):
    if not isinstance(value, str) or not re.fullmatch('[a-f0-9]{40}', value):
        raise ValueError('invalid commit or blob')
    return value


def analyze(snapshot):
    main = sha(snapshot['main'])
    blobs = snapshot['blobs']
    if not isinstance(blobs, dict) or not blobs or not snapshot['pulls']:
        raise ValueError('missing snapshot')
    scopes, reviews, waves = {}, [], []
    for pr in sorted(snapshot['pulls'], key=lambda item: item['number']):
        number, files = pr['number'], pr['files']
        if (type(number) is not int or number <= 0 or number in scopes
                or not isinstance(files, list) or not files or type(pr['changed_files']) is not int
                or len(files) != pr['changed_files'] or not isinstance(pr['base'], str) or not pr['base']):
            raise ValueError('duplicate PR or incomplete file list')
        paths, seen, matches = set(), set(), 0
        for item in files:
            path, status = item['filename'], item['status']
            if not isinstance(path, str) or not path or path in seen:
                raise ValueError('invalid or duplicate filename')
            seen.add(path)
            paths.add(path)
            if status == 'renamed':
                old = item['previous_filename']
                if not isinstance(old, str) or not old:
                    raise ValueError('missing rename origin')
                paths.add(old)
            elif status in ('added', 'modified'):
                matches += sha(item['sha']) == blobs.get(path)
            elif status != 'removed':
                raise ValueError('unsupported change')
        scopes[number] = paths
        if pr['base'] != 'main':
            route = 'check_base_branch'
        elif matches == len(files):
            route = 'verify_existing_content'
        else:
            route = 'review_diff'
            for wave in waves:
                if all(paths.isdisjoint(scopes[n]) for n in wave):
                    wave.append(number)
                    break
            else:
                waves.append([number])
        reviews.append(dict(number=number, head=sha(pr['head']), base=pr['base'],
                            files=len(files), matching_blobs=matches, route=route))
    for row in reviews:
        n = row['number']
        row['overlaps'] = [k for k in scopes if k != n and scopes[n] & scopes[k]]
    return dict(main=main, reviews=reviews, review_waves=waves,
                execution_authorized=False, merge_authorized=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.snapshot.read_text(encoding='utf-8'), object_pairs_hook=unique_fields)
        result = analyze(data)
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        parser.exit(2, 'Invalid PR snapshot or incomplete file records\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
