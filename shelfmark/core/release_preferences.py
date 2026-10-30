"""Format priorities used when automatically selecting a release."""

from typing import Any

EBOOK_FORMAT_PRIORITY = (
    "epub",
    "azw3",
    "mobi",
    "pdf",
    "fb2",
    "djvu",
    "cbz",
    "cbr",
    "txt",
    "rtf",
    "docx",
    "doc",
    "zip",
    "rar",
)

AUDIOBOOK_FORMAT_PRIORITY = (
    "m4b",
    "mp3",
    "m4a",
    "mp4",
    "flac",
    "opus",
    "ogg",
    "aac",
    "wma",
    "wav",
    "zip",
    "rar",
)


def build_format_priority_default(formats: tuple[str, ...]) -> list[dict[str, object]]:
    """Build the settings value for an enabled ordered-format preference."""
    return [{"id": file_format, "enabled": True} for file_format in formats]


def build_format_priority_options(formats: tuple[str, ...]) -> list[dict[str, str]]:
    """Build labels for an ordered-format settings field."""
    return [{"id": file_format, "label": file_format.upper()} for file_format in formats]


def normalize_format_priority(
    value: Any,
    *,
    key: str,
    allowed_formats: tuple[str, ...],
) -> tuple[Any, str | None]:
    """Validate an ordered format preference from a settings trust boundary."""
    if not isinstance(value, list):
        return value, f"{key} must be an ordered list of format preferences"

    allowed = set(allowed_formats)
    normalized: list[dict[str, object]] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, dict):
            return value, f"{key} entries must be objects with id and enabled fields"

        file_format = str(item.get("id", "")).strip().lower()
        enabled = item.get("enabled")
        if file_format not in allowed:
            return value, f"{key} contains an unsupported format: {file_format or '(blank)'}"
        if file_format in seen:
            return value, f"{key} contains a duplicate format: {file_format}"
        if not isinstance(enabled, bool):
            return value, f"{key} entries must use a boolean enabled field"

        seen.add(file_format)
        normalized.append({"id": file_format, "enabled": enabled})

    missing = [file_format for file_format in allowed_formats if file_format not in seen]
    normalized.extend({"id": file_format, "enabled": True} for file_format in missing)
    return normalized, None
