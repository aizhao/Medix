import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest import mock

from config import _optional_bool
from core.llm_client import LLMClient


def _chunk(text=None, usage=None):
    choices = [] if text is None else [SimpleNamespace(delta=SimpleNamespace(content=text))]
    return SimpleNamespace(choices=choices, usage=usage)


async def _stream(chunks):
    for chunk in chunks:
        yield chunk


class StubCompletions:
    def __init__(self, chunks, reject_stream_options=False):
        self.chunks = chunks
        self.reject_stream_options = reject_stream_options
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.reject_stream_options and "stream_options" in kwargs:
            raise TypeError("stream_options is not supported")
        return _stream(self.chunks)


def _client_with(stub, enable_thinking=None):
    client = object.__new__(LLMClient)
    client.model_type = "openai_compatible"
    client.model_name = "demo-model"
    client.temperature = 0.0
    client.max_tokens = 32
    client.config = {
        "api_key": "test-key",
        "base_url": "http://stub",
        "model_name": "demo-model",
        "enable_thinking": enable_thinking,
    }
    client.client = SimpleNamespace(chat=SimpleNamespace(completions=stub))
    return client


class StreamTests(unittest.TestCase):
    def test_chat_stream_yields_deltas_and_records_usage(self):
        usage = SimpleNamespace(prompt_tokens=7, completion_tokens=3)
        stub = StubCompletions([_chunk("你"), _chunk("好"), _chunk(None, usage=usage)])
        client = _client_with(stub)

        async def run():
            return [piece async for piece in client.chat_stream([{"role": "user", "content": "hi"}])]

        self.assertEqual(asyncio.run(run()), ["你", "好"])
        self.assertTrue(stub.calls[0]["stream"])
        self.assertEqual(stub.calls[0]["stream_options"], {"include_usage": True})

    def test_chat_stream_retries_without_usage_reporting(self):
        stub = StubCompletions([_chunk("ok")], reject_stream_options=True)
        client = _client_with(stub)

        async def run():
            return [piece async for piece in client.chat_stream([{"role": "user", "content": "hi"}])]

        self.assertEqual(asyncio.run(run()), ["ok"])
        self.assertEqual(len(stub.calls), 2)
        self.assertNotIn("stream_options", stub.calls[1])

    def test_chat_stream_requires_api_key(self):
        client = _client_with(StubCompletions([]))
        client.config = {"api_key": "", "base_url": "http://stub", "model_name": "demo-model"}

        async def run():
            return [piece async for piece in client.chat_stream([{"role": "user", "content": "hi"}])]

        with self.assertRaises(RuntimeError):
            asyncio.run(run())

    def test_disable_thinking_is_sent_as_extra_body(self):
        stub = StubCompletions([_chunk("ok")])
        client = _client_with(stub, enable_thinking=False)

        async def run():
            return [piece async for piece in client.chat_stream([{"role": "user", "content": "hi"}])]

        asyncio.run(run())
        self.assertEqual(stub.calls[0]["extra_body"], {"enable_thinking": False})

    def test_thinking_default_is_left_to_provider(self):
        stub = StubCompletions([_chunk("ok")])
        client = _client_with(stub, enable_thinking=None)

        async def run():
            return [piece async for piece in client.chat_stream([{"role": "user", "content": "hi"}])]

        asyncio.run(run())
        self.assertIsNone(stub.calls[0].get("extra_body"))


class ConfigFlagTests(unittest.TestCase):
    def test_optional_bool_leaves_unset_alone(self):
        with mock.patch.dict(os.environ, {"X_FLAG": ""}):
            self.assertIsNone(_optional_bool("X_FLAG"))
        with mock.patch.dict(os.environ, {"X_FLAG": "false"}):
            self.assertFalse(_optional_bool("X_FLAG"))
        with mock.patch.dict(os.environ, {"X_FLAG": "TRUE"}):
            self.assertTrue(_optional_bool("X_FLAG"))


if __name__ == "__main__":
    unittest.main()