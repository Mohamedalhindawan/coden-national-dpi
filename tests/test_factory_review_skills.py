"""Offline byte and index checks for archived instructions. Never load a skill."""

import json
import unittest
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from ai_factory.project import read_text
from ai_factory.review_queue import unique_fields

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "docs/review-skills/v4"
# SHA-256 of .github/skills/<name>/SKILL.md at PR #206's pinned source.
SOURCE = "62db59828dfa68d01188b3ecac634933955ed323"
PINS = {
    "factory-adopt-first-gate": "61971176c61721dd0c7eb7339ffd8e708ec38c2379a9ee5b9bb8e2e6e674094e",
    "factory-batch-intake": "b5e2d2d477c15cc4c84109aebf4bc9ae0fd3d500b6ddfcdc375822f9e1c17842",
    "factory-independent-review": "8724e484e61c5514bee8f56aacff1049031fc20fe84cac56ddf631569ac66757",
    "factory-pr-stack-recovery": "2084c53550108df05ea7331dd3bcd66e263e06e04faf8775db791abdc42c7352",
    "factory-sandbox-preflight": "9ebcfb6e27d05ed2d0f5e3dc37a5d076d5edf473bc8ec81a338fd28d4324e6f6",
    "factory-tdd-multifile": "12081f01df79b89faadf59dc8e6fd459746c3ae2a59bb2b12b46142dd440c350",
}


def archive_text(path, limit):
    # Retain the parent-link check from PR #202. read_text rejects non-regular files.
    if any(parent.is_symlink() for parent in path.parents):
        raise ValueError("linked archive directory")
    return read_text(path, limit)


def check_document(path, name):
    text = archive_text(path, 6999)
    if sha256(text.encode()).hexdigest() != PINS[name]:
        raise ValueError("archived document digest mismatch")
    if not text.startswith(f"---\nname: {name}\ndescription: "):
        raise ValueError("archived skill name mismatch")


class ArchivedSkillTests(unittest.TestCase):
    def test_archive_is_complete_and_review_only(self):
        index = json.loads(archive_text(ARCHIVE / "index.json", 20000), object_pairs_hook=unique_fields)
        entries = index.pop("skills")
        self.assertIs(index.pop("execution_authorized"), False)
        self.assertIs(index.pop("release_authorized"), False)
        self.assertEqual(index, {"source_commit": SOURCE, "status": "REVIEW_ONLY_NOT_ACTIVE"})
        self.assertCountEqual([item["name"] for item in entries], PINS)
        self.assertCountEqual([p.parent.name for p in ARCHIVE.glob("*/SKILL.md")], PINS)
        for item in entries:
            name = item["name"]
            with self.subTest(skill=name):
                self.assertEqual(item, {
                    "name": name,
                    "path": f"docs/review-skills/v4/{name}/SKILL.md",
                    "source": f".github/skills/{name}/SKILL.md",
                    "status": "historical_review_required",
                })
                check_document(ARCHIVE / name / "SKILL.md", name)

    def test_one_changed_byte_fails_verification(self):
        name = "factory-batch-intake"
        original = archive_text(ARCHIVE / name / "SKILL.md", 6999).encode()
        with TemporaryDirectory() as folder:
            copy = Path(folder) / "edited.md"
            copy.write_bytes(original[:-1] + bytes([original[-1] ^ 1]))
            with self.assertRaisesRegex(ValueError, "digest"):
                check_document(copy, name)
