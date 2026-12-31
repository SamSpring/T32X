"""Local relay restricted to the paired, signed T3 desktop."""

import asyncio
import json
import traceback
from contextlib import asynccontextmanager
from uuid import UUID

from aiohttp import (
    ClientError,
    ClientSession,
    ClientTimeout,
    DummyCookieJar,
    WSMsgType,
    WSServerHandshakeError,
    web,
)

from . import sharing
from . import web as host
from .guard import Hold, require

PORT = 39149
ADDRESS = f"127.0.0.1:{PORT}"
ORIGIN = f"http://{ADDRESS}"
SUB = "orchestration.subscribeThread"
SHELL = "orchestration.subscribeShell"
DISPATCH = "orchestration.dispatchCommand"
# Limit the extra connection to display and the ordinary text composer.
READS = {
    # The Mac client checks the connection during a long-running request.
    "server.probe",
    "subscribeServerConfig",
    "subscribeServerLifecycle",
    "subscribeProjectClones",
    "subscribeHtmlPreviewTheme",
    "subscribeVcsStatus",
    "subscribeVcsBranch",
    "subscribeDiscoveredLocalServers",
    "server.getProviderRuntimeModeLimits",
    "peerLinks.names",
    "server.reportClientActivity",
    "scheduledTasks.subscribe",
    "orchestration.subscribePromptSuggestion",
    "orchestration.getArchivedShellSnapshot",
    "orchestration.getThreadTitles",
    "orchestration.getThreadFamily",
    "orchestration.getThreadLinkMetadata",
    "assets.createUrl",
    "server.refreshProviders",
}
HTTP_PATHS = {
    "/api/auth/session",
    "/api/auth/browser-session",
    "/.well-known/t3/environment",
    "/.well-known/t3/desktop-readiness",
    "/oauth/token",
    "/api/auth/websocket-ticket",
}
SKIP = {
    "upgrade",
    "connection",
    "content-length",
    "transfer-encoding",
    "keep-alive",
    "proxy-authorization",
    "proxy-authenticate",
    "te",
    "trailer",
}
LIMIT = 16 * 1024 * 1024


class PhoneInput(dict):
    """An internal marker assigned by the phone connection, never by a JSON field."""


def typed_message(msg, key):
    allowed = {
        "type",
        "createdBy",
        "creationSource",
        "commandId",
        "threadId",
        "messageId",
        "text",
        "attachments",
        "titleSeed",
        "modelSelection",
        "deliveryIntent",
        "dispatchMode",
    }
    require(
        set(msg) <= allowed
        and msg["type"] == "message.dispatch"
        and msg["createdBy"] == "user"
        and msg["creationSource"] == ("mobile" if type(msg) is PhoneInput else "web")
        and msg["threadId"] == key
        and msg["attachments"] == []
        and msg.get("deliveryIntent", "auto") == "auto"
        and msg["dispatchMode"] == {"type": "start_immediately"},
        "Send only a new text message after the reply finishes.",
    )
    for field in ("commandId", "messageId"):
        require(
            isinstance(msg[field], str) and str(UUID(msg[field])) == msg[field],
            "Unexpected message identity.",
        )
    return sharing.plain(msg["text"])


class Frames:
    """T3 splits large payloads across text frames, prefixed by record separators."""

    def __init__(self):
        self.parts = []
        self.size = 0

    def add(self, data):
        self.size += len(data)
        require(self.size <= LIMIT, "Message too large.")
        if data.startswith("\x1e"):
            self.parts.append(data[1:])
            return None
        self.size = 0
        data = "".join(self.parts) + data
        self.parts.clear()
        result = json.loads(data)
        require(isinstance(result, dict), "Unrecognized T3 response.")
        return result


async def emit(ws, payload):
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    for index in range(0, len(raw), 48000):
        part = raw[index : index + 48000]
        await ws.send_str(("\x1e" if index + 48000 < len(raw) else "") + part)


