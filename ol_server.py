#!/usr/bin/env python3
# 哩哩机 联机服务（MQTT over WebSocket，只用标准库）。端口 8083，路径 /mqtt
# 对方掉线/切后台时消息存在服务器，上线补发。数据在 ~/liliji-ol
import asyncio, base64, hashlib, json, os, struct, time

PORT = int(os.environ.get('OL_PORT', '8083'))
ROOT = os.path.expanduser(os.environ.get('OL_DIR', '~/liliji-ol'))
os.makedirs(ROOT, exist_ok=True)
SF = os.path.join(ROOT, 'sessions.json')
QMAX = 500                 # 每个会话最多存 500 条
KEEP = 7 * 86400           # 离线会话保留 7 天
GUID = '258EAFA5-E914-47DA-95CA-C5AB0DC85B11'

S = {}   # cid -> {'subs':{topic:qos}, 'q':[[topic,payload_b64]], 'seen':ts, 'clean':bool}
LIVE = {}  # cid -> Conn
try:
    with open(SF, encoding='utf-8') as f:
        S = json.load(f)
except Exception:
    S = {}
_dirty = [False]

def mark():
    _dirty[0] = True

async def saver():
    while True:
        await asyncio.sleep(3)
        if not _dirty[0]:
            continue
        _dirty[0] = False
        now = time.time()
        for k in [k for k, v in S.items() if k not in LIVE and now - v.get('seen', 0) > KEEP]:
            S.pop(k, None)
        keep = {k: v for k, v in S.items() if not v.get('clean')}
        tmp = SF + '.tmp'
        try:
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(keep, f)
            os.replace(tmp, SF)
        except Exception:
            pass

def vlen(n):
    o = bytearray()
    while True:
        b = n % 128; n //= 128
        if n: b |= 128
        o.append(b)
        if not n: return bytes(o)

def pkt(h, body):
    return bytes([h]) + vlen(len(body)) + body

def s16(b, i):
    l = (b[i] << 8) | b[i + 1]
    return b[i + 2:i + 2 + l].decode('utf-8', 'replace'), i + 2 + l

class Conn:
    def __init__(self, r, w):
        self.r = r; self.w = w; self.cid = None; self.pid = 0; self.closed = False

    async def ws_send(self, data):
        if self.closed: return
        n = len(data)
        if n < 126: hd = bytes([0x82, n])
        elif n < 65536: hd = bytes([0x82, 126]) + struct.pack('>H', n)
        else: hd = bytes([0x82, 127]) + struct.pack('>Q', n)
        try:
            self.w.write(hd + data); await self.w.drain()
        except Exception:
            self.closed = True

    async def ws_recv(self):
        h = await self.r.readexactly(2)
        op = h[0] & 15; ln = h[1] & 127; masked = h[1] & 128
        if ln == 126: ln = struct.unpack('>H', await self.r.readexactly(2))[0]
        elif ln == 127: ln = struct.unpack('>Q', await self.r.readexactly(8))[0]
        if ln > 8 * 1024 * 1024: raise ValueError('too big')
        mk = await self.r.readexactly(4) if masked else b'\0\0\0\0'
        d = bytearray(await self.r.readexactly(ln))
        if masked:
            for i in range(ln): d[i] ^= mk[i & 3]
        return op, bytes(d)

    async def deliver(self, topic, payload, qos):
        tb = topic.encode('utf-8'); body = bytes([len(tb) >> 8, len(tb) & 255]) + tb; h = 0x30
        if qos:
            self.pid = self.pid % 65000 + 1; body += bytes([self.pid >> 8, self.pid & 255]); h = 0x32
        await self.ws_send(pkt(h, body + payload))

async def route(topic, payload, qos):
    for cid, s in list(S.items()):
        sq = s['subs'].get(topic)
        if sq is None: continue
        q = min(qos, sq); c = LIVE.get(cid)
        if c and not c.closed:
            await c.deliver(topic, payload, q)
        elif q >= 1 and not s.get('clean'):
            s['q'].append([topic, base64.b64encode(payload).decode()])
            if len(s['q']) > QMAX: del s['q'][:len(s['q']) - QMAX]
            mark()

