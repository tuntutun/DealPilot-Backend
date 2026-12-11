"""Feishu (Lark) SSO for server deployments.

Off by default: with EVAL_AUTH unset the platform keeps its original
local-only behaviour. With EVAL_AUTH=feishu every page and API needs a
signed session cookie issued after a Feishu OAuth login, and only users
of FEISHU_TENANT_KEY are accepted.

Environment (server only, never committed):
  EVAL_AUTH=feishu
  EVAL_PUBLIC_ORIGIN   e.g. https://115.190.223.196:8444 (no trailing slash)
  FEISHU_APP_ID, FEISHU_APP_SECRET
  FEISHU_TENANT_KEY    tenant allowed to sign in
  EVAL_SESSION_SECRET  at least 32 random characters
  EVAL_SESSION_HOURS   optional, default 12
"""
from __future__ import annotations
import base64, hashlib, hmac, html, json, os, secrets, sys, time
import urllib.error, urllib.parse, urllib.request

SESSION_COOKIE = 'dp_eval_session'
STATE_COOKIE = 'dp_eval_oauth'
CALLBACK = '/auth/feishu/callback'
AUTHORIZE_URL = 'https://accounts.feishu.cn/open-apis/authen/v1/authorize'
TOKEN_URL = 'https://open.feishu.cn/open-apis/authen/v2/oauth/token'
USER_INFO_URL = 'https://open.feishu.cn/open-apis/authen/v1/user_info'
STATE_SECONDS = 600


def enabled() -> bool:
    return os.environ.get('EVAL_AUTH', '').strip().lower() == 'feishu'


def _env(name: str) -> str:
    value = os.environ.get(name, '').strip()
    if not value:
        raise RuntimeError('飞书登录缺少服务器配置 ' + name)
    return value


def check_config() -> None:
    """Fail at startup rather than on the first login attempt."""
    if not enabled():
        return
    for name in ('FEISHU_APP_ID', 'FEISHU_APP_SECRET', 'FEISHU_TENANT_KEY'):
        _env(name)
    if len(_env('EVAL_SESSION_SECRET')) < 32:
        raise RuntimeError('EVAL_SESSION_SECRET 至少需要 32 个字符')
    origin = urllib.parse.urlsplit(_env('EVAL_PUBLIC_ORIGIN'))
    if origin.scheme != 'https' or not origin.netloc or origin.path not in ('', '/'):
        raise RuntimeError('EVAL_PUBLIC_ORIGIN 须为 https://主机[:端口]')


def public_origin() -> str:
    return _env('EVAL_PUBLIC_ORIGIN').rstrip('/')


def public_host() -> str:
    return urllib.parse.urlsplit(public_origin()).netloc


def redirect_uri() -> str:
    return public_origin() + CALLBACK


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip('=')


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + '=' * (-len(text) % 4))


def sign(payload: dict, purpose: str) -> str:
    body = _b64(json.dumps({**payload, 'purpose': purpose}, separators=(',', ':'), ensure_ascii=False).encode())
    mac = hmac.new(_env('EVAL_SESSION_SECRET').encode(), body.encode(), hashlib.sha256).digest()
    return body + '.' + _b64(mac)


def verify(token: str | None, purpose: str) -> dict | None:
    if not token or token.count('.') != 1:
        return None
    body, mac = token.split('.')
    expected = hmac.new(_env('EVAL_SESSION_SECRET').encode(), body.encode(), hashlib.sha256).digest()
    try:
        if not hmac.compare_digest(_unb64(mac), expected):
            return None
        data = json.loads(_unb64(body))
    except (ValueError, json.JSONDecodeError):
        return None
    if data.get('purpose') != purpose or not isinstance(data.get('exp'), (int, float)) or data['exp'] < time.time():
        return None
    return data


def current_user(cookies) -> dict | None:
    data = verify(cookies.get(SESSION_COOKIE), 'session')
    if not data or data.get('tenant') != _env('FEISHU_TENANT_KEY'):
        return None
    return {'open_id': data.get('open_id'), 'name': data.get('name') or '飞书用户'}


