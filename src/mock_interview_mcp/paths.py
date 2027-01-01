import os
from pathlib import Path

# ponytail: assumes an editable install of this checkout; set MOCK_INTERVIEW_CONTENT_ROOT otherwise.
_CHECKOUT = Path(__file__).resolve().parents[2]


def content_root() -> Path:
    root = os.environ.get("MOCK_INTERVIEW_CONTENT_ROOT")
    return Path(root) if root else _CHECKOUT


def sessions_dir() -> Path:
    path = content_root() / "sessions"
    path.mkdir(parents=True, exist_ok=True)
    return path