class Connection:
    def __init__(self, trial, client, upstream, *, selected=None, peer=None):
        self.trial = trial
        self.client = client
        self.upstream = upstream
        self.subs = {}
        self.version = None
        self.watch = None
        self.saved = None
        self.lock = asyncio.Lock()
        self.dispatching = False
        self.selected = selected
        self.peer = peer
        self.readers = {}
        self.shown = {}
        self.replies = set()

    def projection(self, view):
        return view.snapshot()

    async def display(self, request_id, view, *, initial):
        values = [self.projection(view)]
        if initial:
            values.append({"kind": "synchronized"})
        async with self.lock:
            if initial or (
                request_id in self.readers
                and view.cursor > self.shown.get(request_id, -1)
            ):
                await emit(
                    self.client,
                    {
                        "_tag": "Chunk",
                        "requestId": request_id,
                        "values": values,
                    },
                )
                self.readers[request_id] = view.sequence
                self.shown[request_id] = view.cursor

    async def original(self, method, payload, request_id):
        """Handle the selected ID locally. No subscription or command reaches T3 storage."""
        if method == SUB:
            view = await asyncio.to_thread(self.selected.current, force=True)
            await self.display(request_id, view, initial=True)
        elif method == DISPATCH and payload["type"] == "thread.visit":
            # Visits are local acknowledgements. A second read can queue
            # behind the outgoing message and stall the connection checks.
            cursor = max(self.shown.values(), default=None)
            if cursor is None:
                cursor = (await asyncio.to_thread(self.selected.current)).cursor
            await self.confirm(request_id, cursor)
        elif method == DISPATCH and payload["type"] == "message.dispatch":
            require(
                self.peer and len(self.readers) <= 1,
                "Open the original conversation first.",
            )
            # T3 may replay an identical request *before* subscribing on a new
            # socket. Only a prior acknowledgement can succeed in that case.
            sequence = next(iter(self.readers.values()), None)
            if sequence is None:
                confirmed = await asyncio.to_thread(
                    self.selected.replay, payload, self.peer, PORT
                )
                require(type(confirmed) is int, "Open the original conversation first.")
                await self.confirm(request_id, confirmed)
                return True
            # A socket closing cannot cancel a native queue operation or cause a retry.
            task = asyncio.create_task(
                asyncio.to_thread(
                    self.selected.send,
                    payload,
                    sequence,
                    self.peer,
                    PORT,
                    self.trial,
                )
            )
            self.trial.deliveries.add(task)

            def finish(done):
                self.trial.deliveries.discard(done)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(finish)
            try:
                result = await asyncio.shield(task)
            except Hold:
                raise
            except Exception as exc:
                raise Hold("Check the original in Codex. Do not resend.") from exc
            await self.confirm(request_id, result)
            if not self.client.closed:
                # A display refresh must never turn an accepted send into a
                # second (failure) response. The subscription also polls.
                try:
                    await self.publish()
                except (KeyError, TypeError, ValueError):
                    print(
                        "Could not refresh the conversation. Check Codex.", flush=True
                    )
        else:
            raise Hold(
                "Only plain text is available here. Use Codex for other actions."
            )
        return True

    async def confirm(self, request_id, sequence):
        async with self.lock:
            await emit(
                self.client,
                {
                    "_tag": "Exit",
                    "requestId": request_id,
                    "exit": {"_tag": "Success", "value": {"sequence": sequence}},
                },
            )

    async def outgoing(self, q):
        kind = q["_tag"]
        if kind in ("Ping", "Ack", "Interrupt", "Eof"):
            if kind == "Interrupt":
                self.subs.pop(str(q["requestId"]), None)
            return
        require(kind == "Request", "Unsupported T3 operation.")
        method = q["tag"]
        payload = q.get("payload")
        if method == SHELL:
            require(isinstance(payload, dict), "Invalid T3 subscription.")
            for k in (
                "afterSequence",
                "knownProjectIdentities",
                "eventLogId",
                "httpSnapshotFallback",
            ):
                payload.pop(k, None)
            payload["compactShell"] = True
            self.subs[str(q["id"])] = method
        else:
            require(method in READS, "Use Codex for this action.")

    async def answer(self, q):
        try:
            if await self.outgoing(q):
                return
        except (Hold, KeyError, TypeError, ValueError) as exc:
            if "id" not in q:
                raise
            reason = str(exc) if isinstance(exc, Hold) else "Unsupported T3 request."
            denied = {
                "_tag": "Exit",
                "requestId": q["id"],
                "exit": {
                    "_tag": "Failure",
                    "cause": [{"_tag": "Die", "defect": {"message": reason}}],
                },
            }
            async with self.lock:
                await emit(self.client, denied)
            return
        await emit(self.upstream, q)

    def background(self, q):
        payload = q.get("payload")
        return (
            self.selected
            and q.get("_tag") == "Request"
            and q.get("tag") == DISPATCH
            and isinstance(payload, dict)
            and payload.get("threadId") == self.selected.key
            and payload.get("type") == "message.dispatch"
        )

    def filter_shell(self, s):
        shell = s["snapshot"]
        require(
            not shell.get("projects") and not shell.get("threads"),
            "The private T3 host must be empty.",
        )

    async def receive(self, socket, *, out):
        pieces = Frames()
        async for frame in socket:
            require(frame.type == WSMsgType.TEXT, "Unsupported frame.")
            q = pieces.add(frame.data)
            if q is None:
                continue
            if out:
                if self.background(q):
                    # Continue handling server.probe, pings and interrupts while
                    # Codex verifies the writer and accepts this specific message.
                    task = asyncio.create_task(self.answer(q))
                    self.replies.add(task)
                    task.add_done_callback(self.finish_reply)
                else:
                    await self.answer(q)
            else:
                async with self.lock:
                    method = self.subs.get(str(q.get("requestId")))
                    if method == SHELL and q["_tag"] == "Chunk":
                        for s in q["values"]:
                            if s.get("kind") == "snapshot":
                                self.filter_shell(s)
                                await self.add_shell(q["requestId"], s)
                    await emit(self.client, q)

    def finish_reply(self, task):
        self.replies.discard(task)
        if not task.cancelled() and task.exception():
            print("Check the original in Codex. Do not resend.", flush=True)

    async def publish(self):
        if not self.readers:
            return
        try:
            view = await asyncio.to_thread(self.selected.current)
        except Hold:
            return
        for rid in list(self.readers):
            if view.cursor != self.shown.get(rid):
                await self.display(rid, view, initial=False)

    async def update(self):
        await asyncio.Future()

    async def run(self):
        tasks = {
            asyncio.create_task(x)
            for x in (
                self.receive(self.client, out=True),
                self.receive(self.upstream, out=False),
                self.update(),
            )
        }
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in done:
                t.result()
        finally:
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            waiting = list(self.replies)
            for t in waiting:
                t.cancel()
            await asyncio.gather(*waiting, return_exceptions=True)


