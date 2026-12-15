"""合成反例：未支持的明确扫描范围不能通过丢掉条件变成已核对问答。"""
import pytest

from ganselect.agent import validate_model_output
from e24_charge_conditions import charge_question


@pytest.mark.parametrize('parameter,sweep,point',[
    ('qg','VGS=0-15 V',False),
    ('qg','VGS=0 V-15 V',True),
    ('qoss','VDS=0-300 V',False),
    ('qoss','VDS=0 V-300 V',True),
])
def test_unrecognized_sweep_cannot_drop_endpoints_or_become_single_point(parameter,sweep,point):
    question=charge_question(sweep,parameter=parameter)
    if parameter=='qg':
        question.conditions.pop('vgs_start_v')
        question.conditions.pop('vgs_end_v')
        if point:
            question.conditions['vgs_v']=0.0
    else:
        question.raw_text=f'SYN_A 在Tj=25°C、VGS=0 V、{sweep}时，Qoss典型值是多少？'
        question.conditions['vgs_v']=0.0
        if point:
            question.conditions['vds_v']=0.0
    # 原文15/300 V终点不能被省略；不要求新增这种范围语法，只要求保守拒绝。
    with pytest.raises(ValueError,match='requirement_source'):
        validate_model_output(question,question.raw_text)