async def handle_mqtt(c, p, i):
    t = p[0] >> 4; b = p[i:]
    if t == 1:  # CONNECT
        _, j = s16(b, 0); flags = b[j + 1]; j += 4; cid, j = s16(b, j)
        clean = bool(flags & 2)
        if not cid: cid = 'anon' + os.urandom(4).hex()
        old = LIVE.get(cid)
        if old and old is not c:
            old.closed = True
            try: old.w.close()
            except Exception: pass
        present = (cid in S) and not clean
        if clean or cid not in S:
            S[cid] = {'subs': {}, 'q': [], 'seen': time.time(), 'clean': clean}
        S[cid]['clean'] = clean; S[cid]['seen'] = time.time()
        c.cid = cid; LIVE[cid] = c; mark()
        await c.ws_send(pkt(0x20, bytes([1 if present else 0, 0])))
        q = S[cid]['q']; S[cid]['q'] = []
        for tp, pl in q:
            await c.deliver(tp, base64.b64decode(pl), 1)
        if q: mark()
    elif c.cid is None:
        raise ValueError('no connect')
    elif t == 8:  # SUBSCRIBE
        pid = b[:2]; j = 2; rc = []
        while j < len(b):
            tp, j = s16(b, j); q = b[j] & 3; j += 1
            q = min(q, 1); S[c.cid]['subs'][tp] = q; rc.append(q)
        mark(); await c.ws_send(pkt(0x90, pid + bytes(rc)))
    elif t == 10:  # UNSUBSCRIBE
        pid = b[:2]; j = 2
        while j < len(b):
            tp, j = s16(b, j); S[c.cid]['subs'].pop(tp, None)
        mark(); await c.ws_send(pkt(0xB0, pid))
    elif t == 3:  # PUBLISH
        qos = (p[0] >> 1) & 3; tp, j = s16(b, 0)
        if qos:
            pid = b[j:j + 2]; j += 2; await c.ws_send(pkt(0x40, pid))
        await route(tp, b[j:], min(qos, 1))
    elif t == 12:
        await c.ws_send(bytes([0xD0, 0]))
    elif t == 14:
        raise EOFError()

async def client(r, w):
    c = Conn(r, w)
    try:
        head = await asyncio.wait_for(r.readuntil(b'\r\n\r\n'), 15)
        lines = head.decode('latin-1').split('\r\n'); hd = {}
        for ln in lines[1:]:
            if ':' in ln:
                k, v = ln.split(':', 1); hd[k.strip().lower()] = v.strip()
        key = hd.get('sec-websocket-key')
        if not key:
            w.write(b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 2\r\nAccess-Control-Allow-Origin: *\r\n\r\nok'); await w.drain(); w.close(); return
        acc = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        proto = 'Sec-WebSocket-Protocol: mqtt\r\n' if 'mqtt' in hd.get('sec-websocket-protocol', '') else ''
        w.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ' + acc + '\r\n' + proto + '\r\n').encode()); await w.drain()
        buf = b''; frag = b''
        while not c.closed:
            op, d = await asyncio.wait_for(c.ws_recv(), 200)
            if op == 8: break
            if op == 9:
                continue
            if op in (0, 1, 2):
                buf += d
            while len(buf) >= 2:
                mul = 1; ln = 0; i = 1; ok = False
                while i < len(buf) and i < 5:
                    x = buf[i]; i += 1; ln += (x & 127) * mul; mul *= 128
                    if not x & 128: ok = True; break
                if not ok or len(buf) < i + ln: break
                p = buf[:i + ln]; buf = buf[i + ln:]
                await handle_mqtt(c, p, i)
    except Exception:
        pass
    finally:
        c.closed = True
        if c.cid and LIVE.get(c.cid) is c:
            LIVE.pop(c.cid, None)
            s = S.get(c.cid)
            if s:
                s['seen'] = time.time()
                if s.get('clean'): S.pop(c.cid, None)
            mark()
        try: w.close()
        except Exception: pass

async def main():
    srv = await asyncio.start_server(client, '0.0.0.0', PORT)
    asyncio.create_task(saver())
    print('ol server on', PORT, ROOT, flush=True)
    async with srv:
        await srv.serve_forever()

if __name__ == '__main__':
    asyncio.run(main())
