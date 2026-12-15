"""E17 固定案例研究：先冻结 PDF 预期，再记录离线与真实模型的首轮结果。"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

from ganselect.agent import ask
from ganselect.ingest import project_root
from ganselect.pipeline import run_selection
from ganselect.repository import Repository
from ganselect.schemas import Requirement
from ganselect.units import convert


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def requirement_semantics(data):
    """比较独立预期与模型语义；忽略 ID/引用长短，允许等价单位。"""
    request = Requirement.model_validate(data)
    targets = {'device_vds_rating_min_v':'V', 'rated_id':'A', 'actual_current_a':'A',
               'rds_on':'ohm', 'tj_min':'degC', 'tj_max':'degC', 'voltage_fraction':'dimensionless'}
    constraints = []
    for c in request.hard_constraints:
        value = float(convert(c.value, c.unit, targets[c.field])) if c.field in targets else c.value
        constraints.append({'field':c.field, 'operator':c.operator, 'value':value,
                            'value_type':c.value_type if c.field == 'rds_on' else None,
                            'voltage_basis':c.voltage_basis,
                            'conditions':{k:v for k,v in c.conditions.items() if v is not None}})
    return {'corpus_scope':request.corpus_scope, 'hard_constraints':sorted(constraints, key=lambda c:json.dumps(c, sort_keys=True)),
            'soft_preferences':sorted(request.soft_preferences),
            # application 为描述文本；不用于本组器件裁决，保留在原始运行中。
            'operating_context':request.operating_context.model_dump(exclude={'application'})}


def classify(result, device_ids):
    states = {d:'no_decision' for d in device_ids}
    if result:
        for field, status in [('candidates','pass'), ('rejected','reject'), ('unresolved','unknown')]:
            for device in result[field]:
                if device not in states or states[device] != 'no_decision':
                    raise ValueError('invalid_device_partition')
                states[device] = status
    return states


def assess(case, execution, result, device_ids):
    expected = case['expected']
    errors = []
    try:
        actual_states = classify(result, device_ids)
    except (KeyError, TypeError, ValueError):
        actual_states = classify(None, device_ids)
        errors.append('invalid_device_partition')
    expected_states = classify(expected, device_ids)
    actual_request = execution.get('requirements')
    try:
        semantics_match = bool(actual_request) and requirement_semantics(actual_request) == requirement_semantics(case['request'])
        spans_match = bool(actual_request) and all(c['source_span'] in case['input_text'] for c in actual_request['hard_constraints'])
    except (KeyError, TypeError, ValueError):
        semantics_match = spans_match = False
    status = result.get('status') if result else execution['status']
    if status != expected['status']:
        errors.append('status_mismatch')
    if not semantics_match or not spans_match:
        errors.append('requirement_mismatch')
    if actual_states != expected_states:
        errors.append('device_decision_mismatch')
    if expected.get('required_boundary_warning'):
        warning = expected['required_boundary_warning']
        rows = result.get('gate_results',[]) if result else []
        if any(not any(warning in w for g in rows if g['device_id']==d for w in g['warnings']) for d in device_ids):
            errors.append('missing_boundary_warning')
    focus_errors = []
    if result and actual_request and 'hard_constraints' in actual_request and expected.get('focus'):
        ids = {c['constraint_id']:c['field'] for c in actual_request['hard_constraints']}
        focus = expected['focus']
        rows = {g['device_id']:g for g in result.get('gate_results',[]) if ids.get(g['constraint_id'],g['constraint_id']) == focus['field']}
        for device, oracle in focus['devices'].items():
            row = rows.get(device, {})
            if any(row.get(key) != value for key,value in oracle.items()):
                focus_errors.append(device)
        if focus_errors:
            errors.append('gate_reason_mismatch')
    gate_expectation_errors = []
    ids = {c['constraint_id']:c['field'] for c in (actual_request or {}).get('hard_constraints', [])}
    for oracle in expected.get('gate_expectations', []):
        matching = [g for g in (result or {}).get('gate_results', []) if g['device_id'] == oracle['device_id']
                    and ids.get(g['constraint_id']) == oracle['field']]
        if len(matching) != 1 or any(matching[0].get(k) != v for k,v in oracle.items() if k not in {'device_id','field'}):
            gate_expectation_errors.append({'device_id':oracle['device_id'], 'field':oracle['field']})
    if gate_expectation_errors:
        errors.append('gate_expectation_mismatch')
    verified = execution.get('verified') is True or execution['status'] == 'verified'
    if expected['status'] != 'needs_clarification' and not verified:
        errors.append('unverified_execution')
    return {'case_id':case['id'], 'category':case['category'], 'run_id':execution['run_id'],
            'execution_status':execution['status'], 'selection_status':status,
            'requirements_match':semantics_match and spans_match, 'passed':not errors,
            'errors':errors, 'focus_errors':focus_errors, 'gate_expectation_errors':gate_expectation_errors, 'expected_states':expected_states,
            'actual_states':actual_states,
            'false_recommendations':[d for d in device_ids if actual_states[d]=='pass' and expected_states[d]!='pass'],
            'false_exclusions':[d for d in device_ids if actual_states[d]=='reject' and expected_states[d]!='reject'],
            'unnecessary_unknown':[d for d in device_ids if actual_states[d]=='unknown' and expected_states[d] in {'pass','reject'}],
            'expected_unknown':[d for d in device_ids if actual_states[d]==expected_states[d]=='unknown'],
            'no_decision':[d for d in device_ids if actual_states[d]=='no_decision'],
            'reason_code':execution.get('reason_code'), 'error_type':execution.get('error_type')}


def summarize(rows, device_ids):
    confusion = Counter((r['expected_states'][d], r['actual_states'][d]) for r in rows for d in device_ids)
    return {'case_count':len(rows), 'passed':sum(r['passed'] for r in rows),
            'failed_case_ids':[r['case_id'] for r in rows if not r['passed']],
            'requirements_match':sum(r['requirements_match'] for r in rows),
            'execution_statuses':dict(Counter(r['execution_status'] for r in rows)),
            'selection_statuses':dict(Counter(r['selection_status'] for r in rows)),
            **{k:sum(len(r[k]) for r in rows) for k in ['false_recommendations','false_exclusions','unnecessary_unknown','expected_unknown','no_decision']},
            'device_decisions':sum(v for (gold,actual),v in confusion.items() if actual!='no_decision'),
            'confusion':[{'expected':gold, 'actual':actual, 'count':count} for (gold,actual),count in sorted(confusion.items())]}


def run(cases_path, output, live=False):
    root = project_root()
    study = json.loads(cases_path.read_text(encoding='utf-8'))
    scope = study.get('corpus_scope', 'gan')
    repo = Repository(root, scope)
    if study['source_fingerprint'] != repo.source_fingerprint:
        raise ValueError('stale_pdf_oracle')
    cases = study['cases']
    valid_count = len(cases) == 6 if scope == 'sic' else 24 <= len(cases) <= 30
    if not valid_count or len({c['id'] for c in cases}) != len(cases):
        raise ValueError('invalid_scoped_case_count')
    for source in study['pdf_sources']:
        if sha256(root/source['path']) != source['sha256']:
            raise ValueError('changed_source_pdf')
    for case in cases:
        request = Requirement.model_validate(case['request'])
        if request.raw_text != case['input_text']:
            raise ValueError('oracle_input_mismatch')
        states = classify(case['expected'], study['device_ids'])
        if case['expected']['status'] != 'needs_clarification' and 'no_decision' in states.values():
            raise ValueError('incomplete_oracle_partition')
    output.mkdir(parents=True, exist_ok=False)
    # 运行前独立存档；不能使用运行结果改写预期。
    save(output/'frozen_cases.json', study)
    started = datetime.now(timezone.utc).isoformat()
    metadata = {'started_at':started, 'oracle_sha256':sha256(cases_path),
                'corpus_scope':scope,
                'source_fingerprint':repo.source_fingerprint, 'corpus_fingerprint':repo.corpus_fingerprint,
                'runner_sha256':sha256(Path(__file__)), 'mode':'live' if live else 'offline',
                'pdf_review_sha256':{name:sha256(root/name) for name in study['review_files']}}
    save(output/'metadata.json', metadata)
    rows = []
    for case in cases:
        if sha256(cases_path) != metadata['oracle_sha256']:
            raise ValueError('oracle_changed_during_run')
        request = Requirement.model_validate(case['request'])
        if live:
            execution = ask(case['input_text'], root=root, corpus_scope=scope)
        else:
            execution = run_selection(repo, request)
            execution['requirements'] = request.model_dump(mode='json')
        result_path = Path(execution['output_path'])/'result.json'
        result = json.loads(result_path.read_text(encoding='utf-8')) if result_path.exists() else None
        row = assess(case, execution, result, study['device_ids'])
        save(output/(case['id']+'.json'), {'assessment':row, 'execution':execution, 'result':result})
        rows.append(row)
        save(output/'summary.json', {**metadata, **summarize(rows, study['device_ids']), 'cases':rows})
        print(case['id'], row['selection_status'], 'PASS' if row['passed'] else row['errors'], execution['run_id'], flush=True)
    summary = {**metadata, 'completed_at':datetime.now(timezone.utc).isoformat(),
               **summarize(rows, study['device_ids']), 'cases':rows}
    save(output/'summary.json', summary)
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cases', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args()
    result = run(args.cases.resolve(), args.output.resolve(), args.live)
    raise SystemExit(0 if result['passed'] == result['case_count'] else 1)
