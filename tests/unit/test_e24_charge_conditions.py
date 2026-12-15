"""E24：合成条件复现扫描范围、供电名称和不当排名失败模式。"""
import pytest

from ganselect.agent import validate_model_output
from ganselect.compare import compare_records
from ganselect.rules import query_devices
from e24_charge_conditions import charge_question, charge_record, charge_only_device_and_request


@pytest.mark.parametrize('sweep', ['VGS=0 to 18 V', 'VGS=0 V to 18 V', 'VGS=0至18 V',
                                  'VGS从0到18 V', 'VGS=0...18 V', 'VGS=0～18 V',
                                  'VGS=0 V→0.018 kV'])
def test_explicit_gate_sweep_preserves_both_endpoints_and_vdd(sweep):
    question = charge_question(sweep)
    before = question.model_dump()
    validate_model_output(question, question.raw_text)
    assert question.model_dump() == before


@pytest.mark.parametrize('mutation', ['point', 'omit_start', 'wrong_end', 'vds_for_vdd'])
def test_gate_sweep_cannot_be_replaced_by_point_or_wrong_supply(mutation):
    question = charge_question()
    validate_model_output(question, question.raw_text)
    if mutation == 'point':
        question.conditions.pop('vgs_start_v')
        question.conditions.pop('vgs_end_v')
        question.conditions['vgs_v'] = 18.0
    elif mutation == 'omit_start':
        question.conditions.pop('vgs_start_v')
    elif mutation == 'wrong_end':
        question.conditions['vgs_end_v'] = 15.0
    else:
        question.conditions['vds_v'] = question.conditions.pop('vdd_v')
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


def test_vds_sweep_is_not_point_vds_and_does_not_consume_claim():
    question = charge_question(parameter='qoss')
    question.raw_text = 'SYN_A 在Tj=25°C、VGS=0 V、VDS=0至0.4 kV的Qoss典型值，我记得是32 nC。'
    question.conditions.update(vgs_v=0.0, vds_start_v=0.0, vds_end_v=400.0)
    question.claimed_value = 0.032
    question.claimed_unit = 'uC'
    question.claimed_source_span = '32 nC'
    validate_model_output(question, question.raw_text)
    question.conditions['vds_v'] = question.conditions.pop('vds_end_v')
    question.conditions.pop('vds_start_v')
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


@pytest.mark.parametrize('parameter,wrong', [('qg','qoss'), ('qoss','qg'), ('qoss','id')])
def test_charge_parameter_cannot_be_swapped(parameter, wrong):
    question = charge_question(parameter=parameter)
    # 正确对象先通过，再注入错误；数值接近也不能串参数。
    validate_model_output(question, question.raw_text)
    question.parameter_name = wrong
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


@pytest.mark.parametrize('parameter,kind,wrong', [('qg','typ','max'), ('qg','max','typ'),
                                               ('qoss','typ',None), ('qoss','max','typ'),
                                               ('qoss',None,'typ')])
def test_charge_value_type_must_follow_source(parameter, kind, wrong):
    question = charge_question(parameter=parameter, kind=kind)
    validate_model_output(question, question.raw_text)
    question.value_type = wrong
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


def test_negative_gate_sweep_start_is_preserved():
    question = charge_question('VGS=-2 V to 18 V')
    question.conditions['vgs_start_v'] = -2.0
    validate_model_output(question, question.raw_text)
    question.conditions['vgs_start_v'] = 0.0
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


@pytest.mark.parametrize('sweep', ['VGS=0-15 V', 'VGS=0 V-15 V', 'VGS=-2 V-15 V'])
def test_hyphen_sweep_does_not_inherit_record_endpoint_18(sweep):
    question = charge_question(sweep)
    question.conditions['vgs_start_v'] = -2.0 if '-2' in sweep else 0.0
    question.conditions['vgs_end_v'] = 15.0
    validate_model_output(question, question.raw_text)
    question.conditions['vgs_end_v'] = 18.0
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


@pytest.mark.parametrize('sweep,point', [('VGS=0/15 V',False), ('VGS=0 V/15 V',True),
                                       ('VGS=0 V–15 V',True), ('VGS=0 V to unknown',True)])
def test_unsupported_condition_assignment_cannot_disappear(sweep, point):
    question = charge_question(sweep)
    question.conditions.pop('vgs_start_v')
    question.conditions.pop('vgs_end_v')
    if point:
        question.conditions['vgs_v'] = 0.0
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


