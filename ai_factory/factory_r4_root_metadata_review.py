"""Proposed R4 root metadata comparison; not a replacement for R2 admission.

Reuse the existing strict wheel scanner and narrow requirement parser.
No installation, building, source execution, authorization or repinning.
"""
import hashlib
import io
import json
import zipfile

from . import factory_wheel_notice_audit as audit
from .factory_r4_stage_preflight import LOCK_PIN

SOURCE_RECEIPT_PIN = (7929, "c608f38a721ec83d37cb03733acb6aa98157237632422b1ae41caa8d9d43b5ca")


def _load_exact(raw, pin):
    if (type(raw) is not bytes or len(raw) != pin[0]
            or hashlib.sha256(raw).hexdigest() != pin[1]):
        raise ValueError("review input identity mismatch")
    return json.loads(raw)


def _proposed_contract(lock_bytes, source_receipt_bytes):
    lock = _load_exact(lock_bytes, LOCK_PIN)
    source = _load_exact(source_receipt_bytes, SOURCE_RECEIPT_PIN)
    if (lock["status"] != "PROPOSED_R4_REVIEW_ONLY"
            or source["status"] != "PROPOSED_REVIEW_ONLY_NOT_ADMITTED"
            or source["r4_lock_sha256"] != LOCK_PIN[1]
            or any(x.get("build_authorized") is not False
                   or x.get("release_authorized") is not False
                   or x.get("installation_authorized") is not False for x in (lock, source))
            or source.get("notice_adopted") is not False
            or source.get("independent_approval") is not False):
        raise ValueError("unexpected proposed review state")
    roots = {row["name"]: row for row in lock["workspace_roots"]}
    contract = {}
    direct_count = optional_count = 0
    for row in source["root_manifests"]:
        name = row["name"]
        if name not in roots or name in contract:
            raise ValueError("unexpected root")
        target = roots[name]
        if (target["version"] != row["version"] or row["version"] != "1.63.1"
                or target["effective_pyproject_blob"] != row["patched_manifest_blob"]
                or target["requires_dist"] != row["requires_dist"]
                or target["build_requires"] != row["build_requires"]
                or target["requires_python"] != row["requires_python"]
                or row["root_output_sha256"] is not None
                or target["wheel_sha256"] is not None):
            raise ValueError("root manifest mismatch")
        direct = row["requires_dist"]
        optional = row["optional_dependencies"]
        extras = row["provides_extra"]
        if set(optional) != set(extras) or len(set(extras)) != len(extras):
            raise ValueError("optional metadata mismatch")
        reqs = [audit._root_requirement_key(value) for value in direct]
        for extra, values in optional.items():
            reqs.extend(audit._root_requirement_key(value + "; extra == '" + extra + "'")
                        for value in values)
        if len(set(reqs)) != len(reqs):
            raise ValueError("duplicate root requirement")
        direct_count += len(direct)
        optional_count += sum(len(v) for v in optional.values())
        contract[name] = (tuple(sorted(reqs)), tuple(sorted(extras)))
    if (set(contract) != audit._ROOT_OUTPUTS or set(roots) != set(contract)
            or len(lock["workspace_roots"]) != 4
            or direct_count != 45 or optional_count != 6):
        raise ValueError("incomplete root metadata contract")
    return contract


def review_r4_root_metadata(candidates, *, lock_bytes, source_receipt_bytes):
    """Compare strict-scanned candidate METADATA to the unadopted R4 contract.

    Existing R2 scanner is unchanged. Its receipt is not rewritten or promoted.
    A match is a separate review observation; no source-payload or builder
    provenance, installation or admission claim is made.
    """
    contract = _proposed_contract(lock_bytes, source_receipt_bytes)
    reviewed = audit.inspect_root_wheel_outputs(candidates)
    by_digest = {digest: raw for raw, digest in candidates}
    counts = {}
    for item in reviewed["wheels"]:
        name = item["distribution"]["name"]
        prefix = name.replace("-", "_") + "-1.63.1.dist-info/"
        path = prefix + "METADATA"
        record = item["files"][path]
        raw = by_digest[item["wheel_sha256"]]
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            info = archive.getinfo(path)
            if not 0 < info.file_size <= audit.MAX_METADATA:
                raise ValueError("metadata size limit")
            metadata = archive.read(info)
        if (record.get("record_hash_verified") is not True
                or record["bytes"] != len(metadata)
                or record["sha256"] != hashlib.sha256(metadata).hexdigest()):
            raise ValueError("strict scanner metadata mismatch")
        counts[name] = audit._review_root_metadata(metadata, name, contract)
    if set(counts) != set(contract) or sum(counts.values()) != 51:
        raise ValueError("incomplete metadata comparison")
    return {"status": "PROPOSED_R4_ROOT_METADATA_REVIEW_ONLY",
            "root_count": len(counts), "metadata_requirement_count": sum(counts.values()),
            "root_requirement_counts": counts, "record_verified": reviewed["record_verified"],
            "proposed_metadata_match": True, "strict_root_review": reviewed,
            "source_to_wheel_verified": False, "notice_adopted": False,
            "independent_approval": False, "build_authorized": False,
            "installation_authorized": False, "release_authorized": False}
