"""Extract normalized instance facts, validate with isolated offline Arelle.
Never add decoded inline values to instance values. Instance is preferred.
"""
from __future__ import annotations
from collections import defaultdict
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path
from urllib.parse import urlsplit, unquote
from lxml import etree
from .contracts import Source,digest

X="http://www.xbrl.org/2003/instance"
D="http://xbrl.org/2006/xbrldi"
XL="http://www.w3.org/1999/xlink"
XSI="http://www.w3.org/2001/XMLSchema-instance"
NS={"x":X,"d":D,"l":XL}

def xml_tree(path:Path):
    tree=etree.parse(str(path),etree.XMLParser(no_network=True,resolve_entities=False,load_dtd=False,huge_tree=False))
    if tree.docinfo.doctype:
        raise ValueError("DTD is forbidden")
    return tree

def qname(node,value):
    if not value:return None
    prefix,sep,local=value.partition(":")
    if not sep: return f"{{{node.nsmap.get(None,'')}}}{value}"
    if prefix not in node.nsmap: raise ValueError(f"Unresolved QName: {value}")
    return f"{{{node.nsmap[prefix]}}}{local}"

def canonical_element(el):
    return etree.tostring(el,method="c14n",exclusive=True,with_comments=False).decode()

def context_for(c):
    identifier=c.find(f"{{{X}}}entity/{{{X}}}identifier")
    if identifier is None: raise ValueError("Missing XBRL entity identifier")
    p=c.find(f"{{{X}}}period")
    if p is None: raise ValueError("Missing XBRL period")
    start=p.findtext(f"{{{X}}}startDate")
    end=p.findtext(f"{{{X}}}endDate")
    instant=p.findtext(f"{{{X}}}instant")
    forever=p.find(f"{{{X}}}forever") is not None
    dims={}
    for d in c.xpath(".//d:explicitMember|.//d:typedMember",namespaces=NS):
        dimension=qname(d,d.get("dimension"))
        if dimension in dims: raise ValueError("Repeated dimension in context")
        if etree.QName(d).localname=="explicitMember":
            dims[dimension]={"member":qname(d,(d.text or "").strip())}
        else:
            dims[dimension]={"typed_xml":[canonical_element(ch) for ch in d if isinstance(ch.tag,str)]}
    # Non-dimensional segment/scenario content also participates in the aspect key.
    extra=[]
    for parent in c.xpath(".//x:segment|.//x:scenario",namespaces=NS):
        for ch in parent:
            if isinstance(ch.tag,str) and etree.QName(ch).namespace != D:
                extra.append(canonical_element(ch))
    return {"entity":identifier.text or "", "entity_scheme":identifier.get("scheme",""),
            "period_kind":"instant" if instant else "duration" if start and end else "forever" if forever else "unknown",
            "period_start":start,"period_end":instant or end,"dimensions":dims,"context_extra":extra}

def unit_for(u):
    div=u.find(f"{{{X}}}divide")
    if div is None:
        num=u.findall(f"{{{X}}}measure"); den=[]
    else:
        num=div.findall(f"{{{X}}}unitNumerator/{{{X}}}measure")
        den=div.findall(f"{{{X}}}unitDenominator/{{{X}}}measure")
    return {"numerator":sorted(qname(n,(n.text or "").strip()) for n in num),
            "denominator":sorted(qname(n,(n.text or "").strip()) for n in den)}

