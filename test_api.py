import os
import re
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
import core
import identity
import server


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();core.DB_PATH=Path(self.temp.name)/'test.db'
        os.environ['JWT_SECRET']='test-only-secret-that-is-longer-than-thirty-two-characters'
        self.ctx=TestClient(server.app);self.client=self.ctx.__enter__()
        self.body={'name':'Ana','email':'ana@example.com','password':'Minha-senha-2026!'}
    def tearDown(self):self.ctx.__exit__(None,None,None);self.temp.cleanup()
    def pending(self,email=None):
        body={**self.body,**({'email':email} if email else {})}
        response=self.client.post('/api/register',json=body);self.assertEqual(response.status_code,200,response.text)
        ticket=response.json()['ticket'];mail=self.client.post('/api/demo/inbox',json={'ticket':ticket}).json()[0]
        code=re.search(r'\b\d{6}\b',mail['body'])[0];return ticket,code
    def verified(self,email=None):
        ticket,code=self.pending(email);reply=self.client.post('/api/verify',json={'ticket':ticket,'code':code});self.assertEqual(reply.status_code,200,reply.text);return reply.json()
    def header(self,tokens):return {'Authorization':'Bearer '+tokens['access_token']}
    def test_account_lifecycle_and_token_rotation(self):
        ticket,code=self.pending()
        self.assertEqual(self.client.post('/api/login',json=self.body).status_code,401)
        with core.database() as db:
            expected=1 if identity.AUTOMATION else 0
            self.assertEqual(db.execute('SELECT count(*) FROM users').fetchone()[0],expected)
        result=self.client.post('/api/verify',json={'ticket':ticket,'code':code}).json();headers=self.header(result)
        self.assertEqual(self.client.get('/api/me',headers=headers).json()['email'],self.body['email'])
        renewed=self.client.post('/api/refresh',json={'refresh_token':result['refresh_token']})
        self.assertEqual(renewed.status_code,200)
        self.assertEqual(self.client.post('/api/refresh',json={'refresh_token':result['refresh_token']}).status_code,401)
        self.assertEqual(self.client.post('/api/register',json=self.body).status_code,409)
        self.client.post('/api/logout',headers=self.header(renewed.json()))
        self.assertEqual(self.client.get('/api/me',headers=headers).status_code,401)
    def test_wrong_codes_lock_persistently(self):
        ticket,code=self.pending();wrong='000001' if code!='000001' else '000002'
        for _ in range(5):self.assertEqual(self.client.post('/api/verify',json={'ticket':ticket,'code':wrong}).status_code,400)
        self.assertEqual(self.client.post('/api/verify',json={'ticket':ticket,'code':code}).status_code,400)
        with core.database() as db:self.assertEqual(db.execute('SELECT attempts FROM pending WHERE id=?',(ticket,)).fetchone()[0],5)
    def test_expiry_resend_invalidates_old_code(self):
        ticket,old=self.pending()
        with core.database(True) as db:db.execute('UPDATE pending SET expires=0,sent_at=0 WHERE id=?',(ticket,))
        self.assertEqual(self.client.post('/api/verify',json={'ticket':ticket,'code':old}).status_code,400)
        self.assertEqual(self.client.post('/api/resend',json={'ticket':ticket}).status_code,200)
        preview=self.client.post('/api/demo/inbox',json={'ticket':ticket}).json()[0]
        new=re.search(r'\b\d{6}\b',preview['body'])[0]
        self.assertEqual(self.client.post('/api/verify',json={'ticket':ticket,'code':new}).status_code,200)
    def test_profiles_and_outboxes_are_isolated(self):
        first=self.verified();second=self.verified('other@example.com')
        headers=self.header(first)
        self.client.patch('/api/me',headers=headers,json={'name':'Ana editada'})
        self.assertEqual(self.client.get('/api/me',headers=self.header(second)).json()['name'],'Ana')
        self.assertEqual(self.client.get('/api/me',headers={'Authorization':'Bearer invalid'}).status_code,401)
        tid=self.client.post('/api/templates',headers=headers,json={'name':'Aviso','subject':'Olá','body':'Olá {{nome}}!'}).json()['id']
        self.assertEqual(self.client.post(f'/api/templates/{tid}/send',headers=self.header(second)).status_code,404)
        self.assertEqual(self.client.post(f'/api/templates/{tid}/send',headers=headers).status_code,200)
        outbox=self.client.get('/api/outbox',headers=headers).json()
        self.assertTrue(any('Ana editada' in row['body'] for row in outbox))
        self.assertEqual(self.client.delete('/api/me',headers=headers).status_code,200)
        self.assertEqual(self.client.get('/api/me',headers=headers).status_code,401)
        self.assertEqual(self.client.get('/api/me',headers=self.header(second)).status_code,200)
    def test_welcome_is_queued_only_after_verification(self):
        ticket,code=self.pending()
        with core.database() as db:self.assertEqual(db.execute('SELECT count(*) FROM mail').fetchone()[0],1)
        self.client.post('/api/verify',json={'ticket':ticket,'code':code})
        with core.database() as db:self.assertEqual(db.execute('SELECT count(*) FROM mail').fetchone()[0],2 if identity.AUTOMATION else 1)


if __name__=='__main__':unittest.main()
