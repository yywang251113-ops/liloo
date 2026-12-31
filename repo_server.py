#!/usr/bin/env python3
# 哩哩机 仓库接口（独立小服务，不碰原来 8080 的程序）。只用标准库。
# 运行：python3 repo_server.py   端口 8090，数据在 ~/liliji-repo
import json, os, time, uuid, threading, re, hashlib, secrets, random, smtplib, ssl, base64
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formataddr
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

PORT = int(os.environ.get('REPO_PORT', '8090'))
ROOT = os.path.expanduser(os.environ.get('REPO_DIR', '~/liliji-repo'))
MAXB = 2 * 1024 * 1024 * 1024
KINDS = {'char', 'wb', 'thought', 'list', 'bubble', 'frame', 'desk', 'stk', 'font', 'css', 'app', 'file'}
os.makedirs(os.path.join(ROOT, 'data'), exist_ok=True)
IDX = os.path.join(ROOT, 'index.json')
LOCK = threading.Lock()

def load():
    try:
        with open(IDX, encoding='utf-8') as f: return json.load(f)
    except Exception: return {'works': {}}

DB = load()

def save():
    tmp = IDX + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(DB, f, ensure_ascii=False)
    os.replace(tmp, IDX)

# ---------- 12-22 QQ 号账号：验证码发到 QQ号@qq.com，之后用 QQ号 + 自设密码登录 ----------
ACC = os.path.join(ROOT, 'accounts.json')
MAILCFG = os.path.join(ROOT, 'mail.json')   # {"host":"smtp.qq.com","port":465,"user":"发信邮箱","pass":"授权码","name":"Liloo"}
QQRE = re.compile(r'^[1-9][0-9]{4,11}$')
def aload():
    try:
        with open(ACC, encoding='utf-8') as f: a = json.load(f)
    except Exception: a = {}
    a.setdefault('users', {}); a.setdefault('tok', {}); return a
AC = aload(); CODES = {}; IPLOG = {}
def asave():
    tmp = ACC + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(AC, f, ensure_ascii=False)
    os.replace(tmp, ACC)
def phash(pwd, salt): return hashlib.pbkdf2_hmac('sha256', pwd.encode('utf-8'), bytes.fromhex(salt), 120000).hex()
def newtok(qq):
    t = secrets.token_hex(24); AC['tok'][t] = {'qq': qq, 'ts': int(time.time())}; return t
def tokqq(t):
    x = AC['tok'].get(str(t or ''))
    return x['qq'] if x and x['qq'] in AC['users'] and not (x['qq'] in AC.get('ban', {}).get('qq', {})) else ''
def acc_out(qq, tok=None):
    u = AC['users'][qq]; o = {'qq': qq, 'nick': u.get('nick') or qq, 'uid': 'qq' + qq}
    if tok: o['tok'] = tok
    return o
def mergeuid(old, new):
    if not old or old.startswith('qq') or old == new: return
    for w in DB['works'].values():
        if w['uid'] == old: w['uid'] = new
        w['likes'] = list(dict.fromkeys([new if x == old else x for x in w['likes']]))
        for c in w['cm']:
            if c['uid'] == old: c['uid'] = new
            c['likes'] = list(dict.fromkeys([new if x == old else x for x in c['likes']]))
    save()
def sendmail(qq, code):
    with open(MAILCFG, encoding='utf-8') as f: m = json.load(f)
    msg = MIMEText('你的 Liloo 验证码是 ' + code + '，10 分钟内有效。不是你本人操作请忽略。', 'plain', 'utf-8')
    msg['Subject'] = Header('Liloo 验证码 ' + code, 'utf-8')
    msg['From'] = formataddr((str(Header(m.get('name', 'Liloo'), 'utf-8')), m['user'])); msg['To'] = qq + '@qq.com'
    with smtplib.SMTP_SSL(m.get('host', 'smtp.qq.com'), int(m.get('port', 465)), context=ssl.create_default_context(), timeout=20) as s:
        s.login(m['user'], m['pass']); s.sendmail(m['user'], [qq + '@qq.com'], msg.as_string())
# ---------- 12-23 角色写信：只发到登录账号自己的 QQ 邮箱，每个账号每天最多 MAILMAX 封 ----------
from email.mime.multipart import MIMEMultipart
import html as _html
MAILMAX = 10; MAILLOG = {}
def letterhtml(name, subject, body):
    e = _html.escape
    paras = ''.join('<p style="margin:0 0 14px;line-height:1.9">' + e(x) + '</p>' for x in body.split('\n') if x.strip())
    return ('<div style="background:#ececec;padding:28px 12px;font-family:-apple-system,PingFang SC,Microsoft YaHei,sans-serif">'
            '<div style="max-width:520px;margin:0 auto;background:#fff;border-radius:22px;padding:30px 26px;color:#1c1c1e">'
            '<div style="display:flex;align-items:center;gap:12px;margin-bottom:22px">'
            '<div style="width:44px;height:44px;border-radius:50%;background:#1c1c1e;color:#fff;font-weight:700;font-size:18px;text-align:center;line-height:44px">' + e(name[:1]) + '</div>'
            '<div><div style="font-weight:700;font-size:16px">' + e(name) + '</div><div style="font-size:13px">' + e(subject) + '</div></div></div>'
            + paras +
            '<p style="margin:22px 0 0;text-align:right;font-weight:700">' + e(name) + '</p></div>'
            '<div style="text-align:center;font-size:12px;color:#888;margin-top:14px">来自 Liloo 小手机</div></div>')
def sendletter(qq, name, subject, body):
    with open(MAILCFG, encoding='utf-8') as f: m = json.load(f)
    msg = MIMEMultipart('alternative')
    msg['Subject'] = Header(subject, 'utf-8')
    msg['From'] = formataddr((str(Header(name + '（Liloo）', 'utf-8')), m['user'])); msg['To'] = qq + '@qq.com'
    msg.attach(MIMEText(body + '\n\n—— ' + name, 'plain', 'utf-8')); msg.attach(MIMEText(letterhtml(name, subject, body), 'html', 'utf-8'))
    with smtplib.SMTP_SSL(m.get('host', 'smtp.qq.com'), int(m.get('port', 465)), context=ssl.create_default_context(), timeout=20) as s:
        s.login(m['user'], m['pass']); s.sendmail(m['user'], [qq + '@qq.com'], msg.as_string())
def mailsend(j):
    with LOCK: qq = tokqq(j.get('tok'))
    if not qq: return 401, {'ok': False, 'err': '请重新登录'}
    name = str(j.get('name', '')).strip()[:20]; subject = str(j.get('subject', '')).strip()[:60]; body = str(j.get('body', '')).strip()[:5000]
    if not name or not body: return 400, {'ok': False, 'err': '信是空的'}
    day = time.strftime('%Y-%m-%d'); k = qq + '|' + day
    with LOCK:
        for x in [x for x in MAILLOG if not x.endswith(day)]: MAILLOG.pop(x, None)
        if MAILLOG.get(k, 0) >= MAILMAX: return 429, {'ok': False, 'err': '今天的信寄太多了，明天再写'}
        MAILLOG[k] = MAILLOG.get(k, 0) + 1
    try: sendletter(qq, name, subject or (name + '给你写了一封信'), body)
    except FileNotFoundError:
        with LOCK: MAILLOG[k] -= 1
        return 500, {'ok': False, 'err': '服务器还没配发信邮箱'}
    except Exception:
        with LOCK: MAILLOG[k] -= 1
        return 500, {'ok': False, 'err': '信没寄出去'}
    return 200, {'ok': True, 'left': MAILMAX - MAILLOG.get(k, 0)}
# ---------- 12-27 使用时间：每个账号上报自己每天各应用用了多久；只有管理员能看所有人 ----------
ADMF = os.path.join(ROOT, 'admin.json')
# 1230k usage.json 放到仓库外面（~/liliji-data），GitHub 拉取/覆盖仓库时不会被换成旧文件；第一次启动把旧的搬过去
USGDIR = os.path.expanduser(os.environ.get('USAGE_DIR', '~/liliji-data')); os.makedirs(USGDIR, exist_ok=True)
USGF = os.path.join(USGDIR, 'usage.json')
_old = os.path.join(ROOT, 'usage.json')
if not os.path.exists(USGF) and os.path.exists(_old):
    try:
        import shutil; shutil.copy2(_old, USGF)
    except Exception: pass
try:
    with open(USGF, encoding='utf-8') as f: USG = json.load(f)
except Exception: USG = {}
USGSAVE = [0]
def admins():
    try:
        with open(ADMF, encoding='utf-8') as f: a = json.load(f)
        return set(str(x) for x in (a if isinstance(a, list) else a.get('qq', [])))
    except Exception: return {'2723746780'}
def usave(force=False):
    if not force and time.time() - USGSAVE[0] < 10: return
    USGSAVE[0] = time.time(); tmp = USGF + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(USG, f, ensure_ascii=False)
    os.replace(tmp, USGF)
DAYRE = re.compile(r'^\d{4}-\d{1,2}-\d{1,2}$')
HEXRE = re.compile(r'^[0-9a-f]{8,32}$')
def bans():
    b = AC.setdefault('ban', {}); b.setdefault('qq', {}); b.setdefault('act', {}); return b
def isbanned(qq='', act=''):
    b = bans(); return (qq and qq in b['qq']) or (act and act in b['act'])
def usage_put(qq, j):
    # 1230s 按设备分开存（同一个 QQ 多台设备相加）；每台设备每天每个 App 只增不减；一天封顶到北京时间零点至今 + 10 分钟
    import calendar
    days = j.get('days') if isinstance(j.get('days'), dict) else {}
    u = USG.setdefault(qq, {'days': {}, 'seen': 0})
    dev = re.sub(r'[^A-Z0-9\-]', '', str(j.get('dev', '')).upper())[:20] or '_'
    devs = u.get('devs')
    if not isinstance(devs, dict):
        devs = u['devs'] = {}
        if u.get('days'): devs[(re.sub(r'[^A-Z0-9\-]', '', str(u.get('dev', '')).upper())[:20] or '_')] = u['days']
    mine = devs.setdefault(dev, {})
    for d, apps in list(days.items())[:14]:
        if not DAYRE.match(str(d)) or not isinstance(apps, dict): continue
        cur = mine.setdefault(d, {})
        lim = 86400
        try:
            y, mo, da = [int(x) for x in str(d).split('-')]
            t0 = calendar.timegm((y, mo, da, 0, 0, 0)) - 8 * 3600
            lim = max(0, min(86400, int(time.time() - t0) + 600))
        except Exception: pass
        for a, v in list(apps.items())[:80]:
            try: v = int(v)
            except Exception: continue
            a = str(a)[:20]
            if 0 <= v <= 86400 and v > cur.get(a, 0):
                v = min(v, max(cur.get(a, 0), lim - sum(x for k2, x in cur.items() if k2 != a)))
                if v > cur.get(a, 0): cur[a] = v
    key = lambda x: [int(y) for y in x.split('-')]
    for dv in list(devs.keys()):
        ks = sorted(devs[dv].keys(), key=key)
        for k in ks[:-30]: devs[dv].pop(k, None)
        if not devs[dv]: devs.pop(dv, None)
    tot = {}
    for dv, dd in devs.items():
        for d, apps in dd.items():
            t = tot.setdefault(d, {})
            for a, v in apps.items(): t[a] = t.get(a, 0) + v
    u['days'] = tot
    act = str(j.get('act', '')).lower()[:32]; dv0 = str(j.get('dev', ''))[:20]
    if HEXRE.match(act): u['act'] = act
    if dv0: u['dev'] = dv0
    u['seen'] = int(time.time()); usave()
    return devs.get(dev, {})
