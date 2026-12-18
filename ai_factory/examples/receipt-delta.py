def transform(value):
    previous = value['previous']
    current = value['current']
    added = {}
    removed = {}
    retasked = {}
    receipt_changes = {}
    attempt_increases = {}
    attempt_decreases = {}
    unpinned = {}
    shared_receipts = {}
    first_alias = {}
    for alias in previous:
        if not (alias in current):
            removed[alias] = 1
    for alias in current:
        job = current[alias]
        receipt = job[1]
        if receipt == '':
            unpinned[alias] = 1
        else:
            if receipt in first_alias:
                shared_receipts[first_alias[receipt]] = 1
                shared_receipts[alias] = 1
            else:
                first_alias[receipt] = alias
        if alias in previous:
            old = previous[alias]
            if job[0] != old[0]:
                retasked[alias] = 1
            if receipt != old[1]:
                receipt_changes[alias] = 1
            if job[2] > old[2]:
                attempt_increases[alias] = 1
            if job[2] < old[2]:
                attempt_decreases[alias] = 1
        else:
            added[alias] = 1
    return {
        'added': sorted(added),
        'removed': sorted(removed),
        'retasked': sorted(retasked),
        'receipt_changes': sorted(receipt_changes),
        'attempt_increases': sorted(attempt_increases),
        'attempt_decreases': sorted(attempt_decreases),
        'unpinned': sorted(unpinned),
        'shared_receipts': sorted(shared_receipts)
    }