def parse_instance(path:Path,source:Source):
    root=xml_tree(path).getroot()
    if root.tag!=f"{{{X}}}xbrl": raise ValueError("Expected XBRL instance root")
    contexts={c.get("id"):context_for(c) for c in root.findall(f"{{{X}}}context")}
    units={u.get("id"):unit_for(u) for u in root.findall(f"{{{X}}}unit")}
    facts=[]
    for el in root.iter():
        cid=el.get("contextRef")
        if cid is None: continue
        if cid not in contexts: raise ValueError("Unknown XBRL contextRef")
        uid=el.get("unitRef")
        if uid is not None and uid not in units: raise ValueError("Unknown XBRL unitRef")
        raw="".join(el.itertext()).strip()
        nil=el.get(f"{{{XSI}}}nil","false") in {"true","1"}
        num=None
        if uid and not nil:
            try:
                val=Decimal(raw)
                if val.is_finite(): num=str(val)
            except InvalidOperation: pass
        fact={"source_document_id":source.document_id,"source_ids":[el.get("id") or f"line:{el.sourceline}"],
              "concept":el.tag,"concept_name":etree.QName(el).localname,
              "context_ids":[cid],"unit":units.get(uid),"unit_ref":uid,"value_text":raw if not nil else None,
              "value_numeric":num,"is_nil":nil,"decimals":el.get("decimals"),"precision":el.get("precision"),
              "language":el.get("{http://www.w3.org/XML/1998/namespace}lang"),**contexts[cid]}
        facts.append(fact)
    return deduplicate(facts)

def accuracy_half_unit(fact):
    """Return half of the XBRL rounding unit for a numeric fact.

    For decimals=d, the rounding unit is 10**(-d).
    For precision=p, it is 10**(magnitude-p+1), where magnitude is
    floor(log10(abs(value))). INF means exact accuracy (zero tolerance).

    None means that the accuracy cannot be established safely.
    """
    raw_value = fact.get("value_numeric")
    if raw_value is None:
        return None

    try:
        value = Decimal(str(raw_value))
    except (InvalidOperation, TypeError, ValueError):
        return None

    if not value.is_finite():
        return None

    decimals_raw = fact.get("decimals")
    precision_raw = fact.get("precision")

    # XBRL accuracy must be expressed using one of these attributes, not both.
    if decimals_raw is not None and precision_raw is not None:
        return None
    if decimals_raw is None and precision_raw is None:
        return None

    raw_accuracy = decimals_raw if decimals_raw is not None else precision_raw
    raw_accuracy = str(raw_accuracy).strip().upper()

    if raw_accuracy in {"INF", "+INF"}:
        return Decimal(0)

    try:
        accuracy = int(raw_accuracy)
    except (TypeError, ValueError):
        return None

    if decimals_raw is not None:
        exponent = -accuracy
    else:
        # A finite precision cannot establish an order of magnitude for zero.
        if accuracy <= 0 or value.is_zero():
            return None
        exponent = value.copy_abs().adjusted() - accuracy + 1

    try:
        # A generous precision avoids rounding while calculating the tolerance.
        with localcontext() as context:
            context.prec = 100
            rounding_unit = Decimal(1).scaleb(exponent)
            return rounding_unit / Decimal(2)
    except (InvalidOperation, OverflowError, ValueError):
        return None


def facts_conflict(first, second):
    """Return True only when two facts with identical aspects may conflict.

    Numeric facts are compatible when their XBRL accuracy intervals overlap.
    Missing/invalid accuracy is treated conservatively as a possible conflict.
    """
    first_nil = bool(first.get("is_nil"))
    second_nil = bool(second.get("is_nil"))

    if first_nil or second_nil:
        return first_nil != second_nil

    first_raw = first.get("value_numeric")
    second_raw = second.get("value_numeric")

    if first_raw is None and second_raw is None:
        return first.get("value_text") != second.get("value_text")

    if first_raw is None or second_raw is None:
        return True

    try:
        first_value = Decimal(str(first_raw))
        second_value = Decimal(str(second_raw))
    except (InvalidOperation, TypeError, ValueError):
        return first.get("value_text") != second.get("value_text")

    if not first_value.is_finite() or not second_value.is_finite():
        return True

    # Different lexical representations of the same number are not a conflict.
    if first_value == second_value:
        return False

    first_tolerance = accuracy_half_unit(first)
    second_tolerance = accuracy_half_unit(second)

    # Without a trustworthy accuracy declaration, do not suppress a warning.
    if first_tolerance is None or second_tolerance is None:
        return True

    try:
        with localcontext() as context:
            context.prec = 100
            distance = abs(first_value - second_value)
            combined_tolerance = first_tolerance + second_tolerance
            # Closed intervals are used conservatively: touching intervals
            # are considered compatible, not contradictory.
            return distance > combined_tolerance
    except (InvalidOperation, OverflowError, ValueError):
        return True


