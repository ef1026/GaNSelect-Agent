"""案例评分的合成失败模式；不调用模型，也不生成真实器件预期。"""
from copy import deepcopy

import pytest

from ganselect.case_study import assess, requirement_semantics, summarize
from requirement_sources import selection_requirement


@pytest.fixture
def assessment_input(devices):
    request = selection_requirement().model_dump(mode='json')
    device_ids = [d.device_id for d in devices]
    expected = {'status':'evaluated', 'candidates':[device_ids[0]],
                'rejected':[device_ids[1]], 'unresolved':[device_ids[2]]}
    case = {'synthetic':True, 'id':'SYN_ASSESSMENT', 'category':'synthetic_scoring',
            'input_text':request['raw_text'], 'request':request, 'expected':expected}
    execution = {'status':'verified', 'run_id':'SYNTHETIC_RUN', 'requirements':deepcopy(request)}
    execution['requirements']['input_source'] = 'model'
    result = {**deepcopy(expected), 'gate_results':[]}
    return case, execution, result, device_ids


def test_equivalent_units_and_constraint_order_keep_semantics(assessment_input):
    case, execution, result, device_ids = assessment_input
    constraints = execution['requirements']['hard_constraints']
    voltage = next(c for c in constraints if c['field'] == 'device_vds_rating_min_v')
    voltage.update(value=0.65, unit='kV', constraint_id='model_voltage')
    resistance = next(c for c in constraints if c['field'] == 'rds_on')
    resistance.update(value=0.07, unit='ohm', constraint_id='model_resistance')
    constraints.reverse()
    assert requirement_semantics(execution['requirements']) == requirement_semantics(case['request'])
    row = assess(case, execution, result, device_ids)
    assert row['requirements_match'] and row['passed']


def test_changed_threshold_fails_even_when_candidate_sets_are_unchanged(assessment_input):
    case, execution, result, device_ids = assessment_input
    resistance = next(c for c in execution['requirements']['hard_constraints'] if c['field'] == 'rds_on')
    resistance['value'] = 75.0
    row = assess(case, execution, result, device_ids)
    assert row['actual_states'] == row['expected_states']
    assert not row['requirements_match'] and not row['passed']
    assert 'requirement_mismatch' in row['errors']
    assert row['false_recommendations'] == row['false_exclusions'] == []


@pytest.mark.parametrize('destination,error_field', [
    ('candidates','false_recommendations'), ('rejected','false_exclusions'),
])
def test_gold_unknown_is_neither_pass_nor_reject(assessment_input, destination, error_field):
    case, execution, result, device_ids = assessment_input
    unknown = device_ids[2]
    result['unresolved'].remove(unknown)
    result[destination].append(unknown)
    row = assess(case, execution, result, device_ids)
    assert row['requirements_match'] and not row['passed']
    assert row[error_field] == [unknown]
    assert row['expected_unknown'] == []
    assert 'device_decision_mismatch' in row['errors']


def test_unknown_is_unnecessary_when_pdf_oracle_can_decide(assessment_input):
    case, execution, result, device_ids = assessment_input
    result.update(status='insufficient_information', candidates=[], rejected=[], unresolved=device_ids)
    row = assess(case, execution, result, device_ids)
    assert not row['passed']
    assert row['unnecessary_unknown'] == device_ids[:2]
    assert row['expected_unknown'] == [device_ids[2]]
    assert row['false_recommendations'] == row['false_exclusions'] == []


@pytest.mark.parametrize('status', ['model_service_error','execution_error','execution_incomplete'])
def test_execution_failure_has_no_decision_and_is_not_correct_unknown(assessment_input, status):
    case, execution, _, device_ids = assessment_input
    execution.update(status=status, requirements=None, error_type='SyntheticFailure')
    row = assess(case, execution, None, device_ids)
    assert not row['passed'] and not row['requirements_match']
    assert row['execution_status'] == status
    assert row['actual_states'] == {d:'no_decision' for d in device_ids}
    assert row['no_decision'] == device_ids
    assert row['expected_unknown'] == row['unnecessary_unknown'] == []
    assert row['false_recommendations'] == row['false_exclusions'] == []
    summary = summarize([row], device_ids)
    assert summary['case_count'] == 1 and summary['passed'] == 0
    assert summary['device_decisions'] == 0
    assert summary['no_decision'] == len(device_ids)
    assert summary['expected_unknown'] == 0


def test_verified_flag_cannot_hide_a_missing_device_decision(assessment_input):
    case, execution, result, device_ids = assessment_input
    result['unresolved'] = []
    row = assess(case, execution, result, device_ids)
    assert not row['passed']
    assert row['no_decision'] == [device_ids[2]]
    assert row['expected_unknown'] == []
    assert 'device_decision_mismatch' in row['errors']


def test_invalid_requirement_is_scored_as_failure_without_raising(assessment_input):
    case, execution, result, device_ids = assessment_input
    execution['requirements']['hard_constraints'][0]['value'] = None
    row = assess(case, execution, result, device_ids)
    assert not row['requirements_match'] and not row['passed']
    assert 'requirement_mismatch' in row['errors']
    assert row['actual_states'] == row['expected_states']


@pytest.mark.parametrize('fault', ['duplicate_device','unknown_device'])
def test_invalid_partition_is_scored_as_failure_without_raising(assessment_input, fault):
    case, execution, result, device_ids = assessment_input
    result['rejected'].append(device_ids[0] if fault == 'duplicate_device' else 'SYN_UNKNOWN_DEVICE')
    row = assess(case, execution, result, device_ids)
    assert not row['passed']
    assert 'invalid_device_partition' in row['errors']
    assert row['actual_states'] == {d:'no_decision' for d in device_ids}
    assert row['no_decision'] == device_ids


def test_required_boundary_warning_must_cover_every_device(assessment_input):
    case, execution, result, device_ids = assessment_input
    warning = 'SYNTHETIC_BOUNDARY_WARNING'
    case['expected']['required_boundary_warning'] = warning
    result['gate_results'] = [{'device_id':d, 'warnings':[warning]} for d in device_ids]
    assert assess(case, execution, result, device_ids)['passed']
    result['gate_results'][-1]['warnings'] = []
    row = assess(case, execution, result, device_ids)
    assert row['actual_states'] == row['expected_states']
    assert row['requirements_match'] and not row['passed']
    assert 'missing_boundary_warning' in row['errors']


@pytest.mark.parametrize('status,value,passed',[('pass',650,True),('unknown',None,False),('pass',900,False)])
def test_formal_sic_score_checks_each_voltage_gate_not_only_partition(assessment_input,status,value,passed):
    case,execution,result,device_ids=assessment_input
    voltage=next(c for c in execution['requirements']['hard_constraints'] if c['field']=='device_vds_rating_min_v')
    case['expected']['gate_expectations']=[{'device_id':device_ids[0],'field':'device_vds_rating_min_v','status':'pass','observed_value':650}]
    result['gate_results']=[{'device_id':device_ids[0],'constraint_id':voltage['constraint_id'],'status':status,'observed_value':value}]
    row=assess(case,execution,result,device_ids)
    assert row['passed']==passed and row['actual_states']==row['expected_states']
    assert bool(row['gate_expectation_errors']) is not passed