def safe_next(value: str | None) -> str:
    value = value or '/'
    if not value.startswith('/') or value.startswith('//') or '\\' in value or value.startswith('/auth/'):
        return '/'
    return value


def login_redirect(next_path: str | None) -> tuple[str, str]:
    """Return (Feishu authorize URL, signed state cookie value)."""
    state = secrets.token_urlsafe(24)
    cookie = sign({'state': state, 'next': safe_next(next_path), 'exp': int(time.time()) + STATE_SECONDS}, 'oauth')
    query = urllib.parse.urlencode({'client_id': _env('FEISHU_APP_ID'), 'response_type': 'code',
                                    'redirect_uri': redirect_uri(), 'state': state})
    return AUTHORIZE_URL + '?' + query, cookie


def _post_json(url: str, payload: dict, headers: dict | None = None) -> dict:
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method='POST',
                                 headers={'Content-Type': 'application/json; charset=utf-8', **(headers or {})})
    return _open(req)


def _get_json(url: str, headers: dict) -> dict:
    return _open(urllib.request.Request(url, headers=headers))


def _open(req) -> dict:
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read(1024 * 1024))
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read(1024 * 1024))
        except ValueError:
            return {'code': e.code, 'msg': 'HTTP ' + str(e.code)}
    except (urllib.error.URLError, OSError, ValueError):
        raise LoginError('连接飞书开放平台失败，请稍后重试') from None


class LoginError(Exception):
    pass


def finish_login(code: str | None, state: str | None, state_cookie: str | None) -> tuple[dict, str]:
    """Exchange the code, check the tenant, return (user, next path)."""
    saved = verify(state_cookie, 'oauth')
    if not saved or not state or not hmac.compare_digest(saved.get('state', ''), state):
        raise LoginError('登录状态已失效，请重新登录')
    if not code:
        raise LoginError('飞书未返回授权码（可能取消了授权）')
    token = _post_json(TOKEN_URL, {'grant_type': 'authorization_code', 'client_id': _env('FEISHU_APP_ID'),
                                   'client_secret': _env('FEISHU_APP_SECRET'), 'code': code,
                                   'redirect_uri': redirect_uri()})
    access = token.get('access_token')
    if token.get('code') not in (0, None) or not access:
        raise LoginError('飞书授权码换取失败（错误码 ' + str(token.get('code') or token.get('error')) + '）')
    info = _get_json(USER_INFO_URL, {'Authorization': 'Bearer ' + access})
    data = info.get('data') or {}
    if info.get('code') != 0 or not data.get('open_id'):
        raise LoginError('读取飞书用户信息失败（错误码 ' + str(info.get('code')) + '）')
    if data.get('tenant_key') != _env('FEISHU_TENANT_KEY'):
        # tenant_key is not secret; logging it lets the operator confirm FEISHU_TENANT_KEY on first setup.
        print('feishu login rejected: tenant_key=' + str(data.get('tenant_key')), file=sys.stderr, flush=True)
        raise LoginError('该飞书账号不属于允许登录的企业')
    return {'open_id': data['open_id'], 'name': data.get('name') or data.get('en_name') or '飞书用户',
            'tenant': data['tenant_key']}, saved.get('next') or '/'


def session_cookie(user: dict) -> tuple[str, int]:
    hours = float(os.environ.get('EVAL_SESSION_HOURS', '12') or 12)
    max_age = int(hours * 3600)
    return sign({**user, 'exp': int(time.time()) + max_age}, 'session'), max_age


def page(title: str, message: str, link: tuple[str, str] | None = ('/auth/login', '重新登录')) -> str:
    a = f'<p><a href="{html.escape(link[0])}">{html.escape(link[1])}</a></p>' if link else ''
    return ('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1"><title>DealPilot 评测平台</title><style>'
            'body{font:15px/1.6 system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1.5rem;color:#222}'
            'a{color:#2457d6}</style></head><body><h1 style="font-size:1.3rem">' + html.escape(title) +
            '</h1><p>' + html.escape(message) + '</p>' + a + '</body></html>')
