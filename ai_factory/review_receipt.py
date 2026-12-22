"""Recompute a supervised receipt from a quiescent, operator-controlled store.

The digest covers the exact task, revision, journal and all output bytes.
Matching it does not attest to the provider, confer authority or retry work.
"""

import os
from hashlib import sha256
from itertools import islice

from . import artifact_evidence as evidence
from . import checkpoint, project

OUTPUTS = {
    "build-summary": ("candidate-1.sql", "events.jsonl", "summary.json"),
    "python-transform": ("candidate.pyz", "README.md", "contract.json",
                         "events.jsonl", "program.py", "review.json"),
}


def measure(paths, row, answer_sha256):
    """Read the same bytes at acknowledgement and after a session interruption."""
    tasks, journal, runs = paths
    task_id = checkpoint._id(row["task_id"])
    if not isinstance(answer_sha256, str) or not evidence.SHA.fullmatch(answer_sha256):
        raise ValueError("invalid answer pin")
    payload = tasks / f"{task_id}.json"
    if evidence._hash_regular_file(payload)[0] != row["task_sha256"]:
        raise ValueError("changed task")
    task = project.read_task(payload)
    state = checkpoint.read(journal, task_id)
    if (state["status"] != "awaiting_human_review" or state["last_commit"] != row["commit"]
            or state["last_branch"] != row["branch"] or task["id"] != task_id
            or task["branch"] != row["branch"] or task["recipe"] not in OUTPUTS):
        raise ValueError("review state mismatch")

    expected = OUTPUTS[task["recipe"]]
    root = evidence._root(runs / task_id)
    with os.scandir(root) as children:
        entry = next(children, None)
        if (entry is None or not entry.is_dir(follow_symlinks=False)
                or next(children, None) is not None):
            raise ValueError("expected one review output")
    directory = evidence._root(entry.path)
    with os.scandir(directory) as children:
        names = sorted(item.name for item in islice(children, len(expected) + 1))
    if names != sorted(expected):
        raise ValueError("unexpected review output files")
    files = []
    for name in names:
        digest, size = evidence._hash_regular_file(directory / name)
        files.append({"path": name, "sha256": digest, "bytes": size})
    manifest = {"schema": evidence.SCHEMA, "task_id": task_id, "files": files}
    entries = evidence._verify_manifest_shape(manifest, task_id)
    receipt = {
        "schema": "coden.review.receipt.v1",
        "task_id": task_id, "branch": row["branch"], "commit": row["commit"],
        "task_sha256": row["task_sha256"], "answer_sha256": answer_sha256,
        "artifact_sha256": entries[expected[0]][0],
        "manifest_sha256": sha256(evidence._canonical(manifest)).hexdigest(),
        "journal_sha256": evidence._hash_regular_file(journal / f"{task_id}.jsonl")[0],
        "files_verified": len(files),
    }
    return {**receipt, "receipt_sha256": sha256(evidence._canonical(receipt)).hexdigest()}
