"""两个页面共享展示组件，不进行工程裁决。"""
import hashlib
import json
from base64 import b64encode
from html import escape
from pathlib import Path

import pymupdf
import streamlit as st


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2)


def evidence_view(root, evidence):
    if not evidence:
        st.info('没有可展示的已核验证据。')
        return
    with st.expander(f'查阅原始证据（{len(evidence)}）', icon=':material/menu_book:'):
        by_id = {e['evidence_id']: e for e in evidence}
        labels = {key: f"{key.split('_')[0]} · 第 {e['pdf_page']} 页 · {e['section_or_table']}"
                  for key, e in by_id.items()}
        selected = st.selectbox('选择手册与页码', list(by_id), format_func=labels.get)
        show_page(root, by_id[selected])


def show_page(root, item):
    st.write(item['title'])
    st.caption(f"revision {item['revision']} · PDF 物理第 {item['pdf_page']} 页 · {item['section_or_table']}")
    path = root/item['local_path']
    try:
        content = path.read_bytes()
    except OSError:
        st.error('无法读取本地原版 PDF，请检查资料文件。')
        return
    if hashlib.sha256(content).hexdigest() != item['sha256']:
        st.error('本地 PDF 哈希不匹配，已停止提供文件。')
        return
    page_number = item['pdf_page']
    with pymupdf.open(stream=content, filetype='pdf') as document:
        if 1 <= page_number <= len(document):
            page = document[page_number - 1]
            preview = page.get_pixmap(dpi=144).tobytes('png')
            st.image(preview, width='stretch', output_format='PNG',
                     caption=f"PDF 原页 · 第 {page_number} 页 · {item['section_or_table']}")
        else:
            st.error('证据页码超出本地 PDF 范围，请核对证据定位。')
    with st.expander('复制抽取文本（表格列与上下标请以原页为准）'):
        st.text(item['quote'])
        st.code('SHA-256: '+item['sha256'], language=None)
    st.download_button('下载固定版本 PDF（请跳转至上方物理页）', content, file_name=path.name,
                       mime='application/pdf', on_click='ignore')


def condition_text(conditions, names):
    parts = []
    for key, value in conditions.items():
        unit = '°C' if key.endswith('_deg_c') else {'v':'V', 'a':'A'}.get(key.split('_')[-1], '')
        text = '未知' if value is None else f'{value} {unit}'.strip()
        parts.append(f'{names.get(key, key)} {text}')
    return ' · '.join(parts)


def comparison_view(comparison):
    names = {'rds_on':'导通电阻 RDS(on)', 'qg':'栅极电荷 Qg', 'qoss':'输出电荷 Qoss'}
    states = {'comparable':'可直接比较', 'unknown':'信息不足', 'not_directly_comparable':'工况不同'}
    differences = {
        'missing_or_ambiguous_record':'缺少记录或存在多组工况', 'missing_value_or_record':'缺少数值或记录',
        'missing_conditions':'测试条件不完整', 'missing_gate_drive':'缺少栅极驱动条件',
        'tj_deg_c':'结温', 'ta_deg_c':'环境温度', 'id_a':'漏极电流', 'ig_a':'栅极电流',
        'vgs_v':'栅源电压', 'vds_v':'漏源电压', 'vdd_v':'供电电压',
        'vgs_start_v':'起始栅源电压', 'vgs_end_v':'终止栅源电压',
        'vds_start_v':'起始漏源电压', 'vds_end_v':'终止漏源电压',
        'calculation_basis':'计算依据', 'production_test':'生产测试', 'temperature_source':'温度依据',
        'test_mode':'测试模式', 'final_test_id_max_a':'终测最大漏极电流',
    }
    for metric in comparison['metrics']:
        with st.container(key=metric['metric']['name'], gap='xsmall'):
            spec = metric['metric']
            st.subheader(f"{names[spec['name']]} · {spec['value_type']} · {states[metric['status']]}")
            if metric['lower_device_ids']:
                st.write('所列工况下最低值：'+'、'.join(metric['lower_device_ids']))
            else:
                st.write('不排名 · '+'、'.join(differences.get(k, k) for k in metric['differences']))
            rows = [p for d in metric['records'] for p in d['records']]
            lines = []
            for device in metric['records']:
                model = escape(device['device_id'])
                if not device['records']:
                    lines.append(f'<li><b>{model}</b><span>无匹配记录</span></li>')
                for record in device['records']:
                    original = escape(record['original_value_text'])
                    conditions = escape(condition_text(record['conditions'], differences))
                    lines.append(f'<li><b>{model}</b><span>{original}</span><small>{conditions}</small></li>')
            st.html('<ul class="records">'+''.join(lines)+'</ul>')
            if rows:
                fields = ['device_id', 'original_value_text', 'conditions', 'parameter_id', 'evidence_id',
                          'value_type', 'value', 'unit']
                display = [{key: json.dumps(p[key], ensure_ascii=False) if key == 'conditions' else p[key]
                            for key in fields} for p in rows]
                with st.expander(f"原始记录与证据编号（{len(rows)}）"):
                    st.dataframe(display, hide_index=True, column_order=fields[:5],
                                 column_config={'device_id':'型号', 'original_value_text':'手册原值', 'conditions':'测试条件',
                                                'parameter_id':'参数编号', 'evidence_id':'证据编号',
                                                'value':st.column_config.NumberColumn('value', format='%.10g')})
    st.write('Pareto（仅共同可比维度）：'+('、'.join(comparison['pareto_device_ids']) or '未计算'))


def illustration(filename):
    data = b64encode(Path(__file__).with_name(filename).read_bytes()).decode('ascii')
    return f'<img src="data:image/svg+xml;base64,{data}" alt="">'


def workbench_style(section, title, description):
    """仅接收固定页面文案和本地插图。"""
    assets = Path(__file__).parent
    st.html(assets/'workbench.css')
    package = illustration('package.svg')
    st.html(f'''<div class="intro"><span>{section}</span><h1>{title}</h1>
        <p>{description}</p><div aria-hidden="true">{package}</div></div>''')
