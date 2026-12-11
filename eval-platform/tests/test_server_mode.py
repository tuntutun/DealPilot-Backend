"""Server deployment mode: Feishu SSO gate and environment-only model keys."""
import sys, urllib.parse
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from fastapi.testclient import TestClient
import store as db, jobs, models, app, auth

TENANT = 'tenant-allowed'


@pytest.fixture
def data(tmp_path, monkeypatch):
    root = tmp_path / 'archive'; scope = root / '优惠核价评测'; d = scope / '平台数据'
    for k, v in [('ARCHIVE', root), ('SCOPE', scope), ('DATA', d)]:
        monkeypatch.setattr(db, k, v)
    for k in ('EVAL_AUTH', 'EVAL_KEYS_FROM_ENV'):
        monkeypatch.delenv(k, raising=False)
    db.init(); jobs.STOP.clear()


@pytest.fixture
def server(data, monkeypatch):
    for k, v in {'EVAL_AUTH': 'feishu', 'EVAL_PUBLIC_ORIGIN': 'https://testserver', 'FEISHU_APP_ID': 'cli_test',
                 'FEISHU_APP_SECRET': 'app-secret', 'FEISHU_TENANT_KEY': TENANT,
                 'EVAL_SESSION_SECRET': 'x' * 40, 'EVAL_KEYS_FROM_ENV': '1'}.items():
        monkeypatch.setenv(k, v)
    auth.check_config()
    client = TestClient(app.app, base_url='https://testserver', follow_redirects=False)
    client.headers['X-CSRF-Token'] = app.CSRF
    return client


def feishu(monkeypatch, tenant=TENANT, calls=None):
    calls = calls if calls is not None else []
    def post(url, payload, headers=None):
        calls.append(('post', url, payload)); return {'code': 0, 'access_token': 'u-token'}
    def get(url, headers):
        calls.append(('get', url, headers))
        return {'code': 0, 'data': {'open_id': 'ou_1', 'name': '测试同事', 'tenant_key': tenant}}
    monkeypatch.setattr(auth, '_post_json', post); monkeypatch.setattr(auth, '_get_json', get)
    return calls


def login(client):
    r = client.get('/auth/login', params={'next': '/#settings'})
    assert r.status_code == 302
    state = urllib.parse.parse_qs(urllib.parse.urlsplit(r.headers['location']).query)['state'][0]
    return client.get(auth.CALLBACK, params={'code': 'c1', 'state': state})


def test_local_mode_unchanged(data):
    c = TestClient(app.app)
    assert c.get('/api/bootstrap').json()['auth'] == 'local'
    assert c.get('/api/bootstrap', headers={'host': 'evil.example'}).status_code == 403
    assert c.get('/auth/login', follow_redirects=False).headers['location'] == '/'


def test_server_requires_login(server):
    assert server.get('/healthz', headers={'host': '127.0.0.1:8794'}).json() == {'ok': True, 'auth': 'feishu'}
    assert server.get('/api/bootstrap').status_code == 401
    assert server.post('/api/models', json={}).status_code == 401
    r = server.get('/')
    assert r.status_code == 302 and r.headers['location'].startswith('/auth/login?next=')
    assert server.get('/static/app.js').status_code == 302
    assert server.get('/', headers={'host': '115.190.223.196:8444'}).status_code == 403


def test_login_redirect_targets_feishu(server):
    r = server.get('/auth/login')
    url = urllib.parse.urlsplit(r.headers['location']); q = urllib.parse.parse_qs(url.query)
    assert url.netloc == 'accounts.feishu.cn' and q['client_id'] == ['cli_test']
    assert q['redirect_uri'] == ['https://testserver/auth/feishu/callback'] and q['response_type'] == ['code']
    assert 'dp_eval_oauth' in r.headers['set-cookie'] and 'Secure' in r.headers['set-cookie']


def test_login_sets_session(server, monkeypatch):
    calls = feishu(monkeypatch)
    r = login(server)
    assert r.status_code == 302 and r.headers['location'] == '/#settings'
    assert calls[0][2]['redirect_uri'] == 'https://testserver/auth/feishu/callback'
    assert calls[0][2]['client_secret'] == 'app-secret'
    b = server.get('/api/bootstrap').json()
    assert b['user'] == '测试同事' and b['auth'] == 'feishu' and b['keys_from_env'] is True
    assert db.one("SELECT * FROM audit WHERE action='auth.login'")['entity'] == 'ou_1'


