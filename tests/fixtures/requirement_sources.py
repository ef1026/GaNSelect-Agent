"""需求来源校验的合成输入；不代表真实器件参数或工程工况。"""
from ganselect.fact_check import FactQuestion
from ganselect.schemas import Requirement


def selection_requirement(rating=650, gate_voltage=3):
    rating_span=f'连续耐压至少 {rating} V'
    resistance_span=f'Tj=25°C、VGS={gate_voltage} V、ID=10 A 时 RDS(on) 最大值不超过 70 mΩ'
    text=f'合成需求：400 V 母线，选择{rating_span}的 GaN，必须底面散热；要求{resistance_span}。'
    return Requirement(raw_text=text,operating_context={'bus_voltage_v':400},hard_constraints=[
        {'constraint_id':'voltage','field':'device_vds_rating_min_v','operator':'>=','value':rating,'unit':'V','source_span':rating_span},
        {'constraint_id':'cooling','field':'cooling_type','operator':'==','value':'bottom_side','source_span':'必须底面散热'},
        {'constraint_id':'resistance','field':'rds_on','operator':'<=','value':70,'unit':'mOhm','value_type':'max',
         'conditions':{'tj_deg_c':25,'vgs_v':gate_voltage,'id_a':10},'source_span':resistance_span},
    ])


def soft_requirement():
    text='合成需求：400 V 母线，选择连续耐压至少 650 V 的 GaN，最好顶面散热，偏低导通电阻。'
    return Requirement(raw_text=text,operating_context={'bus_voltage_v':400},soft_preferences=['top_side','conduction'],hard_constraints=[
        {'constraint_id':'voltage','field':'device_vds_rating_min_v','operator':'>=','value':650,'unit':'V','source_span':'连续耐压至少 650 V'},
    ])


def cancelled_cooling_requirement():
    text=('第1轮用户输入：合成需求：400 V 母线，选择连续耐压至少 650 V 的 GaN，必须顶面散热，偏低导通电阻。\n'
          '第2轮用户输入：修改要求：散热面不限，取消必须顶面散热；其余条件不变。')
    return Requirement(raw_text=text,operating_context={'bus_voltage_v':400},soft_preferences=['conduction'],hard_constraints=[
        {'constraint_id':'voltage','field':'device_vds_rating_min_v','operator':'>=','value':650,'unit':'V','source_span':'连续耐压至少 650 V'},
    ])


def changed_rating_requirement():
    text=('第1轮用户输入：合成需求：400 V 母线，选择连续耐压至少 650 V 的 GaN，必须顶面散热。\n'
          '第2轮用户输入：修改要求：器件连续耐压至少 700 V；其余条件不变。')
    return Requirement(raw_text=text,operating_context={'bus_voltage_v':400},hard_constraints=[
        {'constraint_id':'voltage','field':'device_vds_rating_min_v','operator':'>=','value':700,'unit':'V','source_span':'器件连续耐压至少 700 V'},
        {'constraint_id':'cooling','field':'cooling_type','operator':'==','value':'top_side','source_span':'必须顶面散热'},
    ])


def fact_question():
    parameter_span='Tj=25°C、VGS=3 V、ID=10 A 下的 RDS(on) 典型值'
    text=f'合成事实问题：SYN_A 在{parameter_span}是 51 mΩ 吗？它是否大于 50.5 mΩ？'
    return FactQuestion(request_kind='fact_check',raw_text=text,device_id='SYN_A',parameter_name='rds_on',value_type='typ',
        conditions={'tj_deg_c':25,'vgs_v':3,'id_a':10},parameter_source_span=parameter_span,
        claimed_value=51,claimed_unit='mOhm',claimed_source_span='51 mΩ',
        threshold_value=50.5,threshold_unit='mOhm',threshold_source_span='大于 50.5 mΩ',comparison_operator='>')


def gate_current_requirement():
    requirement=selection_requirement()
    requirement.raw_text=requirement.raw_text.replace('VGS=3 V','IG=26 mA')
    resistance=requirement.hard_constraints[2]
    resistance.source_span=resistance.source_span.replace('VGS=3 V','IG=26 mA')
    resistance.conditions={'tj_deg_c':25.0,'ig_a':0.026,'id_a':10.0}
    return requirement


def rated_current_requirement():
    span='Datasheet 在 Tc=25°C 的连续额定电流至少 10 A'
    text=f'合成需求：400 V 母线，选择连续耐压至少 650 V 的 GaN；要求{span}。'
    return Requirement(raw_text=text,operating_context={'bus_voltage_v':400},hard_constraints=[
        {'constraint_id':'voltage','field':'device_vds_rating_min_v','operator':'>=','value':650,'unit':'V','source_span':'连续耐压至少 650 V'},
        {'constraint_id':'current','field':'rated_id','operator':'>=','value':10,'unit':'A','conditions':{'tc_deg_c':25},'source_span':span},
    ])


def missing_resistance_conditions_requirement():
    requirement=selection_requirement()
    resistance=requirement.hard_constraints[2]
    span='RDS(on) 最大值不超过 70 mΩ'
    requirement.raw_text=requirement.raw_text.replace(resistance.source_span,span)
    resistance.source_span=span
    resistance.conditions={}
    return requirement


def scaled_voltage_and_frequency_requirement():
    requirement=selection_requirement(rating=700)
    requirement.raw_text=requirement.raw_text.replace('至少 700 V','至少 0.7 kV')+'开关频率 500 kHz。'
    requirement.hard_constraints[0].source_span='连续耐压至少 0.7 kV'
    requirement.operating_context.switching_frequency_hz=500000.0
    return requirement


def added_rating_requirement():
    requirement=soft_requirement()
    requirement.raw_text+='另外必须连续耐压至少 700 V。'
    requirement.hard_constraints.append(requirement.hard_constraints[0].model_copy(update={
        'constraint_id':'additional_voltage','value':700.0,'source_span':'必须连续耐压至少 700 V',
    }))
    return requirement


def changed_bus_requirement():
    text=('第1轮用户输入：合成需求：400 V 母线，选择连续耐压至少 650 V 的 GaN，必须顶面散热。\n'
          '第2轮用户输入：修改要求：母线改为 450 V；其余条件不变。')
    return Requirement(raw_text=text,operating_context={'bus_voltage_v':450},hard_constraints=[
        {'constraint_id':'voltage','field':'device_vds_rating_min_v','operator':'>=','value':650,'unit':'V','source_span':'连续耐压至少 650 V'},
        {'constraint_id':'cooling','field':'cooling_type','operator':'==','value':'top_side','source_span':'必须顶面散热'},
    ])


def cancelled_cooling_and_changed_rating_requirement():
    requirement=changed_rating_requirement()
    requirement.raw_text=requirement.raw_text.replace('修改要求：器件连续耐压至少 700 V',
        '修改要求：取消必须顶面散热并且器件连续耐压至少 700 V')
    requirement.hard_constraints=requirement.hard_constraints[:1]
    return requirement


def gate_charge_fact_question():
    parameter_span='Tj=25°C、VDS=400 V、ID=10 A、VGS=3 V 下的 Qg 典型值'
    text=f'合成事实问题：SYN_A 在{parameter_span}是 4.7 nC 吗？'
    return FactQuestion(request_kind='fact_check',raw_text=text,device_id='SYN_A',parameter_name='qg',value_type='typ',
        conditions={'tj_deg_c':25,'vds_v':400,'id_a':10,'vgs_v':3},parameter_source_span=parameter_span,
        claimed_value=4.7,claimed_unit='nC',claimed_source_span='4.7 nC')
