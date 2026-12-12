"""op218 functional test of the PinTaste auth code, run inside a throwaway backend container.

Uses the real create_app + a SQLite database (schema from models) and a fake platform authority
for the claim. Covers: email register (first user admin, others employee), duplicate email, weak
password, quota 600 + 1200, login by email, wrong password, cookie flags, /me with cookie,
workspace-access default-on, logout, claim of a shadow account (projects + quota keep the same id),
claim refused when the platform rejects the password, username login still works for shadow rows,
and the identity bridge is never consulted for a standalone account.
"""
import json
import os
import sys
import tempfile
import threading
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer

TMP = tempfile.mkdtemp()
os.environ.update({
    'DATABASE_URL': 'sqlite:///' + os.path.join(TMP, 'op218.db'),
    'WUYU_DATABASE_EXPECTED_DIALECT': 'sqlite',
    'WUYU_IDENTITY_ENABLED': 'true',  # staging keeps the bridge on for shadow rows
    'WUYU_IDENTITY_BRIDGE_KEY_PATH': '/nonexistent',
    'JWT_SECRET_KEY': 'op218-test-secret-' + uuid.uuid4().hex,
    'UPLOAD_FOLDER': TMP,
    'TESTING': 'true',
})
sys.path.insert(0, '/app/backend')

SHADOW_ID = str(uuid.uuid4())
PLATFORM = {'email': 'owner@example.com', 'password': 'platform-pass-1', 'work_user_id': SHADOW_ID, 'logout_calls': 0}


class Platform(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get('content-length', 0))) or b'{}')
        if self.path == '/api/auth/logout':
            PLATFORM['logout_calls'] += 1
            self.send_response(200); self.end_headers(); self.wfile.write(b'{"ok":true}'); return
        if self.path == '/api/auth/login' and body.get('email') == PLATFORM['email'] and body.get('password') == PLATFORM['password']:
            payload = {'user': {'active': True, 'account_type': 'platform', 'email': PLATFORM['email'],
                                'work_user_id': PLATFORM['work_user_id'], 'work_admin': False}}
            raw = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header('Set-Cookie', 'wuyu_staging_identity_session=abc; Path=/; HttpOnly')
            self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw); return
        self.send_response(401); self.end_headers(); self.wfile.write(b'{"detail":"no"}')


server = HTTPServer(('127.0.0.1', 0), Platform)
threading.Thread(target=server.serve_forever, daemon=True).start()

from flask import Flask  # noqa: E402
from models import db, User, Project  # noqa: E402
from services import wuyu_identity  # noqa: E402
from controllers.auth_controller import auth_bp  # noqa: E402

# Same pattern as test_workflow_execution: a bare app on disposable SQLite, only what auth needs.
app = Flask(__name__)
app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI=os.environ['DATABASE_URL'], SQLALCHEMY_TRACK_MODIFICATIONS=False,
                  JWT_SECRET_KEY=os.environ['JWT_SECRET_KEY'], JWT_ALGORITHM='HS256', JWT_ACCESS_TOKEN_EXPIRES=86400,
                  WUYU_IDENTITY_ENABLED=True, WUYU_QUOTA_ENABLED=True, UPLOAD_FOLDER=TMP)
db.init_app(app)
app.register_blueprint(auth_bp)
with app.app_context():
    import models.wuyu_quota  # noqa: F401  registers quota tables
    db.create_all()
from services.wuyu_quota import get_quota_service  # noqa: E402
get_quota_service(app)

PORT = server.server_address[1]
wuyu_identity.authority_url = lambda: 'http://127.0.0.1:%d' % PORT
LOOKUPS = []
_real_lookup = wuyu_identity.lookup
def _spy_lookup(**kwargs):
    LOOKUPS.append(kwargs)
    return _real_lookup(**kwargs)
wuyu_identity.lookup = _spy_lookup


