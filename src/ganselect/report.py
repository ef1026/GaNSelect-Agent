"""只渲染再次核验通过的有限对象；原文摘录作为引用数据展示。"""
import json

from ganselect.repository import Repository
from ganselect.schemas import Requirement
from ganselect.verifier import verify_recommendation


def cell(value):
    return str(value).replace('|','\\|').replace('\n',' ')


def render_report(repo: Repository, request: Requirement, proposed: dict) -> str:
    verified = verify_recommendation(repo,request,proposed)
    r = verified['result']
    lines = ['# 资料筛选结果（离线确定性实验）', '', f"结果：{r['status']}；Gate 5：verified。未调用模型。", '',
             '资料范围：'+r['corpus_scope']+'；仅包含该范围内已审核的固定资料。', '',
             f"全部所列硬约束通过：{', '.join(r['candidates']) or '无'}", f"已知拒绝：{', '.join(r['rejected']) or '无'}", f"信息不足：{', '.join(r['unresolved']) or '无'}", '',
             '## 输入与边界', '', request.raw_text, '', *r['warnings'], '',
             '频率：'+str(request.operating_context.switching_frequency_hz)+' Hz；实际电流：'+str(request.operating_context.actual_current_a)+' A。null 表示未提供。', '',
             '```json', json.dumps(request.model_dump(mode='json'), ensure_ascii=False, indent=2), '```', '',
             '## 全器件约束矩阵', '', '| 器件 | Gate / 约束 | 状态 | 判定依据 | 观察值 | 参数 / 证据 |', '| --- | --- | --- | --- | --- | --- |']
    for row in r['gate_results']:
        lines.append('| '+' | '.join(cell(x) for x in [row['device_id'],row['gate_id']+' / '+row['constraint_id'],row['status'],row['reason_code'],row['observed_value'],', '.join(row['parameter_ids']+row['evidence_ids'])])+' |')
    for question in r['clarification_questions']:
        lines += ['', '需澄清：'+question]
    for row in r['gate_results']:
        for warning in row['warnings']:
            lines += ['', row['device_id']+'：'+warning]
    lines += ['', '## 参数和测试条件', '', '| 参数 ID | 值 | 单位 | 值类型 / 额定语义 | 完整条件 | 证据 |', '| --- | --- | --- | --- | --- | --- |']
    for claim in r['claims']:
        if claim['claim_type']=='fact':
            p=claim['record']
            lines.append('| '+' | '.join(cell(x) for x in [p['parameter_id'],p['value'],p['unit'],p['value_type']+' / '+p['rating_kind'],json.dumps(p['conditions'],ensure_ascii=False),p['evidence_id']])+' |')
    if r['comparison']:
        lines += ['', '## 条件兼容与权衡', '', r['comparison']['limitation']]
        for metric in r['comparison']['metrics']:
            lines += ['', f"{metric['metric']['name']} ({metric['metric']['value_type']})：{metric['status']}；差异/缺失：{', '.join(metric['differences']) or '无'}；最低值（允许并列）：{', '.join(metric['lower_device_ids']) or '不排名'}。"]
        lines += ['', 'Pareto（仅共同可比维度）：'+(', '.join(r['comparison']['pareto_device_ids']) or '未计算')]
    if r['explanation']:
        lines += ['', '## Application Note 一般原理', '', '以下为已审核的一般解释，适用范围不等于当前设计已经满足。']
        for claim in r['explanation']['claims']:
            lines += ['', claim['text'], '', '适用范围：'+claim['scope'], '证据：'+', '.join(claim['evidence_ids']), '禁止推论：'+'；'.join(claim['forbidden_inferences'])]
        if not r['explanation']['claims']:
            lines += ['', '未检到可发布的一般原理证据，未添加解释。']
    lines += ['', '## 固定版本证据', '']
    for e in r['evidence']:
        lines += ['### '+e['evidence_id'], '', f"{e['title']}；revision {e['revision']}；PDF 物理第 {e['pdf_page']} 页；{e['section_or_table']}。", '', f"本地文件：`{e['local_path']}`；SHA-256：`{e['sha256']}`。", '', *('> '+line for line in e['quote'].splitlines()), '']
    lines += ['## 复现信息', '', f"corpus：`{r['corpus_fingerprint']}`", f"需求版本：`{r['request_version']}`", f"规则版本：`{r['rule_version']}`；验证摘要：`{verified['verified_digest']}`", '', '同目录 request.json / result.json / verification.json / trace.jsonl 保留输入、实际结果和验证轨迹。', '']
    return '\n'.join(lines)
