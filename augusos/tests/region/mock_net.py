#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""本地 mock 网络设施：Geo/IP 校验 HTTP 服务、SOCKS5 代理、HTTP 代理（仅测试用）。"""
import argparse
import base64
import http.client
import http.server
import json
import select
import socket
import socketserver
import ssl
import threading
import urllib.parse


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("closed")
        buf += chunk
    return buf


class _GeoHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        srv = self.server
        srv.hits.append(self.path)
        payload = srv.payloads.get(self.path, srv.default)
        if callable(payload):
            payload = payload(self.path)
        body = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class GeoServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, payloads=None, default=None, certfile=None, keyfile=None):
        super().__init__(("127.0.0.1", 0), _GeoHandler)
        self.payloads = payloads or {}
        self.default = default or {"ip": "8.8.8.8", "country": "US"}
        self.hits = []
        self._thread = None
        self.scheme = "http"
        if certfile:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile, keyfile)
            self.socket = ctx.wrap_socket(self.socket, server_side=True)
            self.scheme = "https"

    @property
    def url(self):
        return "%s://127.0.0.1:%d" % (self.scheme, self.server_address[1])

    def start(self):
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        try:
            self.shutdown()
            self.server_close()
        except Exception:
            pass


class _Socks5Handler(socketserver.BaseRequestHandler):
    def handle(self):
        sock = self.request
        srv = self.server
        try:
            hdr = _recv_exact(sock, 2)
            if hdr[0] != 5:
                return
            methods = _recv_exact(sock, hdr[1])
            if srv.username is not None:
                if 2 not in methods:
                    sock.sendall(b"\x05\xff")
                    return
                sock.sendall(b"\x05\x02")
                auth = _recv_exact(sock, 2)
                user = _recv_exact(sock, auth[1]).decode("utf-8", "replace")
                plen = _recv_exact(sock, 1)[0]
                password = _recv_exact(sock, plen).decode("utf-8", "replace")
                srv.auth_seen.append((user, password))
                if user != srv.username or password != srv.password:
                    sock.sendall(b"\x01\x01")
                    return
                sock.sendall(b"\x01\x00")
            else:
                if 0 not in methods:
                    sock.sendall(b"\x05\xff")
                    return
                sock.sendall(b"\x05\x00")

            req = _recv_exact(sock, 4)
            _ver, cmd, _rsv, atyp = req
            if cmd != 1:
                sock.sendall(b"\x05\x07\x00\x01" + b"\x00" * 6)
                return
            if atyp == 1:
                host = socket.inet_ntoa(_recv_exact(sock, 4))
            elif atyp == 4:
                host = socket.inet_ntop(socket.AF_INET6, _recv_exact(sock, 16))
            elif atyp == 3:
                ln = _recv_exact(sock, 1)[0]
                host = _recv_exact(sock, ln).decode("utf-8", "replace")
            else:
                return
            port = int.from_bytes(_recv_exact(sock, 2), "big")
            srv.targets.append((host, port))
            try:
                remote = socket.create_connection((host, port), timeout=6)
            except OSError:
                sock.sendall(b"\x05\x05\x00\x01" + b"\x00" * 6)
                return
            sock.sendall(b"\x05\x00\x00\x01" + b"\x00" * 6)
            sockets = [sock, remote]
            while True:
                readable, _, _ = select.select(sockets, [], [], 15)
                if not readable:
                    break
                for s in readable:
                    data = s.recv(65536)
                    if not data:
                        return
                    (remote if s is sock else sock).sendall(data)
        except Exception:
            return
        finally:
            pass


class Socks5Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, host="127.0.0.1", port=0, username=None, password=None):
        super().__init__((host, int(port)), _Socks5Handler)
        self.username = username
        self.password = password
        self.auth_seen = []
        self.targets = []
        self.hits = []
        self._thread = None

    @property
    def port(self):
        return self.server_address[1]

    def start(self):
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        try:
            self.shutdown()
            self.server_close()
        except Exception:
            pass


class _HttpProxyHandler(socketserver.StreamRequestHandler):
    def handle(self):
        srv = self.server
        try:
            line = self.rfile.readline().decode("latin-1", "replace").strip()
            if not line:
                return
            parts = line.split()
            if len(parts) < 2:
                return
            method, target = parts[0], parts[1]
            headers = {}
            while True:
                h = self.rfile.readline()
                if not h or h in (b"\r\n", b"\n"):
                    break
                k, _, v = h.decode("latin-1", "replace").partition(":")
                headers[k.strip().lower()] = v.strip()
            srv.hits.append((method, target))
            if srv.username is not None:
                token = base64.b64encode(("%s:%s" % (srv.username, srv.password)).encode()).decode()
                if headers.get("proxy-authorization") != "Basic " + token:
                    self.wfile.write(b"HTTP/1.1 407 Proxy Authentication Required\r\n"
                                     b"Proxy-Authenticate: Basic realm=\"mock\"\r\n"
                                     b"Content-Length: 0\r\nConnection: close\r\n\r\n")
                    self.wfile.flush()
                    return
            if method == "CONNECT":
                host, _, port = target.rpartition(":")
                remote = socket.create_connection((host.strip("[]"), int(port)), timeout=6)
                self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                self.wfile.flush()
                sockets = [self.connection, remote]
                while True:
                    readable, _, _ = select.select(sockets, [], [], 15)
                    if not readable:
                        break
                    for s in readable:
                        data = s.recv(65536)
                        if not data:
                            return
                        (remote if s is self.connection else self.connection).sendall(data)
                return
            if method == "GET" and target.startswith("http://"):
                u = urllib.parse.urlsplit(target)
                path = u.path or "/"
                if u.query:
                    path += "?" + u.query
                conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=6)
                conn.request("GET", path, headers={"Host": u.netloc})
                resp = conn.getresponse()
                body = resp.read()
                conn.close()
                hdr = ("HTTP/1.1 %d %s\r\nContent-Type: application/json\r\nContent-Length: %d\r\n"
                       "Connection: close\r\n\r\n" % (resp.status, resp.reason, len(body))).encode()
                self.wfile.write(hdr + body)
                self.wfile.flush()
                return
            self.wfile.write(b"HTTP/1.1 405 Method Not Allowed\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            self.wfile.flush()
        except Exception:
            return


class HttpProxyServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, host="127.0.0.1", port=0, username=None, password=None):
        super().__init__((host, int(port)), _HttpProxyHandler)
        self.username = username
        self.password = password
        self.hits = []
        self._thread = None

    @property
    def port(self):
        return self.server_address[1]

    def start(self):
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        try:
            self.shutdown()
            self.server_close()
        except Exception:
            pass


def _main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["socks5"])
    ap.add_argument("--port", type=int, required=True)
    args = ap.parse_args()
    srv = Socks5Server(port=args.port)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    _main()
