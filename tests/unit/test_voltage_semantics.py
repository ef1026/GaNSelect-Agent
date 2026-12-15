"""等级、带条件击穿下限与连续工作应力的独立回归；全部使用 synthetic 数据。"""
import pytest
from pydantic import ValidationError

from ganselect.rules import evaluate_device, query_devices
from ganselect.schemas import ParameterRecord
from voltage_semantics import voltage_device, voltage_record, voltage_request


def rows(device, request):
    return {row.constraint_id:row for row in evaluate_device(device, request)}


@pytest.mark.parametrize('required,status', [(650,'pass'), (651,'reject')])
def test_explicit_voltage_class_boundary_and_evidence(required, status):
    grade = voltage_record('voltage_class', conditions={'tj_deg_c':25})
    device = voltage_device(grade)
    request = voltage_request(required)
    before = (device.model_dump(mode='json'), request.model_dump(mode='json'))
    result = rows(device, request)['grade']
    assert result.status == status
    assert result.observed_value == 650
    assert result.parameter_ids == [grade.parameter_id]
    assert result.evidence_ids == [grade.evidence_id]
    assert (device.model_dump(mode='json'), request.model_dump(mode='json')) == before


@pytest.mark.parametrize('record_value,record_unit,required,required_unit', [
    (.65,'kV',650,'V'), (650,'V',.65,'kV'),
])
def test_voltage_class_accepts_equivalent_kilovolts(record_value, record_unit, required, required_unit):
    device = voltage_device(voltage_record('voltage_class', record_value, unit=record_unit))
    assert rows(device, voltage_request(required, unit=required_unit))['grade'].status == 'pass'


def test_explicit_class_conditions_match_without_inventing_conditions():
    grade = voltage_record('voltage_class', conditions={'tj_deg_c':25})
    result = rows(voltage_device(grade), voltage_request(conditions={'tj_deg_c':25}))['grade']
    assert result.status == 'pass' and result.parameter_ids == [grade.parameter_id]


@pytest.mark.parametrize('failure', ['missing_value','duplicate','condition_mismatch'])
def test_explicit_unusable_class_never_falls_back_to_favorable_continuous_rating(failure):
    grade = voltage_record('voltage_class', None if failure == 'missing_value' else 650,
                           conditions={'tj_deg_c':25})
    grades = [grade]
    if failure == 'duplicate':
        grades.append(voltage_record('voltage_class', 700, suffix='other_class', conditions={'tj_deg_c':25}))
    fallback = voltage_record('vds', 900)
    request = voltage_request(conditions={'tj_deg_c':150} if failure == 'condition_mismatch' else {})
    result = rows(voltage_device(*grades, fallback), request)['grade']
    assert result.status == 'unknown'
    assert set(result.parameter_ids) == {p.parameter_id for p in grades}
    assert set(result.evidence_ids) == {p.evidence_id for p in grades}
    assert fallback.parameter_id not in result.parameter_ids


@pytest.mark.parametrize('required,status', [(650,'pass'), (651,'reject')])
def test_legacy_continuous_rating_fallback_preserves_gan_boundary(required, status):
    fallback = voltage_record('vds', 650)
    result = rows(voltage_device(fallback), voltage_request(required))['grade']
    assert result.status == status
    assert result.parameter_ids == [fallback.parameter_id]
    assert result.evidence_ids == [fallback.evidence_id]


def test_breakdown_min_alone_does_not_invent_a_product_class():
    breakdown = voltage_record('vds_breakdown', 650, conditions={'tj_deg_c':25,'vgs_v':0,'id_a':.0006})
    device = voltage_device(breakdown)
    request = voltage_request()
    before = device.model_dump(mode='json')
    result = query_devices([device], request)
    assert result['candidates'] == []
    assert result['unresolved'] == [device.device_id]
    assert rows(device, request)['grade'].status == 'unknown'
    assert device.model_dump(mode='json') == before