def deduplicate(facts):
    """Deduplicate identical XBRL facts and flag only incompatible values.

    Facts are compared only when all their XBRL aspects match, including
    entity, period, unit, dimensions, language and non-dimensional context.
    """
    unique = {}
    aspects = defaultdict(list)

    for original in facts:
        aspect = digest({
            key: original.get(key)
            for key in (
                "concept",
                "entity",
                "entity_scheme",
                "period_kind",
                "period_start",
                "period_end",
                "dimensions",
                "context_extra",
                "unit",
                "language",
            )
        })

        # Canonicalize the numeric value without rounding. This allows values
        # such as 1000 and 1000.0 to deduplicate when all other attributes match.
        raw_value = original.get("value_numeric")
        value = Decimal(str(raw_value)) if raw_value is not None else None

        if value is not None and value.is_finite():
            sign, digits, exponent = value.as_tuple()
            digits = list(digits)
            while len(digits) > 1 and digits[-1] == 0:
                digits.pop()
                exponent += 1
            canonical_value = [
                sign if any(digits) else 0,
                digits,
                exponent if any(digits) else 0,
            ]
        else:
            canonical_value = original.get("value_text")

        key = digest([
            aspect,
            canonical_value,
            original.get("is_nil"),
            original.get("decimals"),
            original.get("precision"),
        ])

        if key in unique:
            previous = unique[key]
            previous["source_ids"].extend(original["source_ids"])
            previous["context_ids"] = sorted(
                set(previous["context_ids"] + original["context_ids"])
            )
        else:
            fact = {
                **original,
                "aspect_key": aspect,
                "fact_key": key,
                "value_key": digest([canonical_value, original.get("is_nil")]),
                "possible_conflict": False,
            }
            unique[key] = fact
            aspects[aspect].append(fact)

    # Compare every pair within the same aspect group. Mark only facts that
    # participate in an incompatible pair, rather than flagging the whole group.
    for group in aspects.values():
        for index, first in enumerate(group):
            for second in group[index + 1:]:
                if facts_conflict(first, second):
                    first["possible_conflict"] = True
                    second["possible_conflict"] = True

    return list(unique.values())
def attach_labels(facts, paths):
    """Resolve label arcs through actual locally available schema element IDs."""
    schema_ids={}
    for path in paths:
        if path.suffix.lower()!=".xsd":continue
        root=xml_tree(path).getroot()
        namespace=root.get("targetNamespace")
        if not namespace:continue
        for el in root.xpath("./*[local-name()='element']"):
            if el.get("id") and el.get("name"):
                schema_ids[path.name,el.get("id")]=f"{{{namespace}}}{el.get('name')}"
    labels=defaultdict(set)
    for path in paths:
        if not path.name.lower().endswith("_lab.xml"):continue
        root=xml_tree(path).getroot()
        for link in root.xpath("//*[local-name()='labelLink']"):
            loc={}; resources={}
            for child in link:
                name=etree.QName(child).localname
                if name=="loc":
                    ref=urlsplit(child.get(f"{{{XL}}}href",""))
                    if not ref.scheme and not ref.netloc:
                        concept=schema_ids.get((Path(unquote(ref.path)).name,unquote(ref.fragment)))
                        if concept:loc[child.get(f"{{{XL}}}label")]=concept
                elif name=="label":
                    role=child.get(f"{{{XL}}}role","")
                    lang=child.get("{http://www.w3.org/XML/1998/namespace}lang","")
                    if role.endswith("/label") and lang.lower().startswith("en"):
                        resources[child.get(f"{{{XL}}}label")]=" ".join("".join(child.itertext()).split())
            for arc in link.xpath("./*[local-name()='labelArc']"):
                concept=loc.get(arc.get(f"{{{XL}}}from"));label=resources.get(arc.get(f"{{{XL}}}to"))
                if concept and label:labels[concept].add(label)
    for f in facts:
        candidates=labels[f["concept"]]
        f["label"]=next(iter(candidates)) if len(candidates)==1 else None

