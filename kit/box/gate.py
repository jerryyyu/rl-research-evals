"""Give a machine with no network one way out: HTTPS to the model API, and nothing else.

outer: listens on a unix socket and connects only to allowed hosts (runs with network).
inner: listens on 127.0.0.1:8118 and forwards to that socket (runs without network).
"""
import asyncio, os, sys, urllib.parse

ALLOW = set(os.environ.get("GATE_ALLOW", "api.anthropic.com:443").split(","))
UP = os.environ.get("GATE_UPSTREAM")  # only needed behind another proxy


async def pump(r, w):
    try:
        while data := await r.read(65536):
            w.write(data)
            await w.drain()
    except OSError:
        pass
    finally:
        w.close()


async def join(r1, w1, r2, w2):
    await asyncio.gather(pump(r1, w2), pump(r2, w1))


async def outer(r, w):
    try:
        head = await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 30)
        verb, target = head.split(b" ")[:2]
        target = target.decode()
        if verb != b"CONNECT" or target not in ALLOW:
            print("refused", target[:200], flush=True)
            w.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
            await w.drain()
            return w.close()
        if UP:
            u = urllib.parse.urlparse(UP)
            r2, w2 = await asyncio.open_connection(u.hostname, u.port)
            w2.write(head)
        else:
            host, port = target.rsplit(":", 1)
            r2, w2 = await asyncio.open_connection(host, int(port))
            w.write(b"HTTP/1.1 200 OK\r\n\r\n")
        await join(r, w, r2, w2)
    except Exception as exc:
        print("error", repr(exc)[:200], flush=True)
        w.close()


async def main(mode, path):
    if mode == "outer":
        if os.path.exists(path):
            os.unlink(path)
        server = await asyncio.start_unix_server(outer, path)
        os.chmod(path, 0o666)
    else:
        async def inner(r, w):
            await join(r, w, *await asyncio.open_unix_connection(path))
        server = await asyncio.start_server(inner, "127.0.0.1", 8118)
    await server.serve_forever()

asyncio.run(main(*sys.argv[1:3]))
