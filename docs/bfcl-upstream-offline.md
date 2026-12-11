# BFCL offline fixture scoring

The official PyPI wheel of bfcl-eval 2026.3.23 is pinned to SHA-256
3bb6dfa5f0c68ad403c9ec50b00db2bb3b4cc9b38ab1ff33f48fe30d853d3a0a.
The Windows Python 3.12 environment uses the separate hash-locked file
server/benchmarks/bfcl/requirements-windows-py312.lock. SoundFile is
explicitly pinned because the upstream Qwen Agent dependency imports it
without declaring it. Do not install these 131 packages into the MCP server.

From the repository root, create a dedicated environment in an appropriate
scratch directory (not the server's .venv):

~~~powershell
uv venv --python 3.12 .bfcl-venv
uv pip sync --python .bfcl-venv/Scripts/python.exe --require-hashes server/benchmarks/bfcl/requirements-windows-py312.lock
~~~

Stage UTF-8 JSON Lines in
results/gorilla-openfunctions-v2/BFCL_v4_simple_python_result.json
under a dedicated artifact directory. Each row has only id and result.
The reviewed safe subset contains `simple_python_0`, `simple_python_1`, and
`simple_python_2`; result is one function-call expression with literal
keyword arguments. For example:

~~~json
{"id":"simple_python_0","result":"calculate_triangle_area(base=10,height=5,unit='units')"}
{"id":"simple_python_1","result":"math.factorial(number=5)"}
{"id":"simple_python_2","result":"math.hypot(x=4,y=5)"}
~~~

Supply the SHA-256 of the exact file to the wrapper:

~~~powershell
.bfcl-venv/Scripts/python.exe -I -X utf8 server/scripts/bfcl_score.py --artifact-root PATH_TO_ARTIFACT --sha256 EXPECTED_SHA256
~~~

The wrapper copies validated predictions to a new run directory, uses a
fresh home and temporary directory, does not inherit provider credentials,
rejects executable argument expressions and non-allowlisted functions, and
invokes the official evaluator for the fixed simple_python category. A Python
audit hook denies socket and subprocess operations during evaluation. This is
not an OS or native-code sandbox.

For local inference on the versioned `safe-python-v1` subset, run:

~~~powershell
.bfcl-venv/Scripts/python.exe -I -X utf8 server/scripts/bfcl_score.py --artifact-root PATH_TO_NEW_ARTIFACT_DIR --infer-local
~~~

This sends one OpenAI-compatible chat-completions request per case to
`http://127.0.0.1:10100/inference/v1/chat/completions` using the exact model ID
`hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf` and
`auto_load: false`. `--endpoint` may select another HTTP loopback host and
port at `/v1/chat/completions` or
`/inference/v1/chat/completions`. The three cases exactly follow the
`bfcl-eval==2026.3.23` prompts and IDs: triangle area, `math.factorial(5)`,
and `math.hypot(4, 5)`. Each request advertises only its allowlisted function
and bounded argument schema. The response must contain exactly one valid call.
Function names, argument names, value types, and numeric bounds are checked
before staging. Calls are converted to artifact text and are never executed by
the inference adapter.

If an endpoint request or response fails for a case, the scorer writes a
bounded safe wrong-answer call for that case and records the failure in
`bfcl-local-inference-manifest.json`; it does not omit the attempt. The
artifact and manifest are refused if they already exist. The upstream
evaluator still evaluates the staged expressions, so this subset is limited
to the three reviewed single-turn pure calls. Abstention, multiple calls per
turn, sequential or stateful tasks, other categories, and arbitrary function
schemas are not supported. A Windows live run against the pinned local Qwen
model on 2026-12-11 returned three valid predictions; the upstream scorer
reported 3/3 correct on this subset. This is not a full BFCL score.
The model registry label selects the original decoder; it is not evidence
that Gorilla or Magnitude generated the fixture.

The earlier upstream smoke test on Windows returned exactly 1/2 correct
(50%) for the original two-record artifact. Any score from `safe-python-v1`
is a three-case partial score, not a leaderboard score or general model
benchmark. Linux/macOS and arbitrary categories are unverified. The scorer
is deliberately not an MCP tool. Running the offline mode alone never
invokes inference; `--infer-local` is the explicit opt-in before scoring.
Each run creates a new score directory; prior scores and input are retained.