def test_charge_parameter_span_cannot_be_bare_number():
    question = charge_question(parameter='qoss')
    validate_model_output(question, question.raw_text)
    question.parameter_source_span = '25'
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


@pytest.mark.parametrize('parameter', ['qg','qoss'])
def test_charge_max_without_value_suffix_is_not_typ(parameter):
    question = charge_question(parameter=parameter, kind='max')
    question.raw_text = question.raw_text.replace('最大值', '最大')
    question.parameter_source_span = question.parameter_source_span.replace('最大值', '最大')
    validate_model_output(question, question.raw_text)
    question.value_type = 'typ'
    with pytest.raises(ValueError, match='requirement_source'):
        validate_model_output(question, question.raw_text)


@pytest.mark.parametrize('name', ['qg', 'qoss'])
def test_charge_coulomb_and_nanocoulomb_equivalence_preserves_inputs(name):
    a = charge_record(name=name)
    b = charge_record(device_id='SYN_B', name=name, value=32e-9, unit='C')
    before = [p.model_dump() for p in [a,b]]
    result = compare_records([a,b])
    assert result['status'] == 'comparable'
    assert result['lower_device_ids'] == ['SYN_A','SYN_B']
    assert result['parameter_ids'] == [a.parameter_id,b.parameter_id]
    assert result['evidence_ids'] == sorted([a.evidence_id,b.evidence_id])
    assert [p.model_dump() for p in [a,b]] == before


def test_qg_different_current_cannot_rank_even_with_smaller_charge():
    a, b = charge_record(), charge_record('SYN_B', value=15)
    b.conditions['id_a'] = 5
    result = compare_records([a,b])
    assert result['status'] == 'not_directly_comparable'
    assert result['differences'] == ['id_a']
    assert result['lower_device_ids'] == []


def test_qg_vdd_is_not_a_vds_alias():
    a, b = charge_record(), charge_record('SYN_B')
    b.conditions['vds_v'] = b.conditions.pop('vdd_v')
    result = compare_records([a,b])
    assert result['status'] != 'comparable'
    assert result['lower_device_ids'] == []


@pytest.mark.parametrize('name', ['qg','qoss'])
def test_unknown_sweep_start_cannot_rank(name):
    a, b = charge_record(name=name), charge_record('SYN_B', name=name)
    field = 'vgs_start_v' if name == 'qg' else 'vds_start_v'
    a.conditions[field] = b.conditions[field] = None
    result = compare_records([a,b])
    assert result['status'] == 'unknown'
    assert result['lower_device_ids'] == []


def test_qoss_table_value_without_sweep_and_gate_conditions_stays_unknown():
    a, b = charge_record(name='qoss'), charge_record('SYN_B', name='qoss')
    for p in [a,b]:
        p.conditions = {'tj_deg_c':25, 'vds_v':400, 'calculation_basis':'Coss'}
    result = compare_records([a,b])
    assert result['status'] == 'unknown'
    assert result['lower_device_ids'] == []


def test_qoss_other_disclosed_conditions_cannot_be_ignored():
    a, b = charge_record(name='qoss'), charge_record('SYN_B', name='qoss')
    a.conditions['frequency_hz'] = 250000
    b.conditions['frequency_hz'] = 1000000
    result = compare_records([a,b])
    assert result['status'] == 'not_directly_comparable'
    assert result['differences'] == ['frequency_hz']
    assert result['lower_device_ids'] == []


@pytest.mark.parametrize('name', ['qg','qoss'])
def test_charge_typ_is_not_max_and_missing_max_is_not_zero(name):
    a, b = charge_record(name=name), charge_record('SYN_B', name=name)
    b.value_type = 'max'
    assert compare_records([a,b])['status'] == 'not_directly_comparable'
    a.value_type = 'max'
    a.value = b.value = None
    a.missing_reason = b.missing_reason = 'not_disclosed'
    result = compare_records([a,b])
    assert result['status'] == 'unknown'
    assert result['lower_device_ids'] == []


def test_charge_records_do_not_fill_continuous_voltage_or_cooling():
    device, request = charge_only_device_and_request()
    result = query_devices([device], request)
    assert result['candidates'] == []
    relevant = {g['constraint_id']:g for g in result['gate_results']}
    assert relevant['context.bus_voltage_v']['status'] == 'unknown'
    assert relevant['cooling']['status'] == 'unknown'
