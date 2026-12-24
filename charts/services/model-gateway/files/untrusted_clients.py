"""What the gateway adds for clients that are not trusted, as a LiteLLM callback.

- It refuses a request with any other field than those of a chat completion. LiteLLM itself refuses the address of
  another provider, but takes an api_key and extra_headers from the body and sends them to the model server. It has no
  setting for that.
- It refuses a message part that is not text or an image in the message itself. LiteLLM fetches the address of a file or
  an image. Its guard stops private addresses only, and only after it asked DNS for a name that can carry data.
- It refuses a tool that is not a function: a model server can run such a tool itself and call the address in it.
- It prints one JSON line for each answer: the user, the model and the tokens. LiteLLM counts the tokens of a stream
  also when the client turns the usage off. The user is the header x-litellm-end-user-id, before a user in the body.
"""
import json

from fastapi import HTTPException
from litellm.integrations.custom_logger import CustomLogger

FIELDS = {
    "model", "messages", "metadata", "user", "stream", "stream_options", "n", "seed", "stop",
    "temperature", "top_p", "max_tokens", "max_completion_tokens", "presence_penalty", "frequency_penalty",
    "logit_bias", "logprobs", "top_logprobs", "response_format", "tools", "tool_choice", "parallel_tool_calls",
    "reasoning_effort", "thinking", "chat_template_kwargs",
}
# LiteLLM puts these beside the fields of the body before it calls the hook. It overwrites them when a client sends them.
ADDED = {
    "litellm_call_id", "litellm_logging_obj", "proxy_server_request", "secret_fields",
    "_litellm_stream_usage_injected", "_litellm_strip_stream_usage",
}


def is_plain(message):
    match message:
        case {"content": str()}:
            return True
        case {"content": [*parts]}:
            return all(map(holds_its_data, parts))
        case {"role": _}:
            return message.get("content") is None
    return False


def holds_its_data(part):
    match part:
        case {"type": "text", "text": str()}:
            return True
        case {"type": "image_url", "image_url": str(url) | {"url": str(url)}}:
            return url.startswith("data:")
    return False


def is_list(value, accepts):
    return isinstance(value, list) and all(map(accepts, value))


def is_function(tool):
    return isinstance(tool, dict) and tool.get("type") == "function"


class UntrustedClients(CustomLogger):
    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        if refused := sorted(set(data) - FIELDS - ADDED):
            raise HTTPException(400, {"error": f"The gateway does not take these fields: {', '.join(refused)}"})
        if not is_list(data.get("messages"), is_plain):
            raise HTTPException(400, {"error": "The gateway takes only text, and images as data URLs."})
        if data.get("tools") is not None and not is_list(data["tools"], is_function):
            raise HTTPException(400, {"error": "The gateway takes only tools of the type function."})

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        entry = kwargs["standard_logging_object"]
        print(json.dumps({
            "usage": True,
            "user": entry["end_user"],
            "model": entry["model_group"],
            "prompt_tokens": entry["prompt_tokens"],
            "completion_tokens": entry["completion_tokens"],
        }), flush=True)


handler = UntrustedClients()
