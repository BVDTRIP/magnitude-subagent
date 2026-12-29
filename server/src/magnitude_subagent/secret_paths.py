"""Non-bypassable secret-path normalization, detection, and output redaction."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any
from urllib.parse import unquote

_MAX_WALK_DEPTH = 5
_MAX_STRING_LEAVES = 200

_FILE_URI_RE = re.compile(r"^file://(?:localhost)?", re.IGNORECASE)
_WIN_DRIVE_SLASH_RE = re.compile(r"^/([a-z]:/)")
_HOME_VAR_RE = re.compile(r"^(?:\$\{home\}|\$home|%userprofile%)(?=/|$)")
_MULTI_SLASH_RE = re.compile(r"/{2,}")

_SSH_KEY_RE = re.compile(r"^id_(?:rsa|dsa|ecdsa|ed25519)(?:_sk)?(?:\.pub)?$")
_KEYCHAIN_EXT_RE = re.compile(r"\.keychain(?:-db)?$")
_CERT_KEY_EXT_RE = re.compile(r"\.(?:pem|key|p12|pfx|jks|keystore|ppk)$")

_QUOTED_RE = re.compile(r'"([^"]+)"|\'([^\']+)\'|`([^`]+)`')
_SHELL_SPLIT_RE = re.compile(r"[\s|;&<>(),{}\[\]]+")

_ENV_ALLOWED = frozenset({
    ".env.example",
    ".env.sample",
    ".env.template",
    ".env.dist",
    ".env.defaults",
})

_SECRET_EXACT_NAMES = frozenset({
    ".netrc",
    "_netrc",
    ".git-credentials",
    ".pgpass",
    ".npmrc",
    ".pypirc",
    "secret.json",
    "secrets.json",
})

_BROWSER_CRED_FILES = frozenset({
    "cookies.sqlite",
    "login data",
    "logins.json",
    "key3.db",
    "key4.db",
})

_SECRET_DIR_SEGMENTS = frozenset({
    ".ssh",
    ".aws",
    ".azure",
    ".gnupg",
})

_SUBPATH_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:^|/)\.huggingface/token(?:/|$)"), "huggingface token"),
    (
        re.compile(r"(?:^|/)\.cache/huggingface/(?:token|stored_tokens)(?:/|$)"),
        "huggingface cached token",
    ),
    (re.compile(r"(?:^|/)\.config/gcloud(?:/|$)"), "gcloud credentials"),
    (re.compile(r"(?:^|/)\.kube/config(?:/|$)"), "kubernetes config"),
    (re.compile(r"(?:^|/)\.docker/config\.json(?:/|$)"), "docker credentials"),
    (re.compile(r"(?:^|/)\.config/gh/hosts\.ya?ml(?:/|$)"), "github cli credentials"),
    (re.compile(r"(?:^|/)library/keychains(?:/|$)"), "macos keychains"),
    (
        re.compile(
            r"(?:^|/)(?:google/chrome|microsoft/edge|bravesoftware/brave-browser|brave|chromium|firefox)/user data(?:/|$)"
        ),
        "browser credential store",
    ),
    (
        re.compile(r"(?:^|/)(?:\.mozilla/firefox|mozilla/firefox/profiles)(?:/|$)"),
        "firefox profile credential store",
    ),
)

_STANDARD_FILE_WEB_TOOLS = frozenset({
    "read_file",
    "write_file",
    "create_file",
    "edit_file",
    "replace_file_content",
    "multi_replace_file_content",
    "delete_file",
    "list_dir",
    "list_directory",
    "search_directory",
    "find_file",
    "find_by_name",
    "grep_search",
    "view_file",
    "view_file_outline",
    "view_code_item",
    "search_web",
    "read_url_content",
    "fetch_url",
})

_PROSE_KEYS_SKIP_FOR_FILE_TOOLS = frozenset({
    "content",
    "contents",
    "text",
    "body",
    "replacement",
    "replacement_content",
    "target_content",
    "prompt",
    "message",
    "summary",
    "description",
})

_SHELL_TOOL_NAMES = frozenset({
    "run_command",
    "bash",
    "sh",
    "shell",
    "powershell",
})

_SHELL_KEYS = frozenset({
    "command",
    "cmd",
    "script",
    "code",
    "shell_command",
})


@dataclass(frozen=True)
class SecretHit:
    """Represents a detected secret path reference in a tool invocation."""

    path: str
    reason: str


def _normalize_home(home: str | Path | None) -> str:
    if home is None:
        raw_home = str(Path.home())
    else:
        raw_home = str(home)
    norm = raw_home.strip().replace("\\", "/").lower()
    norm = _MULTI_SLASH_RE.sub("/", norm).rstrip("/")
    return norm


def _collapse_dot_segments(path: str) -> str:
    if not path:
        return ""
    leading_slash = path.startswith("/")
    parts = [p for p in path.split("/") if p != "" and p != "."]
    if not parts:
        return "/" if leading_slash else "."
    joined = "/".join(parts)
    return f"/{joined}" if leading_slash else joined


def normalize_for_secrets(raw: str, *, home: str | Path | None = None) -> str:
    """Normalize a raw path string for consistent secret-path matching.

    Strips outer quotes and ``file://`` scheme, normalizes ``\\`` to ``/``,
    collapses ``$HOME``, ``${HOME}``, ``%USERPROFILE%``, and the ``home`` prefix
    to ``~``, collapses duplicate ``/`` and ``./``, and lowercases while
    preserving ``..`` segments so traversal cannot bypass segment checks.
    """
    text = raw.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ('"', "'", "`"):
        text = text[1:-1].strip()
    else:
        text = text.strip("\"'`").strip()

    if not text:
        return ""

    if _FILE_URI_RE.match(text):
        text = _FILE_URI_RE.sub("", text, count=1)
        text = unquote(text)

    text = text.replace("\\", "/").lower()
    text = _MULTI_SLASH_RE.sub("/", text)
    text = _WIN_DRIVE_SLASH_RE.sub(r"\1", text)
    text = _HOME_VAR_RE.sub("~", text)

    home_norm = _normalize_home(home)
    if home_norm:
        if text == home_norm:
            text = "~"
        elif text.startswith(home_norm + "/"):
            text = "~" + text[len(home_norm) :]

    text = _collapse_dot_segments(text)
    if len(text) > 1 and text.endswith("/"):
        text = text.rstrip("/")
    return text


def secret_path_reason(path: str, *, home: str | Path | None = None) -> str | None:
    """Return a short denial reason if ``path`` refers to a protected secret location."""
    if not path or not isinstance(path, str):
        return None
    norm = normalize_for_secrets(path, home=home)
    if not norm:
        return None

    segments = [seg for seg in norm.split("/") if seg]
    if not segments:
        return None

    for seg in segments:
        if seg in _SECRET_DIR_SEGMENTS:
            return f"protected directory '{seg}'"

    for pattern, reason in _SUBPATH_RULES:
        if pattern.search(norm):
            return reason

    filename = segments[-1]

    if _SSH_KEY_RE.match(filename):
        return "ssh key file"

    if filename in _SECRET_EXACT_NAMES:
        return f"credential file '{filename}'"

    if filename in _BROWSER_CRED_FILES:
        return f"browser credential file '{filename}'"

    if _KEYCHAIN_EXT_RE.search(filename):
        return "keychain file"

    if _CERT_KEY_EXT_RE.search(filename):
        return "private key or certificate store"

    if filename == ".env" or filename.startswith(".env."):
        if filename not in _ENV_ALLOWED:
            return "dotenv secret file"

    return None


def _check_shell_or_code_string(
    text: str, *, home: str | Path | None = None
) -> SecretHit | None:
    # 1. Check whole string directly (handles unquoted paths with spaces).
    direct_reason = secret_path_reason(text, home=home)
    if direct_reason is not None:
        return SecretHit(path=text.strip(), reason=direct_reason)

    # 2. Check quoted substrings (handles quoted paths with spaces or code literals).
    for match in _QUOTED_RE.finditer(text):
        quoted = match.group(1) or match.group(2) or match.group(3) or ""
        if quoted:
            q_reason = secret_path_reason(quoted, home=home)
            if q_reason is not None:
                return SecretHit(path=quoted, reason=q_reason)

    # 3. Tokenize across whitespace, pipes, redirections, and punctuation.
    for token in _SHELL_SPLIT_RE.split(text):
        if not token:
            continue
        cleaned = token.strip("\"'`")
        if not cleaned:
            continue
        reason = secret_path_reason(cleaned, home=home)
        if reason is not None:
            return SecretHit(path=cleaned, reason=reason)
        if "=" in cleaned:
            _, rhs = cleaned.split("=", 1)
            rhs_clean = rhs.strip("\"'`")
            if rhs_clean:
                rhs_reason = secret_path_reason(rhs_clean, home=home)
                if rhs_reason is not None:
                    return SecretHit(path=rhs_clean, reason=rhs_reason)

    return None


def detect_secret_access(
    tool_name: str,
    args: dict[str, Any] | None,
    *,
    home: str | Path | None = None,
) -> SecretHit | None:
    """Inspect tool arguments for secret-path access across file, shell, and MCP tools.

    Walks nested ``dict``/``list`` arguments up to depth 5 (capped at 200 string
    leaves) so codemode ``execute``, ``magnitude_execute_capability``, and
    external MCP tools cannot bypass the secret-path floor.
    """
    if not isinstance(args, dict) or not args:
        return None

    tool = (tool_name or "").strip().lower()
    is_standard_file_tool = tool in _STANDARD_FILE_WEB_TOOLS
    is_shell_tool = tool in _SHELL_TOOL_NAMES
    leaves_checked = 0

    def _walk(value: Any, *, key_name: str, depth: int) -> SecretHit | None:
        nonlocal leaves_checked
        if depth > _MAX_WALK_DEPTH or leaves_checked >= _MAX_STRING_LEAVES:
            return None

        if isinstance(value, str):
            leaves_checked += 1
            k_lower = key_name.lower()
            if (
                is_shell_tool
                or k_lower in _SHELL_KEYS
                or (not is_standard_file_tool and any(ch in value for ch in (" ", "\t", "|", "<", ">", "=")))
            ):
                return _check_shell_or_code_string(value, home=home)
            reason = secret_path_reason(value, home=home)
            if reason is not None:
                return SecretHit(path=value, reason=reason)
            return None

        if isinstance(value, dict):
            if depth >= _MAX_WALK_DEPTH:
                return None
            for k, v in value.items():
                if leaves_checked >= _MAX_STRING_LEAVES:
                    return None
                k_str = str(k)
                if is_standard_file_tool and k_str.lower() in _PROSE_KEYS_SKIP_FOR_FILE_TOOLS:
                    continue
                hit = _walk(v, key_name=k_str, depth=depth + 1)
                if hit is not None:
                    return hit
            return None

        if isinstance(value, (list, tuple)):
            if depth >= _MAX_WALK_DEPTH:
                return None
            for item in value:
                if leaves_checked >= _MAX_STRING_LEAVES:
                    return None
                hit = _walk(item, key_name=key_name, depth=depth + 1)
                if hit is not None:
                    return hit
            return None

        return None

    return _walk(args, key_name="", depth=0)


def redact_secret_lines(text: str, *, home: str | Path | None = None) -> str:
    """Filter out lines referencing secret paths and append a redaction summary."""
    if not text:
        return text

    lines = text.splitlines()
    kept: list[str] = []
    dropped = 0

    for line in lines:
        stripped = line.strip()
        if not stripped:
            kept.append(line)
            continue

        is_secret = secret_path_reason(stripped, home=home) is not None
        if not is_secret:
            for token in stripped.split():
                candidate = token.strip("\"'`,;:")
                if candidate and secret_path_reason(candidate, home=home) is not None:
                    is_secret = True
                    break

        if is_secret:
            dropped += 1
        else:
            kept.append(line)

    if dropped == 0:
        return text

    kept.append(f"[redacted {dropped} secret path line(s)]")
    return "\n".join(kept)