def usage_all():
    out = []
    for qq, u in AC['users'].items():
        g = USG.get(qq, {'days': {}, 'seen': 0})
        out.append({'qq': qq, 'nick': u.get('nick') or qq, 'seen': g.get('seen', 0), 'days': g.get('days', {}), 'dev': g.get('dev', ''), 'banned': bool(isbanned(qq, g.get('act', ''))), 'admin': qq in admins(), 'bound': bool(g.get('act') and g.get('act') in ACTS['bind']), 'claimed': bool(g.get('dev') and str(g.get('dev')).upper() in ACTS.get('claim', {}).get('dev', {})), 'leak': sum(len(v) for k, v in ACTS.get('leak', {}).items() if g.get('dev') and k.split('.')[0] == str(g.get('dev')).upper()), 'ips': [x[0] for x in ACTS.get('ip', {}).get(g.get('act', ''), [])][-3:]})
    out.sort(key=lambda x: x['seen'], reverse=True)
    return out

# ---------- 1230l 一机一码：服务器验码 + 绑定第一台手机 + 发 3 天有效的签名凭证 ----------
# 纯 Python P-256 ECDSA（不依赖第三方库）
P=0xffffffff00000001000000000000000000000000ffffffffffffffffffffffff
A=P-3
B=0x5ac635d8aa3a93e7b3ebbd55769886bc651d06b0cc53b0f63bce3c3e27d2604b
N=0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551
G=(0x6b17d1f2e12c4247f8bce6e563a440f277037d812deb33a0f4a13945d898c296,0x4fe342e2fe1a7f9b8ee7eb4a7c0f9e162bce33576b315ececbb6406837bf51f5)
def ec_inv(a,m): return pow(a,m-2,m)
def ec_add(p,q):
    if p is None: return q
    if q is None: return p
    if p[0]==q[0] and (p[1]+q[1])%P==0: return None
    if p==q: l=(3*p[0]*p[0]+A)*ec_inv(2*p[1],P)%P
    else: l=(q[1]-p[1])*ec_inv(q[0]-p[0],P)%P
    x=(l*l-p[0]-q[0])%P; return (x,(l*(p[0]-x)-p[1])%P)
def ec_mul(k,p):
    r=None
    while k:
        if k&1: r=ec_add(r,p)
        p=ec_add(p,p); k>>=1
    return r
def ec_keygen():
    d=secrets.randbelow(N-1)+1; Q=ec_mul(d,G); return d,Q
def ec_sign(d,msg):
    z=int.from_bytes(hashlib.sha256(msg.encode('utf-8')).digest(),'big')
    while True:
        k=secrets.randbelow(N-1)+1; R=ec_mul(k,G); r=R[0]%N
        if not r: continue
        s=ec_inv(k,N)*(z+r*d)%N
        if s: return '%064x%064x'%(r,s)
def ec_verify(Q,msg,sig):
    r=int(sig[:64],16); s=int(sig[64:],16)
    if not(0<r<N and 0<s<N): return False
    z=int.from_bytes(hashlib.sha256(msg.encode('utf-8')).digest(),'big')
    w=ec_inv(s,N); X=ec_add(ec_mul(z*w%N,G),ec_mul(r*w%N,Q))
    return X is not None and X[0]%N==r

ACTF = os.path.join(USGDIR, 'acts.json'); KEYF = os.path.join(USGDIR, 'act_key.txt')
try:
    with open(ACTF, encoding='utf-8') as f: ACTS = json.load(f)
except Exception: ACTS = {}
ACTS.setdefault('bind', {}); ACTS.setdefault('issued', {})
def actsave():
    tmp = ACTF + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: json.dump(ACTS, f, ensure_ascii=False)
    os.replace(tmp, ACTF)
def actkey():
    try:
        with open(KEYF, encoding='utf-8') as f: d = int(f.read().strip(), 16)
        return d if 0 < d < N else 0
    except Exception: return 0
TICKET_DAYS = 3
# 这个日期以后，旧版离线激活码（作者以前发的）如果还没在服务器登记过，一律不认；之前用过的老用户不受影响
STRICT_AT = time.mktime((2027, 1, 7, 0, 0, 0, 0, 0, -1))
AL = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ'; ADAYS = [0, 1, 3, 7, 15, 30, 90, 180, 365]
def _sk():
    x = '71fb0452f907fd7ce15510abd4863898117278c299b64443da62b2455990a142'; m = '85d4ee249fd423de612eb80b952773545e6df097b6a53cd0e1fb63dadf56e4d5'
    return bytes(int(x[i:i+2], 16) ^ int(m[i:i+2], 16) for i in range(0, 64, 2))
OLDSK = _sk()
def anorm(c): return re.sub(r'[\s\-_]', '', str(c or '').upper())
def ahash(c): return hashlib.sha256(('LLJREV|' + anorm(c)).encode('utf-8')).digest()[:8].hex()
def ab32(b, n):
    o = ''; bits = 0; v = 0
    for x in b:
        v = (v << 8) | x; bits += 8
        while bits >= 5 and len(o) < n:
            o += AL[(v >> (bits - 5)) & 31]; bits -= 5
        if len(o) >= n: break
    return o
def oldcheck(dev, c):
    import hmac as _h
    c = anorm(c)
    if len(c) != 16 or any(ch not in AL for ch in c): return None
    idx = AL.index(c[0])
    if idx >= len(ADAYS): return None
    mac = ab32(_h.new(OLDSK, ('LLJ1|' + re.sub(r'\s', '', str(dev).upper()) + '|' + c[:2]).encode('utf-8'), hashlib.sha256).digest(), 14)
    return ADAYS[idx] if c[2:] == mac else None
DEVRE = re.compile(r'^LL-[2-9A-Z]{10}$')
# 2026-12-30 用户要求：以前的旧激活码全部作废，只认服务器发的（领取或管理员生成）
OLD_CODES_OK = False
OLDMSG = '以前的激活码已经作废了，请在激活页点「没有激活码？领取一个」'
def act_verify(j):
    code = anorm(j.get('code')); dev = str(j.get('dev', '')).strip().upper(); hw = re.sub(r'[^0-9a-f]', '', str(j.get('hw', '')).lower())[:32]
    if len(code) != 16 or not DEVRE.match(dev): return 400, {'ok': False, 'err': '激活码或设备码不对'}
    h = ahash(code); now = time.time()
    if isbanned('', h): return 200, {'ok': False, 'err': '这个激活码已被停用', 'ban': True}
    b = ACTS['bind'].get(h)
    if not OLD_CODES_OK and h not in ACTS['issued']: return 200, {'ok': False, 'err': OLDMSG, 'old': True}
    if b:
        if b['dev'] != dev or (b.get('hw') and b['hw'] != hw):
            return 200, {'ok': False, 'err': '这个激活码已经在别的手机上用过了，一个码只能用在一台手机上', 'other': True}
        if hw and not b.get('hw'): b['hw'] = hw; actsave()
    else:
        iss = ACTS['issued'].get(h); days = None; at = now
        if iss:
            if iss.get('dev') and iss['dev'] != dev: return 200, {'ok': False, 'err': '这个激活码是给别的设备码发的'}
            days = int(iss.get('days', 0))
        else:
            days = oldcheck(dev, code)
            if days is None: return 200, {'ok': False, 'err': '激活码和这台设备对不上'}
            used = [u for u in USG.values() if u.get('act') == h and u.get('dev') and u.get('dev') != dev]
            if used: return 200, {'ok': False, 'err': '这个激活码已经在别的手机上用过了，一个码只能用在一台手机上', 'other': True}
            seen = any(u.get('act') == h for u in USG.values())
            if now > STRICT_AT and not seen: return 200, {'ok': False, 'err': '这个激活码没有在服务器登记，请找作者要新的'}
            try:
                ca = float(j.get('at', 0)) / 1000
                if 1764547200 < ca < now: at = ca
            except Exception: pass
        b = {'dev': dev, 'hw': hw, 'days': days, 'at': int(at), 'ts': int(now)}
        ACTS['bind'][h] = b; actsave()
    if b['days'] and now > b['at'] + b['days'] * 86400: return 200, {'ok': False, 'err': '激活码已到期，请换一个新的', 'exp': True}
    try:
        ipl = ACTS.setdefault('ip', {}).setdefault(h, []); ip = str(j.get('_ip', ''))
        if ip and (not ipl or ipl[-1][0] != ip): ipl.append([ip, int(now)]); del ipl[:-10]
        wm = str(j.get('wm', ''))[:40]
        if wm and wm.split('.')[0] != dev:
            lk = ACTS.setdefault('leak', {}).setdefault(wm, [])
            if not any(x[0] == dev for x in lk): lk.append([dev, ip, int(now)]); actsave()
    except Exception: pass
    d = actkey()
    if not d: return 200, {'ok': True, 'nokey': True, 'days': b['days'], 'at': b['at'] * 1000}
    pay = json.dumps({'c': h, 'd': dev, 'h': b.get('hw', ''), 'y': b['days'], 'a': b['at'] * 1000, 't': int(now * 1000), 'e': int((now + TICKET_DAYS * 86400) * 1000)}, separators=(',', ':'))
    return 200, {'ok': True, 'pay': pay, 'sig': ec_sign(d, pay), 'days': b['days'], 'at': b['at'] * 1000}
