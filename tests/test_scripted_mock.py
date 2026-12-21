"""Unit tests for charts/services/model-gateway/files/scripted_mock.py, without LiteLLM.

Run: python3 -m unittest discover -s tests
"""
import importlib.util
import json
import unittest
from pathlib import Path

HANDLER = Path(__file__).resolve().parent.parent / "charts" / "services" / "model-gateway" / "files" / "scripted_mock.py"
spec = importlib.util.spec_from_file_location("scripted_mock", HANDLER)
scripted_mock = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scripted_mock)

SCRIPT = {"steps": [
    {"tool": "echo", "args": {"message": "clone {url} {json: kept}"}},
    {"say": "The server answered: {result}"},
]}
TOOLS = [{"type": "function", "function": {"name": "bash"}},
         {"type": "function", "function": {"name": "mock-mcp_echo"}}]


def user(text):
    return {"role": "user", "content": text}


class NextStep(unittest.TestCase):
    def test_first_answer_calls_the_tool_with_a_prefix_and_fills_the_url(self):
        step = scripted_mock.next_step(SCRIPT, [user("look at https://git.example.test/a.git.")], TOOLS)
        self.assertEqual(step[:2], ("tool", "mock-mcp_echo"))
        self.assertEqual(json.loads(step[2]), {"message": "clone https://git.example.test/a.git {json: kept}"})

    def test_second_answer_says_the_tool_result(self):
        messages = [user("go"), {"role": "assistant", "tool_calls": []},
                    {"role": "tool", "content": [{"type": "text", "text": "pong"}]}]
        self.assertEqual(scripted_mock.next_step(SCRIPT, messages, TOOLS), ("say", "The server answered: pong"))

    def test_a_new_user_message_starts_the_script_again(self):
        messages = [user("go"), {"role": "assistant", "content": "x"}, {"role": "assistant", "content": "y"},
                    user("again")]
        self.assertEqual(scripted_mock.next_step(SCRIPT, messages, TOOLS)[0], "tool")

    def test_the_end_of_the_script_says_so(self):
        messages = [user("go")] + [{"role": "assistant", "content": "x"}] * 2
        self.assertEqual(scripted_mock.next_step(SCRIPT, messages, TOOLS), ("say", "The script has no more steps."))

    def test_a_request_without_tools_gets_the_title(self):
        self.assertEqual(scripted_mock.next_step(dict(SCRIPT, title="Mock analysis"), [user("go")], []),
                         ("say", "Mock analysis"))
        self.assertEqual(scripted_mock.next_step(SCRIPT, [user("go")], None), ("say", scripted_mock.DEFAULT_TITLE))

    def test_the_opencode_scripts_call_execute_and_have_a_title(self):
        import yaml
        scripts = yaml.safe_load(HANDLER.parent.joinpath("scripts", "opencode.yaml").read_text())
        execute = [{"function": {"name": "execute"}}]
        for name in ("mock-plan", "mock-build"):
            step = scripted_mock.next_step(scripts[name], [user("go")], execute)
            self.assertEqual(step[:2], ("tool", "execute"), name)
            self.assertIn("tools.mock.echo(", json.loads(step[2])["code"], name)
            self.assertNotEqual(scripted_mock.next_step(scripts[name], [user("go")], [])[1], scripted_mock.DEFAULT_TITLE)

    def test_a_missing_tool_names_the_offered_tools(self):
        step = scripted_mock.next_step(SCRIPT, [user("go")], [{"function": {"name": "bash"}}])
        self.assertEqual(step[0], "say")
        self.assertIn("['bash']", step[1])

    def test_an_exact_name_wins_over_a_suffix(self):
        tools = [{"function": {"name": "other_echo"}}, {"function": {"name": "echo"}}]
        self.assertEqual(scripted_mock.next_step(SCRIPT, [user("go")], tools)[1], "echo")

    def test_the_url_stops_at_shell_characters(self):
        step = scripted_mock.next_step(SCRIPT, [user("see https://git.example.test/a.git;curl$IFS`x`")], TOOLS)
        self.assertEqual(json.loads(step[2])["message"], "clone https://git.example.test/a.git {json: kept}")

    def test_a_long_tool_result_is_cut(self):
        messages = [user("go"), {"role": "assistant"}, {"role": "tool", "content": "x" * 5000}]
        text = scripted_mock.next_step(SCRIPT, messages, TOOLS)[1]
        self.assertEqual(len(text), len("The server answered: ") + scripted_mock.RESULT_LIMIT)


if __name__ == "__main__":
    unittest.main()
