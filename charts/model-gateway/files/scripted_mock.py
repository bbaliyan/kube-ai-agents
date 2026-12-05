"""A scripted mock model for the LiteLLM proxy.

A mock that only answers text ends each turn at once, so it cannot test an agent that calls tools. This handler
replays a script instead: each answer is the next step of the script for the model that was asked, a tool call or a
text. It uses LiteLLM's own extension point for a custom provider (custom_provider_map), so it needs no service of
its own. The scripts are in scripts.json beside this file. Each script is
    {"delaySeconds": 0, "steps": [{"tool": "<name>", "args": {...}} | {"say": "<text>"}]}
The step to play is the number of answers that the model gave since the last user message. In a text of a step,
{url} is the first http or https URL of the last user message, and {result} is the result of the last tool call.
"""
import asyncio
import json
import re
import time
import uuid
from pathlib import Path

SCRIPTS_FILE = Path(__file__).with_name("scripts.json")
RESULT_LIMIT = 2000


def load_scripts(path=SCRIPTS_FILE):
    return json.loads(path.read_text())


def _text(content):
    """The text of a message content, which is a string or a list of parts."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _turn(messages):
    """The last user message and the messages after it."""
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            return _text(messages[index].get("content")), messages[index + 1:]
    return "", messages


def _fill(value, url, result):
    """Replaces {url} and {result} in every string of a step. Plain replace, so other braces stay as they are."""
    if isinstance(value, str):
        return value.replace("{url}", url).replace("{result}", result)
    if isinstance(value, dict):
        return {key: _fill(item, url, result) for key, item in value.items()}
    if isinstance(value, list):
        return [_fill(item, url, result) for item in value]
    return value


def _tool_name(wanted, tools):
    """The name of the offered tool that is `wanted`, or ends with _wanted or -wanted. Agents prefix MCP tools."""
    names = [tool.get("function", {}).get("name", "") for tool in tools or []]
    for name in names:
        if name == wanted:
            return name, names
    for name in names:
        if name.endswith("_" + wanted) or name.endswith("-" + wanted):
            return name, names
    return None, names


def next_step(script, messages, tools):
    """The answer to play: ("tool", name, arguments as JSON) or ("say", text)."""
    user_text, after = _turn(messages)
    played = sum(1 for message in after if message.get("role") == "assistant")
    tool_results = [message for message in after if message.get("role") == "tool"]
    result = _text(tool_results[-1].get("content"))[:RESULT_LIMIT] if tool_results else ""
    match = re.search(r"https?://\S+", user_text)
    url = match.group(0).rstrip(".,;)") if match else ""
    steps = script.get("steps", [])
    if played >= len(steps):
        return ("say", "The script has no more steps.")
    step = _fill(steps[played], url, result)
    if "say" in step:
        return ("say", step["say"])
    name, offered = _tool_name(step["tool"], tools)
    if name is None:
        return ("say", f"The script wants the tool {step['tool']!r}, but the request offers only {offered}.")
    return ("tool", name, json.dumps(step.get("args", {})))


def _script_name(model):
    """The model is scripted-mock/<script name>."""
    return model.split("/", 1)[-1]


try:
    import litellm
    from litellm import CustomLLM
except ImportError:  # The unit tests run without LiteLLM.
    CustomLLM = object


class ScriptedMock(CustomLLM):
    def __init__(self, scripts=None):
        super().__init__()
        self._scripts = scripts

    def _answer(self, model, messages, optional_params):
        scripts = self._scripts if self._scripts is not None else load_scripts()
        script = scripts.get(_script_name(model))
        if script is None:
            return script, ("say", f"No script named {_script_name(model)!r}.")
        return script, next_step(script, messages, optional_params.get("tools"))

    def _response(self, model, messages, optional_params):
        script, answer = self._answer(model, messages, optional_params)
        if answer[0] == "say":
            return script, litellm.mock_completion(model=model, messages=messages, mock_response=answer[1])
        call = {"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                "function": {"name": answer[1], "arguments": answer[2]}}
        response = litellm.mock_completion(model=model, messages=messages, mock_response="", mock_tool_calls=[call])
        response.choices[0].finish_reason = "tool_calls"
        return script, response

    def completion(self, model, messages, *args, optional_params=None, **kwargs):
        script, response = self._response(model, messages, optional_params or {})
        time.sleep((script or {}).get("delaySeconds", 0))
        return response

    async def acompletion(self, model, messages, *args, optional_params=None, **kwargs):
        script, response = self._response(model, messages, optional_params or {})
        await asyncio.sleep((script or {}).get("delaySeconds", 0))
        return response

    def _chunk(self, model, messages, optional_params):
        script, answer = self._answer(model, messages, optional_params or {})
        usage = {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20}
        if answer[0] == "say":
            chunk = {"text": answer[1], "tool_use": None, "is_finished": True, "finish_reason": "stop",
                     "usage": usage, "index": 0}
        else:
            chunk = {"text": "", "is_finished": True, "finish_reason": "tool_calls", "usage": usage, "index": 0,
                     "tool_use": {"id": f"call_{uuid.uuid4().hex[:12]}", "type": "function",
                                  "function": {"name": answer[1], "arguments": answer[2]}, "index": 0}}
        return script, chunk

    def streaming(self, model, messages, *args, optional_params=None, **kwargs):
        script, chunk = self._chunk(model, messages, optional_params)
        time.sleep((script or {}).get("delaySeconds", 0))
        yield chunk

    async def astreaming(self, model, messages, *args, optional_params=None, **kwargs):
        script, chunk = self._chunk(model, messages, optional_params)
        await asyncio.sleep((script or {}).get("delaySeconds", 0))
        yield chunk


handler = ScriptedMock()
