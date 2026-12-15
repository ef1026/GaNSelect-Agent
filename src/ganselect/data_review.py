"""单器件审核准备检查；不建库、不批准资料、不进行选型。"""

import hashlib
import json
from pathlib import Path

import pymupdf

from ganselect.schemas import CorpusManifest, Device, Evidence, GeneralClaim
from ganselect.corpus_scope import corpus_paths, validate_scope, SCOPE_DEVICE_IDS


# 这里只记录整份器件资料的审核范围，与实验参考判断的核查分开。
USER_REVIEWED_GAN = {"IGT65R055D2", "IGT65R025D2", "IGT65R140D2",
                     "IGLT65R055D2", "IGOT65R055D2", "IGLT65R110D2"}

def check_device_records(
    device: Device, evidence: list[Evidence], manifest: CorpusManifest, root: Path
) -> dict:
    """检查批准边界和来源关联；不能证明表格转写的语义正确。"""
    if device.synthetic or any(p.synthetic for p in device.parameters) or any(e.synthetic for e in evidence):
        raise ValueError("真实资料审核入口禁止 synthetic 数据")
    evidence_by_id = {item.evidence_id: item for item in evidence}
    if len(evidence_by_id) != len(evidence):
        raise ValueError("evidence_id 重复")
    parameter_ids = [p.parameter_id for p in device.parameters]
    if len(parameter_ids) != len(set(parameter_ids)):
        raise ValueError("parameter_id 重复")
    documents = {item.document_id: item for item in manifest.documents}

    def check_evidence(evidence_id: str, require_approved: bool, visited: set[str]) -> None:
        if evidence_id in visited:
            return
        visited.add(evidence_id)
        item = evidence_by_id.get(evidence_id)
        if item is None:
            raise ValueError(f"缺失证据：{evidence_id}")
        document = documents.get(item.document_id)
        if document is None or document.source_type != "datasheet" or device.device_id not in document.device_ids:
            raise ValueError(f"器件证据来源不匹配：{evidence_id}")
        if not 1 <= item.pdf_page <= document.page_count:
            raise ValueError(f"证据页码越界：{evidence_id}")
        if require_approved and (item.review_status != "approved" or document.review_status != "approved"):
            raise ValueError(f"已批准记录依赖未批准证据或来源：{evidence_id}")
        for related in item.related_evidence_ids:
            check_evidence(related, require_approved, visited)

    for parameter in device.parameters:
        if parameter.device_id != device.device_id:
            raise ValueError("参数属于其他器件")
        if device.review_status == "approved" and parameter.review_status != "approved":
            raise ValueError("器件整体批准但仍含未批准参数")
        check_evidence(parameter.evidence_id, parameter.review_status == "approved", set())
    for field in ("technology_family", "package_code", "cooling_type"):
        value = getattr(device, field)
        if value is None:
            if field not in device.missing_fields:
                raise ValueError(f"缺失字段未说明原因：{field}")
        else:
            if field in device.missing_fields or not device.evidence_ids.get(field):
                raise ValueError(f"字段缺少证据或缺失状态冲突：{field}")
    for ids in device.evidence_ids.values():
        for evidence_id in ids:
            check_evidence(evidence_id, device.review_status == "approved", set())
    # 包括尚未绑定参数的降额条款，逐条检查，防止审核包留下悬空引用。
    used_documents = set()
    for item in evidence:
        check_evidence(item.evidence_id, item.review_status == "approved", set())
        used_documents.add(item.document_id)
    for document_id in used_documents:
        document = documents[document_id]
        path = (root / document.local_path).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError("PDF 路径超出项目")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != document.sha256:
            raise ValueError("PDF 哈希不符")
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            if pdf.page_count != document.page_count:
                raise ValueError("PDF 实际页数不符")
    return {
        "device_id": device.device_id,
        "parameter_count": len(device.parameters),
        "approved_parameter_count": sum(p.review_status == "approved" for p in device.parameters),
        "pending_parameter_count": sum(p.review_status == "pending" for p in device.parameters),
        "evidence_count": len(evidence),
        "missing_fields": device.missing_fields,
        "structural_check": "pass",
        "review_scope": "device_records",
        "human_review_complete": device.review_status == "approved" and device.device_id in USER_REVIEWED_GAN,
    }