def filtered(headers):
    return [
        (k, v)
        for k, v in headers.items()
        if k.lower() not in SKIP
        and not k.lower().startswith(("sec-websocket-", "x-forwarded-", "proxy-"))
    ]


@asynccontextmanager
async def serve(trial):
    """Loopback only. T3 owns authentication and grants. No tokens are logged."""
    trial.verify()
    async with ClientSession(
        cookie_jar=DummyCookieJar(),
        auto_decompress=False,
        timeout=ClientTimeout(total=15),
        trust_env=False,
    ) as client:

        async def handle(req):
            if req.remote != "127.0.0.1" or req.host != ADDRESS:
                raise web.HTTPForbidden()
            origin = req.headers.get("Origin")
            if origin and origin not in (ORIGIN, "t3code://app"):
                raise web.HTTPForbidden()
            path = req.path
            if (
                path != "/ws"
                and path not in HTTP_PATHS
                and not path.startswith("/api/auth/websocket-ticket/")
            ):
                raise web.HTTPNotFound()
            if (
                req.method not in ("GET", "POST", "OPTIONS")
                or req.rel_url.raw_path != path
                or ".." in path
            ):
                raise web.HTTPForbidden()
            await asyncio.to_thread(trial.verify)
            url = host.ORIGIN + req.raw_path
            headers = filtered(req.headers)
            if path != "/ws":
                async with client.request(
                    req.method,
                    url,
                    headers=headers,
                    data=await req.read(),
                    allow_redirects=False,
                ) as reply:
                    return web.Response(
                        status=reply.status,
                        headers=filtered(reply.headers),
                        body=await reply.read(),
                    )
            async with client.ws_connect(
                url, headers=headers, max_msg_size=LIMIT
            ) as upstream:
                downstream = web.WebSocketResponse(max_msg_size=LIMIT)
                await downstream.prepare(req)
                try:
                    from .library_link import LibraryConnection
                    from .selected import desktop_peer

                    peer = req.transport.get_extra_info("peername")
                    require(
                        await asyncio.to_thread(desktop_peer, peer, PORT),
                        "Use the signed Mac app.",
                    )
                    await trial.join()
                    await LibraryConnection(
                        trial, downstream, upstream, peer=peer
                    ).run()
                except (
                    Hold,
                    KeyError,
                    ValueError,
                    OSError,
                    RuntimeError,
                    TypeError,
                ) as e:
                    print(
                        "T32X paused.",
                        str(e) if isinstance(e, Hold) else type(e).__name__,
                        [
                            (f.name, f.lineno)
                            for f in traceback.extract_tb(e.__traceback__)
                        ][-3:],
                        flush=True,
                    )
                finally:
                    await downstream.close(code=1012)
                return downstream

        @web.middleware
        async def safe(req, handler):
            try:
                return await handler(req)
            except WSServerHandshakeError as exc:
                return web.Response(
                    status=exc.status if 400 <= exc.status < 600 else 502
                )
            except (ClientError, TimeoutError, Hold, OSError):
                return web.Response(status=503)

        app = web.Application(client_max_size=128 * 1024, middlewares=[safe])
        app.router.add_route("*", "/{rest:.*}", handle)
        runner = web.AppRunner(app, access_log=None, shutdown_timeout=1)
        await runner.setup()
        try:
            await web.TCPSite(runner, "127.0.0.1", PORT).start()
            yield
        finally:
            await runner.cleanup()
