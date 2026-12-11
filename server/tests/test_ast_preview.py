import importlib

import pytest


@pytest.fixture
def api():
    try:
        return importlib.import_module('magnitude_subagent.ast_preview')
    except ModuleNotFoundError as exc:
        if exc.name != 'magnitude_subagent.ast_preview':
            raise
        pytest.fail('Inline AST preview module is not implemented', pytrace=False)


def test_structural_search_and_unicode_preview(api):
    source = 'print("caf\u00e9 \U0001f600"); format_label("na\u00efve \U0001f680") # keep\n# format_label("comment")\nname = \'format_label("string")\'\nformat_label("plain")\n'
    result = api.search_python(source, 'format_label($VALUE)', 'normalize_label("$VALUE")')
    assert result['matches'] == [{'start': 17, 'end': 40}, {'start': 106, 'end': 127}]
    assert result['preview'] == source.replace(source[106:127], 'normalize_label("$VALUE")').replace(source[17:40], 'normalize_label("$VALUE")')
    assert api.search_python(source, 'format_label($VALUE)')['preview'] is None


def test_path_string_is_not_opened(api, tmp_path):
    sentinel = tmp_path / 'fixture.py'
    sentinel.write_text('format_label("never read")', encoding='utf-8')
    result = api.search_python(repr(str(sentinel)), 'format_label($VALUE)', 'None')
    assert result == {'matches': [], 'preview': repr(str(sentinel))}
    assert sentinel.read_text(encoding='utf-8') == 'format_label("never read")'


def test_invalid_inputs(api):
    for source, pattern, replacement, code in [
        ('\ud800', 'name', None, 'invalid_input'),
        ('name', ' \t', None, 'invalid_pattern'),
        ('name', 'x\ny', None, 'invalid_pattern'),
        ('name', 'name', '\ud800', 'invalid_input'),
    ]:
        with pytest.raises(api.AstPreviewError) as error:
            api.search_python(source, pattern, replacement)
        assert error.value.code == code


def test_rejects_resource_limits(api):
    for source, pattern, replacement in [
        ('\u00e9' * api.MAX_SOURCE_BYTES, 'x', None),
        ('x', 'x' * (api.MAX_PATTERN_BYTES + 1), None),
        ('x', 'x', 'x' * (api.MAX_REPLACEMENT_BYTES + 1)),
        ('x\n' * (api.MAX_MATCHES + 1), 'x', None),
        ('x\n' * api.MAX_MATCHES, 'x', '\u00e9' * (api.MAX_REPLACEMENT_BYTES // 2)),
    ]:
        with pytest.raises(api.AstPreviewError) as error:
            api.search_python(source, pattern, replacement)
        assert error.value.code == 'limit_exceeded'


def test_overlapping_matches_only_rejected_for_preview(api):
    assert api.search_python('f(f(x))', 'f($X)')['matches'] == [
        {'start': 0, 'end': 7}, {'start': 2, 'end': 6},
    ]
    with pytest.raises(api.AstPreviewError) as error:
        api.search_python('f(f(x))', 'f($X)', 'x')
    assert error.value.code == 'overlapping_matches'


async def test_sdk_structural_preview_reports_results_and_rejects_bad_patterns():
    from google.antigravity.tools.tool_runner import ToolRunner
    from magnitude_subagent.ast_preview import ast_grep_python

    runner = ToolRunner([ast_grep_python])
    result = await runner.execute(
        'ast_grep_python', source='f(1)\n# f(2)', pattern='f($ARG)', replacement='g(1)'
    )
    assert result == {
        'matches': [{'start': 0, 'end': 4}],
        'preview': 'g(1)\n# f(2)',
    }
    error = await runner.execute('ast_grep_python', source='f(1)', pattern=' ')
    assert error == {'status': 'error', 'code': 'invalid_pattern', 'message': 'pattern must not be blank'}
