"""Give a machine with no network one way out: HTTPS to the model API, and nothing else.

outer: listens on a unix socket and connects only to allowed hosts (runs with network).
inner: listens on 127.0.0.1:8118 and forwards to that socket (runs without network).

GATE_ALLOW lists the allowed hosts. A plain "host:port" is passed through unread. That is not enough for Google, where
every host also serves public Cloud Storage to a request that names it, so "host:port=RULE" opens the connection with the
certificate in GATE_CERT and checks each request: it must name that host, and RULE is * (any path) or one path to GET.
"""

import asyncio
import os
import ssl
import sys
import urllib.parse
from asyncio import StreamReader, StreamWriter

LISTED = os.environ.get("GATE_ALLOW", "api.anthropic.com:443").split(",")
ALLOW = {target: rule for target, _, rule in (entry.partition("=") for entry in LISTED)}
UP = os.environ.get("GATE_UPSTREAM")  # only needed behind another proxy
CERT = os.environ.get("GATE_CERT", "")  # the box's own certificate and key, which the agent can't read


async def pump(r: StreamReader, w: StreamWriter) -> None:
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except OSError:
        pass
    finally:
        w.close()


async def join(r1: StreamReader, w1: StreamWriter, r2: StreamReader, w2: StreamWriter) -> None:
    await asyncio.gather(pump(r1, w2), pump(r2, w1))


async def refuse(w: StreamWriter, what: str) -> None:
    print("refused", what[:200], flush=True)
    w.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    await w.drain()
    w.close()


def check(head: bytes, host: str, rule: str) -> tuple[bytes, int | None]:
    """The request to send on, asking for one answer per connection, and how its body ends. ValueError if it is not allowed."""
    first, *lines = head[:-4].decode("latin-1").split("\r\n")
    verb, path, version = first.split(" ")
    if version != "HTTP/1.1" or not path.startswith("/") or any(c in "\r\n\0" for c in "".join((first, *lines))):
        raise ValueError("malformed request")
    fields: list[tuple[str, str]] = []
    for line in lines:
        name, colon, value = line.partition(":")
        if not colon or not name or name != name.strip():
            raise ValueError("malformed header")
        fields.append((name.lower(), value.strip()))
    if [v.lower() for n, v in fields if n == "host"] not in ([host], [host + ":443"]):
        raise ValueError("another host named in the request")
    if rule != "*" and (verb != "GET" or path.partition("?")[0] != rule):
        raise ValueError(f"{verb} {path.partition('?')[0]}")
    sizes = [v for n, v in fields if n == "content-length"]
    coded = [v.lower() for n, v in fields if n == "transfer-encoding"]
    if (
        len(sizes) + len(coded) > 1
        or coded not in ([], ["chunked"])
        or not all(s.isascii() and s.isdigit() for s in sizes)
    ):
        raise ValueError("unclear body length")
    keep = [f"{n}: {v}" for n, v in fields if n not in ("connection", "proxy-connection", "keep-alive", "upgrade")]
    out = "\r\n".join([first, *keep, "connection: close"]) + "\r\n\r\n"
    return out.encode("latin-1"), None if coded else int("".join(sizes) or 0)


async def body(r: StreamReader, w: StreamWriter, size: int | None) -> None:
    """Send on exactly one request body, so that no second request can hide behind it."""

    async def some(n: int) -> None:
        while n:
            data = await r.read(min(n, 65536))
            if not data:
                raise ConnectionError("the request stopped early")
            w.write(data)
            await w.drain()
            n -= len(data)

    if size is not None:
        return await some(size)
    while True:
        digits = (await r.readuntil(b"\r\n")).split(b";")[0].strip()
        if not digits or digits.strip(b"0123456789abcdefABCDEF"):
            raise ValueError("bad chunk")
        n = int(digits, 16)
        w.write(b"%x\r\n" % n)
        if n == 0:
            while await r.readuntil(b"\r\n") != b"\r\n":
                pass  # trailers are dropped
            w.write(b"\r\n")
            return await w.drain()
        await some(n)
        if await r.readexactly(2) != b"\r\n":
            raise ValueError("bad chunk")
        w.write(b"\r\n")


async def dial(target: str) -> tuple[StreamReader, StreamWriter]:
    """A connection to an allowed host, through the other proxy if there is one."""
    host, port = target.rsplit(":", 1)
    if not UP:
        return await asyncio.open_connection(host, int(port))
    u = urllib.parse.urlparse(UP)
    r, w = await asyncio.open_connection(u.hostname, u.port)
    w.write(f"CONNECT {target} HTTP/1.1\r\nHost: {target}\r\n\r\n".encode())
    if (await r.readuntil(b"\r\n\r\n")).split(b" ")[1] != b"200":
        raise ConnectionError("the other proxy refused")
    return r, w


async def inspect(r: StreamReader, w: StreamWriter, target: str, rule: str) -> None:
    """Answer as the host, read one request, and pass it on if it is allowed."""
    host = target.rsplit(":", 1)[0]
    mine = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    mine.load_cert_chain(CERT)
    mine.set_alpn_protocols(["http/1.1"])
    await w.start_tls(mine)
    try:
        head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 300)
    except asyncio.IncompleteReadError:  # opened and closed unused
        return w.close()
    try:
        head, size = check(head, host, rule)
    except ValueError as exc:
        return await refuse(w, f"{target} {exc}")
    r2, w2 = await dial(target)
    await w2.start_tls(ssl.create_default_context(), server_hostname=host)
    w2.write(head)
    send = asyncio.create_task(body(r, w2, size))
    try:
        await pump(r2, w)  # ends when the host has answered and hangs up
    finally:
        send.cancel()
        await asyncio.gather(send, return_exceptions=True)
        w2.close()


async def outer(r: StreamReader, w: StreamWriter) -> None:
    try:
        head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 30)
        verb, name = head.split(b" ")[:2]
        target = name.decode()
        if verb != b"CONNECT" or target not in ALLOW:
            return await refuse(w, target)
        if rule := ALLOW[target]:
            w.write(b"HTTP/1.1 200 OK\r\n\r\n")
            await w.drain()
            return await inspect(r, w, target, rule)
        r2, w2 = await dial(target)
        w.write(b"HTTP/1.1 200 OK\r\n\r\n")
        await join(r, w, r2, w2)
    except Exception as exc:  # noqa: BLE001  one bad connection must not end the gate
        print("error", type(exc).__name__, flush=True)  # its text could hold part of a request, and so a token
        w.close()


async def main(mode: str, path: str) -> None:
    if mode == "outer":
        if os.path.exists(path):
            os.unlink(path)
        server = await asyncio.start_unix_server(outer, path)
        os.chmod(path, 0o666)
    else:

        async def inner(r: StreamReader, w: StreamWriter) -> None:
            await join(r, w, *await asyncio.open_unix_connection(path))

        server = await asyncio.start_server(inner, "127.0.0.1", 8118)
    await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:3]))
