"""Compare proposed package pins to the existing CycloneDX inventory, not installation."""
import re


def reconcile(lock, bom):
    if (bom.get('bomFormat'), bom.get('specVersion')) != ('CycloneDX', '1.5'):
        raise ValueError('unexpected SBOM format')
    expected = {}
    for group, scope in [('runtime_wheels', 'runtime'), ('build_tools', 'build')]:
        seen = set()
        for row in lock[group]:
            name, version, digest, filename = (row[k] for k in ('name', 'version', 'sha256', 'filename'))
            purl = f'pkg:pypi/{name}@{version}'
            if purl in seen or not re.fullmatch('[0-9a-f]{64}', digest):
                raise ValueError('duplicate or invalid lock pin')
            seen.add(purl)
            identity = (name, version, digest, filename)
            prior, scopes = expected.setdefault(purl, (identity, set()))
            if prior != identity:
                raise ValueError('conflicting shared pin')
            scopes.add(scope)
    found = set()
    for component in bom['components']:
        purl = component.get('purl')
        if purl in found or purl not in expected:
            raise ValueError('duplicate or unexpected component')
        found.add(purl)
        (name, version, digest, filename), scopes = expected[purl]
        if (component.get('name'), component.get('version')) != (name, version):
            raise ValueError('component identity mismatch')
        if [h['content'] for h in component.get('hashes', []) if h.get('alg') == 'SHA-256'] != [digest]:
            raise ValueError('component digest mismatch')
        props = component.get('properties', [])
        if [p['value'] for p in props if p['name'] == 'coden:wheel'] != [filename]:
            raise ValueError('component filename mismatch')
        if [p['value'] for p in props if p['name'] == 'coden:scope'] != [','.join(s for s in ('runtime', 'build') if s in scopes)]:
            raise ValueError('component scope mismatch')
    if found != set(expected):
        raise ValueError('missing components')
    return {'scope': 'proposed_external_selection_only', 'matched': len(found),
            'unbuilt_workspace_roots': sum(r.get('wheel_sha256') is None for r in lock['workspace_roots']),
            'installed_inventory_verified': False, 'build_authorized': False, 'release_authorized': False}
