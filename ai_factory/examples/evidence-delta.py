def transform(value):
    previous = value['previous']
    current = value['current']
    known = ['AVAILABLE', 'MISSING', 'MISMATCH', 'DUPLICATE', 'EXPIRED', 'EXPIRING', 'INVALID_METADATA']
    aliases = {}
    for alias in previous:
        aliases[alias] = True
    for alias in current:
        aliases[alias] = True
    new_risk = {}
    ongoing_risk = {}
    recovered = {}
    unchanged_available = {}
    unverified = {}
    newly_missing = {}
    for alias in aliases:
        before = previous.get(alias)
        after = current.get(alias)
        comparable = False
        if before in known:
            if after in known:
                comparable = True
        if comparable:
            if after == 'MISSING':
                if before != 'MISSING':
                    newly_missing[alias] = True
            if before == 'AVAILABLE':
                if after == 'AVAILABLE':
                    unchanged_available[alias] = True
                else:
                    new_risk[alias] = True
            else:
                if after == 'AVAILABLE':
                    recovered[alias] = True
                else:
                    ongoing_risk[alias] = True
        else:
            unverified[alias] = True
    return {'new_risk': sorted(new_risk), 'ongoing_risk': sorted(ongoing_risk), 'recovered': sorted(recovered), 'unchanged_available': sorted(unchanged_available), 'unverified': sorted(unverified), 'newly_missing': sorted(newly_missing)}