"""原文到模型需求的语义边界；只使用合成输入，不调用模型。"""
import pytest
import ganselect.agent as agent
from ganselect.schemas import Constraint, Requirement
from requirement_sources import (
    added_rating_requirement, cancelled_cooling_and_changed_rating_requirement,
    cancelled_cooling_requirement, changed_bus_requirement, changed_rating_requirement,
    fact_question, gate_charge_fact_question, gate_current_requirement,
    missing_resistance_conditions_requirement, rated_current_requirement,
    scaled_voltage_and_frequency_requirement, selection_requirement, soft_requirement,
)


def check_valid(requirement):
    before=requirement.model_dump(mode='json')
    parsed=agent.validate_model_requirement(requirement,requirement.raw_text)
    assert parsed.input_source=='model'
    assert requirement.model_dump(mode='json')==before
    return parsed


def check_rejected(requirement):
    before=requirement.model_dump(mode='json')
    with pytest.raises(ValueError,match='requirement_source'):
        agent.validate_model_requirement(requirement,requirement.raw_text)
    assert requirement.model_dump(mode='json')==before


def test_complete_source_is_accepted_without_mutating_input():
    requirement=selection_requirement()
    parsed=check_valid(requirement)
    assert parsed.hard_constraints==requirement.hard_constraints
    assert parsed.operating_context==requirement.operating_context


def test_explicit_bottom_cooling_cannot_be_omitted():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.hard_constraints=[c for c in requirement.hard_constraints if c.field!='cooling_type']
    check_rejected(requirement)


def test_rating_700_cannot_be_rewritten_as_650():
    requirement=selection_requirement(rating=700)
    check_valid(requirement)
    requirement.hard_constraints[0].value=650.0
    check_rejected(requirement)


def test_gate_voltage_span_cannot_support_device_voltage_rating():
    requirement=selection_requirement(gate_voltage=700)
    check_valid(requirement)
    requirement.hard_constraints[0].value=700.0
    requirement.hard_constraints[0].source_span='VGS=700 V'
    check_rejected(requirement)


def test_equivalent_milliohm_and_ohm_values_are_accepted():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.hard_constraints[2].value=0.07
    requirement.hard_constraints[2].unit='ohm'
    parsed=check_valid(requirement)
    assert parsed.hard_constraints[2].value==0.07


def test_bus_and_device_voltage_rating_cannot_be_exchanged():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.operating_context.bus_voltage_v=650.0
    requirement.hard_constraints[0].value=400.0
    requirement.hard_constraints[0].source_span='400 V 母线'
    check_rejected(requirement)


def test_soft_cooling_preference_cannot_become_hard_constraint():
    requirement=soft_requirement()
    check_valid(requirement)
    requirement.soft_preferences=['conduction']
    requirement.hard_constraints.append(Constraint(constraint_id='cooling',field='cooling_type',operator='==',value='top_side',source_span='最好顶面散热'))
    check_rejected(requirement)


def test_soft_preferences_keep_unspecified_frequency_unknown():
    parsed=check_valid(soft_requirement())
    assert parsed.soft_preferences==['top_side','conduction']
    assert parsed.operating_context.switching_frequency_hz is None


def test_frequency_cannot_be_invented_from_high_level_preferences():
    requirement=soft_requirement()
    check_valid(requirement)
    requirement.operating_context.switching_frequency_hz=500000.0
    check_rejected(requirement)


def test_unsupported_explicit_hard_requirement_cannot_be_silently_omitted():
    requirement=selection_requirement()
    check_valid(requirement)
    # 当前契约无法表达单价；追加后不得仍将原来的结构化需求视为完整。
    requirement.raw_text+='必须单价不超过 10 元。'
    check_rejected(requirement)


