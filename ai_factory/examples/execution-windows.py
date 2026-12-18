def transform(value):
    events = {}
    worker = 0
    for job in value:
        start = value[job][0]
        end = value[job][1]
        if start < 0:
            return {"error": "invalid_window"}
        if end < start:
            return {"error": "invalid_window"}
        if end > start:
            worker += end - start
            events[start] = events.get(start, 0) + 1
            events[end] = events.get(end, 0) - 1
    active = 0
    parallel = 0
    peak = 0
    gap = 0
    longest = 0
    stretch = 0
    running = 0
    previous = 0
    for time in sorted(events):
        duration = time - previous
        if running > 0:
            active += duration
            stretch += duration
            longest = max(longest, stretch)
            if running > 1:
                parallel += duration
        else:
            if active > 0:
                gap += duration
            stretch = 0
        running += events[time]
        peak = max(peak, running)
        previous = time
    return {"worker_ms": worker, "active_ms": active, "parallel_ms": parallel, "peak_jobs": peak, "gap_ms": gap, "longest_ms": longest}
