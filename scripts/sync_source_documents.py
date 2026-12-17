"""Download the shared corpus to the ignored local development source directory."""

from __future__ import annotations

import argparse
import json
import sys
from hashlib import sha256
from pathlib import Path

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from huggingface_hub import snapshot_download

from backend.app.core.settings import get_settings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--revision", help="Override the pinned dataset commit intentionally.")
    args = parser.parse_args()
    settings = get_settings()
    lock = json.loads((REPOSITORY_ROOT / "config" / "corpus.lock.json").read_text(encoding="utf-8"))
    repo_id = settings.hf_repo_id or lock["repo_id"]
    if repo_id != lock["repo_id"] and not args.revision:
        raise SystemExit("HF_REPO_ID differs from corpus.lock.json; pass --revision or update the lock.")
    revision = args.revision or lock["revision"]

    target_dir = Path(settings.source_docs_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    snapshot_download(
        repo_id=repo_id,
        repo_type="dataset",
        revision=revision,
        token=settings.hf_token,
        local_dir=target_dir,
        allow_patterns=["Bidding_Law/**"],
        ignore_patterns=["**/~$*", "**/.cache/**"],
    )
    if repo_id == lock["repo_id"] and revision == lock["revision"]:
        office_files = sorted(
            (path for path in target_dir.rglob("*")
             if path.is_file() and path.suffix.lower() in {".doc", ".docx", ".xlsx"}
             and not path.name.startswith("~$")),
            key=lambda path: path.relative_to(target_dir).as_posix(),
        )
        digest = sha256()
        for path in office_files:
            file_hash = sha256(path.read_bytes()).hexdigest()
            digest.update((path.relative_to(target_dir).as_posix() + "\0" + file_hash + "\n").encode())
        if len(office_files) != lock["office_files"] or digest.hexdigest() != lock["corpus_sha256"]:
            raise SystemExit("Local Office corpus differs from corpus.lock.json")
    print(f"Corpus {repo_id}@{revision} synced to {target_dir}")


if __name__ == "__main__":
    main()