def test_multiturn_cooling_cancellation_preserves_voltage_and_rejects_old_cooling():
    requirement=cancelled_cooling_requirement()
    parsed=check_valid(requirement)
    assert parsed.operating_context.bus_voltage_v==400
    assert [(c.field,c.value) for c in parsed.hard_constraints]==[('device_vds_rating_min_v',650)]
    requirement.hard_constraints.append(Constraint(constraint_id='cooling',field='cooling_type',operator='==',value='top_side',source_span='必须顶面散热'))
    check_rejected(requirement)


def test_multiturn_cooling_cancellation_cannot_drop_unchanged_voltage():
    requirement=cancelled_cooling_requirement()
    check_valid(requirement)
    requirement.hard_constraints=[]
    check_rejected(requirement)


def test_multiturn_new_700_rating_rejects_old_650_source():
    requirement=changed_rating_requirement()
    check_valid(requirement)
    requirement.hard_constraints[0].value=650.0
    requirement.hard_constraints[0].source_span='连续耐压至少 650 V'
    check_rejected(requirement)


def test_fact_question_cannot_bypass_explicit_selection_constraints():
    question=fact_question()
    agent.validate_model_output(question,question.raw_text)
    question.raw_text+='另请选型：400 V 母线，连续耐压至少 650 V，必须底面散热。'
    before=question.model_dump(mode='json')
    with pytest.raises(ValueError,match='requirement_source'):
        agent.validate_model_output(question,question.raw_text)
    assert question.model_dump(mode='json')==before


def test_synthetic_fact_question_with_conditions_and_threshold_is_accepted():
    question=fact_question()
    before=question.model_dump(mode='json')
    parsed=agent.validate_model_output(question,question.raw_text)
    assert parsed.model_dump(mode='json')==before
    assert question.model_dump(mode='json')==before


def test_bare_number_is_not_sufficient_constraint_source():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.hard_constraints[0].source_span='650'
    check_rejected(requirement)


def test_same_threshold_at_two_temperatures_requires_both_constraints():
    requirement=selection_requirement()
    second=requirement.hard_constraints[-1].model_copy(deep=True)
    second.constraint_id='hot_resistance'
    second.conditions['tj_deg_c']=150.0
    second.source_span=second.source_span.replace('25°C','150°C')
    requirement.raw_text+='要求'+second.source_span+'。'
    requirement.hard_constraints.append(second)
    check_valid(requirement)
    requirement.hard_constraints.pop()
    check_rejected(requirement)


def test_cancelling_top_preference_keeps_bottom_hard_constraint():
    requirement=selection_requirement()
    requirement.raw_text='第1轮用户输入：'+requirement.raw_text+'\n第2轮用户输入：取消顶面散热偏好；其余条件不变。'
    check_valid(requirement)
    requirement.hard_constraints=[c for c in requirement.hard_constraints if c.field!='cooling_type']
    check_rejected(requirement)


@pytest.mark.parametrize('conditions',[
    {'tj_deg_c':125.0,'ig_a':0.026,'id_a':10.0},
    {'tj_deg_c':25.0,'ig_a':26.0,'id_a':10.0},
    {'tj_deg_c':25.0,'ig_a':10.0,'id_a':0.026},
],ids=['changed_temperature','milliamps_as_amps','gate_and_drain_current_swapped'])
def test_resistance_conditions_keep_labels_values_and_normalized_units(conditions):
    requirement=gate_current_requirement()
    check_valid(requirement)
    requirement.hard_constraints[2].conditions=conditions
    check_rejected(requirement)


def test_rated_current_case_temperature_cannot_become_junction_temperature():
    requirement=rated_current_requirement()
    check_valid(requirement)
    requirement.hard_constraints[1].conditions={'tj_deg_c':25.0}
    check_rejected(requirement)


def test_maximum_resistance_cannot_be_rewritten_as_typical():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.hard_constraints[2].value_type='typ'
    check_rejected(requirement)


