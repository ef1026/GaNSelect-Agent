"""Synthetic records: VDD and VDS remain distinct test conditions."""
import pytest
from ganselect.compare import compare_records


@pytest.mark.parametrize('second_supply,second_value,status', [
    ('vdd_v',400,'comparable'), ('vdd_v',300,'not_directly_comparable'),
    ('vds_v',400,'not_directly_comparable'), ('vdd_v',None,'unknown'),
])
def test_qg_supply_semantics(devices, second_supply, second_value, status):
    records=[next(p for p in d.parameters if p.name=='qg' and p.value_type=='typ') for d in devices[:2]]
    common={'id_a':20,'vgs_start_v':0,'vgs_end_v':18,'tj_deg_c':25}
    records[0].conditions={**common,'vdd_v':400}
    records[1].conditions={**common,second_supply:second_value}
    result=compare_records(records)
    assert result['status']==status
    if status!='comparable':
        assert result['lower_device_ids']==[]


def test_qg_equal_supply_does_not_hide_different_current(devices):
    records=[next(p for p in d.parameters if p.name=='qg' and p.value_type=='typ') for d in devices[:2]]
    for p,current in zip(records,[20.1,8.9]):
        p.conditions={'vdd_v':400,'id_a':current,'vgs_start_v':0,'vgs_end_v':18,'tj_deg_c':25}
    result=compare_records(records)
    assert result['status']=='not_directly_comparable'
    assert result['differences']==['id_a'] and result['lower_device_ids']==[]