def check_local_references(paths,root):
    # An offline validator must not read malicious paths outside its staging tree.
    for path in paths:
        if path.suffix.lower() not in {".xml",".xsd"}:continue
        tree=xml_tree(path)
        for el in tree.iter():
            if not isinstance(el.tag,str):continue
            if el.get("{http://www.w3.org/XML/1998/namespace}base"):
                raise ValueError("xml:base requires manual review")
            refs=[el.get(f"{{{XL}}}href"),el.get("schemaLocation")]
            xsi=el.get(f"{{{XSI}}}schemaLocation")
            if xsi:refs.extend(xsi.split()[1::2])
            for ref in refs:
                if not ref:continue
                u=urlsplit(ref)
                if u.scheme:
                    if u.scheme not in {"http","https"} or not u.hostname or u.username or u.password:raise ValueError("Forbidden taxonomy reference")
                elif u.netloc or not (path.parent/unquote(u.path)).resolve().is_relative_to(root.resolve()):
                    raise ValueError("Taxonomy reference escapes staging directory")

def validate_arelle(entry:Path,paths:list[Path],packages:list[str]):
    """Explicit status: validated, validation_error, unavailable. Offline only."""
    check_local_references(paths,entry.parent)
    try:
        from arelle.api.Session import Session
        from arelle.RuntimeOptions import RuntimeOptions
    except ImportError:
        return {"status":"unavailable","reason":"Install arelle-release"}
    try:
        options=RuntimeOptions(entrypointFile=str(entry),internetConnectivity="offline",packages=packages or None,
                               validate=True,keepOpen=True,logFile="logToBuffer")
        with Session() as session:
            session.run(options)
            models=session.get_models()
            message=session.get_logs("xml")
            error_count=sum(len(m.errors) for m in models)
            labels={}
            for model in models:
                for qn,concept in model.qnameConcepts.items():
                    label=concept.label(lang="en",fallbackToQname=False)
                    if label:labels[f"{{{qn.namespaceURI}}}{qn.localName}"]=label
            return {"status":"validated" if models and not error_count else "validation_error",
                    "labels":labels,
                    "errors":error_count,"log_xml":message[:200000]}
    except Exception as exc:
        return {"status":"validation_error","reason":type(exc).__name__+": "+str(exc)[:1000]}

def parse_inline(entry:Path,source:Source,paths:list[Path],packages:list[str]):
    """Fallback only when the SEC extracted instance is unavailable."""
    check_local_references(paths,entry.parent)
    from arelle.api.Session import Session
    from arelle.RuntimeOptions import RuntimeOptions
    options=RuntimeOptions(entrypointFile=str(entry),internetConnectivity="offline",packages=packages or None,
                           validate=True,keepOpen=True,logFile="logToBuffer")
    facts=[]
    with Session() as session:
        session.run(options)
        models=session.get_models()
        if len(models)!=1:raise ValueError("Expected one inline XBRL model")
        model=models[0]
        for f in model.factsInInstance:
            if f.context is None:continue
            cid=f.context.id
            unit=unit_for(f.unit) if f.unit is not None else None
            val=getattr(f,"xValue",None)
            num=None
            if unit and val is not None and not f.isNil:
                try:
                    dec=Decimal(str(val))
                    if dec.is_finite():num=str(dec)
                except InvalidOperation:pass
            name=f.qname
            facts.append({"source_document_id":source.document_id,"source_ids":[f.get("id") or f"line:{f.sourceline}"],
                "concept":f"{{{name.namespaceURI}}}{name.localName}","concept_name":name.localName,
                "context_ids":[cid],"unit":unit,"unit_ref":f.get("unitRef"),"value_text":str(f.value) if not f.isNil else None,
                "value_numeric":num,"is_nil":bool(f.isNil),"decimals":f.get("decimals"),"precision":f.get("precision"),
                "language":f.get("{http://www.w3.org/XML/1998/namespace}lang"),**context_for(f.context)})
        validation={"status":"validated" if not model.errors else "validation_error","errors":len(model.errors),
                    "log_xml":session.get_logs("xml")[:200000]}
    if not facts:raise ValueError("No facts extracted from inline XBRL")
    return deduplicate(facts),validation