@pytest.mark.parametrize('temperature,limit',[(25,60),(175,80)])
@pytest.mark.parametrize('label',['最大导通电阻','RDS(on) 最大'])
def test_explicit_maximum_resistance_word_order_preserves_type_and_conditions(temperature, limit, label):
    # 复现E21-04/05原文结构；这里只核对输入语义，不提供任何器件事实。
    span=f'在 Tj = {temperature} °C、VGS = 18 V、ID = 20.1 A 时，{label}必须不超过 {limit} mΩ'
    requirement=Requirement(raw_text=f'选最低耐压等级至少 650 V 的 SiC MOSFET，{span}。',hard_constraints=[
        {'constraint_id':'rating','field':'device_vds_rating_min_v','operator':'>=','value':650,'unit':'V',
         'source_span':'最低耐压等级至少 650 V'},
        {'constraint_id':'resistance','field':'rds_on','operator':'<=','value':limit/1000,'unit':'ohm',
         'value_type':'max','conditions':{'tj_deg_c':temperature,'vgs_v':18,'id_a':20.1},'source_span':span}])
    parsed=check_valid(requirement)
    assert parsed.hard_constraints[1].value_type=='max'
    assert parsed.hard_constraints[1].conditions=={'tj_deg_c':temperature,'vgs_v':18,'id_a':20.1}
    requirement.hard_constraints[1].value_type='typ'
    check_rejected(requirement)


@pytest.mark.parametrize('text',[
    '最大额定电流至少 10 A，RDS(on) 不超过 60 mΩ',
    'RDS(on) 不超过 60 mΩ，最大重复电压 500 V',
    'RDS(on) 最大额定电流至少 10 A',
    'RDS(on) 最大重复电压 500 V',
])
def test_other_maximum_quantities_do_not_supply_resistance_value_type(text):
    from ganselect.requirement_guard import _value_type
    assert _value_type(text) is None


def test_maximum_repetitive_voltage_does_not_turn_unspecified_resistance_into_max():
    requirement=selection_requirement()
    requirement.raw_text=requirement.raw_text.replace('RDS(on) 最大值','RDS(on)').replace('70 mΩ。','70 mΩ，最大重复电压 500 V。')
    requirement.operating_context.max_repetitive_voltage_v=500.0
    requirement.hard_constraints[2].source_span=requirement.hard_constraints[2].source_span.replace('RDS(on) 最大值','RDS(on)')
    requirement.hard_constraints[2].value_type=None
    check_valid(requirement)
    requirement.hard_constraints[2].value_type='max'
    check_rejected(requirement)


def test_missing_resistance_conditions_preserve_constraint_for_gate_zero():
    from ganselect.rules import gate_zero
    parsed=check_valid(missing_resistance_conditions_requirement())
    resistance=next(c for c in parsed.hard_constraints if c.field=='rds_on')
    assert resistance.value==70
    assert resistance.value_type=='max'
    assert resistance.conditions=={}
    assert any('resistance' in question for question in gate_zero(parsed))


def test_kilovolts_are_equivalent_to_volts():
    requirement=scaled_voltage_and_frequency_requirement()
    check_valid(requirement)
    requirement.hard_constraints[0].value=0.7
    requirement.hard_constraints[0].unit='kV'
    check_valid(requirement)


def test_kilohertz_must_be_normalized_to_hertz_in_operating_context():
    requirement=scaled_voltage_and_frequency_requirement()
    parsed=check_valid(requirement)
    assert parsed.operating_context.switching_frequency_hz==500000
    requirement.operating_context.switching_frequency_hz=500.0
    check_rejected(requirement)


def test_additional_rating_in_same_turn_does_not_erase_existing_hard_requirement():
    requirement=added_rating_requirement()
    check_valid(requirement)
    requirement.hard_constraints=requirement.hard_constraints[1:]
    check_rejected(requirement)


def test_strict_resistance_limit_cannot_be_relaxed_to_inclusive_limit():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.raw_text=requirement.raw_text.replace('不超过 70 mΩ','< 70 mΩ')
    requirement.hard_constraints[2].source_span=requirement.hard_constraints[2].source_span.replace('不超过 70 mΩ','< 70 mΩ')
    check_rejected(requirement)


