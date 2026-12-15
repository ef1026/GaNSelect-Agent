"""Device Compare：调用同一个确定性比较器，不调用模型。"""
import streamlit as st
from ui_components import comparison_view, evidence_view, json_text, workbench_style

from ganselect.ingest import project_root
from ganselect.presentation import comparison_bundle
from ganselect.repository import Repository

st.set_page_config(page_title='GaNSelect · 器件对比', layout='wide')
root = project_root()
workbench_style('Device Compare', '器件对比', '按手册工况对照导通电阻、栅极电荷和输出电荷。')


def reset_comparison():
    for key in ['compare_device_ids', 'compare_temperature']:
        st.session_state.pop(key, None)


with st.container(key='filters'):
    source, devices = st.columns([1, 3])
    scope = source.selectbox('资料范围', ['gan', 'sic'], key='compare_corpus_scope',
                             format_func=lambda value: {'gan':'GaN', 'sic':'SiC'}[value], on_change=reset_comparison)
    try:
        repo = Repository(root, corpus_scope=scope)
    except (OSError, ValueError):
        st.error('所选资料范围暂不可用，请完成资料准备后重试。')
        st.stop()
    ids = devices.multiselect('选择 2–3 款 GaN 器件' if scope == 'gan' else '选择两款 SiC 器件',
                              [d.device_id for d in repo.devices], max_selections=3 if scope == 'gan' else 2,
                              placeholder='输入或选择器件型号', key='compare_device_ids')
    values, temperatures, modes = st.columns(3)
    value_type = values.selectbox('值类型', ['typ', 'max'], key='compare_value_type',
                                  format_func={'typ':'典型值 · typ', 'max':'最大值 · max'}.get)
    temperature = temperatures.selectbox('导通电阻结温', ['全部披露条件', '25 °C', '150 °C' if scope == 'gan' else '175 °C'],
                                         key='compare_temperature', help='只限定导通电阻，不推断其他参数的测试温度。')
    mode = modes.selectbox('权衡模式', ['balanced', 'conduction', 'high_frequency'], key='compare_mode',
                           format_func={'balanced':'均衡', 'conduction':'导通优先', 'high_frequency':'高频优先'}.get)
if len(ids) < 2:
    st.caption('选满两款后自动比较，无需调用模型。缺少数据或工况不一致时不排名。')
else:
    bundle = comparison_bundle(root, ids, value_type, None if temperature == '全部披露条件' else float(temperature.split()[0]), mode,
                               corpus_scope=scope)
    with st.container(horizontal=True, horizontal_alignment='distribute', vertical_alignment='center'):
        st.subheader('参数对照')
        st.download_button('导出比较 JSON', json_text(bundle), file_name=scope+'_device_compare.json',
                           mime='application/json', on_click='ignore', icon=':material/download:')
    st.caption(' '.join(bundle['warnings']))
    comparison_view(bundle['comparison'])
    evidence_view(root, bundle['evidence'])
    with st.expander('资料版本'):
        st.caption('资料范围：'+{'gan':'GaN', 'sic':'SiC'}[scope])
        st.caption('语料指纹：'+bundle['corpus_fingerprint'])
