"""One ACP conversation turn using the user's local Bob Shell."""
import asyncio
import json


class BobError(Exception):
    pass


async def ask_bob(project, turns):
    try:
        process = await asyncio.create_subprocess_exec(
            'bob', 'acp', '--disable-mcp', '--disable-subagents', cwd=project,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=4 * 1024 * 1024)
    except OSError as exc:
        raise BobError('Charter could not start Bob Shell. Check that bob is on the server PATH.') from exc

    async def send(message):
        process.stdin.write((json.dumps({'jsonrpc': '2.0', **message}) + '\n').encode())
        await process.stdin.drain()

    chunks = []
    async def call(number, method, params):
        await send(dict(id=number, method=method, params=params))
        while line := await process.stdout.readline():
            msg = json.loads(line)
            if msg.get('method') == 'session/update':
                update = msg['params']['update']
                content = update.get('content', {})
                is_text = update.get('sessionUpdate') == 'agent_message_chunk' and content.get('type') == 'text'
                if method == 'session/prompt' and is_text:
                    chunks.append(content['text'])
            elif 'method' in msg and 'id' in msg:
                if msg['method'] == 'session/request_permission':
                    await send(dict(id=msg['id'], result={'outcome': {'outcome': 'cancelled'}}))
                else:
                    await send(dict(id=msg['id'], error={'code': -32601, 'message': 'Unsupported client method'}))
            elif msg.get('id') == number:
                if 'error' in msg:
                    raise BobError(f"Bob declined {method}: {msg['error'].get('message', 'Unknown error')}")
                return msg['result']
        raise BobError('Bob Shell exited before completing the reply. Check your Bob sign-in and project trust.')

    async def run():
        await call(1, 'initialize', {'protocolVersion': 1, 'clientCapabilities': {}})
        session = await call(2, 'session/new', {'cwd': str(project), 'mcpServers': [],
                                                '_meta': {'bob/mode': 'ask'}})
        prompt = turns[-1]['question']
        if len(turns) > 1:
            history = [{'question': t['question'], 'reply': t.get('reply')} for t in turns[:-1]]
            prompt = ('Previous conversation (JSON):\n' + json.dumps(history, ensure_ascii=False)
                      + '\n\nCurrent question:\n' + prompt)
        result = await call(3, 'session/prompt', {'sessionId': session['sessionId'],
                            'prompt': [{'type': 'text', 'text': prompt}]})
        if result.get('stopReason') != 'end_turn' or not ''.join(chunks).strip():
            raise BobError('Bob ended the turn without a complete text reply.')
        return ''.join(chunks)

    try:
        return await asyncio.wait_for(run(), timeout=90)
    except asyncio.TimeoutError as exc:
        raise BobError('Bob took longer than 90 seconds. You can send a follow-up to try again.') from exc
    except (OSError, KeyError, ValueError) as exc:
        raise BobError('The local Bob Shell connection ended unexpectedly.') from exc
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.communicate()
