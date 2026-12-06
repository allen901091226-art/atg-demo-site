"""Administration service. The public Render static site remains on a separate origin."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
SLOTS = ('head', 'body_start', 'body_end')
MAX_BODY = 250_000
SESSION_TTL = 8 * 3600


def empty_settings():
    return {slot: {'enabled': False, 'code': ''} for slot in SLOTS}


class Application:
    def __init__(self, data_dir=None, origin=None, setup_token=None, secure=None):
        self.origin = (origin or os.environ.get('APP_ORIGIN', '')).rstrip('/')
        if not self.origin or urlsplit(self.origin).scheme not in ('http', 'https'):
            raise RuntimeError('Set APP_ORIGIN to the exact admin HTTPS origin.')
        self.secure = self.origin.startswith('https://') if secure is None else secure
        self.setup_token = setup_token if setup_token is not None else os.environ.get('SETUP_TOKEN', '')
        self.directory = Path(data_dir or os.environ.get('DATA_DIR', './data'))
        self.directory.mkdir(parents=True, exist_ok=True)
        self.database = self.directory / 'settings.sqlite3'
        with self.db() as db:
            db.executescript('''
              CREATE TABLE IF NOT EXISTS account (id INTEGER PRIMARY KEY CHECK(id=1), salt TEXT NOT NULL, password TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, csrf TEXT NOT NULL, expires REAL NOT NULL);
              CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, draft TEXT NOT NULL, live TEXT NOT NULL, updated TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS history (id INTEGER PRIMARY KEY, content TEXT NOT NULL, created TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS attempts (key TEXT PRIMARY KEY, count INTEGER NOT NULL, until REAL NOT NULL);
            ''')
            payload = json.dumps(empty_settings())
            db.execute('INSERT OR IGNORE INTO settings VALUES (1,0,?,?,?)', (payload, payload, '尚未發佈'))

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def __call__(self, env, start):
        try:
            status, headers, body = self.dispatch(env)
        except (ValueError, UnicodeError, json.JSONDecodeError):
            status, headers, body = self.json(400, {'error': '資料格式不正確。'})
        except sqlite3.Error:
            status, headers, body = self.json(503, {'error': '儲存服務暫時無法使用，請稍後再試。'})
        except Exception:
            status, headers, body = self.json(500, {'error': '處理失敗，請稍後再試。'})
        reason = {200:'OK', 303:'See Other', 400:'Bad Request', 401:'Unauthorized', 403:'Forbidden', 404:'Not Found', 405:'Method Not Allowed', 409:'Conflict', 413:'Payload Too Large', 429:'Too Many Requests', 500:'Internal Server Error', 503:'Service Unavailable'}[status]
        headers += [('Content-Length', str(len(body))), ('X-Content-Type-Options','nosniff'), ('Referrer-Policy','no-referrer')]
        if env.get('PATH_INFO') == '/preview':
            headers += [('Cache-Control','no-store'), ('Content-Security-Policy', "sandbox allow-scripts; default-src https: data: 'unsafe-inline'; base-uri 'none'; form-action 'none'")]
        elif not env.get('PATH_INFO','').startswith('/public/'):
            headers += [('Cache-Control','no-store'), ('X-Frame-Options','DENY'), ('Cross-Origin-Resource-Policy','same-origin'), ('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")]
        if self.secure:
            headers.append(('Strict-Transport-Security', 'max-age=31536000'))
        start(f'{status} {reason}', headers)
        return [body]

    @staticmethod
    def json(status, payload):
        return status, [('Content-Type', 'application/json; charset=utf-8')], json.dumps(payload, ensure_ascii=False).encode()

    def session(self, env):
        cookie = SimpleCookie()
        try:
            cookie.load(env.get('HTTP_COOKIE',''))
            raw = cookie['atg_admin'].value
        except Exception:
            return None
        if len(raw) > 128:
            return None
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with self.db() as db:
            return db.execute('SELECT * FROM sessions WHERE id=? AND expires>?', (digest, time.time())).fetchone()

    def logged_in(self):
        raw = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        digest = hashlib.sha256(raw.encode()).hexdigest()
        with self.db() as db:
            db.execute('DELETE FROM sessions WHERE expires<=?', (time.time(),))
            db.execute('INSERT INTO sessions VALUES (?,?,?)', (digest, csrf, time.time()+SESSION_TTL))
        status, headers, body = self.json(200, {'authenticated': True, 'csrf': csrf})
        headers.append(('Set-Cookie', self.cookie(raw)))
        return status, headers, body

    def cookie(self, raw, expired=False):
        return f'atg_admin={raw}; Path=/admin; HttpOnly; SameSite=Strict; Max-Age={0 if expired else SESSION_TTL}' + ('; Secure' if self.secure else '')

    @staticmethod
    def password_hash(password, salt):
        return hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), 600_000).hex()

    def attempt(self, env):
        # Only trust the address supplied by the WSGI server, never arbitrary forwarded headers.
        key = hashlib.sha256(env.get('REMOTE_ADDR', 'unknown').encode()).hexdigest()
        now = time.time()
        with self.db() as db:
            db.execute('DELETE FROM attempts WHERE until<?', (now,))
            row = db.execute('SELECT count FROM attempts WHERE key=?', (key,)).fetchone()
            if row and row['count'] >= 10:
                return False
            db.execute('INSERT INTO attempts VALUES (?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1', (key, now+900))
        return True

    @staticmethod
    def validate_settings(value):
        if not isinstance(value, dict) or set(value) != set(SLOTS):
            raise ValueError()
        result = {}
        for slot in SLOTS:
            entry = value[slot]
            if not isinstance(entry, dict) or set(entry) != {'code', 'enabled'} or type(entry['enabled']) is not bool or not isinstance(entry['code'], str):
                raise ValueError()
            if len(entry['code'].encode()) > 65_536:
                raise ValueError()
            result[slot] = entry
        return result

    def dispatch(self, env):
        path, method = env.get('PATH_INFO','/'), env.get('REQUEST_METHOD','GET')
        if path == '/healthz' and method == 'GET':
            with self.db() as db:
                db.execute('SELECT 1').fetchone()
            return self.json(200, {'ok': True})
        if path == '/' and method == 'GET':
            return 303, [('Location','/admin/')], b''
        if path == '/preview' and method == 'GET':
            # The CSP sandbox gives this document an opaque origin, isolating custom code from admin sessions.
            origin = json.dumps(self.origin)
            script = 'addEventListener("message",event=>{if(event.source!==parent||event.origin!=='+origin+'||typeof event.data!=="string")return;document.open();document.write(event.data);document.close();},{once:true});'
            page = '<!doctype html><html><head><meta charset="utf-8"></head><body><script>'+script+'</script></body></html>'
            return 200, [('Content-Type','text/html; charset=utf-8')], page.encode()
        if path in ('/admin', '/admin/') and method == 'GET':
            return 200, [('Content-Type','text/html; charset=utf-8')], (ROOT/'admin.html').read_bytes()
        if path in ('/admin/app.js', '/admin/style.css') and method == 'GET':
            name = path.rsplit('/',1)[1]
            mime = 'application/javascript' if name.endswith('.js') else 'text/css'
            return 200, [('Content-Type', mime+'; charset=utf-8')], (ROOT/name).read_bytes()
        if path.startswith('/public/snippet/') and method == 'GET':
            slot = path.rsplit('/',1)[1].removesuffix('.js')
            if slot not in SLOTS or not path.endswith('.js'):
                return self.json(404, {'error':'找不到頁面。'})
            with self.db() as db:
                row = db.execute('SELECT live FROM settings WHERE id=1').fetchone()
            entry = json.loads(row['live'])[slot]
            # Parser-blocking scripts in the separate public site preserve exact insertion order.
            code = entry['code'] if entry['enabled'] else ''
            body = ('/* Managed site snippet */\nif(document.readyState === "loading")document.write('+json.dumps(code)+');\n').encode()
            return 200, [('Content-Type','application/javascript; charset=utf-8'), ('Cache-Control','no-store'), ('Cross-Origin-Resource-Policy','cross-origin')], body
        if not path.startswith('/admin/api/'):
            return self.json(404, {'error':'找不到頁面。'})
        session = self.session(env)
        if path == '/admin/api/session' and method == 'GET':
            with self.db() as db:
                setup_required = db.execute('SELECT 1 FROM account').fetchone() is None
            return self.json(200, {'authenticated': bool(session), 'csrf': session['csrf'] if session else None, 'setupRequired':setup_required, 'setupAvailable':len(self.setup_token)>=32})
        if method not in ('GET', 'POST'):
            return self.json(405, {'error':'不支援的操作。'})
        data = {}
        if method == 'POST':
            if env.get('HTTP_ORIGIN') != self.origin or env.get('HTTP_SEC_FETCH_SITE') == 'cross-site':
                return self.json(403, {'error':'請從後台頁面操作。'})
            if env.get('CONTENT_TYPE','').split(';')[0] != 'application/json':
                return self.json(400, {'error':'需要 JSON 資料。'})
            length = int(env.get('CONTENT_LENGTH') or 0)
            if length < 0 or length > MAX_BODY:
                return self.json(413, {'error':'代碼過長。'})
            data = json.loads(env['wsgi.input'].read(length) or b'{}')
            if not isinstance(data, dict):
                raise ValueError()
        if path in ('/admin/api/login','/admin/api/setup') and method == 'POST':
            if not self.attempt(env):
                return self.json(429, {'error':'嘗試次數過多，請在 15 分鐘後再試。'})
            password = data.get('password', '')
            if not isinstance(password, str) or not 12 <= len(password) <= 256:
                return self.json(400, {'error':'密碼需為 12 至 256 個字元。'})
            if path.endswith('/setup'):
                token = data.get('token','')
                if len(self.setup_token)<32 or not isinstance(token,str) or not hmac.compare_digest(token, self.setup_token):
                    return self.json(403, {'error':'啟用碼不正確。'})
                salt = secrets.token_hex(32)
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if db.execute('SELECT 1 FROM account').fetchone():
                        return self.json(409, {'error':'已建立管理員，請登入。'})
                    db.execute('INSERT INTO account VALUES (1,?,?)', (salt,self.password_hash(password,salt)))
                return self.logged_in()
            with self.db() as db:
                account = db.execute('SELECT * FROM account WHERE id=1').fetchone()
            salt = account['salt'] if account else '00'*32
            digest = self.password_hash(password,salt)
            if not account or not hmac.compare_digest(account['password'],digest):
                return self.json(401, {'error':'密碼不正確。'})
            return self.logged_in()
        if not session:
            return self.json(401, {'error':'請先登入後台。'})
        if method == 'POST' and not hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN',''), session['csrf']):
            return self.json(403, {'error':'驗證已失效，請重新登入。'})
        if path == '/admin/api/logout' and method == 'POST':
            with self.db() as db:
                db.execute('DELETE FROM sessions WHERE id=?', (session['id'],))
            result = self.json(200, {'ok':True})
            result[1].append(('Set-Cookie', self.cookie('',expired=True)))
            return result
        if path == '/admin/api/settings' and method == 'GET':
            with self.db() as db:
                row = db.execute('SELECT * FROM settings WHERE id=1').fetchone()
                history = db.execute('SELECT id, created FROM history ORDER BY id DESC LIMIT 20').fetchall()
            return self.json(200, {'revision':row['revision'],'draft':json.loads(row['draft']),'live':json.loads(row['live']),'updated':row['updated'],'history':[dict(item) for item in history], 'publicSite':os.environ.get('PUBLIC_SITE_ORIGIN','https://atg-demo-site.onrender.com')})
        if path in ('/admin/api/draft','/admin/api/publish','/admin/api/rollback') and method == 'POST':
            with self.db() as db:
                db.execute('BEGIN IMMEDIATE')
                row = db.execute('SELECT * FROM settings WHERE id=1').fetchone()
                if type(data.get('revision')) is not int or data['revision'] != row['revision']:
                    return self.json(409, {'error':'其他視窗已修改設定，請重新載入後再操作。'})
                if path.endswith('/rollback'):
                    entry = db.execute('SELECT content FROM history WHERE id=?', (data.get('id'),)).fetchone()
                    if not entry:
                        return self.json(404, {'error':'找不到該版本。'})
                    value = entry['content']
                else:
                    value = json.dumps(self.validate_settings(data.get('settings')), ensure_ascii=False)
                if path.endswith('/draft') or path.endswith('/rollback'):
                    db.execute('UPDATE settings SET draft=?,revision=revision+1 WHERE id=1', (value,))
                else:
                    now = time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())
                    # Store both the previous and new live versions so the first publish is reversible.
                    if not db.execute('SELECT 1 FROM history').fetchone():
                        db.execute('INSERT INTO history(content,created) VALUES (?,?)', (row['live'],'初始空白設定'))
                    db.execute('INSERT INTO history(content,created) VALUES (?,?)', (value,now))
                    db.execute('UPDATE settings SET draft=?,live=?,updated=?,revision=revision+1 WHERE id=1', (value,value,now))
                    db.execute('DELETE FROM history WHERE id NOT IN (SELECT id FROM history ORDER BY id DESC LIMIT 20)')
            return self.json(200, {'ok':True})
        return self.json(404, {'error':'找不到操作。'})


def create_app():
    return Application()
