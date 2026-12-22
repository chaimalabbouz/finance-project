
"""Storage-independent filing processing. All external SEC links are evidence, not fetch instructions."""
from __future__ import annotations
from collections import defaultdict
from pathlib import Path
import hashlib
import re
import threading
from tempfile import TemporaryDirectory
from .contracts import Source,VERSION,canonical,digest
from .html_parser import parse_html
from .images import analyze, OllamaVisionClient
from .image_cache import cache_key as image_analysis_cache_key, load as load_image_cache, store as store_image_cache
from .xbrl_parser import parse_instance,attach_labels,validate_arelle,parse_inline,xml_tree,X


# Arelle creates and tears down substantial in-process state. Keep its
# validation sessions serialized while the surrounding filing work is parallel.
_ARELLE_LOCK = threading.Lock()
_CACHE_LOCKS_GUARD = threading.Lock()
_CACHE_LOCKS: dict[str, threading.Lock] = {}


def _cache_lock(key: str) -> threading.Lock:
    with _CACHE_LOCKS_GUARD:
        return _CACHE_LOCKS.setdefault(key, threading.Lock())


def _create_vision_client(vision_model, vision_mode):
    """Construit uniquement les clients locaux propres à un filing.

    Groq est géré par un contrôleur partagé fourni par le CLI ; ne jamais
    créer un client Groq indépendant dans chaque worker.
    """
    if not vision_model or vision_mode == "off":
        return None
    if vision_model.startswith("groq:"):
        return None
    return OllamaVisionClient()


def _close_vision_client(client):
    """Ferme proprement les clients synchrones quand ils exposent close()."""
    if client is None:
        return
    close = getattr(client, "close", None)
    if callable(close):
        close()


def file_hash(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(65536),b""):h.update(block)
    return h.hexdigest()


