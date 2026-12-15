"""Smart Select：只有显式提交表单才调用真实模型。"""
import streamlit as st
from ui_components import evidence_view, json_text, workbench_style

from ganselect.agent import ask
from ganselect.ingest import project_root
from ganselect.presentation import verified_run

st.set_page_config(page_title='GaNSelect · 智能选型', layout='wide')
root = project_root()
workbench_style('Smart Select', '智能选型', '描述选型要求，按官方手册筛选器件或核对参数。')


def reset_session():
    for key in ['execution', 'session_id']:
        st.session_state.pop(key, None)
    st.session_state['requirement_text'] = ''


def fill_example(prompt):
    st.session_state['requirement_text'] = prompt


with st.container(key='composer'):
    with st.container(horizontal=True, horizontal_alignment='distribute', vertical_alignment='center'):
        scope = st.selectbox('资料范围（切换将开启新会话）', ['auto', 'gan', 'sic'],
                             key='smart_corpus_scope', width=146, label_visibility='collapsed',
                             format_func=lambda value: {'auto':'自动识别', 'gan':'GaN', 'sic':'SiC'}[value],
                             on_change=reset_session)
        st.button('开启新会话', icon=':material/add:', type='tertiary', on_click=reset_session)
    with st.form('selection_request', border=False):
        text = st.text_area('输入需求或补充上一轮条件', key='requirement_text', height=130,
                            label_visibility='collapsed',
                            placeholder='输入选型需求，如母线电压、耐压等级、散热方式和测试条件…')
        with st.container(horizontal=True, horizontal_alignment='distribute', vertical_alignment='center'):
            st.caption('切换范围将重置会话', width='content')
            submitted = st.form_submit_button('提交并运行', type='primary',
                                              icon=':material/arrow_forward:', icon_position='right')
if submitted:
    st.session_state.pop('execution', None)
    if not text.strip():
        st.warning('请输入需求。')
    else:
        with st.spinner('解析、查询、比较并核验证据…'):
            try:
                execution = ask(text.strip(), session_id=st.session_state.get('session_id'), root=root,
                                corpus_scope=None if scope == 'auto' else scope)
                st.session_state.execution = execution
                if execution.get('session_id'):
                    st.session_state.session_id = execution['session_id']
            except Exception as error:  # noqa: BLE001 — 页面边界仅显示错误类型，避免泄露请求内容。
                st.error('执行失败：'+type(error).__name__)
                st.info('本次未生成已验证报告。请检查输入与服务状态后再次提交。页面不会自动重试。')
execution = st.session_state.get('execution')
if execution:
    with st.expander('本轮执行详情'):
        st.write('执行状态：'+execution['status'])
        st.caption('本轮资料范围：'+{'gan':'GaN', 'sic':'SiC'}.get(execution.get('corpus_scope'), '待澄清'))
        st.caption(f"模型：{execution.get('model') or '未调用模型'} · 模型请求 {execution.get('model_requests', 0)} · 工具尝试 {execution.get('tool_attempts', 0)}")
        st.caption('需求版本：'+execution.get('request_version', '未生成'))
        st.json(execution.get('requirements', {}))
        st.write('运行：'+execution.get('run_id', '未开始'))
    if execution['status'] == 'needs_clarification':
        st.subheader('需要补充信息')
        for question in execution['clarification_questions']:
            st.warning(question)
        st.caption('在上方补充答案后再次提交。')
    elif execution['status'] != 'verified':
        st.error('本次没有已验证报告：'+execution.get('reason_code', execution.get('error_type', execution['status'])))
        st.info('请检查输入与服务状态后再次提交。页面不会自动重试。')
    else:
        try:
            bundle = verified_run(root, execution)
        except Exception as error:  # noqa: BLE001 — 页面边界仅显示错误类型，避免泄露请求内容。
            st.error('结果复核未通过，已停止展示：'+type(error).__name__)
            st.stop()
        result = bundle['result']
        status = {'evaluated':'已完成筛选', 'no_feasible_candidate':'无符合条件的器件',
                  'insufficient_information':'资料不足', 'fact_checked':'已核对参数',
                  'needs_clarification':'需要补充信息'}
        st.subheader('资料结果 · '+status[result['status']])
        if 'rejected' in result:
            for label, field in [('全部硬约束通过', 'candidates'), ('已知拒绝', 'rejected'), ('信息不足', 'unresolved')]:
                st.write(f"**{label}（{len(result[field])}）**　"+('、'.join(result[field]) or '无'))
        for warning in result['warnings']:
            st.warning(warning)
        report = bundle['report']
        with st.container(horizontal=True):
            st.download_button('导出 JSON（含真实模型与执行元数据）', json_text(bundle), file_name=execution['run_id']+'.json', mime='application/json', on_click='ignore')
            st.download_button('导出 Markdown', report, file_name=execution['run_id']+'.md', mime='text/markdown', on_click='ignore')
        with st.expander('完整报告与引用', expanded=result.get('request_kind') == 'fact_check'):
            st.markdown(report)
        evidence_view(root, result['evidence'])
elif not st.session_state.get('session_id') and not submitted:
    examples = [
        ('gan', 'tune', '按条件筛选', '400 V 母线，选连续耐压至少 650 V 的 GaN，必须顶面散热。'),
        ('gan', 'search', '核对参数', 'IGLT65R055D2 在 25 °C 下的导通电阻典型值是多少？'),
        ('sic', 'bolt', '按耐压筛选', '选最低耐压等级至少 650 V 的 SiC MOSFET。'),
    ]
    with st.container(key='examples', gap=None):
        st.subheader('需求示例')
        for corpus, icon, title, prompt in examples:
            if scope in ('auto', corpus):
                st.button(f'**{title}**{prompt}', icon=f':material/{icon}:', width='stretch',
                          type='tertiary', on_click=fill_example, args=(prompt,))
st.caption('仅供资料筛选。过冲、热设计、寿命和实际工作电流仍需工程验证。')
