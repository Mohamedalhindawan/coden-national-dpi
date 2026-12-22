"""Canonical PURL for pinned Cargo source identities; no admission."""
import re
from urllib.parse import quote


def cargo_purl(name, version):
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("invalid Cargo name")
    if not isinstance(version, str) or not re.fullmatch(r"[A-Za-z0-9.+-]+", version):
        raise ValueError("invalid Cargo version")
    return "pkg:cargo/" + name + "@" + quote(version, safe="")