def check_corpus_preparation(root: Path, corpus_scope: str = 'gan') -> dict:
    """E03 完整审核包结构检查，允许 pending；不替代 E04 建库前批准检查。"""
    corpus_scope = validate_scope(corpus_scope)
    manifest_path, curated, _ = corpus_paths(root, corpus_scope)
    manifest = CorpusManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    devices = [Device.model_validate_json(path.read_text(encoding="utf-8"))
               for path in sorted((curated / "devices").glob("*.json"))]
    required = SCOPE_DEVICE_IDS[corpus_scope]
    if len(devices) != len(required) or {d.device_id for d in devices} != required:
        raise ValueError("E03 审核包必须包含范围内的全部 GaN 器件" if corpus_scope == 'gan' else "SiC 审核包必须包含范围内的两个器件")
    evidence = [Evidence.model_validate_json(line) for line in
                (curated / "evidence.jsonl").read_text(encoding="utf-8").splitlines() if line]
    if len({e.evidence_id for e in evidence}) != len(evidence):
        raise ValueError("全语料 evidence_id 重复")
    documents = {d.document_id: d for d in manifest.documents}
    if any(set(d.device_ids) - required for d in manifest.documents):
        raise ValueError("document_scope_mismatch：文档登记了当前范围之外的器件")
    if any(e.document_id not in documents for e in evidence):
        raise ValueError("证据引用未登记的文档")
    results = []
    for device in devices:
        datasheets = [d for d in manifest.documents if d.source_type == "datasheet" and device.device_id in d.device_ids]
        if len(datasheets) != 1:
            raise ValueError("每个器件必须且只能固定一份 Datasheet")
        if datasheets[0].manufacturer != device.manufacturer:
            raise ValueError("资料厂商与器件不匹配")
        subset = [e for e in evidence if e.document_id == datasheets[0].document_id]
        result = check_device_records(device, subset, manifest, root)
        if not result["human_review_complete"] and device.review_status == "approved":
            result.update(review_complete=True,
                          reviewer='Codex', user_personal_review='not_claimed')
        results.append(result)
    app_notes = [d for d in manifest.documents if d.source_type == "application_note"]
    if corpus_scope == 'gan' and (len(app_notes) != 1 or len(manifest.documents) != len(required) + 1):
        raise ValueError("E03 审核包需要每款一份 Datasheet 和一份 Application Note")
    if corpus_scope == 'sic' and (len(manifest.documents) != 2 or any(d.source_type != 'datasheet' for d in manifest.documents)):
        raise ValueError("SiC 审核包需要两份 Datasheet，不包含 Application Note")
    app_evidence = {}
    for app_note in app_notes:
        path = (root / app_note.local_path).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError("Application Note 路径超出项目")
        content = path.read_bytes()
        if hashlib.sha256(content).hexdigest() != app_note.sha256:
            raise ValueError("Application Note 哈希不符")
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            if pdf.page_count != app_note.page_count:
                raise ValueError("Application Note 页数不符")
        app_evidence = {e.evidence_id: e for e in evidence if e.document_id == app_note.document_id}
        for item in app_evidence.values():
            if item.synthetic or not 1 <= item.pdf_page <= app_note.page_count:
                raise ValueError("Application Note 证据类型或页码无效")
            if item.review_status == "approved" and app_note.review_status != "approved":
                raise ValueError("已批准解释证据依赖未批准文档")
            if any(eid not in app_evidence for eid in item.related_evidence_ids):
                raise ValueError("解释证据关联超出当前 Application Note")
    claims = [GeneralClaim.model_validate(c) for c in
              json.loads((curated / "general_claims.json").read_text(encoding="utf-8"))]
    if corpus_scope == 'gan' and (not 2 <= len(claims) <= 3 or len({c.claim_id for c in claims}) != len(claims)):
        raise ValueError("E03 需要2–3条ID唯一的一般原理草稿")
    if corpus_scope == 'sic' and claims:
        raise ValueError("SiC 当前语料没有已登记的一般原理")
    for claim in claims:
        for evidence_id in claim.evidence_ids:
            if evidence_id not in app_evidence:
                raise ValueError("一般原理必须引用 Application Note 证据")
            if claim.review_status == "approved" and app_evidence[evidence_id].review_status != "approved":
                raise ValueError("已批准原理依赖未批准证据")
    return {
        "structural_check": "pass",
        "document_count": len(manifest.documents),
        "total_pdf_pages": sum(d.page_count for d in manifest.documents),
        "devices": results,
        "general_claim_count": len(claims),
        "all_records_approved": all(d.review_status == "approved" for d in manifest.documents)
        and all(d.review_status == "approved" for d in devices)
        and all(e.review_status == "approved" for e in evidence)
        and all(c.review_status == "approved" for c in claims),
        "oracle_review": "not_checked",
        "note": "只证明审核包结构；不证明参数转写、图示散热判读或人工预期答案正确。",
    }
