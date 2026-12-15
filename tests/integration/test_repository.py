"""真实语料的隔离重建与故障注入，不修改原件。"""
import json
import shutil
import sqlite3

import pytest

from ganselect.ingest import project_root
from ganselect.repository import Repository, build, database_path, digest, validate_corpus


@pytest.fixture
def approved_copy(tmp_path):
    root = project_root()
    for folder in ('curated', 'manifests', 'raw'):
        shutil.copytree(root / 'data' / folder, tmp_path / 'data' / folder)
    shutil.copytree(root / "configs", tmp_path / "configs")
    return tmp_path


def change_record(root, key, value):
    path = root / 'data/curated/devices/IGT65R055D2.json'
    data = json.loads(path.read_text())
    data['parameters'][0][key] = value
    path.write_text(json.dumps(data))


@pytest.mark.corpus
def test_roundtrip_and_rebuild(approved_copy):
    first = build(approved_copy)
    repo = Repository(approved_copy)
    records = [d.model_dump(mode='json') for d in repo.devices]
    assert (first['devices'], first['parameters'], first['evidence']) == (12, 258, 72)
    expected = validate_corpus(approved_copy)['devices']
    for device in expected:
        device['parameters'].sort(key=lambda p: p['parameter_id'])
    assert records == expected
    assert build(approved_copy) == first
    assert digest([d.model_dump(mode='json') for d in Repository(approved_copy).devices]) == digest(records)


@pytest.mark.corpus
@pytest.mark.parametrize('fault', ['evidence', 'page', 'stale', 'tamper', 'unit', 'hash'])
def test_reject_corrupt_or_stale(approved_copy, fault):
    build(approved_copy)
    original = database_path(approved_copy).read_bytes()
    if fault == 'evidence':
        change_record(approved_copy, 'evidence_id', 'DOES_NOT_EXIST')
    elif fault == 'unit':
        change_record(approved_copy, 'unit', 'nC')
    elif fault == 'stale':
        change_record(approved_copy, 'value', .056)
    elif fault == 'page':
        path = approved_copy / 'data/curated/evidence.jsonl'
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        lines[0]['pdf_page'] = 999
        path.write_text(''.join(json.dumps(item) + '\n' for item in lines))
    elif fault == 'hash':
        path = next((approved_copy / 'data/raw/datasheets').glob('*.pdf'))
        path.write_bytes(path.read_bytes() + b'changed')
    else:
        with sqlite3.connect(database_path(approved_copy)) as connection:
            connection.execute("UPDATE parameters SET data=json_set(data,'$.value',0)")
    with pytest.raises(ValueError):
        Repository(approved_copy)
    if fault in {'evidence', 'page', 'unit', 'hash'}:
        with pytest.raises(ValueError):
            build(approved_copy)
        assert database_path(approved_copy).read_bytes() == original
