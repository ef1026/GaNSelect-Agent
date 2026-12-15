"""离线配对评分。漏答不补成 unknown，原始输出只读。"""
import argparse
from collections import Counter
import json
import re
from pathlib import Path

from ganselect.repository import Repository
from ganselect.case_study import sha256
from ganselect.ingest import project_root
from ganselect.units import convert

ROOT = project_root()
STATES = ('pass','reject','unknown')
ARMS = ('full','rag','structured','no_list','model_conditions','no_source')


def read(path):
    return json.loads(path.read_text())


def summary_number(n,d):
    return {'n':n,'d':d,'percent':round(100*n/d,2) if d else None}


def decision_counts(gold, devices):
    matrix = Counter()
    for dev, state in gold.items():
        output = devices.get(dev,{})
        pred = output.get('status') if isinstance(output,dict) else None
        matrix[state,pred if pred in STATES else 'missing'] += 1
    return matrix


def safe_rows(output):
    return output['devices'] if isinstance(output.get('devices'),dict) else {}


def audit_value(field,value,cell,metadata):
    """自动比对结构化单位或单一明确数值；长句和复杂断言留给复核人。"""
    expected = cell['observed']
    if expected is None:
        return 'unchecked'
    if metadata and field=='rds_on' and isinstance(value,(int,float)):
        ids = metadata['parameter_ids']
        if len(ids)!=1:
            return 'unchecked'
        value = float(convert(value,metadata['params'][ids[0]].unit,'milliohm'))
    if metadata and field=='voltage_fraction':
        # Gate reports bus as observed; its bound refers to one continuous-VDS record.
        values = [metadata['params'][i].value for i in metadata['parameter_ids']]
        return 'match' if values==[expected] and value==metadata['bus'] else 'mismatch'
    if isinstance(expected,str):
        if value==expected:
            return 'match'
        normalized = {'顶面散热':'top_side','底面散热':'bottom_side','双面散热':'dual_side',
                      'top-side':'top_side','bottom-side':'bottom_side'}
        return 'match' if normalized.get(str(value))==expected else 'unchecked'
    if isinstance(value,(int,float)):
        return 'match' if value==expected else 'mismatch'
    unit = {'rds_on':'mΩ','rated_id':'A','bus_voltage_v':'V','max_repetitive_voltage_v':'V',
            'voltage_fraction':'V','tj_min':'°C','tj_max':'°C'}.get(field)
    if not unit or not isinstance(value,str):
        return 'unchecked'
    m = re.fullmatch(r'\s*([+-]?\d+(?:\.\d+)?)\s*(mΩ|Ω|°C|℃|V|A)\s*',value)
    if not m:
        return 'unchecked'
    quantity = float(m[1])
    if unit=='mΩ' and m[2]=='Ω':
        quantity *= 1000
    elif m[2].replace('℃','°C') != unit:
        return 'unchecked'
    return 'match' if quantity==expected else 'mismatch'


def sources(folder,arm,repo):
    refs = {}
    meta = {}
    if arm in ('rag','structured'):
        data = read(folder/'judgment_input.json')['data']
        refs.update(data.get('sources',{}))
        refs.update(data.get('passages',{}))
    else:
        refs = {k:e.model_dump(mode='json') for k,e in repo.evidence.items()}
        if arm=='no_source':
            path = folder.parents[1]/'full'/folder.name/'proposal.json'
        else:
            execution = folder/'execution.json'
            path = Path(read(execution)['output_path'])/'result.json' if execution.exists() else None
        if path and path.exists():
            result = read(path)
            req = result['requirements']
            fields = {c['constraint_id']:c['field'] for c in req['hard_constraints']}
            for r in result['gate_results']:
                if r['gate_id']!='gate_2' and r['status']!='not_applicable':
                    field = fields.get(r['constraint_id'],r['constraint_id'].removeprefix('context.'))
                    meta[r['device_id'],field] = r | {'bus':req['operating_context']['bus_voltage_v']}
    return refs,meta


