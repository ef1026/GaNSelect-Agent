"""E22 合成需求：电压语义和条件必须来自原文，不涉及器件真值。"""
import pytest

from ganselect.agent import validate_model_requirement
from ganselect.rules import gate_zero
from ganselect.schemas import Constraint, Requirement


def requirement(span, basis, conditions=None):
    return Requirement(raw_text=span+'。',hard_constraints=[{
        'constraint_id':'voltage','field':'device_vds_rating_min_v','operator':'>=',
        'value':650,'unit':'V','voltage_basis':basis,'conditions':conditions or {},'source_span':span}])


def valid(request):
    return validate_model_requirement(request,request.raw_text)


def rejected(request):
    with pytest.raises(ValueError,match='requirement_source'):
        valid(request)


@pytest.mark.parametrize('basis',['voltage_class','breakdown_minimum'])
@pytest.mark.parametrize('span',['必须连续耐压至少650 V','器件连续工作耐压至少650 V'])
def test_explicit_continuous_voltage_cannot_be_relabeled(basis, span):
    request=requirement(span,'continuous_rating')
    valid(request)
    request.hard_constraints[0].voltage_basis=basis
    rejected(request)


@pytest.mark.parametrize('basis',['voltage_class','continuous_rating'])
def test_breakdown_cannot_be_relabeled_as_grade_or_continuous(basis):
    request=requirement('在Tj=25°C、VGS=0 V、ID=0.6 mA时，击穿电压下限至少650 V',
                        'breakdown_minimum',{'tj_deg_c':25,'vgs_v':0,'id_a':0.0006})
    valid(request)
    request.hard_constraints[0].voltage_basis=basis
    rejected(request)


@pytest.mark.parametrize('span,basis',[
    ('选电压等级至少650 V的SiC器件','voltage_class'),
    ('必须连续耐压至少650 V','continuous_rating'),
    ('要求击穿电压下限至少650 V','breakdown_minimum'),
])
def test_abbreviated_span_with_explicit_basis_is_checked_against_full_clause(span, basis):
    request=requirement(span,basis)
    request.hard_constraints[0].source_span='至少650 V'
    assert valid(request).hard_constraints[0].voltage_basis==basis


@pytest.mark.parametrize('key,value',[
    ('tj_deg_c',None),('vgs_v',None),('id_a',None),
    ('tj_deg_c',175.0),('vgs_v',18.0),('id_a',0.6),
])
def test_breakdown_conditions_cannot_be_omitted_or_changed(key, value):
    request=requirement('在Tj=25°C、VGS=0 V、ID=0.6 mA时，击穿电压下限至少650 V',
                        'breakdown_minimum',{'tj_deg_c':25,'vgs_v':0,'id_a':0.0006})
    valid(request)
    request.hard_constraints[0].source_span='击穿电压下限至少650 V'
    if value is None:
        request.hard_constraints[0].conditions.pop(key)
    else:
        request.hard_constraints[0].conditions[key]=value
    rejected(request)


def test_continuous_voltage_temperature_cannot_be_dropped_even_with_short_span():
    request=requirement('选择在Tj=175°C时连续耐压至少650 V的器件','continuous_rating',{'tj_deg_c':175})
    valid(request)
    request.hard_constraints[0].conditions={}
    request.hard_constraints[0].source_span='连续耐压至少650 V'
    rejected(request)


def test_grade_does_not_inherit_resistance_conditions_in_same_statement():
    request=requirement('选最低电压等级至少650 V的SiC MOSFET','voltage_class')
    resistance='在Tj=175°C、VGS=18 V、ID=20.1 A时，RDS(on)最大值不超过80 mΩ'
    request.raw_text=request.raw_text[:-1]+'，'+resistance+'。'
    request.hard_constraints.append(Constraint(constraint_id='rds',field='rds_on',operator='<=',value=80,unit='mOhm',
        value_type='max',conditions={'tj_deg_c':175,'vgs_v':18,'id_a':20.1},source_span=resistance))
    request=Requirement.model_validate(request.model_dump(mode='json'))
    assert valid(request).hard_constraints[0].conditions=={}
    request.hard_constraints[0].conditions={'tj_deg_c':175.0,'vgs_v':18.0,'id_a':20.1}
    rejected(request)


def test_same_threshold_with_two_voltage_bases_keeps_both_obligations():
    first=requirement('要求电压等级至少650 V','voltage_class')
    second=requirement('同时必须连续耐压至少650 V','continuous_rating')
    first.raw_text=first.raw_text+second.raw_text
    constraint=second.hard_constraints[0].model_copy(update={'constraint_id':'continuous'})
    first.hard_constraints.append(constraint)
    valid(first)
    first.hard_constraints.pop()
    rejected(first)


def test_missing_breakdown_conditions_stay_missing_for_gate_zero():
    request=requirement('要求击穿电压下限至少650 V','breakdown_minimum')
    parsed=valid(request)
    assert parsed.hard_constraints[0].conditions=={} and gate_zero(parsed)
    request.hard_constraints[0].conditions={'tj_deg_c':25.0,'vgs_v':0.0,'id_a':0.0006}
    rejected(request)


def test_trailing_breakdown_conditions_are_retained():
    request=requirement('击穿电压下限至少650 V，Tj=25°C、VGS=0 V、ID=0.6 mA',
                        'breakdown_minimum',{'tj_deg_c':25,'vgs_v':0,'id_a':0.0006})
    valid(request)
    request.hard_constraints[0].conditions={}
    rejected(request)


def test_multiturn_grade_change_does_not_cancel_continuous_requirement():
    request=requirement('要求电压等级至少650 V','voltage_class')
    continuous=requirement('必须连续耐压至少650 V','continuous_rating').hard_constraints[0]
    continuous.constraint_id='continuous'
    request.hard_constraints.append(continuous)
    request.raw_text=('第1轮用户输入：要求电压等级至少650 V；必须连续耐压至少650 V。\n'
                      '第2轮用户输入：修改要求：电压等级至少700 V；其余条件不变。')
    request.hard_constraints[0].value=700.0
    request.hard_constraints[0].source_span='电压等级至少700 V'
    valid(request)
    request.hard_constraints.pop()
    rejected(request)


def test_trailing_continuous_requirement_cannot_be_hidden_as_grade():
    request=requirement('器件耐压至少650 V','voltage_class')
    request.raw_text='器件耐压至少650 V，要求连续额定值。'
    rejected(request)
