"""固定的 GaN / SiC 资料范围；范围选择来自用户文本或页面，不由模型猜测。"""
import re


SCOPE_DEVICE_IDS = {
    'gan': {'IGT65R025D2', 'IGT65R055D2', 'IGT65R140D2', 'IGLT65R055D2', 'IGOT65R055D2', 'IGLT65R110D2',
            'GS66502B', 'GS66508T', 'GS66516T', 'GNP1150TCA-Z', 'GNP2050TD-Z', 'GNP2070TD-Z'},
    'sic': {'IMW65R048M1H', 'IMW65R107M1H'},
}


def validate_scope(scope):
    if scope not in SCOPE_DEVICE_IDS:
        raise ValueError('unsupported_corpus_scope')
    return scope


def corpus_paths(root, scope='gan'):
    validate_scope(scope)
    if scope == 'gan':
        return root/'data/manifests/corpus.json', root/'data/curated', root/'data/processed/devices.sqlite'
    return root/'data/manifests/sic.json', root/'data/curated/sic', root/'data/processed/sic/devices.sqlite'


def resolve_scope(text, selected=None):
    if selected is not None:
        validate_scope(selected)
    scopes = set()
    for scope, pattern in [('gan', r'(?<![A-Za-z0-9])GaN(?:\s*MOSFET)?(?![A-Za-z0-9])|氮化镓'), ('sic', r'(?<![A-Za-z0-9])SiC(?:\s*MOSFET)?(?![A-Za-z0-9])|碳化硅')]:
        if re.search(pattern, text, re.I) or any(re.search(r'(?<![A-Za-z0-9])'+re.escape(device)+r'(?![A-Za-z0-9])', text, re.I) for device in SCOPE_DEVICE_IDS[scope]):
            scopes.add(scope)
    if len(scopes) > 1 or (selected is not None and scopes and scopes != {selected}):
        raise ValueError('corpus_scope_conflict')
    return next(iter(scopes)) if scopes else (selected or 'gan')
