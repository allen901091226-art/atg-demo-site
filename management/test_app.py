import io
import json
import tempfile
import unittest
from app import Application, empty_settings
from integrate import integrate


class AdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.app=Application(self.tmp.name,'https://admin.example','t'*40)
        self.cookie=''
        self.csrf=''

    def tearDown(self):
        self.tmp.cleanup()

    def call(self,path,body=None,origin='https://admin.example',csrf=None):
        raw=json.dumps(body).encode() if body is not None else b''
        env={'PATH_INFO':path,'REQUEST_METHOD':'POST' if body is not None else 'GET','HTTP_ORIGIN':origin,'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),'REMOTE_ADDR':'127.0.0.1','HTTP_COOKIE':self.cookie,'HTTP_X_CSRF_TOKEN':self.csrf if csrf is None else csrf}
        result={}
        def start(status,headers): result.update(status=int(status.split()[0]),headers=dict(headers))
        output=b''.join(self.app(env,start));result['body']=output
        if 'Set-Cookie' in result['headers']:self.cookie=result['headers']['Set-Cookie'].split(';')[0]
        if result['headers'].get('Content-Type','').startswith('application/json'):
            result['json']=json.loads(output)
        return result

    def setup(self):
        result=self.call('/admin/api/setup',{'token':'t'*40,'password':'Example password 123!'})
        self.assertEqual(result['status'],200)
        self.csrf=result['json']['csrf']
        return result

    def test_login_and_logout_protect_settings(self):
        self.assertEqual(self.call('/admin/api/settings')['status'],401)
        result=self.setup()
        self.assertIn('HttpOnly',result['headers']['Set-Cookie'])
        self.assertIn('Secure',result['headers']['Set-Cookie'])
        self.assertIn('SameSite=Strict',result['headers']['Set-Cookie'])
        self.assertEqual(self.call('/admin/api/settings')['status'],200)
        self.assertEqual(self.call('/admin/api/logout',{})['status'],200)
        self.assertEqual(self.call('/admin/api/settings')['status'],401)
        self.assertEqual(self.call('/admin/api/login',{'password':'Wrong password 123'})['status'],401)
        self.assertEqual(self.call('/admin/api/login',{'password':'Example password 123!'})['status'],200)

    def test_setup_is_once_and_password_hashed(self):
        self.assertEqual(self.call('/admin/api/setup',{'token':'wrong','password':'Example password 123!'})['status'],403)
        self.setup()
        self.assertEqual(self.call('/admin/api/setup',{'token':'t'*40,'password':'Another password 123'})['status'],409)
        with self.app.db() as db:
            saved=db.execute('SELECT password FROM account').fetchone()[0]
        self.assertNotEqual(saved,'Example password 123!')

    def test_cross_origin_and_csrf_rejected(self):
        self.assertEqual(self.call('/admin/api/login',{'password':'Example password 123!'},origin='https://atg-demo-site.onrender.com')['status'],403)
        self.setup()
        data={'revision':0,'settings':empty_settings()}
        self.assertEqual(self.call('/admin/api/publish',data,csrf='wrong')['status'],403)
        self.assertEqual(self.call('/admin/api/publish',data,origin='https://evil.example')['status'],403)

    def test_draft_publish_persist_and_rollback(self):
        self.setup()
        settings=empty_settings()
        settings['head']={'enabled':True,'code':'<meta name="example" content="ok">'}
        self.assertEqual(self.call('/admin/api/draft',{'revision':0,'settings':settings})['status'],200)
        self.assertNotIn(b'meta name',self.call('/public/snippet/head.js')['body'])
        self.assertEqual(self.call('/admin/api/publish',{'revision':0,'settings':settings})['status'],409)
        self.assertEqual(self.call('/admin/api/publish',{'revision':1,'settings':settings})['status'],200)
        script=self.call('/public/snippet/head.js')['body'].decode()
        self.assertIn('document.write',script)
        self.assertIn('example',script)
        state=self.call('/admin/api/settings')['json']
        self.assertEqual(len(state['history']),2)
        self.assertEqual(self.call('/admin/api/rollback',{'revision':state['revision'],'id':state['history'][-1]['id']})['status'],200)
        state=self.call('/admin/api/settings')['json']
        self.assertEqual(state['draft'],empty_settings())
        self.assertIn('example',self.call('/public/snippet/head.js')['body'].decode())
        self.app=Application(self.tmp.name,'https://admin.example','t'*40)
        self.assertEqual(self.call('/admin/api/settings')['json']['live'],settings)
        self.assertEqual(self.call('/admin/api/publish',{'revision':state['revision'],'settings':empty_settings()})['status'],200)
        self.assertNotIn('example',self.call('/public/snippet/head.js')['body'].decode())

    def test_bad_schema_and_limits(self):
        self.setup()
        self.assertEqual(self.call('/admin/api/draft',{'revision':0,'settings':{}})['status'],400)
        settings=empty_settings();settings['head']['code']='a'*65537
        self.assertEqual(self.call('/admin/api/draft',{'revision':0,'settings':settings})['status'],400)
        self.assertEqual(self.call('/public/snippet/no.js')['status'],404)
        self.assertEqual(self.call('/admin/../app.py')['status'],404)

    def test_rate_limit(self):
        for _ in range(10):
            self.assertEqual(self.call('/admin/api/login',{'password':'wrong password 123'})['status'],401)
        self.assertEqual(self.call('/admin/api/login',{'password':'wrong password 123'})['status'],429)

    def test_preview_is_sandboxed_and_no_admin_code_injection(self):
        response=self.call('/preview')
        self.assertIn('sandbox allow-scripts',response['headers']['Content-Security-Policy'])
        self.assertNotIn('allow-same-origin',response['headers']['Content-Security-Policy'])
        self.assertIn('event.origin!=="https://admin.example"',response['body'].decode())
        self.assertIn("script-src 'self'",self.call('/admin/')['headers']['Content-Security-Policy'])
        self.assertNotIn('Access-Control-Allow-Origin',self.call('/admin/api/session')['headers'])

    def test_integration_preserves_existing_page(self):
        from pathlib import Path
        import re
        original=Path('index.html').read_text()
        result=integrate(original,'https://admin.example')
        self.assertEqual(len(re.findall('data-atg-managed=',result)),3)
        stripped=re.sub(r'<script data-atg-managed="[^"]+" src="[^"]+"></script>\n?', '', result)
        self.assertEqual(stripped.replace('<body>\n\n','<body>\n'),original)
        with self.assertRaises(ValueError):integrate(result,'https://admin.example')
        with self.assertRaises(ValueError):integrate(original,'https://admin.example/x')


if __name__ == '__main__':unittest.main()
