def transform(value):
    previous = value["previous"]
    current = value["current"]
    added = {}
    removed = {}
    changed = {}
    unchanged = {}
    for name in current:
        if name in previous:
            if current[name] == previous[name]:
                unchanged[name] = True
            else:
                changed[name] = True
        else:
            added[name] = True
    for name in previous:
        if not (name in current):
            removed[name] = True
    return {
        "added": sorted(added),
        "removed": sorted(removed),
        "changed": sorted(changed),
        "unchanged": sorted(unchanged),
    }
