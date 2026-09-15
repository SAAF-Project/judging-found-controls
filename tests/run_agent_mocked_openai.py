"""
CI test: runs agent.main() with the "openai" provider and a mocked OpenAI client,
asserting that judge_verdicts.json is produced. Exercises the same code path used
for real OpenAI-compatible endpoints and Ollama (both go through
llm_providers.OpenAICompatibleClient).
"""
import json
import os
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parents[1]))

os.environ["OPENAI_API_KEY"] = "test-key"

MOCK_VERDICT = json.dumps({"found": "yes", "page_no": 1, "paragraph": "Mock paragraph."})

message = MagicMock()
message.content = MOCK_VERDICT

choice = MagicMock()
choice.message = message

mock_response = MagicMock()
mock_response.choices = [choice]

mock_client = MagicMock()
mock_client.chat.completions.create.return_value = mock_response

output_path = Path("judge_verdicts_openai_test.json")

with patch("openai.OpenAI", return_value=mock_client):
    import agent  # noqa: E402

    sys.argv = [
        "agent.py",
        "--controls", "samples/sample_controls.json",
        "--policy", str(Path(__file__).parent / "sample_policy.pdf"),
        "--output", str(output_path),
        "--provider", "openai",
        "--model", "gpt-4o-mini",
    ]
    agent.main()

assert output_path.exists(), f"{output_path} was not produced"
verdicts = json.loads(output_path.read_text())
assert len(verdicts) == 3, f"Expected 3 verdicts, got {len(verdicts)}"
print(f"OK: {output_path} produced with {len(verdicts)} verdicts via the openai provider")
output_path.unlink()
