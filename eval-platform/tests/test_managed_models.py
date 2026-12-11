"""Server mode: model connections come from EVAL_MODELS_FILE and cannot be edited from the page."""
import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest
from fastapi.testclient import TestClient
import store as db, jobs, models, app

ENTRY = {'id': 'MODEL-SERVER-DOUBAO', 'role': 'candidate', 'name': '豆包 · 被测',
         'endpoint': 'https://ark.cn-beijing.volces.com/api/v3/responses', 'model': 'doubao-test',
         'key': 'env:EVAL_KEY_ARK', 'options': {'allow_images': True, 'input_price': 0.8, 'output_price': 2.7}}


@pytest.fixture
def client(tmp_path, monkeypatch):
    root = tmp_path / 'archive'; scope = root / '优惠核价评测'; d = scope / '平台数据'
    for k, v in [('ARCHIVE', root), ('SCOPE', scope), ('DATA', d)]:
        monkeypatch.setattr(db, k, v)
    monkeypatch.delenv('EVAL_AUTH', raising=False)
    cfg = tmp_path / 'models.json'
    cfg.write_text(json.dumps([ENTRY, {**ENTRY, 'id': 'MODEL-SERVER-JUDGE', 'role': 'judge', 'name': '豆包 · Judge'}]), encoding='utf-8')
    monkeypatch.setenv('EVAL_MODELS_FILE', str(cfg)); monkeypatch.setenv('EVAL_KEYS_FROM_ENV', '1')
    db.init(); jobs.STOP.clear(); models.seed_managed()
    c = TestClient(app.app); c.headers['X-CSRF-Token'] = app.CSRF
    return c


def test_seeded_and_read_only(client):
    b = client.get('/api/bootstrap').json()
    assert b['managed_models'] is True
    ids = {m['id']: m for m in b['models']}
    assert set(ids) == {'MODEL-SERVER-DOUBAO', 'MODEL-SERVER-JUDGE'}
    assert ids['MODEL-SERVER-JUDGE']['role'] == 'judge' and ids['MODEL-SERVER-DOUBAO']['key_source'] == 'env:EVAL_KEY_ARK'
    assert ids['MODEL-SERVER-DOUBAO']['options']['input_price'] == 0.8
    r = client.post('/api/models', json={'role': 'judge', 'name': 'x', 'endpoint': ENTRY['endpoint'], 'model': 'm', 'api_key': 'env:EVAL_KEY_ARK'})
    assert r.status_code == 403


def test_reseed_updates_in_place(client, tmp_path, monkeypatch):
    cfg = tmp_path / 'models.json'
    cfg.write_text(json.dumps([{**ENTRY, 'model': 'doubao-new'}]), encoding='utf-8')
    models.seed_managed()
    assert db.one("SELECT model FROM models WHERE id='MODEL-SERVER-DOUBAO'")['model'] == 'doubao-new'


def test_bad_config_rejected(tmp_path, monkeypatch):
    cfg = tmp_path / 'bad.json'
    cfg.write_text(json.dumps([{**ENTRY, 'key': 'plain-secret'}]), encoding='utf-8')
    monkeypatch.setenv('EVAL_MODELS_FILE', str(cfg))
    with pytest.raises(ValueError):
        models.seed_managed()


def test_local_mode_not_managed(monkeypatch):
    monkeypatch.delenv('EVAL_MODELS_FILE', raising=False)
    assert models.managed() is False
