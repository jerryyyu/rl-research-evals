"""The gate between the sealed box and the model API: what it lets through to hosts that also serve other things."""
import asyncio
import ssl
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "kit/box"))
import agy_agent as agy  # noqa: E402
import gate  # noqa: E402

HOST = "oauth2.googleapis.com"


def head(*lines):
    return ("\r\n".join(lines) + "\r\n\r\n").encode()


def test_a_request_must_name_its_own_host_and_an_allowed_path():
    ok, size = gate.check(head("POST /token?a=b HTTP/1.1", f"Host: {HOST}", "Content-Length: 12", "Connection: keep-alive"), HOST, "*")
    assert size == 12 and b"connection: close" in ok and b"keep-alive" not in ok
    assert gate.check(head("POST / HTTP/1.1", f"Host: {HOST}:443", "Transfer-Encoding: chunked"), HOST, "*")[1] is None
    www, info = "www.googleapis.com", "/oauth2/v2/userinfo"
    assert gate.check(head(f"GET {info}?alt=json HTTP/1.1", f"Host: {www}"), www, info)[1] == 0
    for path in ("GET /storage/v1/b/x/o/y", f"POST {info}", f"GET {info}/../../../storage/v1", f"GET {info}x"):
        with pytest.raises(ValueError):
            gate.check(head(path + " HTTP/1.1", f"Host: {www}"), www, info)


@pytest.mark.parametrize("lines", [
    ("GET / HTTP/1.1", "Host: storage.googleapis.com"), ("GET / HTTP/1.1",),
    ("GET / HTTP/1.1", f"Host: {HOST}", "Host: storage.googleapis.com"),
    ("GET / HTTP/1.1", f"Host: {HOST}", "Host : storage.googleapis.com"),
    ("GET / HTTP/1.1", f"Host: {HOST}", " folded: x"), ("GET / HTTP/1.1", f"Host: {HOST}\nHost: storage.googleapis.com"),
    ("GET https://storage.googleapis.com/ HTTP/1.1", f"Host: {HOST}"), ("GET / HTTP/1.0", f"Host: {HOST}"),
    ("POST / HTTP/1.1", f"Host: {HOST}", "Content-Length: 1", "Transfer-Encoding: chunked"),
    ("POST / HTTP/1.1", f"Host: {HOST}", "Content-Length: 1", "Content-Length: 2"), ("POST / HTTP/1.1", f"Host: {HOST}", "Content-Length: -1")])
def test_unclear_or_misdirected_requests_are_refused(lines):
    with pytest.raises(ValueError):
        gate.check(head(*lines), HOST, "*")


def test_one_request_per_connection_and_no_secrets_in_the_log(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(agy, "CERT", tmp_path / "private/gate.pem")
    monkeypatch.setattr(agy, "TRUST", tmp_path / "open/trust.pem")
    agy.certify()
    assert agy.CERT.stat().st_mode & 0o777 == 0o600 and agy.CERT.parent.stat().st_mode & 0o777 == 0o700
    assert "PRIVATE KEY" not in agy.TRUST.read_text() and sorted(p.name for p in agy.CERT.parent.iterdir()) == ["gate.pem"]
    monkeypatch.setenv("SSL_CERT_FILE", str(agy.TRUST))  # the stand-in for Google below uses the same certificate
    monkeypatch.setattr(gate, "CERT", str(agy.CERT))
    monkeypatch.setattr(gate, "ALLOW", {f"{HOST}:443": "*"})
    got = []

    async def google(r, w):
        got.append(await r.readuntil(b"\r\n\r\n"))
        got.append(await r.readuntil(b"0\r\n\r\n") if b"chunked" in got[-1] else b"")
        await asyncio.sleep(.1)
        got.append(await r.read(1000) if r._buffer else b"")
        w.write(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nhello")
        await w.drain()
        w.close()

    async def ask(port, data):
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"CONNECT {HOST}:443 HTTP/1.1\r\n\r\n".encode())
        assert b" 200 " in await r.readuntil(b"\r\n\r\n")
        await w.start_tls(ssl.create_default_context(cafile=agy.TRUST), server_hostname=HOST)
        w.write(data)
        answer = await r.read()
        w.close()
        return answer

    async def go():
        theirs = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        theirs.load_cert_chain(agy.CERT)
        up = await asyncio.start_server(google, "127.0.0.1", 0, ssl=theirs)
        monkeypatch.setattr(gate, "dial", lambda target: asyncio.open_connection("127.0.0.1", up.sockets[0].getsockname()[1]))
        mine = await asyncio.start_server(gate.outer, "127.0.0.1", 0)
        port = mine.sockets[0].getsockname()[1]
        second = head("GET /b HTTP/1.1", "Host: storage.googleapis.com")
        one = await ask(port, head("POST /a HTTP/1.1", f"Host: {HOST}", "Authorization: Bearer secret", "Transfer-Encoding: chunked")
                        + b"3\r\nabc\r\n0\r\n\r\n" + second)
        two = await ask(port, head("GET /a?key=secret HTTP/1.1", "Host: storage.googleapis.com", "Authorization: Bearer secret"))
        return one, two

    one, two = asyncio.run(go())
    assert one.endswith(b"hello") and b"Bearer secret" in got[0] and got[1] == b"3\r\nabc\r\n0\r\n\r\n" and got[2] == b""
    assert b" 403 " in two and len(got) == 3
    log = capsys.readouterr().out
    assert "another host" in log and "secret" not in log
