"""Separate R4 exact-byte observations; never an admission or installer."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re

from .factory_build_materials import PINS as R2_PINS, _open_directory, _review_file, _stamp

LOCK_NAME = "CODEN_R4_Target_Dependency_Lock_REVIEW_ONLY.json"
LOCK_PIN = (175951, "9a35966048915df031925208ecdb785272d88715fd0e92311acdfe8613124296")
PAYLOAD_NAME = "CODEN_R4_Root_Source_Payload_REVIEW_ONLY.json"
PAYLOAD_PIN = (119651, "18969fca5913ace8706d9eb549493dd42d29707e36c5bbba66f4a21ead9e648a")
BUILD_NAMES = (
    "cpython-3.13.15+20260814-x86_64-unknown-linux-gnu-install_only.tar.gz",
    "setuptools-84.2.1-py3-none-any.whl",
    "wheel-0.46.3-py3-none-any.whl",
    "packaging-26.3-py3-none-any.whl",
)
SOURCE_PINS = {
    "CODEN_R4_Original_Source_REVIEW_ONLY.tar.gz": (6639766, "f228a520da7aa7b44da204318f2f5d770f2adc5283042dc0f5397a7eb460c75b"),
    "CODEN_R4_Patched_Source_REVIEW_ONLY.tar.gz": (6639866, "01c54bfdd2d60498f3dc2cd9eb5190f364105928e2cc0beb0ee0c2bc2b8fbbcf"),
    "CODEN_R4_Proposed_Notice_Source_REVIEW_ONLY.tar.gz": (6642448, "cc132ea0d48b98f383fe2590c7479222e8b9035f02771095946158243a0fe83e"),
}
SCOPES = ("build", "runtime", "source", "metadata")


def _lock_bytes():
    # Read trusted repository evidence, not a caller-selected staging manifest.
    path = Path(__file__).resolve().parents[1] / "docs" / "evidence" / LOCK_NAME
    with path.open("rb") as stream:
        return stream.read(LOCK_PIN[0] + 1)


def _pins(scope):
    if scope == "build":
        return {name: R2_PINS[name] for name in BUILD_NAMES}
    if scope == "source":
        return dict(SOURCE_PINS)
    if scope == "metadata":
        return {LOCK_NAME: LOCK_PIN, PAYLOAD_NAME: PAYLOAD_PIN}
    if scope != "runtime":
        raise ValueError("unknown R4 review scope")
    raw = _lock_bytes()
    if len(raw) != LOCK_PIN[0] or hashlib.sha256(raw).hexdigest() != LOCK_PIN[1]:
        raise ValueError("R4 lock digest mismatch")
    lock = json.loads(raw)
    if (lock.get("schema") != "coden.review.target-dependency-lock.v1"
            or lock.get("status") != "PROPOSED_R4_REVIEW_ONLY"
            or any(lock.get(k) is not False for k in (
                "build_authorized", "installation_authorized",
                "release_authorized", "equivalent_to_original_uv_lock"))):
        raise ValueError("unexpected R4 lock contract")
    rows = lock["runtime_wheels"]
    if len(rows) != 126:
        raise ValueError("unexpected runtime wheel count")
    pins = {}
    names = set()
    for row in rows:
        filename, size, digest = row["filename"], row["compressed_bytes"], row["sha256"]
        if (not re.fullmatch(r"[A-Za-z0-9_.+-]+\.whl", filename)
                or filename in pins or row["name"] in names
                or type(size) is not int or not 0 < size <= 128 * 1024**2
                or not re.fullmatch(r"[a-f0-9]{64}", digest)):
            raise ValueError("invalid R4 wheel pin")
        names.add(row["name"])
        pins[filename] = (size, digest)
    if sum(size for size, _ in pins.values()) != 103216645:
        raise ValueError("unexpected runtime compressed size")
    return pins


def _result(scope, rows, unexpected, stable, expected):
    matched = sum(value == "MATCH" for value in rows.values())
    complete = matched == expected and unexpected == 0 and stable
    return {
        "scope": scope,
        "status": "R4_STAGE_BYTES_MATCH_REVIEW_ONLY" if complete else "R4_STAGE_BLOCKED",
        "input_bytes_match": complete, "matched": matched, "expected": expected,
        "unexpected_entries": unexpected, "unexpected_count_capped": unexpected == 32,
        "directory_stable_during_review": stable, "files": rows,
        "root_outputs_built": False, "immutable_mount_verified": False,
        "independent_approval": False, "notice_adopted": False,
        "actual_build_performed": False, "build_authorized": False,
        "installation_authorized": False, "live_conversation_authorized": False,
        "release_authorized": False,
    }


def review_inputs(directory, scope):
    """Observe a dedicated staging directory with one exact candidate set.

    No extraction, installation, code execution, network or pin substitution.
    Directory observations are not a common immutable snapshot or an admission
    token. Source scope includes an unadopted notice proposal for review only.
    Runtime scope contains external wheels only, not four unbuilt root outputs.
    """
    pins = _pins(scope)
    fd = _open_directory(directory)
    try:
        initial = _stamp(os.fstat(fd))
        unexpected = 0
        with os.scandir(fd) as entries:
            for entry in entries:
                if entry.name not in pins:
                    unexpected += 1
                    if unexpected >= 32:
                        break
        rows = {name: _review_file(fd, name, size, digest)
                for name, (size, digest) in sorted(pins.items())}
        stable = initial == _stamp(os.fstat(fd))
        return _result(scope, rows, unexpected, stable, len(pins))
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", choices=SCOPES)
    parser.add_argument("directory")
    args = parser.parse_args(argv)
    try:
        result = review_inputs(args.directory, args.scope)
    except (OSError, ValueError, KeyError, TypeError):
        result = _result(args.scope, {}, 0, False, 0)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["input_bytes_match"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
