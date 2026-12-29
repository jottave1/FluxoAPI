"""Verified registration, revocable JWT sessions and a durable mail outbox."""
import hashlib
import os
import secrets
import time

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from core import DEMO, ROOT, database, initialize, limit, queue_mail
from platform_app import create_app

NAME=os.getenv('APPLICATION_NAME','ChaveMail')
AUTOMATION=NAME=='FluxoAPI'
TTL=600 if AUTOMATION else 300
HASHER=PasswordHasher()
SCHEMA='''
CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY,name TEXT,email TEXT UNIQUE,password TEXT,code_hash TEXT,expires INTEGER,attempts INTEGER DEFAULT 0,sent_at INTEGER,user_id INTEGER);
CREATE TABLE IF NOT EXISTS identities(user_id INTEGER PRIMARY KEY REFERENCES users(id),active INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS jwt_sessions(id TEXT PRIMARY KEY,user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,refresh_hash TEXT,expires INTEGER);
CREATE TABLE IF NOT EXISTS templates(id INTEGER PRIMARY KEY,owner INTEGER REFERENCES users(id),name TEXT,subject TEXT,body TEXT);
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY,email TEXT,action TEXT,created INTEGER);
'''
KEY=None


def now(): return int(time.time())


def seed():
    global KEY
    initialize(SCHEMA)
    value=os.getenv('JWT_SECRET')
    if value and len(value)<32: raise RuntimeError('JWT_SECRET precisa ter pelo menos 32 caracteres.')
    if not value:
        path=ROOT/'data'/'.jwt-key'
        if not path.exists():
            path.parent.mkdir(parents=True,exist_ok=True)
            try:
                with path.open('x',encoding='utf-8') as stream: stream.write(secrets.token_urlsafe(64))
            except FileExistsError: pass
        value=path.read_text(encoding='utf-8')
    KEY=value


app=create_app(NAME,seed,accounts=False)


class Register(BaseModel):
    name:str=Field(min_length=2,max_length=80)
    email:str=Field(min_length=3,max_length=200,pattern=r'^[^\s@]+@[^\s@]+\.[^\s@]+$')
    password:str=Field(min_length=10,max_length=200)


class Login(BaseModel):
    email:str=Field(max_length=200)
    password:str=Field(max_length=200)


class Verify(BaseModel):
    ticket:str=Field(min_length=20,max_length=100)
    code:str=Field(min_length=6,max_length=6,pattern=r'^\d{6}$')


class Ticket(BaseModel):
    ticket:str=Field(min_length=20,max_length=100)


def code_hash(ticket,code): return hashlib.sha256((ticket+':'+code).encode()).hexdigest()


def event(db,email,action): db.execute('INSERT INTO activity(email,action,created) VALUES(?,?,?)',(email,action,now()))


@app.post('/api/register')
def register(body:Register):
    email=body.email.strip().lower()
    if not any(c.isalpha() for c in body.password) or not any(c.isdigit() for c in body.password): raise HTTPException(422,'Use ao menos uma letra e um número na senha.')
    hashed=HASHER.hash(body.password)
    ticket=secrets.token_urlsafe(32);code=f'{secrets.randbelow(1000000):06d}'
    with database(True) as db:
        limit(db,'registration',30)
        limit(db,'registration:'+hashlib.sha256(email.encode()).hexdigest(),4,600)
        if db.execute('SELECT id FROM users WHERE email=?',(email,)).fetchone(): raise HTTPException(409,'Este e-mail já foi cadastrado.')
        if db.execute('SELECT id FROM pending WHERE email=?',(email,)).fetchone(): raise HTTPException(409,'Existe um cadastro pendente. Use o reenvio de código.')
        uid=None
        if AUTOMATION:
            uid=db.execute('INSERT INTO users(name,email,password) VALUES(?,?,?)',(body.name,email,hashed)).lastrowid
            db.execute('INSERT INTO identities VALUES(?,0)',(uid,))
        db.execute('INSERT INTO pending(id,name,email,password,code_hash,expires,sent_at,user_id) VALUES(?,?,?,?,?,?,?,?)',(ticket,body.name.strip(),email,hashed,code_hash(ticket,code),now()+TTL,now(),uid))
        queue_mail(db,email,NAME+' · confirme seu e-mail',f'Seu código é {code}. Ele expira em {TTL//60} minutos. Se você não solicitou este cadastro, ignore esta mensagem.')
        event(db,email,'cadastro_pendente')
    return {'ticket':ticket,'expires_in':TTL,'demo':DEMO,'message':'Código colocado na fila de envio.'}


