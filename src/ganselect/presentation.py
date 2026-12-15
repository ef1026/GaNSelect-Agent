"""页面入口复用业务核验；导出对象保留执行信息和固定来源。"""
import json
from ganselect.compare import compare_devices
from ganselect.fact_check import FactQuestion, verify_fact, render_fact_report
from ganselect.report import render_report
from ganselect.repository import Repository
from ganselect.schemas import Requirement
from ganselect.verifier import verify_recommendation


def verified_run(root, execution):
    if execution['status'] != 'verified':
        raise ValueError('unverified_execution')
    raw = execution['requirements']
    request = FactQuestion.model_validate(raw) if raw.get('request_kind') == 'fact_check' else Requirement.model_validate(raw)
    scope = execution.get('corpus_scope', request.corpus_scope)
    if scope != request.corpus_scope:
        raise ValueError('execution_corpus_scope_mismatch')
    repo = Repository(root, corpus_scope=scope)
    result = json.loads((root/'outputs/runs'/execution['run_id']/'result.json').read_text(encoding='utf-8'))
    if result.get('corpus_scope', 'gan') != scope:
        raise ValueError('result_corpus_scope_mismatch')
    if raw.get('request_kind') == 'fact_check':
        verified = verify_fact(repo, request, result)
        report = render_fact_report(repo, request, verified['result'])
    else:
        verified = verify_recommendation(repo, request, result)
        report = render_report(repo, request, verified['result'])
    if verified['verified_digest'] != execution['verified_digest']:
        raise ValueError('execution_digest_mismatch')
    report = report.replace('（离线确定性实验）', '（真实模型与四工具）', 1).replace('未调用模型。', '真实模型已解析需求并调用四工具，工程判断由Python执行。', 1)
    report += f"\n真实模型：`{execution['model']}`；会话：`{execution['session_id']}`；运行：`{execution['run_id']}`。\n"
    return {'corpus_scope': scope, 'execution': execution, 'result': verified['result'], 'report': report}


def comparison_bundle(root, device_ids, value_type, temperature, mode, corpus_scope='gan'):
    repo = Repository(root, corpus_scope=corpus_scope)
    known = {d.device_id: d for d in repo.devices}
    if len(set(device_ids)) != len(device_ids) or not 2 <= len(device_ids) <= 3 or not set(device_ids) <= known.keys():
        raise ValueError('select_two_or_three_known_devices')
    if value_type not in {'typ', 'max'}:
        raise ValueError('invalid_value_type')
    metrics = [{'name': name, 'value_type': value_type,
                'conditions': {'tj_deg_c': temperature} if temperature is not None and name == 'rds_on' else {}}
               for name in ['rds_on', 'qg', 'qoss']]
    comparison = compare_devices([known[d] for d in device_ids], metrics, mode)
    evidence_ids = sorted({p['evidence_id'] for m in comparison['metrics'] for d in m['records'] for p in d['records']})
    warnings = ['纯参数比较不授予选型合格身份。', comparison['limitation']]
    missing = [name for name in ['qg','qoss'] if not any(p.name == name for d in repo.devices for p in d.parameters)]
    if missing:
        warnings.append('当前已审核语料尚未采集：'+', '.join(missing)+'；没有记录不等于原PDF未披露。')
    return {'corpus_scope': corpus_scope, 'request': {'device_ids': device_ids, 'metrics': metrics, 'mode': mode, 'corpus_scope': corpus_scope},
            'corpus_fingerprint': repo.corpus_fingerprint, 'model': 'offline_deterministic',
            'comparison': comparison, 'evidence': repo.evidence_bundle(evidence_ids),
            'warnings': warnings}
