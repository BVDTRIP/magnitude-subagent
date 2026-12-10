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
Supported IDs are simple_python_0 and simple_python_1; result is one
function-call expression with literal keyword arguments. For example:

~~~json
{"id":"simple_python_0","result":"calculate_triangle_area(base=10,height=5,unit='units')"}
{"id":"simple_python_1","result":"math.factorial(number=4)"}
~~~

Supply the SHA-256 of the exact file to the wrapper:

~~~powershell
.bfcl-venv/Scripts/python.exe -I -X utf8 server/scripts/bfcl_score.py --artifact-root PATH_TO_ARTIFACT --sha256 EXPECTED_SHA256
~~~

The wrapper copies validated predictions to a new run directory, uses a
fresh home and temporary directory, does not inherit provider credentials,
rejects executable argument expressions, and invokes the official evaluator
for the fixed simple_python category. A Python audit hook denies socket and
subprocess operations during evaluation. This is not an OS or native-code
sandbox.

For the one supported local inference case (`simple_python_0` only), run:

~~~powershell
.bfcl-venv/Scripts/python.exe -I -X utf8 server/scripts/bfcl_score.py --artifact-root PATH_TO_NEW_ARTIFACT_DIR --infer-local
~~~

This sends an OpenAI-compatible chat-completions request to
`http://127.0.0.1:10100/inference/v1/chat/completions` using the exact model ID
`hf:unsloth/Qwen3.5-4B-MTP-GGUF/Qwen3.5-4B-UD-Q4_K_XL.gguf` and
`auto_load: false`. `--endpoint` may select another HTTP loopback host and
port at `/v1/chat/completions`. The request advertises only the fixed
`calculate_triangle_area(base=10,height=5)` fixture tool. The response must
contain exactly one valid call with those exact arguments. The tool call is
converted to artifact text and is never executed. The generated artifact is
refused if it already exists, then passed through the same SHA-256-checked
offline scorer. No live inference was part of implementation verification;
endpoint compatibility and the pinned model's actual answer remain
unconfirmed until run against the local server.
Malformed or unsupported predictions are rejected before scoring rather
than silently scored. The model registry label selects the original decoder;
it is not evidence that Gorilla or Magnitude generated the fixture.

The upstream smoke test on Windows returned exactly 1/2 correct (50%).
This is a two-fixture partial score, not a leaderboard score or model
benchmark. Linux/macOS and arbitrary categories are unverified. The scorer
is deliberately not an MCP tool.
Each run creates a new score directory; prior scores and input are retained.