# ---------- 1230o 完整小手机只从这里发：验过码才给，每份藏设备码 ----------
PUBAPI = os.environ.get('PUBLIC_API', 'http://43.143.9.194:8090')
APPF = os.path.join(USGDIR, 'app.html'); _APPC = {'m': 0, 'html': '', 'ver': ''}
LOADER_B64 = 'PCFET0NUWVBFIGh0bWw+CjxodG1sIGxhbmc9InpoLUNOIj4KPGhlYWQ+CjxtZXRhIGNoYXJzZXQ9IlVURi04Ij4KPG1ldGEgbmFtZT0idmlld3BvcnQiIGNvbnRlbnQ9IndpZHRoPWRldmljZS13aWR0aCwgaW5pdGlhbC1zY2FsZT0xLCBtYXhpbXVtLXNjYWxlPTEsIHVzZXItc2NhbGFibGU9bm8sIHZpZXdwb3J0LWZpdD1jb3ZlciI+Cjx0aXRsZT5MaWxvbzwvdGl0bGU+CjxzdHlsZT5odG1sLGJvZHl7bWFyZ2luOjA7aGVpZ2h0OjEwMCU7YmFja2dyb3VuZDojZjJmMWY2fSN6TGR7cG9zaXRpb246Zml4ZWQ7aW5zZXQ6MDtkaXNwbGF5OmZsZXg7YWxpZ24taXRlbXM6Y2VudGVyO2p1c3RpZnktY29udGVudDpjZW50ZXI7ZmxleC1kaXJlY3Rpb246Y29sdW1uO2ZvbnQ6NjAwIDIwcHgvMSAtYXBwbGUtc3lzdGVtLCJQaW5nRmFuZyBTQyIsIk1pY3Jvc29mdCBZYUhlaSIsc2Fucy1zZXJpZjtsZXR0ZXItc3BhY2luZzo2cHg7Y29sb3I6I2I5YjZjMztiYWNrZ3JvdW5kOnJhZGlhbC1ncmFkaWVudChjaXJjbGUgYXQgNTAlIDQwJSwjZmZmIDAsI2YyZjFmNiA2MCUpfSN6TGQgc21hbGx7bWFyZ2luLXRvcDoxNHB4O2ZvbnQtc2l6ZToxMnB4O2xldHRlci1zcGFjaW5nOjFweDtmb250LXdlaWdodDo0MDA7Y29sb3I6I2IwYWJiOH08L3N0eWxlPgo8L2hlYWQ+Cjxib2R5Pgo8ZGl2IGlkPSJ6TGQiPkxpbG9vPHNtYWxsPjwvc21hbGw+PC9kaXY+CjxzY3JpcHQ+Ci8qIExpbG9vIOWQr+WKqOWZqO+8iDIwMjYtMTItMzDvvInvvJrlrozmlbTlsI/miYvmnLrkuI3mlL7lnKjlhazlvIDnmoTlnLDmlrnjgILlhYjlnKjov5nph4zmv4DmtLvjgIHogZTnvZHpqozor4HvvIzmnI3liqHlmajpqozov4fmiY3miorlsI/miYvmnLrlj5HkuIvmnaXvvIzlrZjlnKjmnKzmnLrvvIzkuIvmrKHnm7TmjqXmiZPlvIDjgIIgKi8KKGZ1bmN0aW9uKCl7CnZhciBBUEk9JyVBUEklJyxQVUI9J2Q4M2MwZWJiMDNjZjMzOTg1ODk0ZmQyNmVmNGIwYjM1MjY4MDQ2ZDcxMWQ4ZTRiMTAxMjE4M2NkZjZmNTY1YzNkMjRkZjQxNzU2NGNlYTFhMWJjNjVlZDlkY2U0MDFiZTE0Mzg4OTRmZGE0YzM1NjAxOWMxNWQ3ZmNhNmRlM2QzJyxUS0RBWVM9Myo4NjRlNTsKdmFyIExMQz0oZnVuY3Rpb24oKXsKICBmdW5jdGlvbiBzaGEyNTYoYnl0ZXMpewogICAgdmFyIEs9WzB4NDI4YTJmOTgsMHg3MTM3NDQ5MSwweGI1YzBmYmNmLDB4ZTliNWRiYTUsMHgzOTU2YzI1YiwweDU5ZjExMWYxLDB4OTIzZjgyYTQsMHhhYjFjNWVkNSwweGQ4MDdhYTk4LDB4MTI4MzViMDEsMHgyNDMxODViZSwweDU1MGM3ZGMzLDB4NzJiZTVkNzQsMHg4MGRlYjFmZSwweDliZGMwNmE3LDB4YzE5YmYxNzQsMHhlNDliNjljMSwweGVmYmU0Nzg2LDB4MGZjMTlkYzYsMHgyNDBjYTFjYywweDJkZTkyYzZmLDB4NGE3NDg0YWEsMHg1Y2IwYTlkYywweDc2Zjk4OGRhLDB4OTgzZTUxNTIsMHhhODMxYzY2ZCwweGIwMDMyN2M4LDB4YmY1OTdmYzcsMHhjNmUwMGJmMywweGQ1YTc5MTQ3LDB4MDZjYTYzNTEsMHgxNDI5Mjk2NywweDI3YjcwYTg1LDB4MmUxYjIxMzgsMHg0ZDJjNmRmYywweDUzMzgwZDEzLDB4NjUwYTczNTQsMHg3NjZhMGFiYiwweDgxYzJjOTJlLDB4OTI3MjJjODUsMHhhMmJmZThhMSwweGE4MWE2NjRiLDB4YzI0YjhiNzAsMHhjNzZjNTFhMywweGQxOTJlODE5LDB4ZDY5OTA2MjQsMHhmNDBlMzU4NSwweDEwNmFhMDcwLDB4MTlhNGMxMTYsMHgxZTM3NmMwOCwweDI3NDg3NzRjLDB4MzRiMGJjYjUsMHgzOTFjMGNiMywweDRlZDhhYTRhLDB4NWI5Y2NhNGYsMHg2ODJlNmZmMywweDc0OGY4MmVlLDB4NzhhNTYzNmYsMHg4NGM4NzgxNCwweDhjYzcwMjA4LDB4OTBiZWZmZmEsMHhhNDUwNmNlYiwweGJlZjlhM2Y3LDB4YzY3MTc4ZjJdOwogICAgdmFyIEg9WzB4NmEwOWU2NjcsMHhiYjY3YWU4NSwweDNjNmVmMzcyLDB4YTU0ZmY1M2EsMHg1MTBlNTI3ZiwweDliMDU2ODhjLDB4MWY4M2Q5YWIsMHg1YmUwY2QxOV07CiAgICB2YXIgbD1ieXRlcy5sZW5ndGgsbj0oKGwrOSs2Myk+PjYpPDw2LG09bmV3IFVpbnQ4QXJyYXkobik7bS5zZXQoYnl0ZXMpO21bbF09MHg4MDsKICAgIHZhciBibD1sKjg7bVtuLTRdPWJsPj4+MjQ7bVtuLTNdPShibD4+PjE2KSYyNTU7bVtuLTJdPShibD4+PjgpJjI1NTttW24tMV09YmwmMjU1O21bbi01XT1NYXRoLmZsb29yKGwvMHgyMDAwMDAwMCkmMjU1OwogICAgdmFyIHc9bmV3IEFycmF5KDY0KTsKICAgIGZvcih2YXIgbz0wO288bjtvKz02NCl7CiAgICAgIGZvcih2YXIgaT0wO2k8MTY7aSsrKXdbaV09KG1bbytpKjRdPDwyNCl8KG1bbytpKjQrMV08PDE2KXwobVtvK2kqNCsyXTw8OCl8bVtvK2kqNCszXTsKICAgICAgZm9yKGk9MTY7aTw2NDtpKyspe3ZhciBhPXdbaS0xNV0sYj13W2ktMl07dmFyIHMwPSgoYT4+PjcpfChhPDwyNSkpXigoYT4+PjE4KXwoYTw8MTQpKV4oYT4+PjMpLHMxPSgoYj4+PjE3KXwoYjw8MTUpKV4oKGI+Pj4xOSl8KGI8PDEzKSleKGI+Pj4xMCk7d1tpXT0od1tpLTE2XStzMCt3W2ktN10rczEpfDA7fQogICAgICB2YXIgQT1IWzBdLEI9SFsxXSxDPUhbMl0sRD1IWzNdLEU9SFs0XSxGPUhbNV0sRz1IWzZdLEhoPUhbN107CiAgICAgIGZvcihpPTA7aTw2NDtpKyspe3ZhciBTMT0oKEU+Pj42KXwoRTw8MjYpKV4oKEU+Pj4xMSl8KEU8PDIxKSleKChFPj4+MjUpfChFPDw3KSksY2g9KEUmRileKH5FJkcpLHQxPShIaCtTMStjaCtLW2ldK3dbaV0pfDAsUzA9KChBPj4+Mil8KEE8PDMwKSleKChBPj4+MTMpfChBPDwxOSkpXigoQT4+PjIyKXwoQTw8MTApKSxtaj0oQSZCKV4oQSZDKV4oQiZDKSx0Mj0oUzArbWopfDA7SGg9RztHPUY7Rj1FO0U9KEQrdDEpfDA7RD1DO0M9QjtCPUE7QT0odDErdDIpfDA7fQogICAgICBIWzBdPShIWzBdK0EpfDA7SFsxXT0oSFsxXStCKXwwO0hbMl09KEhbMl0rQyl8MDtIWzNdPShIWzNdK0QpfDA7SFs0XT0oSFs0XStFKXwwO0hbNV09KEhbNV0rRil8MDtIWzZdPShIWzZdK0cpfDA7SFs3XT0oSFs3XStIaCl8MDsKICAgIH0KICAgIHZhciBvdXQ9bmV3IFVpbnQ4QXJyYXkoMzIpO2ZvcihpPTA7aTw4O2krKyl7b3V0W2kqNF09SFtpXT4+PjI0O291dFtpKjQrMV09KEhbaV0+Pj4xNikmMjU1O291dFtpKjQrMl09KEhbaV0+Pj44KSYyNTU7b3V0W2kqNCszXT1IW2ldJjI1NTt9CiAgICByZXR1cm4gb3V0OwogIH0KICBmdW5jdGlvbiB1dGY4KHMpe3JldHVybiBuZXcgVGV4dEVuY29kZXIoKS5lbmNvZGUocyk7fQogIGZ1bmN0aW9uIGhleDJiKGgpe3ZhciBvPW5ldyBVaW50OEFycmF5KGgubGVuZ3RoLzIpO2Zvcih2YXIgaT0wO2k8by5sZW5ndGg7aSsrKW9baV09cGFyc2VJbnQoaC5zdWJzdHIoaSoyLDIpLDE2KTtyZXR1cm4gbzt9CiAgZnVuY3Rpb24gaG1hYyhrZXksbXNnKXsKICAgIGlmKGtleS5sZW5ndGg+NjQpa2V5PXNoYTI1NihrZXkpOwogICAgdmFyIGs9bmV3IFVpbnQ4QXJyYXkoNjQpO2suc2V0KGtleSk7CiAgICB2YXIgaXA9bmV3IFVpbnQ4QXJyYXkoNjQrbXNnLmxlbmd0aCksb3A9bmV3IFVpbnQ4QXJyYXkoOTYpOwogICAgZm9yKHZhciBpPTA7aTw2NDtpKyspe2lwW2ldPWtbaV1eMHgzNjtvcFtpXT1rW2ldXjB4NWM7fQogICAgaXAuc2V0KG1zZyw2NCk7b3Auc2V0KHNoYTI1NihpcCksNjQpO3JldHVybiBzaGEyNTYob3ApOwogIH0KICB2YXIgQUw9JzIzNDU2Nzg5QUJDREVGR0hKS0xNTlBRUlNUVVZXWFlaJzsKICBmdW5jdGlvbiBiMzIoYnl0ZXMsbGVuKXt2YXIgcz0nJyxiaXRzPTAsdj0wO2Zvcih2YXIgaT0wO2k8Ynl0ZXMubGVuZ3RoJiZzLmxlbmd0aDxsZW47aSsrKXt2PSh2PDw4KXxieXRlc1tpXTtiaXRzKz04O3doaWxlKGJpdHM+PTUmJnMubGVuZ3RoPGxlbil7cys9QUxbKHY+Pj4oYml0cy01KSkmMzFdO2JpdHMtPTU7fX1yZXR1cm4gczt9CiAgLyog5aSp5pWw5qGj5L2N77ya57Si5byVIDAgPSDmsLjkuYUgKi8KICB2YXIgREFZUz1bMCwxLDMsNywxNSwzMCw5MCwxODAsMzY1XTsKICBmdW5jdGlvbiBub3JtKGMpe3JldHVybiBTdHJpbmcoY3x8JycpLnRvVXBwZXJDYXNlKCkucmVwbGFjZSgvW1xzXC1fXS9nLCcnKTt9CiAgZnVuY3Rpb24gbm9ybURldihkKXtyZXR1cm4gU3RyaW5nKGR8fCcnKS50b1VwcGVyQ2FzZSgpLnJlcGxhY2UoL1xzL2csJycpO30KICAvKiDmv4DmtLvnoIEgPSDmoaPkvY0oMeS9jSkgKyDnm5AoMeS9jSkgKyBITUFDKDE05L2NKe+8jOWFsSAxNiDkvY0gKi8KICBmdW5jdGlvbiBzaWduKHNlY0hleCxkZXYsaWR4LHNhbHQpewogICAgc2FsdD1zYWx0fHxBTFtNYXRoLmZsb29yKE1hdGgucmFuZG9tKCkqMzIpXTsKICAgIHZhciBib2R5PUFMW2lkeF0rc2FsdDsKICAgIHZhciBtYWM9YjMyKGhtYWMoaGV4MmIoc2VjSGV4KSx1dGY4KCdMTEoxfCcrbm9ybURldihkZXYpKyd8Jytib2R5KSksMTQpOwogICAgdmFyIGM9Ym9keSttYWM7cmV0dXJuIGMuc2xpY2UoMCw0KSsnLScrYy5zbGljZSg0LDgpKyctJytjLnNsaWNlKDgsMTIpKyctJytjLnNsaWNlKDEyLDE2KTsKICB9CiAgZnVuY3Rpb24gY2hlY2soc2VjSGV4LGRldixjb2RlKXsKICAgIHZhciBjPW5vcm0oY29kZSk7aWYoYy5sZW5ndGghPT0xNilyZXR1cm4ge29rOmZhbHNlLHdoeTon5L2N5pWw5LiN5a+577yM5bqU6K+l5pivIDE2IOS9jSd9OwogICAgZm9yKHZhciBpPTA7aTwxNjtpKyspaWYoQUwuaW5kZXhPZihjW2ldKTwwKXJldHVybiB7b2s6ZmFsc2Usd2h5Oifph4zpnaLmnInkuI3orqTor4bnmoTlrZfnrKYnfTsKICAgIHZhciBpZHg9QUwuaW5kZXhPZihjWzBdKTtpZihpZHg+PURBWVMubGVuZ3RoKXJldHVybiB7b2s6ZmFsc2Usd2h5Oifmv4DmtLvnoIHkuI3lr7knfTsKICAgIHZhciB3YW50PXNpZ24oc2VjSGV4LGRldixpZHgsY1sxXSkucmVwbGFjZSgvLS9nLCcnKTsKICAgIGlmKHdhbnQhPT1jKXJldHVybiB7b2s6ZmFsc2Usd2h5Oifmv4DmtLvnoIHlkozov5nlj7Dorr7lpIflr7nkuI3kuIonfTsKICAgIHJldHVybiB7b2s6dHJ1ZSxkYXlzOkRBWVNbaWR4XSxjb2RlOmN9OwogIH0KICBmdW5jdGlvbiBoYXNoQ29kZShjb2RlKXtyZXR1cm4gQXJyYXkuZnJvbShzaGEyNTYodXRmOCgnTExKUkVWfCcrbm9ybShjb2RlKSkpKS5zbGljZSgwLDgpLm1hcChmdW5jdGlvbihiKXtyZXR1cm4gKCcwJytiLnRvU3RyaW5nKDE2KSkuc2xpY2UoLTIpO30pLmpvaW4oJycpO30KICByZXR1cm4ge3NoYTI1NjpzaGEyNTYsaG1hYzpobWFjLGIzMjpiMzIsQUw6QUwsREFZUzpEQVlTLHNpZ246c2lnbixjaGVjazpjaGVjayxub3JtOm5vcm0sbm9ybURldjpub3JtRGV2LGhhc2hDb2RlOmhhc2hDb2RlLGhleDJiOmhleDJifTsKfSkoKTsKdmFyIEVDPShmdW5jdGlvbigpe2lmKHR5cGVvZiBCaWdJbnQ9PT0ndW5kZWZpbmVkJylyZXR1cm4gbnVsbDsKIHZhciBwPUJpZ0ludCgnMHhmZmZmZmZmZjAwMDAwMDAxMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmZmJyksbj1CaWdJbnQoJzB4ZmZmZmZmZmYwMDAwMDAwMGZmZmZmZmZmZmZmZmZmZmZiY2U2ZmFhZGE3MTc5ZTg0ZjNiOWNhYzJmYzYzMjU1MScpLGE9cC0zbjsKIHZhciBHeD1CaWdJbnQoJzB4NmIxN2QxZjJlMTJjNDI0N2Y4YmNlNmU1NjNhNDQwZjI3NzAzN2Q4MTJkZWIzM2EwZjRhMTM5NDVkODk4YzI5NicpLEd5PUJpZ0ludCgnMHg0ZmUzNDJlMmZlMWE3ZjliOGVlN2ViNGE3YzBmOWUxNjJiY2UzMzU3NmIzMTVlY2VjYmI2NDA2ODM3YmY1MWY1Jyk7CiBmdW5jdGlvbiBtZCh4LG0pe3glPW07cmV0dXJuIHg8MG4/eCttOnh9CiBmdW5jdGlvbiBwdyhiLGUsbSl7dmFyIHI9MW47Yj1tZChiLG0pO3doaWxlKGU+MG4pe2lmKGUmMW4pcj1yKmIlbTtiPWIqYiVtO2U+Pj0xbn1yZXR1cm4gcn0KIGZ1bmN0aW9uIGl2KHgsbSl7cmV0dXJuIHB3KHgsbS0ybixtKX0KIGZ1bmN0aW9uIGRibChQKXtpZighUClyZXR1cm4gbnVsbDt2YXIgWD1QWzBdLFk9UFsxXSxaPVBbMl07aWYoWT09PTBuKXJldHVybiBudWxsO3ZhciBaMj1aKlolcCxNPTNuKihYLVoyKSooWCtaMiklcCxZMj1ZKlklcCxTPTRuKlgqWTIlcCxYMz1tZChNKk0tMm4qUyxwKSxZMz1tZChNKihTLVgzKS04bipZMipZMixwKSxaMz0ybipZKlolcDtyZXR1cm4gW1gzLFkzLFozXX0KIGZ1bmN0aW9uIGFkKFAsUSl7aWYoIVApcmV0dXJuIFE7aWYoIVEpcmV0dXJuIFA7dmFyIFoxPVBbMl0qUFsyXSVwLFoyPVFbMl0qUVsyXSVwLFUxPVBbMF0qWjIlcCxVMj1RWzBdKloxJXAsUzE9UFsxXSpaMipRWzJdJXAsUzI9UVsxXSpaMSpQWzJdJXA7aWYoVTE9PT1VMilyZXR1cm4gUzE9PT1TMj9kYmwoUCk6bnVsbDt2YXIgSD1tZChVMi1VMSxwKSxSPW1kKFMyLVMxLHApLEgyPUgqSCVwLEgzPUgyKkglcCxVMUgyPVUxKkgyJXAsWDM9bWQoUipSLUgzLTJuKlUxSDIscCksWTM9bWQoUiooVTFIMi1YMyktUzEqSDMscCksWjM9SCpQWzJdKlFbMl0lcDtyZXR1cm4gW1gzLFkzLFozXX0KIGZ1bmN0aW9uIG1sKGssUCl7dmFyIHI9bnVsbDt3aGlsZShrPjBuKXtpZihrJjFuKXI9YWQocixQKTtQPWRibChQKTtrPj49MW59cmV0dXJuIHJ9CiBmdW5jdGlvbiBhZmYoUCl7aWYoIVApcmV0dXJuIG51bGw7dmFyIHppPWl2KFBbMl0scCksejI9emkqemklcDtyZXR1cm4gW1BbMF0qejIlcCxQWzFdKnoyJXAqemklcF19CiBmdW5jdGlvbiB2ZXJpZnkocHViSGV4LG1zZ0J5dGVzLHNpZ0hleCl7dHJ5e2lmKCEvXlswLTlhLWZdezEyOH0kLy50ZXN0KHNpZ0hleCkpcmV0dXJuIGZhbHNlO3ZhciByPUJpZ0ludCgnMHgnK3NpZ0hleC5zbGljZSgwLDY0KSkscz1CaWdJbnQoJzB4JytzaWdIZXguc2xpY2UoNjQpKTtpZihyPD0wbnx8cj49bnx8czw9MG58fHM+PW4pcmV0dXJuIGZhbHNlOwogIHZhciBoYj1MTEMuc2hhMjU2KG1zZ0J5dGVzKSx6PTBuO2Zvcih2YXIgaT0wO2k8aGIubGVuZ3RoO2krKyl6PSh6PDw4bil8QmlnSW50KGhiW2ldKTt2YXIgdz1pdihzLG4pOwogIHZhciBRPVtCaWdJbnQoJzB4JytwdWJIZXguc2xpY2UoMCw2NCkpLEJpZ0ludCgnMHgnK3B1YkhleC5zbGljZSg2NCkpLDFuXTt2YXIgWD1hZmYoYWQobWwoeip3JW4sW0d4LEd5LDFuXSksbWwocip3JW4sUSkpKTtyZXR1cm4gISFYJiZtZChYWzBdLG4pPT09cn1jYXRjaChlKXtyZXR1cm4gZmFsc2V9fQogcmV0dXJuIHt2ZXJpZnk6dmVyaWZ5fTt9KSgpOwp2YXIgTFM9d2luZG93LmxvY2FsU3RvcmFnZTsKZnVuY3Rpb24gZyhrKXt0cnl7cmV0dXJuIExTLmdldEl0ZW0oayl9Y2F0Y2goZSl7cmV0dXJuIG51bGx9fQpmdW5jdGlvbiBwKGssdil7dHJ5e0xTLnNldEl0ZW0oayx2KX1jYXRjaChlKXt9fQpmdW5jdGlvbiBKKGspe3RyeXtyZXR1cm4gSlNPTi5wYXJzZShnKGspfHwnbnVsbCcpfWNhdGNoKGUpe3JldHVybiBudWxsfX0KdmFyIFJYPS9eTEwtWzItOUEtWl17MTB9JC87CmZ1bmN0aW9uIGRldigpe3ZhciBkPWcoJ19fenJhd19kZXYnKTtpZighZHx8IVJYLnRlc3QoZCkpZD1nKCdsbGpfZGV2X3YxJyk7aWYoIWR8fCFSWC50ZXN0KGQpKXt2YXIgcj1uZXcgVWludDhBcnJheSgxMCk7Y3J5cHRvLmdldFJhbmRvbVZhbHVlcyhyKTtkPSdMTC0nO2Zvcih2YXIgaT0wO2k8MTA7aSsrKWQrPUxMQy5BTFtyW2ldJjMxXTt9cCgnX196cmF3X2RldicsZCk7cmV0dXJuIGR9CnZhciBfaHc9bnVsbDtmdW5jdGlvbiBodygpe2lmKF9odyE9PW51bGwpcmV0dXJuIF9odztfaHc9Jyc7dHJ5e3ZhciB4PXdpbmRvdy5MTEomJkxMSi5od2lkJiZMTEouaHdpZCgpO2lmKHgmJlN0cmluZyh4KS5sZW5ndGg+MylfaHc9QXJyYXkuZnJvbShMTEMuc2hhMjU2KG5ldyBUZXh0RW5jb2RlcigpLmVuY29kZSgnTExKSFd8Jyt4KSkpLnNsaWNlKDAsMTYpLm1hcChmdW5jdGlvbihiKXtyZXR1cm4gKCcwJytiLnRvU3RyaW5nKDE2KSkuc2xpY2UoLTIpfSkuam9pbignJyl9Y2F0Y2goZSl7fXJldHVybiBfaHd9CmZ1bmN0aW9uIGNvZGUoKXt2YXIgYT1KKCdfX3pyYXdfYWN0Jyk7aWYoYSYmYS5jb2RlKXJldHVybiBhO2E9SignbGxqX2FjdF92MScpO3JldHVybiBhJiZhLmNvZGU/e2NvZGU6YS5jb2RlLGF0OmEuYXR9Om51bGx9CmZ1bmN0aW9uIG1zZyh0KXt2YXIgbT1kb2N1bWVudC5xdWVyeVNlbGVjdG9yKCcjekxkIHNtYWxsJyk7aWYobSltLnRleHRDb250ZW50PXR8fCcnfQovKiDmnKzmnLrnvJPlrZjnmoTlsI/miYvmnLogKi8KZnVuY3Rpb24gaWRiKCl7cmV0dXJuIG5ldyBQcm9taXNlKGZ1bmN0aW9uKHIsail7dmFyIHE9aW5kZXhlZERCLm9wZW4oJ2xsal9hcHAnLDEpO3Eub251cGdyYWRlbmVlZGVkPWZ1bmN0aW9uKCl7cS5yZXN1bHQuY3JlYXRlT2JqZWN0U3RvcmUoJ2EnKX07cS5vbnN1Y2Nlc3M9ZnVuY3Rpb24oKXtyKHEucmVzdWx0KX07cS5vbmVycm9yPWZ1bmN0aW9uKCl7aihxLmVycm9yKX19KX0KZnVuY3Rpb24gY2dldCgpe3JldHVybiBpZGIoKS50aGVuKGZ1bmN0aW9uKGRiKXtyZXR1cm4gbmV3IFByb21pc2UoZnVuY3Rpb24ocil7dmFyIHQ9ZGIudHJhbnNhY3Rpb24oJ2EnKS5vYmplY3RTdG9yZSgnYScpLmdldCgnYXBwJyk7dC5vbnN1Y2Nlc3M9ZnVuY3Rpb24oKXtyKHQucmVzdWx0fHxudWxsKX07dC5vbmVycm9yPWZ1bmN0aW9uKCl7cihudWxsKX19KX0pLmNhdGNoKGZ1bmN0aW9uKCl7cmV0dXJuIG51bGx9KX0KZnVuY3Rpb24gY3B1dCh2KXtyZXR1cm4gaWRiKCkudGhlbihmdW5jdGlvbihkYil7cmV0dXJuIG5ldyBQcm9taXNlKGZ1bmN0aW9uKHIpe3ZhciB0PWRiLnRyYW5zYWN0aW9uKCdhJywncmVhZHdyaXRlJyk7dC5vYmplY3RTdG9yZSgnYScpLnB1dCh2LCdhcHAnKTt0Lm9uY29tcGxldGU9ZnVuY3Rpb24oKXtyKDEpfTt0Lm9uZXJyb3I9ZnVuY3Rpb24oKXtyKDApfX0pfSkuY2F0Y2goZnVuY3Rpb24oKXtyZXR1cm4gMH0pfQpmdW5jdGlvbiB0a09rKGMpe3ZhciBMPUooJ19fenJhd19sZHInKXx8e307dmFyIHQ9SignX196cmF3X3RrJyk7dmFyIG5vdz1NYXRoLm1heChEYXRlLm5vdygpLEwuc2Vlbnx8MCk7CiAgaWYodCYmdC5wYXkmJnQuc2lnJiZFQyYmRUMudmVyaWZ5KFBVQixuZXcgVGV4dEVuY29kZXIoKS5lbmNvZGUodC5wYXkpLHQuc2lnKSl7dHJ5e3ZhciB5PUpTT04ucGFyc2UodC5wYXkpO2lmKHkuYz09PUxMQy5oYXNoQ29kZShjKSYmeS5kPT09ZGV2KCkmJigheS5ofHx5Lmg9PT1odygpKSYmbm93PChMLnZ0fHwwKStUS0RBWVMpcmV0dXJuIHRydWV9Y2F0Y2goZSl7fX0KICBpZihMLm5va2V5JiZMLnN2PT09TExDLmhhc2hDb2RlKGMpJiZub3c8KEwudnR8fDApK1RLREFZUylyZXR1cm4gdHJ1ZTtyZXR1cm4gZmFsc2V9CmZ1bmN0aW9uIGxhdW5jaChodG1sKXt0cnl7dmFyIEw9SignX196cmF3X2xkcicpfHx7fTtMLnNlZW49TWF0aC5tYXgoTC5zZWVufHwwLERhdGUubm93KCkpO3AoJ19fenJhd19sZHInLEpTT04uc3RyaW5naWZ5KEwpKTt9Y2F0Y2goZSl7fQogIGRvY3VtZW50Lm9wZW4oKTtkb2N1bWVudC53cml0ZShodG1sKTtkb2N1bWVudC5jbG9zZSgpfQpmdW5jdGlvbiBwb3N0KHBhdGgsYm9keSl7cmV0dXJuIGZldGNoKEFQSStwYXRoLHttZXRob2Q6J1BPU1QnLGhlYWRlcnM6eydDb250ZW50LVR5cGUnOidhcHBsaWNhdGlvbi9qc29uJ30sYm9keTpKU09OLnN0cmluZ2lmeShib2R5KX0pLnRoZW4oZnVuY3Rpb24ocil7cmV0dXJuIHIuanNvbigpfSl9CmZ1bmN0aW9uIHNhdmVkKGMsail7cCgnX196cmF3X2FjdCcsSlNPTi5zdHJpbmdpZnkoe2NvZGU6YyxhdDpqLmF0fHxEYXRlLm5vdygpLGxkcjoxLHQ6RGF0ZS5ub3coKX0pKTt2YXIgTD1KKCdfX3pyYXdfbGRyJyl8fHt9O0wudnQ9RGF0ZS5ub3coKTtMLnNlZW49TWF0aC5tYXgoTC5zZWVufHwwLERhdGUubm93KCkpO0wuc3Y9TExDLmhhc2hDb2RlKGMpOwogIGlmKGoucGF5JiZqLnNpZyl7cCgnX196cmF3X3RrJyxKU09OLnN0cmluZ2lmeSh7cGF5OmoucGF5LHNpZzpqLnNpZ30pKTtkZWxldGUgTC5ub2tleX1lbHNlIGlmKGoubm9rZXkpTC5ub2tleT0xO3AoJ19fenJhd19sZHInLEpTT04uc3RyaW5naWZ5KEwpKX0KZnVuY3Rpb24gZ2V0KGMsY2FjaGUpe21zZyhjYWNoZT8n5q2j5Zyo6aqM6K+B4oCmJzon56ys5LiA5qyh5omT5byA77yM5q2j5Zyo5LiL6L295bCP5omL5py64oCmJyk7CiAgcmV0dXJuIHBvc3QoJy9hY2N0L2FwcF9nZXQnLHtjb2RlOmMuY29kZSxkZXY6ZGV2KCksaHc6aHcoKSxhdDpjLmF0LGhhdmU6Y2FjaGU/Y2FjaGUudmVyOicnfSkudGhlbihmdW5jdGlvbihqKXsKICAgIGlmKCFqfHwhai5vayl7aWYoaiYmKGoub3RoZXJ8fGouYmFufHxqLmV4cHx8ai5vbGR8fGouZXJyKSlyZXR1cm4gZ2F0ZShqLmVycnx8J+a/gOa0u+eggeS4jeiDveeUqCcpO3JldHVybiBnYXRlKCcnKX0KICAgIHNhdmVkKGMuY29kZSxqKTsKICAgIGlmKGouc2FtZSYmY2FjaGUpcmV0dXJuIGxhdW5jaChjYWNoZS5odG1sKTsKICAgIGlmKGouaHRtbCl7Y3B1dCh7dmVyOmoudmVyLGh0bWw6ai5odG1sLGRldjpkZXYoKX0pO3JldHVybiBsYXVuY2goai5odG1sKX0KICAgIGlmKGNhY2hlKXJldHVybiBsYXVuY2goY2FjaGUuaHRtbCk7Z2F0ZSgn5pyN5Yqh5Zmo5LiK6L+Y5rKh5pyJ5bCP5omL5py677yM6K+35om+5byA5Y+R6ICFJyk7CiAgfSl9CmZ1bmN0aW9uIHN0YXJ0KCl7dmFyIGM9Y29kZSgpOwogIGNnZXQoKS50aGVuKGZ1bmN0aW9uKGNhY2hlKXsKICAgIGlmKGNhY2hlJiZjYWNoZS5kZXYhPT1kZXYoKSljYWNoZT1udWxsOwogICAgaWYoIWMpcmV0dXJuIGdhdGUoJycpOwogICAgZ2V0KGMsY2FjaGUpLmNhdGNoKGZ1bmN0aW9uKCl7aWYoY2FjaGUmJnRrT2soYy5jb2RlKSlyZXR1cm4gbGF1bmNoKGNhY2hlLmh0bWwpO2dhdGUoY2FjaGU/J+i2hei/hyAzIOWkqeayoeiBlOe9kemqjOivgeS6hu+8jOi/nuS4iue9keWwseS8muiHquWKqOino+W8gCc6J+esrOS4gOasoeaJk+W8gOmcgOimgeiBlOe9kScpO3NldFRpbWVvdXQoc3RhcnQsMTUwMDApfSk7CiAgfSl9Ci8qIOa/gOa0u+mhte+8iOWSjOWwj+aJi+acuumHjOeahOS4gOagt++8iSAqLwp2YXIgY3NzPScjbGxBY3R7cG9zaXRpb246Zml4ZWQ7aW5zZXQ6MDt6LWluZGV4OjIxNDc0ODM2NDc7YmFja2dyb3VuZC1jb2xvcjojZjZlZWYyO2JhY2tncm91bmQtaW1hZ2U6bGluZWFyLWdyYWRpZW50KDE2NWRlZywjZjhlZWYzLCNlZWYwZjgpO2Rpc3BsYXk6ZmxleDthbGlnbi1pdGVtczpjZW50ZXI7anVzdGlmeS1jb250ZW50OmNlbnRlcjtmb250LWZhbWlseTotYXBwbGUtc3lzdGVtLCJQaW5nRmFuZyBTQyIsIk1pY3Jvc29mdCBZYUhlaSIsc2Fucy1zZXJpZjtjb2xvcjojM2EzMjM2O3BhZGRpbmc6MjRweDtib3gtc2l6aW5nOmJvcmRlci1ib3h9JworJyNsbEFjdCAqe2JveC1zaXppbmc6Ym9yZGVyLWJveH0jbGxBY3QgLmxje3dpZHRoOjEwMCU7bWF4LXdpZHRoOjM2MHB4O2JhY2tncm91bmQ6I2ZmZjtib3JkZXItcmFkaXVzOjIycHg7cGFkZGluZzoyNHB4IDIwcHggMjBweDtib3gtc2hhZG93OjAgMTBweCA0MHB4IHJnYmEoMTQwLDEwMCwxMzAsLjE1KX0nCisnI2xsQWN0IGgye21hcmdpbjowIDAgNHB4O2ZvbnQtc2l6ZToyMXB4O2ZvbnQtd2VpZ2h0OjY1MH0jbGxBY3QgLmxze2ZvbnQtc2l6ZToxMi41cHg7Y29sb3I6I2EwOTM5YTttYXJnaW46MCAwIDE4cHg7bGluZS1oZWlnaHQ6MS42fScKKycjbGxBY3QgLmxie2ZvbnQtc2l6ZToxMnB4O2NvbG9yOiNhMDkzOWE7bWFyZ2luOjAgMCA2cHh9I2xsQWN0IC5sZHtkaXNwbGF5OmZsZXg7Z2FwOjhweDttYXJnaW4tYm90dG9tOjE2cHh9JworJyNsbEFjdCAubGQgY29kZXtmbGV4OjE7YmFja2dyb3VuZDojZjdmMmY1O2JvcmRlci1yYWRpdXM6MTJweDtwYWRkaW5nOjExcHggMTJweDtmb250OjYwMCAxNXB4LzEuMiB1aS1tb25vc3BhY2UsTWVubG8sbW9ub3NwYWNlO2xldHRlci1zcGFjaW5nOi4wNmVtO3VzZXItc2VsZWN0OmFsbDstd2Via2l0LXVzZXItc2VsZWN0OmFsbH0nCisnI2xsQWN0IGJ1dHRvbntib3JkZXI6MDtib3JkZXItcmFkaXVzOjEycHg7Zm9udC1zaXplOjE0cHg7Y3Vyc29yOnBvaW50ZXJ9I2xsQWN0IC5sY3B7YmFja2dyb3VuZDojZWZlNGVhO2NvbG9yOiM4YTVlNzQ7cGFkZGluZzowIDE0cHh9JworJyNsbEFjdCBpbnB1dHt3aWR0aDoxMDAlO2JvcmRlcjoxLjVweCBzb2xpZCAjZWFkZmU1O2JvcmRlci1yYWRpdXM6MTJweDtwYWRkaW5nOjEycHg7Zm9udDo2MDAgMTZweCB1aS1tb25vc3BhY2UsTWVubG8sbW9ub3NwYWNlO2xldHRlci1zcGFjaW5nOi4wOGVtO3RleHQtdHJhbnNmb3JtOnVwcGVyY2FzZTtvdXRsaW5lOm5vbmU7YmFja2dyb3VuZDojZmZmO2NvbG9yOiMzYTMyMzZ9I2xsQWN0IGlucHV0OmZvY3Vze2JvcmRlci1jb2xvcjojYzc5YmIwfScKKycjbGxBY3QgLmxnb3t3aWR0aDoxMDAlO21hcmdpbi10b3A6MTJweDtiYWNrZ3JvdW5kOiNjNDhhYTU7Y29sb3I6I2ZmZjtwYWRkaW5nOjEzcHg7Zm9udC1zaXplOjE1cHg7Zm9udC13ZWlnaHQ6NjAwfSNsbEFjdCAubG17bWluLWhlaWdodDoyMHB4O21hcmdpbi10b3A6MTBweDtmb250LXNpemU6MTNweDtjb2xvcjojYzA1MjZmO3RleHQtYWxpZ246Y2VudGVyfSNsbEFjdCAubG0ub2t7Y29sb3I6IzRmOWE2ZX0nOwoKdmFyIGVsPW51bGw7CmZ1bmN0aW9uIGdhdGUod2h5KXt2YXIgZD1kb2N1bWVudC5nZXRFbGVtZW50QnlJZCgnekxkJyk7aWYoZClkLnN0eWxlLmRpc3BsYXk9J25vbmUnOwogIGlmKGVsKXtlbC5xdWVyeVNlbGVjdG9yKCcubG0nKS50ZXh0Q29udGVudD13aHl8fCcnO3JldHVybn0KICBpZighZG9jdW1lbnQuZ2V0RWxlbWVudEJ5SWQoJ2xsQWN0Q3NzJykpe3ZhciBzPWRvY3VtZW50LmNyZWF0ZUVsZW1lbnQoJ3N0eWxlJyk7cy5pZD0nbGxBY3RDc3MnO3MudGV4dENvbnRlbnQ9Y3NzO2RvY3VtZW50LmhlYWQuYXBwZW5kQ2hpbGQocyl9CiAgZWw9ZG9jdW1lbnQuY3JlYXRlRWxlbWVudCgnZGl2Jyk7ZWwuaWQ9J2xsQWN0JzsKICBlbC5pbm5lckhUTUw9JzxkaXYgY2xhc3M9ImxjIj48aDI+5r+A5rS7TGlsb288L2gyPjxwIGNsYXNzPSJscyI+56ys5LiA5qyh55So54K55LiL6Z2i44CM6aKG5Y+W5LiA5Liq44CN77yM5q+P5Y+w5omL5py66IO96aKG5LiA5qyh5rC45LmF5r+A5rS756CB44CC5bey57uP5pyJ56CB55qE55u05o6l5aGr6L+b5p2l44CC6ZyA6KaB6IGU572R44CCPC9wPicKICAgKyc8cCBjbGFzcz0ibGIiPuiuvuWkh+eggTwvcD48ZGl2IGNsYXNzPSJsZCI+PGNvZGU+PC9jb2RlPjxidXR0b24gY2xhc3M9ImxjcCI+5aSN5Yi2PC9idXR0b24+PC9kaXY+JwogICArJzxwIGNsYXNzPSJsYiI+5r+A5rS756CBPC9wPjxpbnB1dCBtYXhsZW5ndGg9IjE5IiBwbGFjZWhvbGRlcj0iWFhYWC1YWFhYLVhYWFgtWFhYWCIgYXV0b2NvbXBsZXRlPSJvZmYiIGF1dG9jYXBpdGFsaXplPSJjaGFyYWN0ZXJzIiBzcGVsbGNoZWNrPSJmYWxzZSI+PGJ1dHRvbiBjbGFzcz0ibGdvIj7mv4DmtLs8L2J1dHRvbj48YnV0dG9uIGNsYXNzPSJsY2wiIHN0eWxlPSJ3aWR0aDoxMDAlO21hcmdpbi10b3A6OHB4O2JhY2tncm91bmQ6I2YzZWNmMDtjb2xvcjojOGE1ZTc0O3BhZGRpbmc6MTJweDtmb250LXNpemU6MTRweCI+5rKh5pyJ5r+A5rS756CB77yf6aKG5Y+W5LiA5LiqPC9idXR0b24+PGRpdiBjbGFzcz0ibG0iPjwvZGl2PjwvZGl2Pic7CiAgZWwucXVlcnlTZWxlY3RvcignY29kZScpLnRleHRDb250ZW50PWRldigpO2VsLnF1ZXJ5U2VsZWN0b3IoJy5sbScpLnRleHRDb250ZW50PXdoeXx8Jyc7CiAgdmFyIGlucD1lbC5xdWVyeVNlbGVjdG9yKCdpbnB1dCcpLG09ZWwucXVlcnlTZWxlY3RvcignLmxtJyk7CiAgZWwucXVlcnlTZWxlY3RvcignLmxjcCcpLm9uY2xpY2s9ZnVuY3Rpb24oKXt2YXIgZD1kZXYoKSxvaz1mYWxzZTt0cnl7aWYod2luZG93LkxMSiYmTExKLmNvcHkpe0xMSi5jb3B5KGQpO29rPXRydWV9fWNhdGNoKGUpe31pZighb2smJm5hdmlnYXRvci5jbGlwYm9hcmQpbmF2aWdhdG9yLmNsaXBib2FyZC53cml0ZVRleHQoZCkuY2F0Y2goZnVuY3Rpb24oKXt9KTttLmNsYXNzTmFtZT0nbG0gb2snO20udGV4dENvbnRlbnQ9J+W3suWkjeWItuiuvuWkh+eggSd9OwogIGlucC5hZGRFdmVudExpc3RlbmVyKCdpbnB1dCcsZnVuY3Rpb24oKXt2YXIgYz1MTEMubm9ybShpbnAudmFsdWUpLnNsaWNlKDAsMTYpO3ZhciBmPWMucmVwbGFjZSgvKC57NH0pKD89LikvZywnJDEtJyk7aWYoZiE9PWlucC52YWx1ZSlpbnAudmFsdWU9Zn0pOwogIGZ1bmN0aW9uIGdvKCl7dmFyIGM9TExDLm5vcm0oaW5wLnZhbHVlKTttLmNsYXNzTmFtZT0nbG0nO2lmKGMubGVuZ3RoIT09MTYpe20udGV4dENvbnRlbnQ9J+S9jeaVsOS4jeWvue+8jOW6lOivpeaYryAxNiDkvY0nO3JldHVybn0KICAgIG0udGV4dENvbnRlbnQ9J+ato+WcqOiBlOe9kemqjOivgeKApic7CiAgICBjZ2V0KCkudGhlbihmdW5jdGlvbihjYWNoZSl7aWYoY2FjaGUmJmNhY2hlLmRldiE9PWRldigpKWNhY2hlPW51bGw7CiAgICAgIHBvc3QoJy9hY2N0L2FwcF9nZXQnLHtjb2RlOmMsZGV2OmRldigpLGh3Omh3KCksYXQ6RGF0ZS5ub3coKSxoYXZlOmNhY2hlP2NhY2hlLnZlcjonJ30pLnRoZW4oZnVuY3Rpb24oail7CiAgICAgICAgaWYoIWp8fCFqLm9rKXttLmNsYXNzTmFtZT0nbG0nO20udGV4dENvbnRlbnQ9KGomJmouZXJyKXx8J+a/gOa0u+eggeS4jeWvuSc7cmV0dXJufQogICAgICAgIHNhdmVkKGMsaik7bS5jbGFzc05hbWU9J2xtIG9rJzttLnRleHRDb250ZW50PSfmv4DmtLvmiJDlip/vvIzmraPlnKjmiZPlvIDigKYnOwogICAgICAgIGlmKGouc2FtZSYmY2FjaGUpcmV0dXJuIGxhdW5jaChjYWNoZS5odG1sKTsKICAgICAgICBpZihqLmh0bWwpe2NwdXQoe3ZlcjpqLnZlcixodG1sOmouaHRtbCxkZXY6ZGV2KCl9KS50aGVuKGZ1bmN0aW9uKCl7bGF1bmNoKGouaHRtbCl9KTtyZXR1cm59CiAgICAgICAgbS5jbGFzc05hbWU9J2xtJzttLnRleHRDb250ZW50PSfmnI3liqHlmajkuIrov5jmsqHmnInlsI/miYvmnLrvvIzor7fmib7lvIDlj5HogIUnOwogICAgICB9KS5jYXRjaChmdW5jdGlvbigpe20uY2xhc3NOYW1lPSdsbSc7bS50ZXh0Q29udGVudD0n6ZyA6KaB6IGU572R5omN6IO95r+A5rS777yM6L+e5LiK572R5YaN54K55LiA5qyhJ30pfSl9CiAgZWwucXVlcnlTZWxlY3RvcignLmxnbycpLm9uY2xpY2s9Z287aW5wLmFkZEV2ZW50TGlzdGVuZXIoJ2tleWRvd24nLGZ1bmN0aW9uKGUpe2lmKGUua2V5PT09J0VudGVyJylnbygpfSk7CiAgZWwucXVlcnlTZWxlY3RvcignLmxjbCcpLm9uY2xpY2s9ZnVuY3Rpb24oKXttLmNsYXNzTmFtZT0nbG0nO20udGV4dENvbnRlbnQ9J+ato+WcqOmihuWPluKApic7CiAgICBwb3N0KCcvYWNjdC9hY3RfY2xhaW0nLHtkZXY6ZGV2KCksaHc6aHcoKX0pLnRoZW4oZnVuY3Rpb24oail7aWYoaiYmai5vayYmai5jb2RlKXtpbnAudmFsdWU9ai5jb2RlO2dvKCl9ZWxzZSBtLnRleHRDb250ZW50PShqJiZqLmVycil8fCfmsqHpoobliLAnfSkuY2F0Y2goZnVuY3Rpb24oKXttLnRleHRDb250ZW50PSfpnIDopoHogZTnvZHmiY3og73pooblj5YnfSl9OwogIGRvY3VtZW50LmJvZHkuYXBwZW5kQ2hpbGQoZWwpfQpzdGFydCgpOwp9KSgpOwo8L3NjcmlwdD4KPC9ib2R5Pgo8L2h0bWw+Cg=='
def loader_html():
    L = base64.b64decode(LOADER_B64).decode('utf-8').replace('%API%', PUBAPI)
    # 1230q 老 APK 自动更新只认 >=100KB 的文件，启动器太小会被拒，补一段空白注释撑到 100KB 以上
    if len(L.encode('utf-8')) < 100000: L = L.replace('</body>', '<!--' + ' ' * 110000 + '-->\n</body>', 1)
    return L
