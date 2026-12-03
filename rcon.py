#!/usr/bin/env python3
"""Cliente RCON minimo (protocolo Source/Quake3).

Uso:
    python rcon.py "list"
    python rcon.py "polycore lag" "data get entity jogador Pos"

Senha/host/porta vem de config.py (NEXA_RCON_HOST, NEXA_RCON_PORT,
NEXA_RCON_PASS ou rcon.env). Nunca passe senha na linha de comando em
producao: ela fica no historico do shell.
"""
import socket
import struct
import sys

import config


def read_packet(sock):
    raw = b""
    while len(raw) < 4:
        chunk = sock.recv(4 - len(raw))
        if not chunk:
            return None, None, None
        raw += chunk
    (length,) = struct.unpack("<i", raw)
    body = b""
    while len(body) < length:
        chunk = sock.recv(length - len(body))
        if not chunk:
            break
        body += chunk
    rid, rtype = struct.unpack("<ii", body[:8])
    payload = body[8:-2].decode("utf-8", "replace")
    return rid, rtype, payload


def send(sock, rid, rtype, payload):
    data = payload.encode("utf-8")
    body = struct.pack("<ii", rid, rtype) + data + b"\x00\x00"
    sock.sendall(struct.pack("<i", len(body)) + body)


def main():
    if len(sys.argv) < 2:
        print('uso: python rcon.py "comando" ["comando2" ...]')
        return 1
    if not config.RCON_PASS:
        print("RCON_PASS nao configurado (NEXA_RCON_PASS ou rcon.env)")
        return 1
    commands = sys.argv[1:]
    s = socket.create_connection((config.RCON_HOST, config.RCON_PORT), timeout=15)
    send(s, 1, 3, config.RCON_PASS)
    rid, rtype, _ = read_packet(s)
    if rid == -1:
        print("AUTH_FAIL")
        return 1
    out = []
    for i, cmd in enumerate(commands, start=2):
        send(s, i, 2, cmd)
        parts = []
        s.settimeout(8)
        try:
            while True:
                rid, rtype, payload = read_packet(s)
                if payload is None:
                    break
                parts.append(payload)
        except socket.timeout:
            pass
        out.append(f"$ {cmd}\n" + "".join(parts))
    print("\n".join(out))
    s.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