def test_multiturn_bus_change_does_not_change_device_rating():
    requirement=changed_bus_requirement()
    parsed=check_valid(requirement)
    assert parsed.operating_context.bus_voltage_v==450
    assert parsed.hard_constraints[0].value==650
    requirement.hard_constraints[0].value=450.0
    requirement.hard_constraints[0].source_span='母线改为 450 V'
    check_rejected(requirement)


def test_fact_claimed_value_and_comparison_threshold_cannot_be_exchanged():
    question=fact_question()
    agent.validate_model_output(question,question.raw_text)
    question.claimed_value,question.threshold_value=question.threshold_value,question.claimed_value
    with pytest.raises(ValueError,match='requirement_source'):
        agent.validate_model_output(question,question.raw_text)


def test_fact_strict_comparison_cannot_become_inclusive():
    question=fact_question()
    agent.validate_model_output(question,question.raw_text)
    question.comparison_operator='>='
    with pytest.raises(ValueError,match='requirement_source'):
        agent.validate_model_output(question,question.raw_text)


def test_entire_request_source_still_binds_value_to_correct_field():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.hard_constraints[0].source_span=requirement.raw_text
    check_valid(requirement)
    requirement.hard_constraints[0].value=400.0
    check_rejected(requirement)


def test_fact_threshold_cannot_be_reused_as_user_claimed_value():
    question=fact_question()
    agent.validate_model_output(question,question.raw_text)
    question.claimed_value=question.threshold_value
    question.claimed_source_span='50.5 mΩ'
    with pytest.raises(ValueError,match='requirement_source'):
        agent.validate_model_output(question,question.raw_text)


def test_cooling_cancellation_does_not_swallow_simultaneous_rating_change():
    requirement=cancelled_cooling_and_changed_rating_requirement()
    parsed=check_valid(requirement)
    assert [(c.field,c.value) for c in parsed.hard_constraints]==[('device_vds_rating_min_v',700)]
    requirement.hard_constraints[0].value=650.0
    requirement.hard_constraints[0].source_span='连续耐压至少 650 V'
    check_rejected(requirement)


def test_voltage_upper_bound_cannot_be_parsed_as_minimum_rating():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.raw_text=requirement.raw_text.replace('连续耐压至少 650 V','连续耐压不超过 650 V')
    requirement.hard_constraints[0].source_span='连续耐压不超过 650 V'
    check_rejected(requirement)


def test_alternative_cooling_surfaces_cannot_be_reduced_to_top_side_only():
    requirement=selection_requirement()
    check_valid(requirement)
    requirement.raw_text=requirement.raw_text.replace('必须底面散热','必须顶面或底面散热')
    requirement.hard_constraints[1].value='top_side'
    requirement.hard_constraints[1].source_span='必须顶面或底面散热'
    check_rejected(requirement)


@pytest.mark.parametrize('omitted',['conditions','value_type','claimed','threshold'])
def test_fact_full_input_obligations_cannot_be_hidden_by_shorter_source_span(omitted):
    question=fact_question()
    agent.validate_model_output(question,question.raw_text)
    if omitted=='conditions':
        question.conditions={}
        question.parameter_source_span='RDS(on) 典型值'
    elif omitted=='value_type':
        question.value_type=None
        question.parameter_source_span='RDS(on)'
    else:
        setattr(question,omitted+'_value',None)
        setattr(question,omitted+'_unit',None)
        setattr(question,omitted+'_source_span',None)
        if omitted=='threshold':
            question.comparison_operator=None
    with pytest.raises(ValueError,match='requirement_source'):
        agent.validate_model_output(question,question.raw_text)


def test_gate_charge_in_nanocoulombs_is_a_valid_fact_question():
    question=gate_charge_fact_question()
    before=question.model_dump(mode='json')
    parsed=agent.validate_model_output(question,question.raw_text)
    assert parsed.model_dump(mode='json')==before
    assert question.model_dump(mode='json')==before
