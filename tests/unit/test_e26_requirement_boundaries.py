"""E26 合成需求回归；数值只测试解析语义，不作为真实器件事实。"""
import pytest

from ganselect.requirement_guard import validate_requirement_source, validate_fact_source
from ganselect.rules import gate_zero
from requirement_sources import (
    soft_requirement, gate_current_requirement, rated_current_requirement,
    cancelled_cooling_requirement, changed_rating_requirement, selection_requirement,
)
from e24_charge_conditions import charge_question


def test_equivalent_kilovolt_preserves_bus_and_continuous_rating():
    q = soft_requirement()
    q.raw_text = q.raw_text.replace('400 V', '0.4 kV').replace('650 V', '0.65 kV')
    q.hard_constraints[0].source_span = '连续耐压至少 0.65 kV'
    validate_requirement_source(q)
    q.operating_context.bus_voltage_v = 0.4
    with pytest.raises(ValueError, match='context_mismatch'):
        validate_requirement_source(q)


def test_reordered_resistance_conditions_preserve_ampere_conversion():
    q = gate_current_requirement()
    c = q.hard_constraints[2]
    span = 'ID=10 A、IG=0.026 A、Tj=25°C 时 RDS(on) 最大值不超过 0.07 Ω'
    q.raw_text = q.raw_text.replace(c.source_span, span)
    c.source_span = span
    validate_requirement_source(q)
    c.conditions['ig_a'] = 26
    with pytest.raises(ValueError, match='constraint_mismatch'):
        validate_requirement_source(q)


def test_milliampere_rated_current_cannot_become_actual_current():
    q = rated_current_requirement()
    q.raw_text = q.raw_text.replace('10 A', '10000 mA')
    q.hard_constraints[1].source_span = q.hard_constraints[1].source_span.replace('10 A', '10000 mA')
    validate_requirement_source(q)
    q.hard_constraints[1].field = 'actual_current_a'
    with pytest.raises(ValueError, match='constraint_mismatch'):
        validate_requirement_source(q)


def test_multiturn_bus_restore_rejects_stale_context():
    q = soft_requirement()
    q.raw_text = ('第1轮用户输入：' + q.raw_text + '\n第2轮用户输入：修改母线电压为651 V；其余条件不变。'
                  '\n第3轮用户输入：将母线电压改为400 V；其余条件不变。')
    validate_requirement_source(q)
    q.operating_context.bus_voltage_v = 651
    with pytest.raises(ValueError, match='context_mismatch'):
        validate_requirement_source(q)


def test_cooling_cancellation_cannot_delete_unmodified_voltage():
    q = cancelled_cooling_requirement()
    validate_requirement_source(q)
    q.hard_constraints.clear()
    with pytest.raises(ValueError, match='omitted_constraint'):
        validate_requirement_source(q)


def test_combined_cancellation_and_rating_change_rejects_old_rating():
    q = changed_rating_requirement()
    q.raw_text = q.raw_text.replace('修改要求：器件连续耐压至少 700 V',
                                  '取消必须顶面散热，并且将器件连续耐压改为至少700 V')
    q.hard_constraints = q.hard_constraints[:1]
    q.hard_constraints[0].source_span = '器件连续耐压改为至少700 V'
    validate_requirement_source(q)
    q.hard_constraints[0].value = 650
    with pytest.raises(ValueError, match='constraint_mismatch'):
        validate_requirement_source(q)


def test_missing_resistance_value_type_requires_clarification():
    q = selection_requirement()
    q.raw_text = q.raw_text.replace('最大值', '')
    q.hard_constraints[2].source_span = q.hard_constraints[2].source_span.replace('最大值', '')
    q.hard_constraints[2].value_type = None
    validate_requirement_source(q)
    assert any('值类型' in question for question in gate_zero(q))


def test_conflicting_case_temperatures_cannot_keep_one():
    q = rated_current_requirement()
    q.raw_text = q.raw_text.replace('Tc=25°C', 'Tc=25°C且Tc=100°C')
    with pytest.raises(ValueError, match='ambiguous_conditions'):
        validate_requirement_source(q)


def test_two_bus_values_without_modification_cannot_keep_one():
    q = soft_requirement()
    q.raw_text = q.raw_text.replace('400 V 母线', '400 V 母线，450 V 母线')
    with pytest.raises(ValueError, match='context_mismatch'):
        validate_requirement_source(q)


def test_negative_gate_sweep_start_cannot_default_to_zero():
    q = charge_question('VGS=-3 to 18 V')
    q.conditions['vgs_start_v'] = -3
    validate_fact_source(q)
    q.conditions['vgs_start_v'] = 0
    with pytest.raises(ValueError, match='condition_mismatch'):
        validate_fact_source(q)


def test_drain_voltage_cannot_be_replaced_by_supply_voltage():
    q = charge_question()
    q.raw_text = q.raw_text.replace('VDD=400 V', 'VDS=400 V')
    q.conditions['vds_v'] = q.conditions.pop('vdd_v')
    validate_fact_source(q)
    q.conditions['vdd_v'] = q.conditions.pop('vds_v')
    with pytest.raises(ValueError, match='condition_mismatch'):
        validate_fact_source(q)


def test_maximum_charge_cannot_be_answered_with_typical_semantics():
    q = charge_question(kind='max')
    validate_fact_source(q)
    q.value_type = 'typ'
    with pytest.raises(ValueError, match='fact_parameter_mismatch'):
        validate_fact_source(q)
