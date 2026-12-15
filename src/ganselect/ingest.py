"""离线页抽取；不推断表格参数、不改变审核状态。"""

import hashlib
import json
from pathlib import Path

import pymupdf

from ganselect.schemas import CorpusManifest, Document
from ganselect.corpus_scope import corpus_paths


def project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def load_manifest(root: Path, corpus_scope: str = 'gan') -> CorpusManifest:
    return CorpusManifest.model_validate_json(
        corpus_paths(root, corpus_scope)[0].read_text(encoding="utf-8")
    )


def extract_pages(document: Document, root: Path) -> list[dict]:
    """哈希、PDF 类型及页数匹配后才保存从 1 开始的页文本。"""
    source = (root / document.local_path).resolve()
    if not source.is_relative_to(root.resolve()):
        raise ValueError("PDF 不在项目目录内")
    content = source.read_bytes()
    if hashlib.sha256(content).hexdigest() != document.sha256:
        raise ValueError("PDF 哈希不符；不能静默接受新版本")
    if not content.startswith(b"%PDF-"):
        raise ValueError("文件不是 PDF")
    with pymupdf.open(stream=content, filetype="pdf") as pdf:
        if pdf.page_count != document.page_count:
            raise ValueError("PDF 页数与 manifest 不符")
        pages = [
            {
                "document_id": document.document_id,
                "revision": document.revision,
                "sha256": document.sha256,
                "pdf_page": index + 1,
                "text": page.get_text("text", sort=True),
            }
            for index, page in enumerate(pdf)
        ]
    destination = root / "data/processed/pages" / document.document_id
    destination.mkdir(parents=True, exist_ok=True)
    for page in pages:
        (destination / f"{page['pdf_page']:03d}.json").write_text(
            json.dumps(page, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return pages