@pytest.mark.parametrize('rating_kind', ['pulsed','transient'])
def test_pulse_or_transient_rating_cannot_support_class_or_working_stress(rating_kind):
    pulse = voltage_record('vds', 900, rating_kind=rating_kind)
    device = voltage_device(pulse, voltage_record('vds_breakdown', 650))
    result = rows(device, voltage_request(bus=600, repetitive=600))
    for key in ['grade','context.bus_voltage_v','context.max_repetitive_voltage_v']:
        assert result[key].status == 'unknown'
        assert pulse.parameter_id not in result[key].parameter_ids


@pytest.mark.parametrize('kind', ['voltage_class','vds_breakdown'])
def test_grade_or_breakdown_cannot_support_bus_repetitive_or_fraction(kind):
    device = voltage_device(voltage_record(kind, 650))
    result = rows(device, voltage_request(bus=400, repetitive=450, fraction=.8))
    for key in ['context.bus_voltage_v','context.max_repetitive_voltage_v','fraction']:
        assert result[key].status == 'unknown'


def test_grade_650_does_not_override_continuous_600_stress_rejection():
    grade = voltage_record('voltage_class', 650)
    continuous = voltage_record('vds', 600)
    device = voltage_device(grade, continuous, voltage_record('vds_breakdown', 800))
    request = voltage_request(bus=625, repetitive=625)
    result = rows(device, request)
    assert result['grade'].status == 'pass'
    assert result['grade'].parameter_ids == [grade.parameter_id]
    for key in ['context.bus_voltage_v','context.max_repetitive_voltage_v']:
        assert result[key].status == 'reject'
        assert result[key].observed_value == 600
        assert result[key].parameter_ids == [continuous.parameter_id]
        assert result[key].evidence_ids == [continuous.evidence_id]
    selection = query_devices([device], request)
    assert selection['candidates'] == [] and selection['rejected'] == [device.device_id]


def test_explicit_continuous_requirement_cannot_be_satisfied_by_grade_only():
    device = voltage_device(voltage_record('voltage_class', 650), voltage_record('vds_breakdown', 800))
    request = voltage_request(voltage_phrase='连续耐压')
    result = rows(device, request)['grade']
    assert result.status == 'unknown'
    assert query_devices([device], request)['candidates'] == []


def test_explicit_continuous_requirement_uses_lower_continuous_record():
    grade = voltage_record('voltage_class', 650)
    continuous = voltage_record('vds', 600)
    request = voltage_request(voltage_phrase='连续耐压')
    result = rows(voltage_device(grade, continuous), request)['grade']
    assert result.status == 'reject'
    assert result.observed_value == 600
    assert result.parameter_ids == [continuous.parameter_id]
    assert result.evidence_ids == [continuous.evidence_id]


@pytest.mark.parametrize('phrase,basis', [
    ('最低耐压等级','voltage_class'),
    ('连续耐压','continuous_rating'),
    ('击穿电压下限','breakdown_minimum'),
    ('合成旧输入的耐压','continuous_rating'),
])
def test_voltage_basis_is_normalized_and_saved_from_source_span(phrase, basis):
    request = voltage_request(voltage_phrase=phrase)
    assert request.hard_constraints[0].voltage_basis == basis
    assert request.model_dump(mode='json')['hard_constraints'][0]['voltage_basis'] == basis


@pytest.mark.parametrize('required,status', [(650,'pass'), (651,'reject')])
def test_explicit_breakdown_minimum_uses_only_matching_test_conditions(required, status):
    conditions = {'tj_deg_c':25,'vgs_v':0,'id_a':.0006}
    breakdown = voltage_record('vds_breakdown', 650, conditions=conditions)
    device = voltage_device(breakdown, voltage_record('voltage_class', 900), voltage_record('vds', 900))
    request = voltage_request(required, conditions=conditions, voltage_phrase='击穿电压下限')
    result = rows(device, request)['grade']
    assert result.status == status
    assert result.observed_value == 650
    assert result.parameter_ids == [breakdown.parameter_id]
    assert result.evidence_ids == [breakdown.evidence_id]


def test_breakdown_mismatched_temperature_is_unknown_without_grade_fallback():
    breakdown = voltage_record('vds_breakdown', 650, conditions={'tj_deg_c':25,'vgs_v':0,'id_a':.0006})
    device = voltage_device(breakdown, voltage_record('voltage_class', 900), voltage_record('vds', 900))
    request = voltage_request(conditions={'tj_deg_c':150,'vgs_v':0,'id_a':.0006}, voltage_phrase='击穿电压下限')
    assert rows(device, request)['grade'].status == 'unknown'
    assert query_devices([device], request)['candidates'] == []


