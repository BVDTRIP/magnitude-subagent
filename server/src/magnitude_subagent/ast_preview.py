"""Bounded structural matching and literal previews for inline Python source."""

from ast_grep_py import SgRoot

MAX_SOURCE_BYTES = 8 * 1024
MAX_PATTERN_BYTES = 1024
MAX_REPLACEMENT_BYTES = 4096
MAX_PREVIEW_BYTES = 64 * 1024
MAX_MATCHES = 100


class AstPreviewError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _byte_count(text: str, field: str, limit: int) -> int:
    if not isinstance(text, str):
        raise AstPreviewError('invalid_input', f'{field} must be a string')
    if len(text) > limit:
        raise AstPreviewError('limit_exceeded', f'{field} exceeds its UTF-8 byte limit')
    try:
        size = len(text.encode('utf-8'))
    except UnicodeEncodeError as exc:
        raise AstPreviewError('invalid_input', f'{field} is not valid Unicode') from exc
    if size > limit:
        raise AstPreviewError('limit_exceeded', f'{field} exceeds its UTF-8 byte limit')
    return size


def search_python(source: str, pattern: str, replacement: str | None = None) -> dict:
    """Return sorted zero-based, half-open code-point spans and an optional literal preview."""
    source_size = _byte_count(source, 'source', MAX_SOURCE_BYTES)
    _byte_count(pattern, 'pattern', MAX_PATTERN_BYTES)
    replacement_size = 0 if replacement is None else _byte_count(
        replacement, 'replacement', MAX_REPLACEMENT_BYTES
    )
    if not pattern.strip():
        raise AstPreviewError('invalid_pattern', 'pattern must not be blank')

    root = SgRoot(source, 'python').root()
    # ponytail: find_all materializes matches; the source cap bounds that work.
    try:
        nodes = root.find_all(pattern=pattern)
    except RuntimeError as exc:
        raise AstPreviewError('invalid_pattern', 'ast-grep rejected the Python pattern') from exc
    if len(nodes) > MAX_MATCHES:
        raise AstPreviewError('limit_exceeded', 'too many matches')
    ranges = [node.range() for node in nodes]
    spans = sorted((span.start.index, span.end.index) for span in ranges)

    preview = None
    if replacement is not None:
        end = 0
        projected_size = source_size
        for start, stop in spans:
            if start < end:
                raise AstPreviewError('overlapping_matches', 'cannot preview overlapping matches')
            projected_size += replacement_size - len(source[start:stop].encode('utf-8'))
            end = stop
        if projected_size > MAX_PREVIEW_BYTES:
            raise AstPreviewError('limit_exceeded', 'preview exceeds its UTF-8 byte limit')
        parts = []
        end = 0
        for start, stop in spans:
            parts.extend((source[end:start], replacement))
            end = stop
        preview = ''.join([*parts, source[end:]])

    return {'matches': [{'start': start, 'end': end} for start, end in spans], 'preview': preview}


def ast_grep_python(source: str, pattern: str, replacement: str | None = None) -> dict:
    """Search supplied Python source structurally and optionally preview literal replacements.

    Args:
        source: Inline Python source from an authorized workspace read, up to 8 KiB.
        pattern: An AST-Grep Python pattern, for example f($ARG).
        replacement: Optional literal replacement text used only in the preview.
    """
    try:
        return search_python(source, pattern, replacement)
    except AstPreviewError as exc:
        return {'status': 'error', 'code': exc.code, 'message': str(exc)}