def app_cur():
    try: m = os.path.getmtime(APPF)
    except Exception: return '', ''
    if m != _APPC['m']:
        with open(APPF, encoding='utf-8') as f: t = f.read()
        _APPC.update(m=m, html=t, ver=hashlib.md5(t.encode('utf-8')).hexdigest()[:12])
    return _APPC['html'], _APPC['ver']
def watermark(t, dev, h):
    w = dev + '.' + h; ts = str(int(time.time()))
    t = t.replace('<head>', '<head><script>window.__llWm="' + w + '";</script>', 1)
    i = t.find('</style>', len(t) // 2)
    if i > 0: t = t[:i] + '/*' + w + '*/' + t[i:]
    k = t.rfind('</body>')
    if k > 0: t = t[:k] + '<!--lw ' + w + ' ' + ts + '-->' + t[k:]
    return t
def app_get(j):
    code, r = act_verify(j)
    if not r.get('ok'): return code, r
    t, ver = app_cur()
    if not t: return 200, dict(r, ok=True, ver='', none=True)
    if j.get('have') == ver: return 200, dict(r, ver=ver, same=True)
    return 200, dict(r, ver=ver, html=watermark(t, str(j.get('dev', '')).strip().upper(), ahash(j.get('code'))))
def app_upload(j):
    t = j.get('html')
    if not isinstance(t, str) or len(t) < 200000 or 'llActGate' not in t: return 400, {'ok': False, 'err': '这不像小手机的 html 文件'}
    tmp = APPF + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f: f.write(t)
    os.replace(tmp, APPF); _, ver = app_cur(); return 200, {'ok': True, 'ver': ver, 'size': len(t)}
def loader_install():
    out = os.path.expanduser(os.environ.get('LOADER_OUT', '~/xsj/index.html'))
    try:
        if not os.path.exists(APPF) and os.path.exists(out) and os.path.getsize(out) > 1000000:
            import shutil; shutil.copy2(out, APPF)
        if os.path.isdir(os.path.dirname(out)):
            L = loader_html(); cur = ''
            try:
                with open(out, encoding='utf-8') as f: cur = f.read()
            except Exception: pass
            if cur != L:
                with open(out + '.tmp', 'w', encoding='utf-8') as f: f.write(L)
                os.replace(out + '.tmp', out)
    except Exception as e: print('loader_install', e)
loader_install()
def act_gen(j):
    days = int(j.get('days', 0)) if str(j.get('days', '0')).isdigit() else 0
    n = max(1, min(50, int(j.get('n', 1)) if str(j.get('n', '1')).isdigit() else 1))
    dev = str(j.get('dev', '')).strip().upper()
    if dev and not DEVRE.match(dev): return 400, {'ok': False, 'err': '设备码不对'}
    out = []
    for _ in range(n):
        c = ''.join(AL[secrets.randbelow(32)] for _ in range(16)); h = ahash(c)
        ACTS['issued'][h] = {'days': days, 'dev': dev, 'ts': int(time.time()), 'code': c}
        out.append(c[:4] + '-' + c[4:8] + '-' + c[8:12] + '-' + c[12:])
    actsave(); return 200, {'ok': True, 'codes': out}
# 1230q 酒馆 PNG 角色卡解锁码（和小手机 zActJs 的 codeFor 同算法），解锁后记在 QQ 账号上，换设备登录同一个 QQ 自动解锁
def _imul(a, b): return (a * b) & 0xffffffff
def _cyrb(s, seed):
    M = 0xffffffff; h1 = (0xdeadbeef ^ seed) & M; h2 = (0x41c6ce57 ^ seed) & M
    for ch in s:
        c = ord(ch); h1 = _imul(h1 ^ c, 2654435761); h2 = _imul(h2 ^ c, 1597334677)
    h1 = _imul(h1 ^ (h1 >> 16), 2246822507); h1 ^= _imul(h2 ^ (h2 >> 13), 3266489909)
    h2 = _imul(h2 ^ (h2 >> 16), 2246822507); h2 ^= _imul(h1 ^ (h1 >> 13), 3266489909)
    return [h1 & M, h2 & M]
def pngcode(dev):
    A = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'; S = 'llj#9f3k2-wyy-0318'
    dev = re.sub(r'[^A-Z0-9]', '', str(dev).upper()); a = _cyrb(S + '|' + dev, 7); b = _cyrb(dev + '|' + S, 131); out = ''
    for v in (a[0], a[1], b[0], b[1]):
        for _ in range(6):
            if len(out) < 8: out += A[v & 31]; v >>= 5
    return out[:4] + '-' + out[4:]
CLAIM_DAYS = 0  # 自己领的码：0 = 永久
def act_claim(j, ip):
    dev = str(j.get('dev', '')).strip().upper(); hw = re.sub(r'[^0-9a-f]', '', str(j.get('hw', '')).lower())[:32]
    if not DEVRE.match(dev): return 400, {'ok': False, 'err': '设备码不对'}
    cl = ACTS.setdefault('claim', {'dev': {}, 'hw': {}, 'ip': {}})
    msg = '这台手机已经领过激活码了，还需要的话请找开发者说明原因'
    if dev in cl['dev'] or (hw and hw in cl['hw']): return 200, {'ok': False, 'err': msg, 'again': True}
    day = time.strftime('%Y-%m-%d'); lg = [x for x in cl['ip'].get(ip, []) if x == day]
    if len(lg) >= 3: return 200, {'ok': False, 'err': '这个网络今天领太多次了，请找开发者', 'again': True}
    c = ''.join(AL[secrets.randbelow(32)] for _ in range(16)); h = ahash(c); now = int(time.time())
    ACTS['issued'][h] = {'days': CLAIM_DAYS, 'dev': dev, 'ts': now, 'code': c, 'by': 'claim'}
    cl['dev'][dev] = {'hw': hw, 'ts': now, 'h': h}
    if hw: cl['hw'][hw] = dev
    cl['ip'][ip] = lg + [day]
    actsave(); return 200, {'ok': True, 'code': c[:4] + '-' + c[4:8] + '-' + c[8:12] + '-' + c[12:]}
def act_unclaim(j):
    cl = ACTS.setdefault('claim', {'dev': {}, 'hw': {}, 'ip': {}})
    dev = str(j.get('dev', '')).strip().upper()
    if not dev and j.get('qq'): dev = str(USG.get(str(j.get('qq')), {}).get('dev', '')).upper()
    r = cl['dev'].pop(dev, None)
    if not r: return 400, {'ok': False, 'err': '这台手机没领过'}
    if r.get('hw'): cl['hw'].pop(r['hw'], None)
    actsave(); return 200, {'ok': True}
def act_unbind(j):
    h = ''
    if j.get('code'): h = ahash(j.get('code'))
    elif j.get('qq'): h = USG.get(str(j.get('qq')), {}).get('act', '')
    if not h or h not in ACTS['bind']: return 400, {'ok': False, 'err': '没找到这个激活码的绑定'}
    ACTS['bind'].pop(h, None); actsave(); return 200, {'ok': True}
def checkcode(qq, code):
    c = CODES.get(qq)
    if not c or time.time() > c['exp']: return '验证码过期了，重新发一个'
    c['n'] += 1
    if c['n'] > 5: CODES.pop(qq, None); return '错太多次，重新发一个'
    if str(code).strip() != c['code']: return '验证码不对'
    CODES.pop(qq, None); return ''
def acct(h, p, j):
    qq = str(j.get('qq', '')).strip(); ip = h.client_address[0]
    if p == '/acct/code':
        if not QQRE.match(qq): return 400, {'ok': False, 'err': 'QQ 号不对'}
        purpose = j.get('for', 'reg')
        if purpose == 'reg' and qq in AC['users']: return 400, {'ok': False, 'err': '这个 QQ 已经注册了，直接登录'}
        if purpose == 'reset' and qq not in AC['users']: return 400, {'ok': False, 'err': '这个 QQ 还没注册'}
        now = time.time(); c = CODES.get(qq)
        if c and now - c['sent'] < 60: return 429, {'ok': False, 'err': '一分钟后再发'}
        lg = [t for t in IPLOG.get(ip, []) if now - t < 3600]
        if len(lg) >= 10: return 429, {'ok': False, 'err': '发太多了，过一会再试'}
        code = '%06d' % random.SystemRandom().randint(0, 999999)
        try: sendmail(qq, code)
        except FileNotFoundError: return 500, {'ok': False, 'err': '服务器还没配发信邮箱'}
        except Exception: return 500, {'ok': False, 'err': '验证码没发出去'}
        CODES[qq] = {'code': code, 'exp': now + 600, 'sent': now, 'n': 0}; lg.append(now); IPLOG[ip] = lg
        return 200, {'ok': True}
    if p == '/acct/reg':
        pwd = str(j.get('pwd', ''))
        if not QQRE.match(qq): return 400, {'ok': False, 'err': 'QQ 号不对'}
        if qq in AC['users']: return 400, {'ok': False, 'err': '这个 QQ 已经注册了'}
        if len(pwd) < 6: return 400, {'ok': False, 'err': '密码至少 6 位'}
        e = checkcode(qq, j.get('code', ''))
        if e: return 400, {'ok': False, 'err': e}
        salt = secrets.token_hex(16)
        AC['users'][qq] = {'salt': salt, 'hash': phash(pwd, salt), 'nick': str(j.get('nick', '')).strip()[:20] or qq, 'ts': int(time.time())}
        t = newtok(qq); asave(); mergeuid(str(j.get('olduid', ''))[:64], 'qq' + qq)
        return 200, {'ok': True, 'acct': acc_out(qq, t)}
    if p == '/acct/act_verify': j['_ip'] = h.client_address[0]; return act_verify(j)
    if p == '/acct/act_claim': return act_claim(j, h.client_address[0])
    if p == '/acct/app_get': j['_ip'] = h.client_address[0]; return app_get(j)
    if p == '/acct/actcheck':
        act = str(j.get('act', '')).lower()[:32]
        return 200, {'ok': True, 'banned': bool(HEXRE.match(act) and isbanned('', act))}
    if p == '/acct/login':
        if isbanned(qq): return 403, {'ok': False, 'err': '这个账号已被停用', 'banned': True}
        u = AC['users'].get(qq)
        if not u or phash(str(j.get('pwd', '')), u['salt']) != u['hash']: return 400, {'ok': False, 'err': 'QQ 号或密码不对'}
        t = newtok(qq); asave(); mergeuid(str(j.get('olduid', ''))[:64], 'qq' + qq)
        return 200, {'ok': True, 'acct': acc_out(qq, t)}
    if p == '/acct/reset':
        pwd = str(j.get('pwd', ''))
        if qq not in AC['users']: return 400, {'ok': False, 'err': '这个 QQ 还没注册'}
        if len(pwd) < 6: return 400, {'ok': False, 'err': '密码至少 6 位'}
        e = checkcode(qq, j.get('code', ''))
        if e: return 400, {'ok': False, 'err': e}
        u = AC['users'][qq]; u['salt'] = secrets.token_hex(16); u['hash'] = phash(pwd, u['salt'])
        AC['tok'] = {k: v for k, v in AC['tok'].items() if v['qq'] != qq}; t = newtok(qq); asave()
        return 200, {'ok': True, 'acct': acc_out(qq, t)}
    xt = AC['tok'].get(str(j.get('tok') or ''))
    if xt and p == '/acct/usage' and isbanned(xt['qq']): return 200, {'ok': True, 'banned': True}
    q2 = tokqq(j.get('tok'))
    if not q2: return 401, {'ok': False, 'err': '请重新登录'}
    if p == '/acct/png_get':
        return 200, {'ok': True, 'png': bool(AC['users'].get(q2, {}).get('png'))}
    if p == '/acct/png_set':
        dev = str(j.get('dev', '')); c = re.sub(r'[^A-Z0-9]', '', str(j.get('code', '')).upper())
        if len(re.sub(r'[^A-Z0-9]', '', dev.upper())) != 8 or pngcode(dev).replace('-', '') != c: return 400, {'ok': False, 'err': '酒馆卡码不对'}
        if not AC['users'][q2].get('png'): AC['users'][q2]['png'] = int(time.time()); asave()
        return 200, {'ok': True}
    if p == '/acct/me':
        o = acc_out(q2); o['admin'] = q2 in admins(); return 200, {'ok': True, 'acct': o}
    if p == '/acct/usage':
        mydays = usage_put(q2, j); return 200, {'ok': True, 'admin': q2 in admins(), 'banned': bool(isbanned(q2, USG.get(q2, {}).get('act', ''))), 'days': mydays}
    if p == '/acct/ban':
        if q2 not in admins(): return 403, {'ok': False, 'err': '没有权限'}
        tq = str(j.get('qq', '')).strip()
        if tq not in AC['users']: return 400, {'ok': False, 'err': '没有这个用户'}
        if tq in admins(): return 400, {'ok': False, 'err': '不能停用自己'}
        b = bans(); act = USG.get(tq, {}).get('act', ''); now = int(time.time())
        if j.get('on'):
            b['qq'][tq] = now
            if act: b['act'][act] = now
        else:
            b['qq'].pop(tq, None)
            if act: b['act'].pop(act, None)
        asave(); return 200, {'ok': True, 'banned': bool(j.get('on'))}
    if p == '/acct/app_upload':
        if q2 not in admins(): return 403, {'ok': False, 'err': '没有权限'}
        return app_upload(j)
    if p in ('/acct/act_gen', '/acct/act_unbind', '/acct/act_unclaim'):
        if q2 not in admins(): return 403, {'ok': False, 'err': '没有权限'}
        return act_gen(j) if p == '/acct/act_gen' else (act_unbind(j) if p == '/acct/act_unbind' else act_unclaim(j))
    if p == '/acct/usage_all':
        if q2 not in admins(): return 403, {'ok': False, 'err': '没有权限'}
        return 200, {'ok': True, 'users': usage_all()}
    if p == '/acct/nick':
        AC['users'][q2]['nick'] = str(j.get('nick', '')).strip()[:20] or q2; asave(); return 200, {'ok': True, 'acct': acc_out(q2)}
    if p == '/acct/pwd':
        u = AC['users'][q2]; new = str(j.get('new', ''))
        if phash(str(j.get('old', '')), u['salt']) != u['hash']: return 400, {'ok': False, 'err': '旧密码不对'}
        if len(new) < 6: return 400, {'ok': False, 'err': '密码至少 6 位'}
        u['salt'] = secrets.token_hex(16); u['hash'] = phash(new, u['salt'])
        cur = str(j.get('tok')); AC['tok'] = {k: v for k, v in AC['tok'].items() if v['qq'] != q2 or k == cur}; asave()
        return 200, {'ok': True}
    if p == '/acct/logout':
        AC['tok'].pop(str(j.get('tok')), None); asave(); return 200, {'ok': True}
    return 404, {'ok': False}
def realuid(uid, tok):
    """有 tok 就用账号的 uid；冒充 qq 开头的 uid 不给过。"""
    q = tokqq(tok)
    if q: return 'qq' + q
    if str(uid).startswith('qq'): return None
    return uid

def pub(w, uid=''):
    return {'id': w['id'], 'kind': w['kind'], 'title': w['title'], 'desc': w.get('desc', ''), 'by': w['by'],
            'mine': bool(uid) and w['uid'] == uid, 'ts': w['ts'], 'likes': len(w['likes']), 'liked': uid in w['likes'],
            'imports': w['imports'], 'cover': w.get('cover', ''), 'fname': w.get('fname', ''), 'size': w.get('size', 0),
            'cm': [{'id': c['id'], 'by': c['by'], 'mine': bool(uid) and c['uid'] == uid, 'text': c['text'], 'ts': c['ts'],
                    'likes': len(c['likes']), 'liked': uid in c['likes'], 'reply': c.get('reply')} for c in w['cm']]}

class H(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        b = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        gz = len(b) > 4096 and 'gzip' in (self.headers.get('Accept-Encoding') or '')
        if gz:
            import gzip as _gz; b = _gz.compress(b, 6)
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        if gz: self.send_header('Content-Encoding', 'gzip')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Access-Control-Allow-Headers', 'Content-Type')
        self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
        self.send_header('Content-Length', str(len(b)))
        self.end_headers(); self.wfile.write(b)

    def log_message(self, *a): pass
    def do_OPTIONS(self): self._send(200, {'ok': True})

    def do_GET(self):
        u = urlparse(self.path); q = {k: v[0] for k, v in parse_qs(u.query).items()}; uid = realuid(q.get('uid', ''), q.get('tok')) or ''
        if u.path == '/repo/list':
            with LOCK: ws = [pub(w, uid) for w in DB['works'].values()]
            for w in ws: w['cm'] = len(w['cm'])
            ws.sort(key=lambda w: w['ts'], reverse=True)
            return self._send(200, {'ok': True, 'works': ws})
        if u.path == '/repo/get':
            w = DB['works'].get(q.get('id', ''))
            if not w: return self._send(404, {'ok': False, 'err': '作品不在了'})
            return self._send(200, {'ok': True, 'work': pub(w, uid)})
        if u.path == '/repo/file':
            w = DB['works'].get(q.get('id', ''))
            if not w: return self._send(404, {'ok': False, 'err': '作品不在了'})
            try:
                with open(os.path.join(ROOT, 'data', w['id'] + '.json'), encoding='utf-8') as f: data = json.load(f)
            except Exception: return self._send(500, {'ok': False, 'err': '文件丢了'})
            return self._send(200, {'ok': True, 'data': data})
        if u.path == '/repo/ping': return self._send(200, {'ok': True})
        if u.path == '/app/loader':
            b = loader_html().encode('utf-8'); self.send_response(200); self.send_header('Content-Type', 'text/html; charset=utf-8'); self.send_header('Content-Length', str(len(b))); self.end_headers(); self.wfile.write(b); return
        self._send(404, {'ok': False})

    def do_POST(self):
        n = int(self.headers.get('Content-Length') or 0)
        if n > MAXB: return self._send(413, {'ok': False, 'err': '文件太大'})
        try: j = json.loads(self.rfile.read(n).decode('utf-8') or '{}')
        except Exception: return self._send(400, {'ok': False, 'err': '格式不对'})
        p = urlparse(self.path).path
        if p == '/acct/mail':
            code, obj = mailsend(j); return self._send(code, obj)
        if p.startswith('/acct/'):
            with LOCK: code, obj = acct(self, p, j)
            return self._send(code, obj)
        uid = realuid(str(j.get('uid', ''))[:64], j.get('tok'))
        if uid is None: return self._send(401, {'ok': False, 'err': '请重新登录'})
        if not uid: return self._send(400, {'ok': False, 'err': '缺少 uid'})
        with LOCK:
            if p == '/repo/post':
                k = j.get('kind'); t = str(j.get('title', '')).strip()[:30]
                if k not in KINDS or not t or j.get('data') is None: return self._send(400, {'ok': False, 'err': '缺内容'})
                wid = 'w' + uuid.uuid4().hex[:12]
                with open(os.path.join(ROOT, 'data', wid + '.json'), 'w', encoding='utf-8') as f: json.dump(j['data'], f, ensure_ascii=False)
                DB['works'][wid] = {'id': wid, 'kind': k, 'title': t, 'desc': str(j.get('desc', ''))[:200], 'by': str(j.get('by', '匿名'))[:20],
                                    'uid': uid, 'ts': int(time.time() * 1000), 'likes': [], 'imports': 0, 'cm': [],
                                    'cover': str(j.get('cover', ''))[:300000], 'fname': str(j.get('fname', ''))[:80], 'size': n}
                save(); return self._send(200, {'ok': True, 'id': wid})
            w = DB['works'].get(j.get('id', ''))
            if not w: return self._send(404, {'ok': False, 'err': '作品不在了'})
            if p == '/repo/like':
                if uid in w['likes']: w['likes'].remove(uid)
                else: w['likes'].append(uid)
            elif p == '/repo/import': w['imports'] += 1
            elif p == '/repo/del':
                if w['uid'] != uid: return self._send(403, {'ok': False, 'err': '只能删自己的'})
                del DB['works'][w['id']]
                try: os.remove(os.path.join(ROOT, 'data', w['id'] + '.json'))
                except Exception: pass
                save(); return self._send(200, {'ok': True})
            elif p == '/repo/comment':
                t = str(j.get('text', '')).strip()[:300]
                if not t: return self._send(400, {'ok': False, 'err': '没写内容'})
                rid = j.get('reply_to')
                if rid:
                    c = next((c for c in w['cm'] if c['id'] == rid), None)
                    if not c: return self._send(404, {'ok': False, 'err': '评论不在了'})
                    c['reply'] = {'by': str(j.get('by', '匿名'))[:20], 'text': t}
                else:
                    w['cm'].append({'id': 'c' + uuid.uuid4().hex[:10], 'uid': uid, 'by': str(j.get('by', '匿名'))[:20], 'text': t,
                                    'ts': int(time.time() * 1000), 'likes': []})
            elif p == '/repo/clike':
                c = next((c for c in w['cm'] if c['id'] == j.get('cid')), None)
                if not c: return self._send(404, {'ok': False})
                if uid in c['likes']: c['likes'].remove(uid)
                else: c['likes'].append(uid)
            elif p == '/repo/cdel':
                w['cm'] = [c for c in w['cm'] if not (c['id'] == j.get('cid') and c['uid'] == uid)]
            else: return self._send(404, {'ok': False})
            save(); return self._send(200, {'ok': True, 'work': pub(w, uid)})

import atexit
atexit.register(lambda: usave(True))
if __name__ == '__main__':
    print('repo server on', PORT, ROOT)
    ThreadingHTTPServer(('0.0.0.0', PORT), H).serve_forever()
