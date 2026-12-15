"""实验评分和隔离判断的合成回归。"""
import importlib.util
from pathlib import Path

import pytest

from ganselect.repository import Repository
from ganselect.schemas import Constraint, Requirement
from ganselect import rules

ROOT = Path(__file__).resolve().parents[2]


def module(name):
    path = ROOT / 'experiments/e32' / (name + '.py')
    spec = importlib.util.spec_from_file_location('e32_' + name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


def test_missing_decision_is_not_unknown_and_null_denominator():
    score = module('score')
    counts = score.decision_counts({'A':'pass','B':'reject','C':'unknown'},
                                  {'A':{'status':'unknown'},'B':{'status':'pass'}})
    assert counts == {('pass','unknown'):1, ('reject','pass'):1, ('unknown','missing'):1}
    assert score.summary_number(0,0)['percent'] is None


def test_wrong_type_condition_selection_is_local_to_experiment():
    run = module('run')
    d = next(d for d in Repository(ROOT).devices if d.device_id=='GS66508T')
    request = Requirement(raw_text='实验合成请求')
    c = Constraint(constraint_id='C',field='rds_on',operator='<=',value=60,unit='mΩ',value_type='max',
                   conditions={'tj_deg_c':25,'id_a':9,'vgs_v':6},source_span='合成门限')
    assert rules.check_constraint(d,c,request).status=='reject'
    typ = next(p for p in d.parameters if p.name=='rds_on' and p.conditions.get('tj_deg_c')==25 and p.value_type=='typ')
    assert run.condition_check(rules.check_constraint,{(d.device_id,'C'):typ.parameter_id},d,c,request).status=='pass'
    assert run.condition_check(rules.check_constraint,{(d.device_id,'C'):None},d,c,request).status=='unknown'
    assert rules.check_constraint(d,c,request).status=='reject'


def test_omitted_hard_constraint_ablation_preserves_value_guard():
    from ganselect.requirement_guard import validate_requirement_source
    run = module('run')
    req = Requirement(raw_text='400 V 母线，必须顶面散热；最高工作结温至少 150°C。',
                      operating_context={'bus_voltage_v':400}, input_source='model')
    with pytest.raises(ValueError):
        validate_requirement_source(req)
    run.without_coverage(req)
    req.operating_context.bus_voltage_v = 410
    with pytest.raises(ValueError):
        run.without_coverage(req)


def test_reproduction_inputs_exclude_answers_and_review_claims():
    annotate = module('annotate')
    for case in annotate.read(annotate.SOURCE / 'inputs.json'):
        assert set(case) == {'id', 'input_text', 'request', 'criteria'}
        assert all(set(item) == {'id', 'basis'} for item in case['criteria'])
    assert annotate.TARGET == module('run').GOLD == ROOT / 'outputs/runs/e32_reference.json'


@pytest.mark.corpus
def test_reference_recomputed_without_review_metadata(tmp_path, monkeypatch):
    import json
    run = module('run')
    annotate = module('annotate')
    reference = tmp_path / 'reference.json'
    monkeypatch.setattr(run, 'GOLD', reference)
    reference.write_text(json.dumps(annotate.reference(), ensure_ascii=False, indent=1), encoding='utf-8')
    assert annotate.sha(reference) == annotate.read(annotate.SOURCE / 'freeze.json')['reference_sha256']
    assert set(annotate.read(reference)) == {'pdf_basis_sha256', 'cases'}
    reference.write_text('{}')
    with pytest.raises(ValueError, match='reference_changed'):
        run.run(tmp_path / 'batch', 1)
    assert not (tmp_path / 'batch').exists()