@pytest.mark.parametrize('missing', ['tj_deg_c','vgs_v','id_a'])
def test_breakdown_missing_test_condition_requires_clarification(missing):
    conditions = {'tj_deg_c':25,'vgs_v':0,'id_a':.0006}
    breakdown = voltage_record('vds_breakdown', 650, conditions=conditions)
    request = voltage_request(conditions={k:v for k,v in conditions.items() if k != missing},
                              voltage_phrase='击穿电压下限')
    result = query_devices([voltage_device(breakdown)], request)
    assert result['status'] == 'needs_clarification'
    assert result['clarification_questions']
    assert result['candidates'] == result['rejected'] == result['unresolved'] == []


def test_fraction_uses_continuous_rating_even_when_grade_would_pass():
    grade = voltage_record('voltage_class', 650)
    continuous = voltage_record('vds', 600)
    result = rows(voltage_device(grade, continuous), voltage_request(bus=500, fraction=.8))
    assert result['grade'].status == 'pass'
    assert result['fraction'].status == 'reject'  # 500 > 0.8*600，不能改用0.8*650。
    assert result['fraction'].parameter_ids == [continuous.parameter_id]
    assert result['fraction'].evidence_ids == [continuous.evidence_id]


def test_continuous_equality_only_claims_datasheet_boundary():
    continuous = voltage_record('vds', 650)
    result = rows(voltage_device(continuous), voltage_request(bus=650))['context.bus_voltage_v']
    assert result.status == 'pass'
    warning = ' '.join(result.warnings)
    assert '边界' in warning and '未验证' in warning
    assert result.parameter_ids == [continuous.parameter_id]


def test_gate_one_keeps_missing_continuous_record_when_checking_uniqueness():
    known = voltage_record('vds', 650, suffix='continuous_25', conditions={'tj_deg_c':25})
    missing = voltage_record('vds', None, suffix='continuous_175', conditions={'tj_deg_c':175})
    device = voltage_device(known, missing, voltage_record('voltage_class', 900))
    result = rows(device, voltage_request(bus=600, repetitive=600))
    for key in ['context.bus_voltage_v','context.max_repetitive_voltage_v']:
        assert result[key].status == 'unknown'
        assert set(result[key].parameter_ids) == {known.parameter_id, missing.parameter_id}
        assert set(result[key].evidence_ids) == {known.evidence_id, missing.evidence_id}


def test_gate_one_single_null_continuous_record_cannot_fall_back_to_grade_or_breakdown():
    missing = voltage_record('vds', None, conditions={'tj_deg_c':175})
    device = voltage_device(missing, voltage_record('voltage_class', 900), voltage_record('vds_breakdown', 900))
    result = rows(device, voltage_request(bus=600, repetitive=600))
    for key in ['context.bus_voltage_v','context.max_repetitive_voltage_v']:
        assert result[key].status == 'unknown'
        assert result[key].observed_value is None
        assert result[key].parameter_ids == [missing.parameter_id]
        assert result[key].evidence_ids == [missing.evidence_id]


@pytest.mark.parametrize('name,value_type,rating_kind', [
    ('voltage_class','min','not_applicable'),
    ('voltage_class','max','not_applicable'),
    ('voltage_class','nominal','continuous'),
    ('voltage_class','nominal','pulsed'),
    ('vds_breakdown','max','not_applicable'),
    ('vds_breakdown','typ','not_applicable'),
    ('vds_breakdown','min','continuous'),
    ('vds_breakdown','min','transient'),
])
def test_schema_rejects_wrong_voltage_parameter_semantics(name, value_type, rating_kind):
    valid = voltage_record(name).model_dump(mode='json')
    invalid = {**valid, 'value_type':value_type, 'rating_kind':rating_kind}
    with pytest.raises(ValidationError):
        ParameterRecord.model_validate(invalid)
    assert ParameterRecord.model_validate(valid).model_dump(mode='json') == valid