@app.post('/api/resend')
def resend(body:Ticket):
    with database(True) as db:
        row=db.execute('SELECT * FROM pending WHERE id=?',(body.ticket,)).fetchone()
        if not row: return {'message':'Se houver um cadastro pendente, um código será enviado.'}
        if now()-row['sent_at']<30: raise HTTPException(429,'Aguarde 30 segundos antes de reenviar.')
        limit(db,'resend:'+body.ticket,5,3600)
        code=f'{secrets.randbelow(1000000):06d}'
        db.execute('UPDATE pending SET code_hash=?,expires=?,attempts=0,sent_at=? WHERE id=?',(code_hash(body.ticket,code),now()+TTL,now(),body.ticket))
        queue_mail(db,row['email'],NAME+' · novo código',f'Seu novo código é {code}. O código anterior não é mais válido.')
        event(db,row['email'],'codigo_reenviado')
    return {'message':'Se houver um cadastro pendente, um código será enviado.'}


def token_pair(db,uid,sid=None):
    sid=sid or secrets.token_urlsafe(24)
    refresh=secrets.token_urlsafe(48)
    db.execute('INSERT INTO jwt_sessions VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET refresh_hash=excluded.refresh_hash,expires=excluded.expires',(sid,uid,hashlib.sha256(refresh.encode()).hexdigest(),now()+7*86400))
    token=jwt.encode({'sub':str(uid),'sid':sid,'iat':now(),'exp':now()+900,'iss':NAME,'aud':NAME},KEY,algorithm='HS256')
    return {'access_token':token,'refresh_token':sid+'.'+refresh,'token_type':'bearer','expires_in':900}


@app.post('/api/verify')
def verify(body:Verify):
    error=None;result=None
    with database(True) as db:
        row=db.execute('SELECT * FROM pending WHERE id=?',(body.ticket,)).fetchone()
        if not row: error='Cadastro pendente não encontrado.'
        elif row['expires']<now(): error='O código expirou. Solicite um novo.'
        elif row['attempts']>=5: error='Código bloqueado. Solicite um novo.'
        elif not secrets.compare_digest(row['code_hash'],code_hash(body.ticket,body.code)):
            db.execute('UPDATE pending SET attempts=attempts+1 WHERE id=?',(body.ticket,));error='Código incorreto.'
        else:
            uid=row['user_id']
            if not uid:
                uid=db.execute('INSERT INTO users(name,email,password) VALUES(?,?,?)',(row['name'],row['email'],row['password'])).lastrowid
                db.execute('INSERT INTO identities VALUES(?,1)',(uid,))
            else: db.execute('UPDATE identities SET active=1 WHERE user_id=?',(uid,))
            db.execute('DELETE FROM pending WHERE id=?',(body.ticket,))
            event(db,row['email'],'email_confirmado')
            if AUTOMATION: queue_mail(db,row['email'],'Boas-vindas ao '+NAME,f'Olá, {row["name"]}! Sua conta está confirmada. Você já pode explorar as automações.')
            result=token_pair(db,uid)
    if error: raise HTTPException(400,error)
    return result


@app.post('/api/login')
def login(body:Login):
    email=body.email.lower().strip()
    with database(True) as db: limit(db,'login:'+hashlib.sha256(email.encode()).hexdigest())
    with database() as db: row=db.execute('SELECT u.*,i.active FROM users u JOIN identities i ON i.user_id=u.id WHERE u.email=?',(email,)).fetchone()
    valid=False
    if row:
        try: valid=HASHER.verify(row['password'],body.password)
        except VerificationError: pass
    if not valid or not row['active']: raise HTTPException(401,'E-mail ou senha incorretos, ou conta ainda não confirmada.')
    with database(True) as db:
        event(db,email,'login');return token_pair(db,row['id'])


def identity(request,db):
    raw=request.headers.get('authorization','')
    try:
        payload=jwt.decode(raw[7:] if raw.startswith('Bearer ') else '',KEY,algorithms=['HS256'],issuer=NAME,audience=NAME,options={'require':['sub','sid','exp','iat','iss','aud']})
        user=db.execute('SELECT u.* FROM users u JOIN identities i ON i.user_id=u.id JOIN jwt_sessions s ON s.user_id=u.id WHERE u.id=? AND i.active=1 AND s.id=? AND s.expires>?',(int(payload['sub']),payload['sid'],now())).fetchone()
        if not user: raise ValueError()
        return dict(user),payload['sid']
    except (jwt.PyJWTError,ValueError,KeyError,TypeError): raise HTTPException(401,'Sessão inválida ou expirada. Entre novamente.')