def fingerprint(sources,options):
    # Cache paths and upload read-back verification are operational settings,
    # not changes to the semantic processing result.
    semantic_options={k:v for k,v in options.items()
                      if k not in {"image_cache_dir","verify_artifacts","vision_controller"}}
    # "all" is the historical behavior; omitting it preserves existing run IDs.
    if semantic_options.get("vision_mode")=="all" or semantic_options.get("vision_model") is None:
        semantic_options.pop("vision_mode",None)
    return digest({"version":VERSION,"sources":[s.model_dump() for s in sorted(sources,key=lambda s:s.document_id)],
                   "options":semantic_options})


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
            if options.get("verify_artifacts",True):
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
        cache_dir=options.get("image_cache_dir")
        cache_stats={"enabled":bool(cache_dir),"hits":0,"misses":0,"writes":0}
        vision_model=options.get("vision_model")
        vision_mode=options.get("vision_mode","all")
        vision_controller=options.get("vision_controller")

        # Le client Ollama est local au filing ; Groq est partagé entre workers.
        vision_client=_create_vision_client(vision_model,vision_mode) if groups else None

        try:
            for sha,group in groups.items():
                asset=group[0]
                refs=[r for s in group for r in occurrences[s.document_id]]
                ref_payload=[r.model_dump(mode="json") for r in refs]
                analysis_context=[{"section":r.section,"caption":r.caption,"alt":r.alt,
                                   "nearby_text":r.nearby_text} for r in refs]

                key_cache=image_analysis_cache_key(
                    sha,use_ocr=options["ocr"],model=vision_model,vision_mode=vision_mode,
                    occurrences=analysis_context,dependencies=options.get("dependencies",{}))

                # Deux filings peuvent référencer la même image au même moment.
                # Le verrou par clé évite deux appels VLM identiques en parallèle.
                with _cache_lock(key_cache):
                    result=load_image_cache(cache_dir,key_cache)

                    if result is not None:
                        cache_stats["hits"]+=1
                    else:
                        if cache_dir:
                            cache_stats["misses"]+=1

                        result=analyze(
                            paths[asset.document_id],asset.filename,refs,
                            use_ocr=options["ocr"],
                            model=vision_model,
                            vision_mode=vision_mode,
                            vision_client=vision_client,
                            vision_controller=vision_controller,
                        )

                        # Ne jamais mémoriser un échec transitoire ni un saut dû
                        # au coupe-circuit : une exécution ultérieure doit pouvoir réessayer.
                        cacheable=(
                            result.get("ocr_status")!="failed"
                            and result.get("vision_status") not in {"failed","skipped_circuit_open"}
                        )
                        if cacheable and store_image_cache(cache_dir,key_cache,result):
                            cache_stats["writes"]+=1

                record={
                    "sha256":sha,
                    "original_document_ids":[s.document_id for s in group],
                    "original_keys":[s.storage_key for s in group],
                    "analysis":result,
                    "occurrences":ref_payload
                }

                key=put(f"images/{sha}",record)
                artifacts.append(key)

                ocr_incomplete=result.get("ocr_status") in {"failed","disabled"}
                vision_incomplete=result.get("vision_status") in {"failed","disabled"}
                if ocr_incomplete or vision_incomplete:
                    warnings.append({
                        "document":asset.filename,
                        "warning":"image analysis incomplete",
                        "severity":"warning" if ocr_incomplete else "advisory",
                        "errors":result.get("warnings",[]),
                        "vision_status":result.get("vision_status"),
                        "ocr_status":result.get("ocr_status"),
                    })

                for s in group:
                    asset_lookup[s.document_id]=(key,result)

                for s in group:
                    for ref in occurrences[s.document_id]:
                        images.append({
                            **ref.model_dump(),
                            "asset_key":key,
                            "image_type":result["image_type"],
                            "relevant":result["relevant"],
                            "sha256":sha
                        })

                    if not occurrences[s.document_id]:
                        warnings.append({
                            "document":s.filename,
                            "warning":"downloaded image without resolved occurrence",
                            "asset_key":key
                        })

        finally:
            _close_vision_client(vision_client)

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
            doc_payload["image_references"]=[
                {
                    **r.model_dump(),
                    "asset_key":asset_lookup.get(r.target_document_id,(None,None))[0]
                }
                for r in doc.images
            ]

            key=put(f"documents/{doc.source.document_id}",doc_payload)
            artifacts.append(key)
            all_docs.append({
                "document_id":doc.source.document_id,
                "storage_key":key,
                "blocks":len(doc.blocks),
                "warnings":doc.warnings
            })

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
            with _ARELLE_LOCK:
                validation=validate_arelle(paths[instance.document_id],xpaths,options.get("taxonomy_packages",[]))

        else:
            primaries=[s for s in sources if s.role=="primary" and s.mime_type=="text/html"]
            inline=next((s for s in primaries if b"xmlns:ix" in paths[s.document_id].read_bytes().lower()),None)

            if inline:
                with _ARELLE_LOCK:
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

        report={
            "version":VERSION,
            "fingerprint":fp,
            "filing_id":head.filing_id,
            "accession":head.accession,
            "documents":all_docs,
            "tables":len(tables),
            "image_occurrences":len(images),
            "facts":len(facts),
            "possible_fact_conflicts":sum(f["possible_conflict"] for f in facts),
            "warnings":warnings,
            "xbrl_validation":validation["status"],
            "xbrl_validation_key":val_key,
            "artifacts":artifacts,
            "settings":{k:v for k,v in options.items() if k not in {"image_cache_dir","verify_artifacts","vision_controller"}},
            "image_analysis_cache":cache_stats,
            "vision_controller":vision_controller.snapshot() if vision_controller is not None else None,
            "unresolved_local_links":unresolved_links,
            "completeness":"review_required" if any(w.get("severity") != "advisory" for w in warnings) else "complete"
        }

        report_key=put("validation/report",report)

    return {
        "fingerprint":fp,
        "documents":all_docs,
        "tables":tables,
        "images":images,
        "facts":facts,
        "report":report,
        "report_key":report_key
    }
