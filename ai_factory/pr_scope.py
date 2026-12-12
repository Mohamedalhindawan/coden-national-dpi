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


def analyze(snapshot, *, review_tasks=False):
    main = sha(snapshot['main'])
    blobs = snapshot['blobs']
    if not isinstance(blobs, dict) or not blobs or not snapshot['pulls']:
        raise ValueError('missing snapshot')
    scopes, reviews, waves = {}, [], []
    compare = {}
    for pr in sorted(snapshot['pulls'], key=lambda item: item['number']):
        number, files = pr['number'], pr['files']
        if (type(number) is not int or number <= 0 or number in scopes
                or not isinstance(files, list) or not files or type(pr['changed_files']) is not int
                or len(files) != pr['changed_files'] or not isinstance(pr['base'], str) or not pr['base']):
            raise ValueError('duplicate PR or incomplete file list')
        paths, seen, matches = set(), set(), 0
        different = set()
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
                different.update((old, path))
            elif status in ('added', 'modified'):
                if sha(item['sha']) == blobs.get(path):
                    matches += 1
                else:
                    different.add(path)
            elif status == 'removed':
                different.add(path)
            else:
                raise ValueError('unsupported change')
        scopes[number] = paths
        compare[number] = sorted(different)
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
    result = dict(main=main, reviews=reviews, review_waves=waves,
                  execution_authorized=False, merge_authorized=False)
    if review_tasks:
        tasks, held = [], []
        for row in reviews:
            if row['route'] not in ('review_diff', 'verify_existing_content'):
                continue
            n = row['number']
            if row['overlaps']:
                held.append(n)
                continue
            paths_to_check = (sorted(scopes[n]) if row['route'] == 'verify_existing_content'
                              else compare[n])
            tasks.append(dict(number=n, main=main, head=row['head'], compare_paths=paths_to_check,
                              action='compare_content', execution_authorized=False))
        result.update(review_tasks=tasks, held_overlaps=held)
    return result


def compare(snapshot):
    """Check selected PR file records against independent head tree exports."""
    result = analyze(snapshot, review_tasks=True)
    heads = snapshot['head_trees']
    tasks = result['review_tasks']
    if not isinstance(heads, dict) or set(heads) != {str(t['number']) for t in tasks}:
        raise ValueError('tree selection mismatch')
    pulls = {pr['number']: pr for pr in snapshot['pulls']}
    for task in tasks:
        number = task['number']
        tree = heads[str(number)]
        if tree['head'] != task['head'] or not isinstance(tree['blobs'], dict):
            raise ValueError('stale head')
        task['tree_sha'] = sha(tree['tree_sha'])
        blobs = tree['blobs']
        for item in pulls[number]['files']:
            path = item['filename']
            if item['status'] == 'removed':
                if path in blobs:
                    raise ValueError('removed file present')
            elif sha(item['sha']) != blobs.get(path):
                raise ValueError('head blob mismatch')
        comparisons = []
        for path in task['compare_paths']:
            before = sha(snapshot['blobs'][path]) if path in snapshot['blobs'] else None
            after = sha(blobs[path]) if path in blobs else None
            state = ('absent_both' if before is after is None else 'equal' if before == after else 'head_only' if before is None
                     else 'main_only' if after is None else 'different')
            comparisons.append(dict(path=path, main_blob=before, head_blob=after, state=state))
        task['comparisons'] = comparisons
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('--review-tasks', action='store_true',
                        help='Include pinned read-only comparisons without selected path overlaps')
    parser.add_argument('--compare', action='store_true',
                        help='Require matching head tree exports and compare selected blobs')
    args = parser.parse_args()
    try:
        data = json.loads(args.snapshot.read_text(encoding='utf-8'), object_pairs_hook=unique_fields)
        result = compare(data) if args.compare else analyze(data, review_tasks=args.review_tasks)
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        parser.exit(2, 'Invalid PR snapshot or incomplete file records\n')
    print(json.dumps(result, sort_keys=True))


if __name__ == '__main__':
    main()
