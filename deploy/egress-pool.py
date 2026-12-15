#!/usr/bin/env python3
"""egress-pool: a local HTTP and SOCKS5 proxy for a server whose provider filters outbound traffic.

Each connection goes direct when the destination answers, otherwise through the fixed upstreams
(--upstream, e.g. an ssh -R tunnel) and then the fastest public SOCKS5 proxies. Public proxies are
downloaded from --source lists, kept only if they reach a --check host over TLS, and rechecked
every --refresh seconds. Point clients at it with HTTPS_PROXY=http://127.0.0.1:1088.
Standard library only, Python 3.11+.
"""
import argparse, asyncio, ipaddress, json, os, re, socket, ssl, struct, sys, time, urllib.request

SOURCES = [
    "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies&protocol=socks5"
    "&country=ru&proxy_format=ipport&format=text",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/countries/RU/data.txt",
]
HOLD = 600  # seconds a failed route is skipped for that destination


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def addr(host: str, port: int) -> bytes:
    try:
        ip = ipaddress.ip_address(host)
        return (b"\x01" if ip.version == 4 else b"\x04") + ip.packed + struct.pack(">H", port)
    except ValueError:
        h = host.encode()
        return b"\x03" + bytes([len(h)]) + h + struct.pack(">H", port)


async def via_socks(hp: str, host: str, port: int, t: float):
    h, p = hp.rsplit(":", 1)
    r, w = await asyncio.wait_for(asyncio.open_connection(h, int(p)), t)
    try:
        w.write(b"\x05\x01\x00")
        await w.drain()
        if (await asyncio.wait_for(r.readexactly(2), t))[1] != 0:
            raise OSError("socks auth")
        w.write(b"\x05\x01\x00" + addr(host, port))
        await w.drain()
        rep = await asyncio.wait_for(r.readexactly(4), t)
        if rep[1] != 0:
            raise OSError(f"socks reply {rep[1]}")
        n = {1: 4, 4: 16}.get(rep[3]) or (await asyncio.wait_for(r.readexactly(1), t))[0]
        await asyncio.wait_for(r.readexactly(n + 2), t)
        return r, w
    except BaseException:
        w.close()
        raise