def test_other_tenant_rejected(server, monkeypatch):
    feishu(monkeypatch, tenant='someone-else')
    r = login(server)
    assert r.status_code == 403 and '不属于' in r.text
    assert server.get('/api/bootstrap').status_code == 401


def test_state_mismatch_rejected(server, monkeypatch):
    calls = feishu(monkeypatch)
    server.get('/auth/login')
    r = server.get(auth.CALLBACK, params={'code': 'c1', 'state': 'forged'})
    assert r.status_code == 403 and not calls


def use_session(client, value):
    client.cookies.clear(); client.cookies.set(auth.SESSION_COOKIE, value)


def test_tampered_and_expired_session(server, monkeypatch):
    feishu(monkeypatch); login(server)
    good = server.cookies.get(auth.SESSION_COOKIE)
    use_session(server, good)
    assert server.get('/api/bootstrap').status_code == 200
    use_session(server, good[:-2] + ('A' if good[-2] != 'A' else 'B') + good[-1])
    assert server.get('/api/bootstrap').status_code == 401
    expired = auth.sign({'open_id': 'ou_1', 'name': 'x', 'tenant': TENANT, 'exp': 1}, 'session')
    use_session(server, expired)
    assert server.get('/api/bootstrap').status_code == 401
    oauth_token = auth.sign({'open_id': 'ou_1', 'name': 'x', 'tenant': TENANT, 'exp': 2**40}, 'oauth')
    use_session(server, oauth_token)
    assert server.get('/api/bootstrap').status_code == 401


def test_safe_next():
    assert auth.safe_next('//evil.example/x') == '/'
    assert auth.safe_next('https://evil.example') == '/'
    assert auth.safe_next('/auth/logout') == '/'
    assert auth.safe_next('/#runs') == '/#runs'


def test_config_checked(monkeypatch):
    monkeypatch.setenv('EVAL_AUTH', 'feishu')
    for k in ('FEISHU_APP_ID', 'FEISHU_APP_SECRET', 'FEISHU_TENANT_KEY', 'EVAL_SESSION_SECRET', 'EVAL_PUBLIC_ORIGIN'):
        monkeypatch.delenv(k, raising=False)
    with pytest.raises(RuntimeError):
        auth.check_config()


def model_body(key):
    return {'role': 'judge', 'name': '豆包 Judge', 'endpoint': 'https://ark.cn-beijing.volces.com/api/v3/chat/completions',
            'model': 'doubao-test', 'api_key': key, 'options': {'json_mode': 'json'}}


def test_env_keys_only(server, monkeypatch):
    feishu(monkeypatch); login(server)
    r = server.post('/api/models', json=model_body('sk-plain-text'))
    assert r.status_code == 400 and 'env:' in r.json()['error']
    assert server.post('/api/models', json=model_body('env:lowercase')).status_code == 400
    r = server.post('/api/models', json=model_body('env:EVAL_KEY_ARK'))
    assert r.status_code == 200 and r.json()['key_source'] == 'env:EVAL_KEY_ARK'
    stored = db.one('SELECT secret FROM models')['secret']
    assert stored == 'env:EVAL_KEY_ARK'
    with pytest.raises(ValueError, match='EVAL_KEY_ARK'):
        models.resolve_key(stored)
    monkeypatch.setenv('EVAL_KEY_ARK', 'ark-from-env')
    assert models.resolve_key(stored) == 'ark-from-env'
    assert server.get('/api/bootstrap').json()['key_envs'] == ['EVAL_KEY_ARK']
    with pytest.raises(ValueError, match='环境变量'):
        models.resolve_key(db.encode('legacy-saved-key'))


def test_local_mode_still_encrypts(data):
    c = TestClient(app.app); c.headers['X-CSRF-Token'] = app.CSRF
    assert c.post('/api/models', json=model_body('local-key')).status_code == 200
    stored = db.one('SELECT secret FROM models')['secret']
    assert stored != 'local-key' and models.resolve_key(stored) == 'local-key'
