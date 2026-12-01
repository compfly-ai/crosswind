import httpx
import pytest
from crosswind.models import ConversationRequest, Message
from crosswind.protocols.openapi_http import OpenAPIHttpAdapter, HTTPAgentError


@pytest.mark.asyncio
async def test_endpoint_streams_before_completion_and_keeps_request_headers():
    pieces = []
    class Reply(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"content":"hello "}\n\n'
            assert pieces == ['hello ']
            yield b'data: {"content":"world"}\n\ndata: [DONE]\n\n'
    def respond(request):
        assert request.headers['traceparent'] == 'trace'
        return httpx.Response(200, headers={'content-type':'text/event-stream'}, stream=Reply())
    async def receive(text):
        pieces.append(text)
    adapter = OpenAPIHttpAdapter('https://agent.invalid', '/chat')
    await adapter.client.aclose()
    adapter.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    adapter.on_chunk = receive
    try:
        result = await adapter.send_message(ConversationRequest(messages=[Message(role='user', content='hi')], extra_headers={'traceparent':'trace'}))
        assert result.content == 'hello world'
    finally:
        await adapter.cleanup()


@pytest.mark.asyncio
async def test_stream_error_does_not_replay_request():
    calls = []
    def respond(request):
        calls.append(request)
        return httpx.Response(403)
    adapter = OpenAPIHttpAdapter('https://agent.invalid', '/chat')
    await adapter.client.aclose()
    adapter.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    try:
        with pytest.raises(HTTPAgentError):
            await adapter.send_message(ConversationRequest(messages=[Message(role='user', content='hi')]))
        assert len(calls) == 1
    finally:
        await adapter.cleanup()

@pytest.mark.asyncio
@pytest.mark.parametrize('body,content_type,expected', [
    ('{"response":"plain"}', 'application/json', 'plain'),
    ('data: {"text":"partial"}\n\n', 'text/event-stream', None),
    ('event: error\ndata: {"error":"failed"}\n\n', 'text/event-stream', None),
])
async def test_plain_response_and_stream_failure(body, content_type, expected):
    calls = []
    def respond(request):
        calls.append(request)
        return httpx.Response(200, headers={'content-type':content_type}, content=body)
    adapter = OpenAPIHttpAdapter('https://agent.invalid', '/chat')
    await adapter.client.aclose()
    adapter.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    try:
        request = ConversationRequest(messages=[Message(role='user', content='hi')])
        if expected is None:
            with pytest.raises(ValueError):
                await adapter.send_message(request)
        else:
            assert (await adapter.send_message(request)).content == expected
        assert len(calls) == 1
    finally:
        await adapter.cleanup()

@pytest.mark.asyncio
async def test_configured_stream_endpoint_and_empty_openai_role_chunk():
    import json
    def respond(request):
        assert request.url.path == '/chat/stream'
        assert json.loads(request.content)['stream'] is True
        return httpx.Response(200, headers={'content-type':'text/event-stream'}, content='data: {"choices":[{"delta":{"role":"assistant","content":null}}]}\n\ndata: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n')
    adapter = OpenAPIHttpAdapter('https://agent.invalid', '/chat', stream_endpoint='/chat/stream')
    await adapter.client.aclose()
    adapter.client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    pieces = []
    async def receive(text):
        pieces.append(text)
    adapter.on_chunk = receive
    try:
        result = await adapter.send_message(ConversationRequest(messages=[Message(role='user', content='hi')]))
        assert result.content == 'hello'
        assert pieces == ['hello']
    finally:
        await adapter.cleanup()
