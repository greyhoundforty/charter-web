"""IBM Bob Shell over ACP (Agent Client Protocol), using the user's local installation.

Three layers, each usable and testable on its own:

- ``JsonRpcPipe``: newline-delimited JSON-RPC over a subprocess. Knows nothing about ACP or Bob.
- ``AcpBob``: the ACP conversation (initialize, session/new, session/prompt) and Bob's error messages.
- ``build_prompt``: pure function that turns saved turns into the prompt text, within a size budget.
"""
import asyncio
import json

from errors import AssistantError

DEFAULT_HISTORY_CHARS = 24_000


class BobError(AssistantError):
    pass


class RpcError(Exception):
    """The peer answered a request with a JSON-RPC error."""

    def __init__(self, method, message):
        super().__init__(message)
        self.method = method


class RpcClosed(Exception):
    """The peer closed its output before answering."""


class JsonRpcPipe:
    """One JSON-RPC peer on a subprocess' stdin/stdout.

    ``handlers`` maps methods the peer may call on us to ``callable(params) -> result``.
    Any other peer request is answered with "method not found".
    """

    def __init__(self, process, handlers=None):
        self._process = process
        self._handlers = handlers or {}
        self._ids = 0

    @classmethod
    async def spawn(cls, argv, cwd, handlers=None, limit=4 * 1024 * 1024):
        process = await asyncio.create_subprocess_exec(
            *argv, cwd=cwd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=limit)
        return cls(process, handlers)

    async def _send(self, message):
        self._process.stdin.write((json.dumps({'jsonrpc': '2.0', **message}) + '\n').encode())
        await self._process.stdin.drain()

    async def request(self, method, params, on_notification=None):
        """Send a request and return its result, serving peer requests and notifications meanwhile."""
        self._ids += 1
        number = self._ids
        await self._send(dict(id=number, method=method, params=params))
        while line := await self._process.stdout.readline():
            msg = json.loads(line)
            if 'method' in msg and 'id' in msg:
                await self._answer(msg)
            elif 'method' in msg:
                if on_notification:
                    on_notification(msg['method'], msg.get('params', {}))
            elif msg.get('id') == number:
                if 'error' in msg:
                    raise RpcError(method, msg['error'].get('message', 'Unknown error'))
                return msg['result']
        raise RpcClosed()

    async def _answer(self, msg):
        handler = self._handlers.get(msg['method'])
        if handler:
            await self._send(dict(id=msg['id'], result=handler(msg.get('params', {}))))
        else:
            await self._send(dict(id=msg['id'], error={'code': -32601, 'message': 'Unsupported client method'}))

    async def close(self):
        if self._process.returncode is None:
            try:
                self._process.kill()
            except ProcessLookupError:
                pass
        await self._process.communicate()


def build_prompt(turns, max_chars=DEFAULT_HISTORY_CHARS):
    """Prompt text for the last turn, with earlier turns as JSON context.

    Keeps the most recent earlier turns that fit in ``max_chars`` of JSON; when older turns are
    dropped the prompt says how many.
    """
    question = turns[-1]['question']
    history = [{'question': t['question'], 'reply': t.get('reply')} for t in turns[:-1]]
    if not history:
        return question
    kept, size = [], 2
    for item in reversed(history):
        size += len(json.dumps(item, ensure_ascii=False)) + 2
        if size > max_chars:
            break
        kept.append(item)
    kept.reverse()
    omitted = len(history) - len(kept)
    label = 'Previous conversation (JSON)'
    if omitted:
        label += f'; the {omitted} oldest turn{"s" if omitted != 1 else ""} omitted for length'
    return f'{label}:\n{json.dumps(kept, ensure_ascii=False)}\n\nCurrent question:\n{question}'


class AcpBob:
    """Answers one turn per call by starting ``bob acp`` in the project directory."""

    COMMAND = ('bob', 'acp', '--disable-mcp', '--disable-subagents')
    PROTOCOL_VERSION = 1
    MODE = 'ask'

    def __init__(self, timeout=90, command=COMMAND, history_chars=DEFAULT_HISTORY_CHARS):
        self.timeout = timeout
        self.command = tuple(command)
        self.history_chars = history_chars

    def reply(self, workspace, turns):
        return asyncio.run(self._reply(workspace, turns))

    async def _reply(self, workspace, turns):
        # Interactive tool approvals are declined; Bob answers from the workspace in Ask mode.
        handlers = {'session/request_permission': lambda params: {'outcome': {'outcome': 'cancelled'}}}
        try:
            pipe = await JsonRpcPipe.spawn(self.command, workspace, handlers)
        except OSError as exc:
            raise BobError('Charter could not start Bob Shell. Check that bob is on the server PATH.') from exc
        try:
            return await asyncio.wait_for(self._converse(pipe, workspace, turns), timeout=self.timeout)
        except asyncio.TimeoutError as exc:
            raise BobError(f'Bob took longer than {self.timeout} seconds. '
                           'You can send a follow-up to try again.') from exc
        except RpcError as exc:
            raise BobError(f'Bob declined {exc.method}: {exc}') from exc
        except RpcClosed as exc:
            raise BobError('Bob Shell exited before completing the reply. '
                           'Check your Bob sign-in and project trust.') from exc
        except (OSError, KeyError, ValueError, TypeError, AttributeError) as exc:
            raise BobError('The local Bob Shell connection ended unexpectedly.') from exc
        finally:
            await pipe.close()

    async def _converse(self, pipe, workspace, turns):
        await pipe.request('initialize', {'protocolVersion': self.PROTOCOL_VERSION, 'clientCapabilities': {}})
        session = await pipe.request('session/new', {'cwd': str(workspace), 'mcpServers': [],
                                                     '_meta': {'bob/mode': self.MODE}})
        chunks = []

        def collect(method, params):
            if method != 'session/update':
                return
            update = params['update']
            content = update.get('content', {})
            if update.get('sessionUpdate') == 'agent_message_chunk' and content.get('type') == 'text':
                chunks.append(content['text'])

        result = await pipe.request(
            'session/prompt',
            {'sessionId': session['sessionId'],
             'prompt': [{'type': 'text', 'text': build_prompt(turns, self.history_chars)}]},
            on_notification=collect)
        text = ''.join(chunks)
        if result.get('stopReason') != 'end_turn' or not text.strip():
            raise BobError('Bob ended the turn without a complete text reply.')
        return text