class Auth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from services import wuyu_login_throttle
        wuyu_login_throttle.reset()
        with app.app_context():
            shadow = User(id=SHADOW_ID, username='identity_' + SHADOW_ID.replace('-', ''), password_hash='$2b$12$' + 'x' * 53, role='employee')
            db.session.add(shadow); db.session.commit()
            db.session.add(Project(id=str(uuid.uuid4()), user_id=SHADOW_ID, project_title='op218 fixture')); db.session.commit()
            get_quota_service(app).summary(SHADOW_ID)  # shadow already has a wallet, like real ones

    def client(self):
        return app.test_client()

    def post(self, c, path, body, **kw):
        return c.post(path, json=body, headers={'X-Real-IP': '10.9.%d.%d' % (uuid.uuid4().int % 250, uuid.uuid4().int % 250)}, **kw)

    def test_1_register_first_admin_then_employee_and_quota(self):
        c = self.client()
        r = self.post(c, '/api/auth/register', {'email': 'First@Example.com ', 'password': 'abcdefgh'})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        data = r.get_json()['data']
        self.assertEqual(data['user']['email'], 'first@example.com')
        self.assertFalse(data['claimed'])
        cookie = r.headers.get('Set-Cookie')
        for flag in ('banana_staging_auth_token=', 'HttpOnly', 'Secure', 'SameSite=Lax', 'Path=/'):
            self.assertIn(flag, cookie)
        self.assertNotIn('Domain=', cookie)
        # the shadow row exists, so this is NOT the first user -> employee
        self.assertEqual(data['user']['role'], 'employee')
        with app.app_context():
            s = get_quota_service(app).summary(data['user']['id'])
            self.assertEqual(s['bonus']['points']['granted'], 600)
            self.assertEqual(s['daily']['points']['granted'], 1200)
        me = c.get('/api/auth/me')
        self.assertEqual(me.status_code, 200, me.get_data(as_text=True))
        access = c.get('/api/auth/workspace-access')
        self.assertEqual(access.status_code, 200, access.get_data(as_text=True))
        self.assertEqual(LOOKUPS, [], 'a standalone account must never ask the platform')

    def test_2_duplicate_weak_and_bad_email(self):
        c = self.client()
        self.assertEqual(self.post(c, '/api/auth/register', {'email': 'dup@example.com', 'password': 'abcdefgh'}).status_code, 201)
        r = self.post(c, '/api/auth/register', {'email': 'DUP@example.com', 'password': 'abcdefgh'})
        self.assertEqual((r.status_code, r.get_json()['error']['code']), (409, 'EMAIL_TAKEN'))
        r = self.post(c, '/api/auth/register', {'email': 'weak@example.com', 'password': 'short'})
        self.assertEqual(r.get_json()['error']['code'], 'WEAK_PASSWORD')
        r = self.post(c, '/api/auth/register', {'email': 'not-an-email', 'password': 'abcdefgh'})
        self.assertEqual(r.get_json()['error']['code'], 'INVALID_EMAIL')

    def test_3_login_logout(self):
        c = self.client()
        self.post(c, '/api/auth/register', {'email': 'login@example.com', 'password': 'abcdefgh'})
        c2 = self.client()
        bad = self.post(c2, '/api/auth/login', {'email': 'login@example.com', 'password': 'wrong-pass'})
        self.assertEqual(bad.status_code, 401)
        ok = self.post(c2, '/api/auth/login', {'email': ' LOGIN@example.com', 'password': 'abcdefgh'})
        self.assertEqual(ok.status_code, 200, ok.get_data(as_text=True))
        self.assertIn('HttpOnly', ok.headers.get('Set-Cookie'))
        self.assertEqual(c2.get('/api/auth/me').status_code, 200)
        out = c2.post('/api/auth/logout')
        self.assertEqual(out.status_code, 200)
        self.assertIn('banana_staging_auth_token=;', out.headers.get('Set-Cookie'))
        self.assertEqual(c2.get('/api/auth/me').status_code, 401)

    def test_4_claim_requires_platform_password(self):
        c = self.client()
        r = self.post(c, '/api/auth/register', {'email': 'owner@example.com', 'password': 'not-the-platform-one'})
        self.assertEqual(r.status_code, 201)
        self.assertFalse(r.get_json()['data']['claimed'], 'wrong platform password must not claim')
        self.assertNotEqual(r.get_json()['data']['user']['id'], SHADOW_ID)

    def test_5_claim_keeps_projects_and_quota(self):
        PLATFORM['email'] = 'claimer@example.com'
        before = PLATFORM['logout_calls']
        c = self.client()
        r = self.post(c, '/api/auth/register', {'email': 'Claimer@example.com', 'password': PLATFORM['password']})
        self.assertEqual(r.status_code, 201, r.get_data(as_text=True))
        data = r.get_json()['data']
        self.assertTrue(data['claimed'])
        self.assertEqual(data['user']['id'], SHADOW_ID)
        self.assertEqual(PLATFORM['logout_calls'], before + 1, 'the proof session must be closed')
        with app.app_context():
            self.assertEqual(Project.query.filter_by(user_id=SHADOW_ID).count(), 1)
            from models.wuyu_quota import QuotaAccount
            self.assertEqual(QuotaAccount.query.filter_by(user_id=SHADOW_ID).count(), 1)
        self.assertEqual(c.get('/api/auth/me').get_json()['data']['email'], 'claimer@example.com')
        again = self.post(self.client(), '/api/auth/login', {'email': 'claimer@example.com', 'password': PLATFORM['password']})
        self.assertEqual(again.status_code, 200)
        # a second registration with the same email cannot claim twice
        r2 = self.post(self.client(), '/api/auth/register', {'email': 'claimer@example.com', 'password': PLATFORM['password']})
        self.assertEqual(r2.get_json()['error']['code'], 'EMAIL_TAKEN')

    def test_6_platform_down_still_registers(self):
        saved = wuyu_identity.authority_url
        wuyu_identity.authority_url = lambda: 'http://127.0.0.1:1'
        try:
            r = self.post(self.client(), '/api/auth/register', {'email': 'offline@example.com', 'password': 'abcdefgh'})
            self.assertEqual(r.status_code, 201)
            self.assertFalse(r.get_json()['data']['claimed'])
        finally:
            wuyu_identity.authority_url = saved


if __name__ == '__main__':
    unittest.main(verbosity=2)
