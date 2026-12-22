"""Storage-independent filing processing. All external SEC links are evidence, not fetch instructions."""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import hashlib
import re
from tempfile import TemporaryDirectory
from .contracts import Source,VERSION,canonical,digest
from .html_parser import parse_html
from .images import analyze
from .xbrl_parser import parse_instance,attach_labels,validate_arelle,parse_inline,xml_tree,X

def file_hash(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(65536),b""):h.update(block)
    return h.hexdigest()

def fingerprint(sources,options):
    return digest({"version":VERSION,"sources":[s.model_dump() for s in sorted(sources,key=lambda s:s.document_id)],"options":options})

def process_filing(sources:list[Source], storage, options):
    if not sources:raise ValueError("Empty filing")
    sources=sorted(sources,key=lambda s:({"primary":0,"exhibits":1,"xbrl":2,"images":3}.get(s.role,99),s.filename,s.document_id))
    head=sources[0]
    if any(s.filing_id!=head.filing_id or s.cik!=head.cik or s.accession!=head.accession for s in sources):raise ValueError("Mixed filing")
    if not head.cik.isdigit() or len(head.cik)!=10 or len(head.accession)!=20 or any(not x.isdigit() for x in head.accession.split("-")):raise ValueError("Unsafe filing identity")
    fp=fingerprint(sources,options)
    root=f"processed/v1/filings/{head.cik}/{head.accession}/{fp}"
    def put(relative,data):
        body=canonical(data)
        sha=hashlib.sha256(body).hexdigest()
        key=f"{root}/{relative}/{sha}.json"
        with TemporaryDirectory() as tmp:
            p=Path(tmp)/"payload";p.write_bytes(body)
            storage.upload_file(p,key,"application/json")
            check=Path(tmp)/"check";storage.download_file(key,check)
            if file_hash(check)!=sha:raise IOError("Processed artifact read-back failed")
        return key
    all_docs=[];tables=[];images=[];facts=[];warnings=[];artifacts=[];unresolved_links=[]
    registry={s.url:s for s in sources}
    by_id={s.document_id:s for s in sources}
    with TemporaryDirectory(prefix="fingraph-processing-") as temp:
        stage=Path(temp); paths={}
        for s in sources:
            if not s.filename or s.filename in {".",".."} or any(c in s.filename for c in ("/","\\",":","\x00")):raise ValueError("Unsafe filename")
            p=stage/s.filename
            if p.exists():raise ValueError("Duplicate original filename in filing")
            storage.download_file(s.storage_key,p)
            if file_hash(p)!=s.sha256:raise ValueError(f"SHA256 mismatch: {s.filename}")
            paths[s.document_id]=p
        parsed=[];occurrences=defaultdict(list)
        for s in sources:
            if s.mime_type=="text/html" and s.role in {"primary","exhibits"}:
                d=parse_html(paths[s.document_id],s,registry)
                parsed.append(d)
                warnings.extend({"document":s.filename,"warning":w} for w in d.warnings)
                for link in d.links:
                    if link.kind=="missing_local":
                        unresolved_links.append({"document":s.filename,"target":link.target_url,"xpath":link.xpath})
                for occ in d.images:
                    if occ.target_document_id in by_id and by_id[occ.target_document_id].role=="images":
                        occurrences[occ.target_document_id].append(occ)
                    elif not re.search(r"(?:^|[_.-])(logo|spacer|icon|pixel)(?:[_.-]|$)",occ.src.rsplit("/",1)[-1],re.I):
                        warnings.append({"document":s.filename,"warning":"unresolved image","target":occ.src})
            elif s.role in {"primary","exhibits"} and s.mime_type in {"application/pdf","text/plain"}:
                from .text_parser import parse_other
                d=parse_other(paths[s.document_id],s)
                parsed.append(d)
                warnings.extend({"document":s.filename,"warning":w} for w in d.warnings)
            elif s.role in {"primary","exhibits"}:
                warnings.append({"document":s.filename,"warning":"unsupported non-HTML primary/exhibit"})
        # Group duplicate image content within a filing, keeping every occurrence.
        groups=defaultdict(list)
        for s in sources:
            if s.role=="images":groups[s.sha256].append(s)
        asset_lookup={}
        for sha,group in groups.items():
            asset=group[0]
            refs=[r for s in group for r in occurrences[s.document_id]]
            result=analyze(paths[asset.document_id],asset.filename,refs,use_ocr=options["ocr"],model=options.get("vision_model"))
            record={"sha256":sha,"original_document_ids":[s.document_id for s in group],"original_keys":[s.storage_key for s in group],
                    "analysis":result,"occurrences":[r.model_dump() for r in refs]}
            key=put(f"images/{sha}",record)
            artifacts.append(key)
            if result.get("ocr_status") in {"failed","disabled"} or result.get("vision_status") in {"failed","disabled"}:
                warnings.append({"document":asset.filename,"warning":"image analysis incomplete","errors":result.get("warnings",[])})
            for s in group:asset_lookup[s.document_id]=(key,result)
            for s in group:
                for ref in occurrences[s.document_id]:
                    images.append({**ref.model_dump(),"asset_key":key,"image_type":result["image_type"],"relevant":result["relevant"],"sha256":sha})
                if not occurrences[s.document_id]:
                    warnings.append({"document":s.filename,"warning":"downloaded image without resolved occurrence","asset_key":key})
        for doc in parsed:
            table_refs={}
            for table in doc.tables:
                payload=table.model_dump(mode="json")
                key=put(f"tables/{table.table_id}",payload)
                artifacts.append(key)
                table_refs[table.table_id]=key
                tables.append({**payload,"storage_key":key})
            doc_payload=doc.model_dump(mode="json",exclude={"tables","images"})
            doc_payload["table_references"]=table_refs
            doc_payload["image_references"]=[{**r.model_dump(),"asset_key":asset_lookup.get(r.target_document_id,(None,None))[0]} for r in doc.images]
            key=put(f"documents/{doc.source.document_id}",doc_payload)
            artifacts.append(key)
            all_docs.append({"document_id":doc.source.document_id,"storage_key":key,"blocks":len(doc.blocks),"warnings":doc.warnings})
        xpaths=[paths[s.document_id] for s in sources if s.role=="xbrl"]
        instances=[]
        for s in sources:
            if s.role=="xbrl" and paths[s.document_id].suffix.lower()==".xml":
                if xml_tree(paths[s.document_id]).getroot().tag==f"{{{X}}}xbrl":instances.append(s)
        validation={"status":"not_applicable"}
        if len(instances)>1:
            raise ValueError("Multiple XBRL instances; explicit selection required")
        if instances:
            instance=instances[0]
            facts=parse_instance(paths[instance.document_id],instance)
            attach_labels(facts,xpaths)
            validation=validate_arelle(paths[instance.document_id],xpaths,options.get("taxonomy_packages",[]))
        else:
            primaries=[s for s in sources if s.role=="primary" and s.mime_type=="text/html"]
            inline=next((s for s in primaries if b"xmlns:ix" in paths[s.document_id].read_bytes().lower()),None)
            if inline:
                facts,validation=parse_inline(paths[inline.document_id],inline,xpaths,options.get("taxonomy_packages",[]))
                attach_labels(facts,xpaths)
            elif head.form_type.rstrip("/A") in {"10-K","10-Q"}:
                warnings.append({"warning":"no XBRL instance or recognized inline namespace"})
                validation={"status":"missing"}
        if validation["status"] not in {"validated","not_applicable"}:
            warnings.append({"warning":"XBRL not fully validated","status":validation["status"]})
            if options.get("require_xbrl_validation"):raise ValueError("XBRL validation required but not successful")
        if validation.get("labels"):
            for f in facts:
                f["label"]=validation["labels"].get(f["concept"]) or f.get("label")
        if any(f["possible_conflict"] for f in facts):
            warnings.append({"warning":"Potential conflicting facts; review decimals and contexts before SQL analytics","severity":"advisory"})
        if facts:
            key=put("xbrl/facts",facts);artifacts.append(key)
        # Keep validation log separately, without treating it as retrievable content.
        val_key=put("validation/xbrl",validation);artifacts.append(val_key)
        report={"version":VERSION,"fingerprint":fp,"filing_id":head.filing_id,"accession":head.accession,
                "documents":all_docs,"tables":len(tables),"image_occurrences":len(images),"facts":len(facts),
                "possible_fact_conflicts":sum(f["possible_conflict"] for f in facts),"warnings":warnings,
                "xbrl_validation":validation["status"],"xbrl_validation_key":val_key,"artifacts":artifacts,
                "settings":options,"unresolved_local_links":unresolved_links,
                "completeness":"review_required" if any(w.get("severity") != "advisory" for w in warnings) else "complete"}
        report_key=put("validation/report",report)
    return {"fingerprint":fp,"documents":all_docs,"tables":tables,"images":images,"facts":facts,"report":report,"report_key":report_key}
