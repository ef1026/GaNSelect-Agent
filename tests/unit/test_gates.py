import pytest
from ganselect.rules import query_devices
from ganselect.schemas import Constraint


def row(result, device, constraint):
    return next(r for r in result['gate_results'] if r['device_id']==device and r['constraint_id']==constraint)


def test_g1_and_evidence(devices,request_data,evidence):
    result=query_devices(devices,request_data)
    assert result['candidates']==['SYN_A']
    assert result['rejected']==['SYN_B']
    assert result['unresolved']==['SYN_C']
    assert len(result['gate_results']) == 21
    ids={e.evidence_id for e in evidence}
    assert all(set(r['evidence_ids']) <= ids for r in result['gate_results'])


def test_g2(devices,request_data):
    request_data.operating_context.bus_voltage_v=800
    assert query_devices(devices,request_data)['rejected']==['SYN_A','SYN_B','SYN_C']


@pytest.mark.parametrize('voltage,status',[(649,'pass'),(650,'pass'),(651,'reject')])
def test_g3(devices,request_data,voltage,status):
    request_data.hard_constraints[0].value=voltage
    result=query_devices(devices,request_data)
    assert all(row(result,d.device_id,'voltage')['status']==status for d in devices)


@pytest.mark.parametrize('resistance,status',[(64,'reject'),(65,'pass'),(66,'pass')])
def test_g4(devices,request_data,resistance,status):
    request_data.hard_constraints[-1].value=resistance
    assert row(query_devices(devices,request_data),'SYN_A','resistance')['status']==status


def test_g5_g6(devices,request_data):
    request_data.operating_context.bus_voltage_v=550
    result=query_devices(devices,request_data)
    assert result['candidates']==['SYN_A']
    assert row(result,'SYN_A','manufacturer_recommendation')['warnings']
    assert not row(result,'SYN_B','manufacturer_recommendation')['warnings']
    request_data.hard_constraints.append(Constraint(constraint_id='user_ratio',field='voltage_fraction',operator='<=',value=.8,unit='dimensionless',source_span='人工输入'))
    assert query_devices(devices,request_data)['rejected']==['SYN_A','SYN_B','SYN_C']


def test_g7_g8(devices,request_data):
    request_data.hard_constraints=request_data.hard_constraints[:2]
    assert query_devices(devices,request_data)['candidates']==['SYN_A','SYN_C']
    request_data.hard_constraints.append(Constraint(constraint_id='actual',field='actual_current_a',operator='>=',value=10,unit='A',source_span='实际承载'))
    result=query_devices(devices,request_data)
    assert result['unresolved']==['SYN_A','SYN_C']
    assert row(result,'SYN_A','actual')['reason_code']=='actual_current_thermal_waveform_not_verified'


@pytest.mark.parametrize('temperature,status',[(150,'pass'),(151,'reject')])
def test_g9(devices,request_data,temperature,status):
    request_data.hard_constraints=[Constraint(constraint_id='tj',field='tj_max',operator='>=',value=temperature,unit='degC',source_span='人工输入')]
    result=query_devices(devices,request_data)
    assert row(result,'SYN_A','tj')['status']==status
    assert row(result,'SYN_B','tj')['status']==status
    assert row(result,'SYN_C','tj')['status']=='unknown'


def test_g10(devices,request_data):
    next(p for p in devices[0].parameters if p.name=='id').rating_kind='pulsed'
    assert row(query_devices(devices,request_data),'SYN_A','current')['status']=='unknown'


def test_missing_max_never_uses_typical(devices,request_data):
    # synthetic SYN_A的typ足够小，也不能替代缺失的max证明硬上限。
    maximum=next(p for p in devices[0].parameters if p.name=='rds_on' and p.value_type=='max')
    maximum.value=None
    maximum.missing_reason='not_disclosed'
    result=query_devices(devices,request_data)
    assert row(result,'SYN_A','resistance')['status']=='unknown'
    assert 'SYN_A' not in result['candidates']