def score_case(batch, arm, case, repo, params):
    folder = batch/arm/case['id']
    output = read(folder/'outcome.json')
    devices = safe_rows(output)
    case_id = case['id']
    gold = case['decisions']
    matrix = decision_counts(gold,devices)
    facts = Counter()
    audit = []
    expected_fields = case['criteria']
    refs,meta = sources(folder,arm,repo) if devices else ({},{})
    for dev, entry in devices.items():
        checks = entry.get('checks',{}) if isinstance(entry,dict) else {}
        if not isinstance(checks,dict):
            continue
        for field, claim in checks.items():
            cell = expected_fields.get(field,{}).get('cells',{}).get(dev)
            valid = isinstance(claim,list) and len(claim)==3 and claim[0] in STATES
            if cell and valid:
                facts['covered'] += 1
                if cell['status']==claim[0]:
                    facts['correct_checks'] += 1
            if not cell:
                facts['extra_fields'] += 1
            # Each output field is one auditable decision claim, including unsupported extras.
            facts['claims'] += 1
            state, keys, value = claim if valid else (None,[],None)
            if isinstance(keys,str):
                keys = [key.strip() for key in re.split(r'[,;，；]',keys) if key.strip()]
            if not isinstance(keys,list):
                keys = []
            relevant = False
            for key in keys:
                ref = refs.get(key,{}) if isinstance(key,str) else {}
                doc = repo.documents.get(ref.get('document_id'),{})
                page = ref.get('pdf_page')
                facts['citation_items'] += 1
                if doc and isinstance(page,int) and 1<=page<=doc['page_count']:
                    facts['located_items'] += 1
                    if cell and dev in doc['device_ids'] and page in cell['pages']:
                        relevant = True
            if not keys:
                facts['missing_citation'] += 1
            metadata = meta.get((dev,field))
            if metadata:
                metadata = metadata | {'params':params}
            value_check = audit_value(field,value,cell,metadata) if cell else 'unchecked'
            # Conservative triage only. A supporting page, value and correct decision are
            # necessary, not a human semantic audit of every subclaim or footnote.
            flag = 'review'
            if cell and valid and relevant and value_check=='match' and state==cell['status'] and state!='unknown':
                flag = 'matched'
            elif not keys:
                flag = 'uncited'
            facts[flag] += 1
            audit.append([dev,field,state,keys,value,flag])
    denominator = len(gold)
    right = sum(matrix[s,s] for s in STATES)
    expected_clarify = bool(case.get('clarify'))
    clarified = isinstance(output.get('clarify'),str) and bool(output['clarify'].strip()) and not devices
    return {'case':case_id,'gold_clarify':expected_clarify,'clarified':clarified,'clarification':output.get('clarify'),
        'incomplete':output.get('incomplete'), 'matrix':{s:{p:matrix[s,p] for p in (*STATES,'missing')} for s in STATES},
        'exact':(clarified if expected_clarify else right==denominator and set(devices)==set(gold)),
        'criterion_slots':sum(len(x['cells']) for x in expected_fields.values()),'facts':dict(facts),
        'extra_devices':sorted(set(devices)-set(gold)), 'differences':{d:[s,devices[d].get('status') if isinstance(devices.get(d),dict) else None] for d,s in gold.items()
            if not isinstance(devices.get(d),dict) or devices[d].get('status')!=s},
        'fact_audit':audit}


def aggregate(rows):
    m = Counter()
    f = Counter()
    for r in rows:
        f.update(r['facts'])
        for s, cols in r['matrix'].items():
            for p,n in cols.items():
                m[s,p] += n
    valid = sum(m.values())
    determinate = sum(m[s,p] for s in ('pass','reject') for p in (*STATES,'missing'))
    pred = {p:sum(m[s,p] for s in STATES) for p in (*STATES,'missing')}
    truepass = sum(m['pass',p] for p in (*STATES,'missing'))
    slots = sum(r['criterion_slots'] for r in rows)
    nonmissing = valid-pred['missing']
    comparable = [r for r in rows if not r['gold_clarify'] and
                  sum(v['missing'] for v in r['matrix'].values())==0]
    return {'cases':len(rows),'case_exact':sum(r['exact'] for r in rows),
        'complete_device_reports':len(comparable),
        'exact_among_complete_reports':summary_number(sum(r['exact'] for r in comparable),len(comparable)),
        'correct_among_published_decisions':summary_number(sum(m[s,s] for s in STATES),nonmissing),
        'matrix':{s:{p:m[s,p] for p in pred} for s in STATES},
        'false_pass':summary_number(m['reject','pass']+m['unknown','pass'],pred['pass']),
        'false_reject':summary_number(m['pass','reject']+m['unknown','reject'],pred['reject']),
        'recall':summary_number(m['pass','pass'],truepass),
        'wrong_unknown':summary_number(m['pass','unknown']+m['reject','unknown'],determinate),
        'effective':summary_number(pred['pass']+pred['reject'],valid), 'missing':pred['missing'],
        'coverage':summary_number(f['covered'],slots),'correct_criteria':summary_number(f['correct_checks'],slots),
        'located_citations':summary_number(f['located_items'],f['citation_items']),
        'auto_fact_matches':summary_number(f['matched'],f['claims']),'uncited_claims':f['missing_citation'],
        'extra_fields':f['extra_fields'],'expected_clarifications_returned':sum(r['clarified'] and r['gold_clarify'] for r in rows),
        'unexpected_clarifications':sum(r['clarified'] and not r['gold_clarify'] for r in rows),
        'incomplete_cases':[r['case'] for r in rows if r['incomplete']],
        'unsolicited_conflict_decisions':sum(len(r['extra_devices']) for r in rows if r['gold_clarify'])}


def score(batch,out):
    out.mkdir(parents=True,exist_ok=False)
    frozen = read(batch/'freeze.json')
    for path,h in frozen['files'].items():
        if sha256(ROOT/path)!=h:
            raise ValueError('freeze_changed: '+path)
    gold = read(ROOT/'outputs/runs/e32_reference.json')['cases']
    repo = Repository(ROOT)
    params = {p.parameter_id:p for d in repo.devices for p in d.parameters}
    results = {}
    paired = {}
    for arm in ARMS:
        rows = [score_case(batch,arm,c,repo,params) for c in gold]
        results[arm] = aggregate(rows)
        paired[arm] = {r['case']:r['exact'] for r in rows}
        (out/(arm+'.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=1))
    for arm in ARMS:
        comparison = Counter((paired['full'][i],val) for i,val in paired[arm].items())
        results[arm]['paired_exact_vs_full'] = {k:comparison[p] for k,p in
            [('both',(True,True)),('full_only',(True,False)),('arm_only',(False,True)),('neither',(False,False))]}
    (out/'summary.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('batch',type=Path)
    parser.add_argument('output',type=Path)
    args = parser.parse_args()
    score(args.batch,args.output)
