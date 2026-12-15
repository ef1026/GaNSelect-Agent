import pytest
from ganselect.schemas import Requirement
from ganselect.rules import gate_zero, query_devices


def test_context_and_units(request_data, devices):
    assert request_data.operating_context.bus_voltage_v == 400
    assert request_data.hard_constraints[0].value == 650
    assert request_data.operating_context.actual_current_a is None
    assert request_data.operating_context.switching_frequency_hz is None
    expected = query_devices(devices,request_data)
    request_data.hard_constraints[-1].value = .07
    request_data.hard_constraints[-1].unit = 'ohm'
    assert query_devices(devices,request_data) == expected


def test_clarification(request_data):
    assert gate_zero(Requirement(raw_text='最好GaN'))
    assert not gate_zero(Requirement(raw_text='400V母线，偏低导通电阻',operating_context={'bus_voltage_v':400},soft_preferences=['conduction']))
    request_data.hard_constraints[-1].value_type = None
    assert gate_zero(request_data)


@pytest.mark.parametrize('key,value', [('unit','nC'),('operator','!='),('value',-650)])
def test_bad_constraint(request_data,key,value):
    data = request_data.model_dump()
    data['hard_constraints'][0][key] = value
    with pytest.raises(ValueError):
        Requirement.model_validate(data)


def test_known_bus_can_reach_voltage_boundary_without_invented_goal(devices):
    request=Requirement(raw_text='在800V连续母线上使用，瞬态耐压高就行。',operating_context={'bus_voltage_v':800})
    assert not gate_zero(request)
    result=query_devices(devices,request)
    assert result['rejected']==['SYN_A','SYN_B','SYN_C']
    assert result['candidates']==[]
