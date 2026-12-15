"""从固定官方 PDF 还原公开仓库省略的整页证据，不修改审核结果。"""

import argparse
import hashlib
import json
import subprocess

import httpx
import pymupdf

from ganselect.ingest import load_manifest, project_root


def download(url):
    for attempt in range(3):
        try:
            response = httpx.get(str(url), timeout=60, follow_redirects=True)
            response.raise_for_status()
            return response.content
        except httpx.TransportError:
            if attempt == 2:
                raise


def restore_evidence(root, sources):
    directory = root / "data/curated"
    records = []
    for line in (directory / "evidence_sources.jsonl").read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record["quote"] is None:
            pdf = sources[record["document_id"]]
            page = record["pdf_page"]
            if record.pop("extractor") == "pdftotext":
                text = subprocess.check_output([
                    "pdftotext", "-layout", "-f", str(page), "-l", str(page), pdf, "-"
                ]).decode("utf-8").strip()
            else:
                with pymupdf.open(pdf) as doc:
                    text = doc[page - 1].get_text("text", sort=True)
            if hashlib.sha256(text.encode()).hexdigest() != record.pop("quote_sha256"):
                raise ValueError(f"{record['evidence_id']} 原文校验失败，请核对 PDF 抽取工具版本")
            record["quote"] = text
        records.append(json.dumps(record, ensure_ascii=False))
    target = directory / "evidence.jsonl"
    content = "\n".join(records) + "\n"
    if target.exists():
        if target.read_text(encoding="utf-8") != content:
            raise ValueError(f"{target} 与还原结果不同，已保留本地文件")
    else:
        target.write_text(content, encoding="utf-8")
    print(f"GaN 证据核对完成，共 {len(records)} 条")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", choices=["gan", "sic"], default="gan")
    scope = parser.parse_args().corpus
    root = project_root()
    sources = {}
    for doc in load_manifest(root, scope).documents:
        path = root / doc.local_path
        print(f"核对 {doc.local_path}")
        data = path.read_bytes() if path.exists() else download(doc.download_url)
        if hashlib.sha256(data).hexdigest() != doc.sha256:
            raise ValueError(f"{doc.local_path} SHA-256 不符，未写入。请核对 {doc.official_url}")
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output:
                output.write(data)
        sources[doc.document_id] = path
    if scope == "gan":
        restore_evidence(root, sources)


if __name__ == "__main__":
    main()
