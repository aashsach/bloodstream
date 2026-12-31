"""Loopback PBX adapter. Supports one SIP/UDP PCMU dialog or a fixed RTP peer."""

import asyncio
import secrets
import socket
import struct
import time
from contextlib import closing

from .client import bridge, decode_mulaw, encode_mulaw, race

HOST = "127.0.0.1"


def udp(port):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    sock.bind((HOST, port))
    return sock


class RTP:
    """Static PT 0, 20 ms PCMU packets. One SSRC per direction."""

    def __init__(self, sock, peer_port):
        self.sock = sock
        self.peer = (HOST, peer_port)
        self.sequence = secrets.randbits(16)
        self.ssrc = secrets.randbits(32)
        self.timestamp = secrets.randbits(32)
        self.next_send = None
        self.source = None
        self.last = None

    def decode(self, data):
        if len(data) < 12:
            return None
        flags, pt, seq, _, source = struct.unpack_from("!BBHII", data)
        if flags >> 6 != 2 or pt & 127 or self.source not in (None, source):
            return None
        offset = 12 + 4 * (flags & 15)
        if flags & 16:
            if len(data) < offset + 4:
                return None
            offset += 4 + 4 * struct.unpack_from("!H", data, offset + 2)[0]
        size = len(data) - (data[-1] if flags & 32 else 0)
        if size - offset != 160:
            return None
        if self.last is not None and not 0 < (seq - self.last) % 65536 < 32768:
            return None
        self.source, self.last = source, seq
        return decode_mulaw(data[offset:size])

    async def input(self):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 0.06
        last_audio = loop.time()
        while True:
            try:
                async with asyncio.timeout_at(deadline):
                    packet, peer = await loop.sock_recvfrom(self.sock, 2048)
            except TimeoutError:
                if loop.time() - last_audio > 60:
                    return
                # DTX and lost packets must not prevent the VAD endpoint.
                if self.source is not None:
                    yield bytes(640)
                deadline = loop.time() + 0.02
                continue
            if peer == self.peer and (pcm := self.decode(packet)) is not None:
                last_audio = loop.time()
                deadline = last_audio + 0.06
                yield pcm

    async def play(self, pcm):
        now = time.monotonic()
        marker = self.next_send is None or now - self.next_send > 0.05
        if marker and self.next_send is not None:
            self.timestamp = (
                self.timestamp + round(max(0, now - self.next_send) * 8000)
            ) % 2**32
        header = struct.pack(
            "!BBHII",
            128,
            128 if marker else 0,
            self.sequence,
            self.timestamp,
            self.ssrc,
        )
        payload = encode_mulaw(pcm).ljust(160, b"\xff")
        await asyncio.get_running_loop().sock_sendto(
            self.sock, header + payload, self.peer
        )
        self.sequence = (self.sequence + 1) % 65536
        self.timestamp = (self.timestamp + 160) % 2**32
        self.next_send = now + 0.02

    async def clear(self):
        # No local output queue. The RTP receiver owns its own playout buffer.
        pass

    async def relay(self, url):
        await bridge(url, self.input(), self.play, self.clear)


def parse_request(data):
    head, sdp = data.decode("utf-8").split("\r\n\r\n", 1)
    first, *lines = head.split("\r\n")
    method, uri, version = first.split()
    if not uri.startswith("sip:") or version != "SIP/2.0":
        raise ValueError("Expected a SIP request")
    headers = {}
    for line in lines:
        key, value = line.split(":", 1)
        headers.setdefault(key.lower(), []).append(value.strip())
    if any(len(headers.get(key, [])) != 1 for key in ("from", "to", "call-id", "cseq")):
        raise ValueError("Missing or ambiguous dialog headers")
    if not headers.get("via"):
        raise ValueError("Missing Via")
    values = {key: values[0] for key, values in headers.items()}
    values["via"] = "\r\nVia: ".join(headers["via"])
    serial, command = values["cseq"].split()
    if (
        not serial.isdecimal()
        or command != method
        or int(values.get("content-length", 0)) != len(sdp.encode())
    ):
        raise ValueError("Invalid sequence or body size")
    return method, values, sdp


