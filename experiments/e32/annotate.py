"""由已核实的 PDF 表列独立换算 E32 标签，不导入选型程序。"""
import hashlib
import json
from pathlib import Path
from decimal import Decimal

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).resolve().parent
TARGET = ROOT / 'outputs/runs/e32_reference.json'


def read(path):
    return json.loads(path.read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate(field, clause, pdf, context):
    limit = clause['value']
    if field in ('bus_voltage_v', 'max_repetitive_voltage_v'):
        return pdf['continuous_vds_V'], limit <= pdf['continuous_vds_V']
    if field == 'voltage_fraction':
        rating = pdf['continuous_vds_V']
        return rating, Decimal(str(context['bus_voltage_v'])) <= Decimal(str(limit)) * rating / 100
    if field in ('package_code', 'cooling_type'):
        value = pdf['package' if field == 'package_code' else 'cooling']
    elif field == 'rated_id':
        value = pdf['rated_id_A_at_Tc_C'].get(str(clause['conditions']['tc_deg_c']))
    elif field in ('tj_min', 'tj_max'):
        value = pdf['tj_range_C'][int(field == 'tj_max')]
    elif field == 'rds_on':
        c = clause['conditions']
        drive = f"VGS={c['vgs_v']:g} V" if 'vgs_v' in c else f"IG={1000*c['ig_a']:g} mA"
        values = [r[f"{c['tj_deg_c']}C_{clause['value_type']}_mohm"] for r in pdf['rds_rows']
                  if r['drive'] == drive and r['id_A'] == c['id_a']]
        value = values[0] if len(values) == 1 else None
    else:
        raise ValueError(field)
    if value is None:
        return None, None
    return value, {'==': value == limit, '<=': value <= limit, '>=': value >= limit}[clause['operator']]


def annotate():
    basis = read(SOURCE / 'pdf_basis.json')
    for name, expected in read(SOURCE / 'freeze.json')['sha256'].items():
        if sha(SOURCE / name) != expected:
            raise ValueError('input_changed: ' + name)
    for pdf in basis.values():
        if sha(ROOT / pdf['pdf']) != pdf['sha256']:
            raise ValueError('pdf_changed: ' + pdf['pdf'])
    results = []
    for case in read(SOURCE / 'inputs.json'):
        req = case['request']
        row = {'id': case['id'], 'input_text': case['input_text'], 'criteria': {}, 'decisions': {}}
        if req is None:
            row['clarify'] = True
        else:
            ctx = req['operating_context']
            clauses = {c['constraint_id']: c for c in req['hard_constraints']}
            for item in case['criteria']:
                key = item['id']
                c = clauses[key] if key in clauses else {'field': key, 'value': ctx[key]}
                field = c['field']
                cells = {}
                for device, pdf in basis.items():
                    value, match = evaluate(field, c, pdf, ctx)
                    status = 'unknown' if match is None else ('pass' if match else 'reject')
                    cells[device] = dict(status=status, observed=value, pages=pdf['pages'][item['basis']])
                row['criteria'][field] = {'requirement': c, 'cells': cells}
            for device in basis:
                states = {r['cells'][device]['status'] for r in row['criteria'].values()}
                status = 'reject' if 'reject' in states else ('unknown' if 'unknown' in states else 'pass')
                row['decisions'][device] = status
        results.append(row)
    return results


def reference():
    return {'pdf_basis_sha256': sha(SOURCE / 'pdf_basis.json'), 'cases': annotate()}


if __name__ == '__main__':
    data = reference()
    TARGET.parent.mkdir(parents=True, exist_ok=True)
    with TARGET.open('x', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
