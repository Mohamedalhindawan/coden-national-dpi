"""Combined proposed R4 root output comparison, never admission.

The original R2 output directory entry point and lock checks remain unchanged.
Only already collected candidate bytes are inspected, with no build or install.
"""
import hashlib
import os

from .factory_build_materials import _open_directory, _stamp
from .factory_root_output_preflight import FILENAMES, MAX_OUTPUT_BYTES, _read_file, _require_exact_directory
from .factory_r4_root_metadata_review import review_r4_root_metadata
from .factory_root_source_payload import compare_root_source_payloads


def review_r4_output_directory(directory, *, lock_bytes, source_receipt_bytes,
                               expectations_bytes):
    """Compare exact four filenames, strict RECORD, proposed metadata and payload.

    Directory/file stability during individual reads is not an immutable
    mount, and this comparison cannot certify who built the candidates.
    """
    fd = _open_directory(directory)
    try:
        before = _stamp(os.fstat(fd))
        _require_exact_directory(fd)
        remaining = MAX_OUTPUT_BYTES
        candidates = []
        by_digest = {}
        for filename, expected_name in sorted(FILENAMES.items()):
            raw = _read_file(fd, filename, remaining)
            remaining -= len(raw)
            digest = hashlib.sha256(raw).hexdigest()
            if digest in by_digest:
                raise ValueError("duplicate root wheel bytes")
            by_digest[digest] = (filename, expected_name)
            candidates.append((raw, digest))
        _require_exact_directory(fd)
        if before != _stamp(os.fstat(fd)):
            raise ValueError("output directory changed during read")
    finally:
        os.close(fd)

    metadata = review_r4_root_metadata(candidates, lock_bytes=lock_bytes,
                                      source_receipt_bytes=source_receipt_bytes)
    strict = metadata["strict_root_review"]
    if (metadata["proposed_metadata_match"] is not True
            or strict["metadata_dependencies_verified"] is not False
            or metadata["release_authorized"] is not False):
        raise ValueError("unexpected R4 metadata review result")

    # The existing payload comparator needs a metadata comparison prerequisite.
    # This private, derived view supplies the independently completed R4
    # comparison, not an R2 lock check. Never mutate or return it as an R2
    # scanner receipt, and never supply it to an admission gate.
    comparison_view = dict(strict, metadata_dependencies_verified=True)
    payload = compare_root_source_payloads(comparison_view, expectations_bytes)
    outputs = []
    for row in strict["wheels"]:
        digest = row["wheel_sha256"]
        filename, expected_name = by_digest[digest]
        if row["distribution"]["name"] != expected_name:
            raise ValueError("root wheel filename identity mismatch")
        outputs.append({"filename": filename, "sha256": digest,
                        "bytes": row["compressed_bytes"]})
    return {"status": "PROPOSED_R4_ROOT_OUTPUT_DIRECTORY_REVIEW_ONLY",
            "wheel_count": len(outputs), "wheels": sorted(outputs, key=lambda x: x["filename"]),
            "total_compressed_bytes": MAX_OUTPUT_BYTES - remaining,
            "metadata_requirement_count": metadata["metadata_requirement_count"],
            "matched_payload_files": payload["matched_payload_files"],
            "root_payload_counts": payload["root_payload_counts"],
            "console_script_count": strict["console_script_count"],
            "filename_identity_match": True, "record_verified": strict["record_verified"],
            "proposed_metadata_match": True, "source_payload_match": payload["source_payload_match"],
            "r2_metadata_lock_verified": False, "immutable_snapshot_verified": False,
            "external_install_paths_verified": False, "builder_provenance_verified": False,
            "source_to_wheel_verified": False, "notice_adopted": False,
            "independent_approval": False, "build_authorized": False,
            "installation_authorized": False, "release_authorized": False}
