from .paths import content_root


def _read(name: str) -> str:
    # Bytes then decode, so CRLF line endings survive untouched.
    return (content_root() / "rubric" / name).read_bytes().decode("utf-8")


def rubric_markdown() -> str:
    return _read("system-design.md")


def judge_rules_markdown() -> str:
    return _read("judge-rules.md")