class Refresh(BaseModel): refresh_token:str=Field(max_length=250)


@app.post('/api/refresh')
def refresh(body:Refresh):
    try: sid,token=body.refresh_token.split('.',1)
    except ValueError: raise HTTPException(401,'Refresh inválido.')
    with database(True) as db:
        row=db.execute('SELECT * FROM jwt_sessions WHERE id=? AND expires>?',(sid,now())).fetchone()
        if not row or not secrets.compare_digest(row['refresh_hash'],hashlib.sha256(token.encode()).hexdigest()): raise HTTPException(401,'Refresh inválido ou já utilizado.')
        return token_pair(db,row['user_id'],sid)


@app.get('/api/me')
def me(request:Request):
    with database() as db: user,_=identity(request,db)
    return {k:user[k] for k in ['id','name','email']}


@app.post('/api/logout')
def logout(request:Request):
    with database(True) as db:
        _,sid=identity(request,db);db.execute('DELETE FROM jwt_sessions WHERE id=?',(sid,))
    return {'ok':True}


class Profile(BaseModel): name:str=Field(min_length=2,max_length=80)


@app.patch('/api/me')
def edit_me(body:Profile,request:Request):
    with database(True) as db:
        user,_=identity(request,db);db.execute('UPDATE users SET name=? WHERE id=?',(body.name.strip(),user['id']));event(db,user['email'],'perfil_atualizado')
    return {'ok':True}


@app.delete('/api/me')
def delete_me(request:Request):
    with database(True) as db:
        user,_=identity(request,db)
        for table in ['identities','jwt_sessions']: db.execute(f'DELETE FROM {table} WHERE user_id=?',(user['id'],))
        db.execute('DELETE FROM templates WHERE owner=?',(user['id'],))
        db.execute('DELETE FROM sessions WHERE user_id=?',(user['id'],))
        for table in ['mail','activity','pending']: db.execute(f'DELETE FROM {table} WHERE '+('recipient' if table=='mail' else 'email')+'=?',(user['email'],))
        db.execute('DELETE FROM users WHERE id=?',(user['id'],))
    return {'ok':True}


@app.post('/api/demo/inbox')
def preview(body:Ticket):
    if not DEMO: raise HTTPException(404,'Prévia local desativada.')
    with database() as db:
        row=db.execute('SELECT email FROM pending WHERE id=?',(body.ticket,)).fetchone()
        if not row: raise HTTPException(404,'Cadastro pendente não encontrado.')
        return [dict(item) for item in db.execute('SELECT id,subject,body,created FROM mail WHERE recipient=? ORDER BY id DESC LIMIT 5',(row['email'],))]


@app.get('/api/activity')
def activity(request:Request):
    with database() as db:
        user,_=identity(request,db)
        return [dict(row) for row in db.execute('SELECT action,created FROM activity WHERE email=? ORDER BY id DESC LIMIT 50',(user['email'],))]


@app.get('/api/outbox')
def outbox(request:Request):
    with database() as db:
        user,_=identity(request,db)
        return [dict(row) for row in db.execute('SELECT id,subject,body,created,sent,attempts FROM mail WHERE recipient=? ORDER BY id DESC LIMIT 100',(user['email'],))]


class Template(BaseModel):
    name:str=Field(min_length=2,max_length=80)
    subject:str=Field(min_length=2,max_length=150,pattern=r'^[^\r\n]+$')
    body:str=Field(min_length=2,max_length=5000)


@app.get('/api/templates')
def templates(request:Request):
    with database() as db:
        user,_=identity(request,db)
        return [dict(row) for row in db.execute('SELECT * FROM templates WHERE owner=? ORDER BY id DESC',(user['id'],))]


@app.post('/api/templates')
def create_template(body:Template,request:Request):
    with database(True) as db:
        user,_=identity(request,db)
        tid=db.execute('INSERT INTO templates(owner,name,subject,body) VALUES(?,?,?,?)',(user['id'],body.name,body.subject,body.body)).lastrowid
    return {'id':tid}


@app.post('/api/templates/{tid}/send')
def send_template(tid:int,request:Request):
    with database(True) as db:
        user,_=identity(request,db);limit(db,'template-send:'+str(user['id']),10,3600)
        row=db.execute('SELECT * FROM templates WHERE id=? AND owner=?',(tid,user['id'])).fetchone()
        if not row: raise HTTPException(404,'Modelo não encontrado.')
        queue_mail(db,user['email'],row['subject'],row['body'].replace('{{nome}}',user['name']))
        event(db,user['email'],'automacao_disparada')
    return {'ok':True,'message':'Mensagem colocada na fila para o próprio usuário.'}
