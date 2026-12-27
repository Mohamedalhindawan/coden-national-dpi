from urllib.parse import unquote


def identity(p):
    if not isinstance(p, str) or not p.startswith('pkg:golang/') or '@' not in p or '?' in p or '#' in p:
        raise ValueError('invalid Go PURL')
    n, v = p[len('pkg:golang/'):].rsplit('@', 1)
    return unquote(n), unquote(v).removeprefix('v')


def scan_identity(p):
    identifier = p.get('Identifier', {})
    actual = identity(identifier.get('PURL'))
    original = identity(identifier.get('BOMRef'))
    declared = (p.get('Name'), str(p.get('Version', '')).removeprefix('v'))
    if original != declared:
        raise ValueError('scanner name/version differs from BOM reference')
    if actual != original and (actual, original) != (('github.com/cli/shurcool-graphql', '0.0.4'), ('github.com/cli/shurcooL-graphql', '0.0.4')):
        raise ValueError('unrecognized scanner PURL mismatch')
    return original