def local(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_private or ip.is_loopback
    except ValueError:
        return host == "localhost"


class Pool:
    def __init__(self, a):
        self.a = a
        self.good: dict[str, float] = {}  # public proxy -> TLS check latency
        self.bad: dict[tuple, float] = {}  # (route, host) -> skip until
        self.last: dict[str, str] = {}  # host -> route that last reached it, tried first
        try:
            self.good = json.load(open(a.state))
        except (OSError, ValueError):
            pass

    def routes(self, host, port):
        now = time.time()
        rs = ["direct"] + self.a.upstream
        if port == 443:  # public proxies only carry TLS: their operators must not read plaintext requests
            rs += sorted(self.good, key=self.good.get)
        if self.last.get(host) in rs:
            rs.insert(0, rs.pop(rs.index(self.last[host])))
        return [x for x in rs if self.bad.get((x, host), 0) < now][: 2 + len(self.a.upstream) + 4]

    async def open(self, host: str, port: int):
        if local(host):
            return await asyncio.wait_for(asyncio.open_connection(host, port), 10)
        err = None
        for x in self.routes(host, port):
            try:
                if x == "direct":
                    c = await asyncio.wait_for(asyncio.open_connection(host, port), 4)
                else:
                    c = await via_socks(x, host, port, 8)
                self.bad.pop((x, host), None)
                self.last[host] = x
                return c
            except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
                err = e
                self.bad[(x, host)] = time.time() + HOLD
        raise OSError(f"no route to {host}:{port}: {err}")

    async def check(self, hp, sem):
        async with sem:
            for target in self.a.check:
                h, p = target.rsplit(":", 1)
                t0 = time.monotonic()
                try:
                    r, w = await via_socks(hp, h, int(p), 8)
                    await asyncio.wait_for(w.start_tls(ssl.create_default_context(), server_hostname=h), 8)
                    w.close()
                    return hp, time.monotonic() - t0
                except Exception:
                    pass
        return hp, None

    def fetch(self, url):
        op = urllib.request.build_opener(urllib.request.ProxyHandler({"https": f"http://{self.a.listen}"}))
        return op.open(url, timeout=30).read().decode(errors="replace")

    async def refresh(self):
        while True:
            cands = set(self.good)
            for url in self.a.source or SOURCES:
                try:
                    text = await asyncio.to_thread(self.fetch, url)
                except Exception as e:
                    log("source failed", url[:60], e)
                    continue
                for line in text.splitlines():
                    m = re.match(r"^(?:socks5h?://)?(\d+\.\d+\.\d+\.\d+:\d+)\s*$", line.strip())
                    if m:
                        cands.add(m.group(1))
            sem = asyncio.Semaphore(64)
            res = await asyncio.gather(*(self.check(c, sem) for c in cands))
            ok = sorted((t, hp) for hp, t in res if t is not None)[: self.a.keep]
            self.good = {hp: round(t, 3) for t, hp in ok}
            os.makedirs(os.path.dirname(self.a.state), exist_ok=True)
            json.dump(self.good, open(self.a.state, "w"))
            log(f"checked {len(cands)}, working {len(self.good)}")
            await asyncio.sleep(self.a.refresh if self.good else 120)

    async def serve(self, r, w):
        up = None
        try:
            first = await asyncio.wait_for(r.readexactly(1), 30)
            if first == b"\x05":
                n = (await r.readexactly(1))[0]
                await r.readexactly(n)
                w.write(b"\x05\x00")
                ver, cmd, _, at = await r.readexactly(4)
                if at == 1:
                    host = socket.inet_ntoa(await r.readexactly(4))
                elif at == 4:
                    host = socket.inet_ntop(socket.AF_INET6, await r.readexactly(16))
                else:
                    host = (await r.readexactly((await r.readexactly(1))[0])).decode()
                port = struct.unpack(">H", await r.readexactly(2))[0]
                if cmd != 1:
                    w.write(b"\x05\x07\x00\x01" + bytes(6))
                    return
                try:
                    up = await self.open(host, port)
                except OSError:
                    w.write(b"\x05\x04\x00\x01" + bytes(6))
                    return
                w.write(b"\x05\x00\x00\x01" + bytes(6))
            else:
                head = first + await asyncio.wait_for(r.readuntil(b"\r\n\r\n"), 30)
                line, _, rest = head.partition(b"\r\n")
                method, target, ver = line.decode().split(" ", 2)
                if method == "CONNECT":
                    host, _, port = target.rpartition(":")
                    port, head = int(port), b""
                else:
                    m = re.match(r"http://([^/:]+)(?::(\d+))?(/.*)?$", target)
                    if not m:
                        w.write(b"HTTP/1.1 400 Bad Request\r\n\r\n")
                        return
                    host, port = m.group(1), int(m.group(2) or 80)
                    hdrs = [h for h in rest.split(b"\r\n") if h and not h.lower().startswith((b"proxy-", b"connection:"))]
                    head = f"{method} {m.group(3) or '/'} {ver}\r\n".encode() + b"\r\n".join(hdrs + [b"Connection: close"]) + b"\r\n\r\n"
                host = host.strip("[]")
                try:
                    up = await self.open(host, port)
                except OSError:
                    w.write(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                    return
                if method == "CONNECT":
                    w.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                else:
                    up[1].write(head)
            await asyncio.gather(pipe(r, up[1]), pipe(up[0], w))
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            pass
        finally:
            for x in (w, up and up[1]):
                if x:
                    x.close()


async def pipe(r, w):
    try:
        while d := await r.read(65536):
            w.write(d)
            await w.drain()
        w.write_eof()
    except (OSError, RuntimeError):
        pass


async def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--listen", default="127.0.0.1:1088")
    p.add_argument("--upstream", action="append", default=[], help="SOCKS5 host:port tried before public proxies")
    p.add_argument("--source", action="append", default=[], help="URL of a public SOCKS5 list (ip:port per line)")
    p.add_argument("--check", action="append", default=[], help="host:port a public proxy must reach over TLS")
    p.add_argument("--state", default="/var/lib/egress-pool/good.json")
    p.add_argument("--refresh", type=int, default=1200)
    p.add_argument("--keep", type=int, default=20)
    a = p.parse_args()
    a.check = a.check or ["pypi.org:443"]
    pool = Pool(a)
    h, port = a.listen.rsplit(":", 1)
    srv = await asyncio.start_server(pool.serve, h, int(port))
    log(f"listening on {a.listen}, {len(pool.good)} saved proxies")
    asyncio.create_task(pool.refresh())
    async with srv:
        await srv.serve_forever()


if __name__ == "__main__":
    if sys.version_info < (3, 11):
        sys.exit("egress-pool needs Python 3.11+ (StreamWriter.start_tls)")
    asyncio.run(main())