def media_port(sdp):
    """Only accept one trusted loopback RTP/AVP audio stream with PCMU/8000."""
    lines = sdp.splitlines()
    addresses = [line for line in lines if line.startswith("c=")]
    if not addresses or any(line != "c=IN IP4 127.0.0.1" for line in addresses):
        raise ValueError("Expected loopback media")
    (media,) = [line for line in lines if line.startswith("m=")]
    kind, port, proto, *formats = media.split()
    if (
        kind != "m=audio"
        or not 1024 <= int(port) <= 65535
        or proto != "RTP/AVP"
        or "0" not in formats
        or any(line in ("a=inactive", "a=sendonly", "a=recvonly") for line in lines)
    ):
        raise ValueError("Bidirectional PCMU required")
    for line in lines:
        if line.startswith("a=ptime:") and line != "a=ptime:20":
            raise ValueError("Expected 20 ms packets")
        if line.startswith("a=rtpmap:0 ") and line.lower() not in (
            "a=rtpmap:0 pcmu/8000",
            "a=rtpmap:0 pcmu/8000/1",
        ):
            raise ValueError("Payload type 0 must be PCMU")
    return int(port)


class Dialog:
    def __init__(self, sock, pbx_port, rtp_port):
        self.sock = sock
        self.pbx = (HOST, pbx_port)
        self.port = sock.getsockname()[1]
        self.tag = secrets.token_hex(8)
        self.offer = None
        session = secrets.randbits(31)
        self.sdp = (
            f"v=0\r\no=- {session} 1 IN IP4 {HOST}\r\ns=Bloodstream\r\n"
            f"c=IN IP4 {HOST}\r\nt=0 0\r\nm=audio {rtp_port} RTP/AVP 0\r\n"
            "a=rtpmap:0 PCMU/8000\r\na=ptime:20\r\na=sendrecv\r\n"
        )

    async def respond(self, h, status, sdp=False):
        to = h["to"]
        if ";tag=" not in to:
            to += f";tag={self.tag}"
        body = self.sdp if sdp else ""
        packet = (
            f"SIP/2.0 {status}\r\nVia: {h['via']}\r\nFrom: {h['from']}\r\n"
            f"To: {to}\r\nCall-ID: {h['call-id']}\r\nCSeq: {h['cseq']}\r\n"
            f"Contact: <sip:bloodstream@{HOST}:{self.port}>\r\n"
            "Allow: OPTIONS, INVITE, ACK, BYE\r\n"
        )
        if body:
            packet += "Content-Type: application/sdp\r\n"
        packet += f"Content-Length: {len(body)}\r\n\r\n{body}"
        await asyncio.get_running_loop().sock_sendto(
            self.sock, packet.encode(), self.pbx
        )

    async def receive(self):
        while True:
            data, peer = await asyncio.get_running_loop().sock_recvfrom(self.sock, 8192)
            if peer != self.pbx:
                continue
            try:
                method, h, body = parse_request(data)
            except ValueError:
                continue
            if method == "OPTIONS":
                await self.respond(h, "200 OK")
            elif not self.offer and method == "INVITE":
                try:
                    if h.get("content-type", "").lower() != "application/sdp":
                        raise ValueError()
                    port = media_port(body)
                except ValueError:
                    await self.respond(h, "488 Not Acceptable Here")
                    continue
                self.offer = h
                await self.respond(h, "200 OK", True)
                return port
            elif method == "INVITE":
                if all(
                    self.offer[key] == h[key] for key in ("call-id", "from", "cseq")
                ):
                    await self.respond(h, "200 OK", True)
                else:
                    await self.respond(h, "486 Busy Here")
            elif (
                self.offer
                and h["call-id"] == self.offer["call-id"]
                and h["from"] == self.offer["from"]
                and f";tag={self.tag}" in h["to"]
            ):
                if method == "BYE":
                    await self.respond(h, "200 OK")
                    return "BYE"
                if method == "ACK":
                    if h["cseq"].split()[0] == self.offer["cseq"].split()[0]:
                        return "ACK"
                else:
                    await self.respond(h, "405 Method Not Allowed")
            elif method != "ACK":
                await self.respond(h, "481 Call Does Not Exist")

    async def hangup(self):
        while await self.receive() != "BYE":
            pass

    async def answer(self, rtp_sock, url):
        peer_port = await self.receive()
        delay = 0.5
        async with asyncio.timeout(32):
            while True:
                try:
                    reply = await asyncio.wait_for(self.receive(), delay)
                    if reply == "BYE":
                        return
                    break
                except TimeoutError:
                    delay = min(delay * 2, 4)
                    await self.respond(self.offer, "200 OK", True)
        await race(RTP(rtp_sock, peer_port).relay(url), self.hangup())


async def run(args):
    if args.mode == "rtp":
        with closing(udp(args.port)) as sock:
            await RTP(sock, args.peer_port).relay(args.backend)
    else:
        with closing(udp(args.port)) as sock, closing(udp(args.rtp_port)) as media:
            await Dialog(sock, args.pbx_port, args.rtp_port).answer(media, args.backend)
