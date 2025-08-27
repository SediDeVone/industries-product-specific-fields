import argparse
import json
import os
import datetime
from typing import Any, Dict, List, Optional, Tuple

from salesforceConnector import connect_to_sf_environment
from api_sf_rest_calls import _sf_client, prepare_object_fields_describe


# ---------- Helpers for Salesforce queries ----------

def sf_describe_map(sf, object_name: str) -> Dict[str, Dict[str, Any]]:
    """Return a map field_api -> field_describe for the given object."""
    d = getattr(sf, object_name).describe()
    result: Dict[str, Dict[str, Any]] = {}
    for f in d.get('fields', []):
        result[f['name']] = f
    return result


def soql_escape(value: str) -> str:
    return value.replace("'", "\\'")


def query_records(sf, soql: str) -> List[Dict[str, Any]]:
    res = sf.query_all(soql)
    rows = res.get('records', [])
    for r in rows:
        if isinstance(r, dict) and 'attributes' in r:
            r.pop('attributes', None)
    return rows


# ---------- Attribute and Pricing parsing ----------

def parse_product_attributes(json_attr: Optional[str]) -> List[Dict[str, Any]]:
    """Parse vlocity_cmt__JSONAttribute__c from Product2 into a normalized list.

    Expected mapping in output: name, code, type, values, required, read_only, default
    """
    if not json_attr:
        return []

    # vlocity JSON is sometimes double-encoded (JSON string inside a JSON string)
    def try_parse(s: str):
        try:
            return json.loads(s)
        except Exception:
            return None

    data = try_parse(json_attr)
    if isinstance(data, str):
        # Attempt to parse again if first load returned a stringified JSON
        data2 = try_parse(data)
        if data2 is not None:
            data = data2
    if data is None:
        return []

    attrs: List[Dict[str, Any]] = []

    # Collect potential attribute nodes from various common structures
    nodes: List[Any] = []
    if isinstance(data, list):
        nodes = data
    elif isinstance(data, dict):
        # Special case: ENNI/OM attribute JSON where top-level keys are category codes
        # and each value is a list of attribute definitions
        try:
            top_values = list(data.values())
        except Exception:
            top_values = []
        if top_values and all(isinstance(v, list) for v in top_values):
            for lst in top_values:
                nodes.extend(lst)
        # Direct lists under frequent keys
        for key in (
            'attributes', 'Attributes', 'Attribute', 'attribute',
            'attributeList', 'attributeValues', 'attributeDefinitions',
            'attributeCategories', 'attributeGroups', 'groups'
        ):
            val = data.get(key)
            if isinstance(val, list):
                nodes.extend(val)
            elif isinstance(val, dict):
                nodes.append(val)
        # Sometimes nested under 'children' or 'nodes'
        for key in ('children', 'nodes', 'items'):
            val = data.get(key)
            if isinstance(val, list):
                nodes.extend(val)

        # As a fallback, if the dict itself looks like an attribute
        if not nodes:
            nodes = [data]

    # Flatten if we have groups with attributes
    flattened: List[Dict[str, Any]] = []
    def maybe_collect(obj: Any):
        if not isinstance(obj, dict):
            return
        # Node might be a group with its own 'attributes'
        if isinstance(obj.get('attributes'), list):
            for it in obj['attributes']:
                if isinstance(it, dict):
                    flattened.append(it)
        # Or Vlocity EPC: attributeCode, displayName, valueList
        if any(k in obj for k in ('attributeCode', 'code', 'apiName', 'attributeName')):
            flattened.append(obj)
        # Or simple attribute with 'name' and maybe 'values'
        elif any(k in obj for k in ('name', 'label', 'displayName')):
            flattened.append(obj)
        # Or nested children with attributes
        if isinstance(obj.get('children'), list):
            for ch in obj['children']:
                maybe_collect(ch)

    for n in nodes:
        maybe_collect(n)

    if not flattened:
        # If still nothing, maybe the list is already of attributes
        for n in nodes:
            if isinstance(n, dict):
                flattened.append(n)

    # Deduplicate by code/name
    seen = set()
    for a in flattened:
        if not isinstance(a, dict):
            continue
        # ENNI-style fields
        name = (
            a.get('name') or a.get('label') or a.get('displayName') or a.get('attributeName') or a.get('attributedisplayname__c') or ''
        )
        code = (
            a.get('code') or a.get('apiName') or a.get('attributeCode') or a.get('name') or a.get('fieldName') or a.get('attributeuniquecode__c') or ''
        )
        # Prefer runtime info UI/data type if present
        run = a.get('attributeRunTimeInfo') or {}
        typ = (
            a.get('type') or a.get('dataType') or a.get('attributeType') or a.get('uiType') or a.get('uidisplaytype__c') or a.get('valuedatatype__c') or run.get('uiDisplayType') or run.get('dataType') or ''
        )
        # Values may be under different keys; in ENNI they are in attributeRunTimeInfo.values as list of {value, displayText}
        values = (
            a.get('values') or a.get('picklistValues') or a.get('valueSet') or a.get('valueList') or a.get('options') or run.get('values') or []
        )
        # Defaults may be list of dicts or single value
        default = a.get('default') or a.get('defaultValue') or a.get('defaultVal') or a.get('defaultDisplayValue') or a.get('value__c') or run.get('default') or ''
        required = bool(
            a.get('required') or a.get('isRequired') or a.get('mandatory') or a.get('isrequired__c') or False
        )
        readonly = bool(
            a.get('readOnly') or a.get('isReadOnly') or a.get('readonly') or a.get('isreadonly__c') or False
        )

        # Normalize values into a simple list
        flat_vals: List[str] = []
        if isinstance(values, list):
            for v in values:
                if isinstance(v, dict):
                    label = (
                        v.get('label') or v.get('name') or v.get('value') or v.get('displayText')
                    )
                    if label is not None:
                        flat_vals.append(str(label))
                else:
                    flat_vals.append(str(v))
        elif isinstance(values, dict):
            flat_vals = [f"{k}:{v}" for k, v in values.items()]
        elif values not in (None, ""):
            flat_vals = [str(values)]

        # Normalize default (can be list of dicts with value/displayText)
        if isinstance(default, list):
            dvals: List[str] = []
            for dv in default:
                if isinstance(dv, dict):
                    dlabel = dv.get('label') or dv.get('displayText') or dv.get('value')
                    if dlabel is not None:
                        dvals.append(str(dlabel))
                else:
                    dvals.append(str(dv))
            default = ", ".join(dvals)
        elif isinstance(default, dict):
            default = default.get('label') or default.get('displayText') or default.get('value') or str(default)

        key = (code or name).lower()
        if key and key in seen:
            continue
        seen.add(key)

        attrs.append({
            'name': name,
            'code': code,
            'type': typ,
            'values': flat_vals,
            'required': required,
            'read_only': readonly,
            'default': str(default) if default is not None else '',
        })

    return attrs


def latest_active_matrix_versions(sf) -> Dict[str, Dict[str, Any]]:
    """Return a map of Matrix Id -> latest active Version record.

    Objects used: vlocity_cmt__CalculationMatrixVersion__c (Active) and parent Matrix.
    """
    # Fetch active versions ordered by CreatedDate desc so first per Matrix is latest
    soql = (
        "SELECT Id, Name, vlocity_cmt__VersionNumber__c, vlocity_cmt__IsEnabled__c, "
        "vlocity_cmt__CalculationMatrixId__c, CreatedDate "
        "FROM vlocity_cmt__CalculationMatrixVersion__c "
        "WHERE vlocity_cmt__IsEnabled__c = true "
        "ORDER BY CreatedDate DESC"
    )
    versions = query_records(sf, soql)
    latest: Dict[str, Dict[str, Any]] = {}
    for v in versions:
        mid = v.get('vlocity_cmt__CalculationMatrixId__c')
        if mid and mid not in latest:
            latest[mid] = v
    return latest


def pricing_rows_for_matrices(sf, matrix_ids: List[str], product_code: Optional[str] = None, latest_versions: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, List[Dict[str, Any]]]:
    """Fetch pricing rows only from the latest version per matrix.

    - If latest_versions is provided (map MatrixId -> Version record), use those Version Ids.
    - If a matrix lacks an active version, fall back to its most recently created version.
    """
    if not matrix_ids:
        return {}

    # Build Version Id set corresponding to the specified matrices
    version_ids: List[str] = []

    # Use provided latest active versions when possible
    if latest_versions:
        for mid in matrix_ids:
            v = latest_versions.get(mid)
            if v and v.get('Id'):
                version_ids.append(v['Id'])

    # Fallback for matrices without active version: pick most recent version by CreatedDate
    missing_mids = [mid for mid in matrix_ids if not (latest_versions and latest_versions.get(mid))]
    if missing_mids:
        mids_in = ", ".join([f"'{soql_escape(i)}'" for i in missing_mids])
        soql_fallback = (
            "SELECT Id, vlocity_cmt__CalculationMatrixId__c "
            "FROM vlocity_cmt__CalculationMatrixVersion__c "
            f"WHERE vlocity_cmt__CalculationMatrixId__c IN ({mids_in}) "
            "ORDER BY vlocity_cmt__CalculationMatrixId__c, CreatedDate DESC"
        )
        versions = query_records(sf, soql_fallback)
        seen_mid = set()
        for v in versions:
            mid = v.get('vlocity_cmt__CalculationMatrixId__c')
            if mid and mid not in seen_mid:
                seen_mid.add(mid)
                if v.get('Id'):
                    version_ids.append(v['Id'])
                # Stop when we covered all missing mids
                if len(seen_mid) == len(missing_mids):
                    break

    if not version_ids:
        return {}

    vers_in = ", ".join([f"'{soql_escape(i)}'" for i in version_ids])
    where = f"vlocity_cmt__CalculationMatrixVersionId__c IN ({vers_in})"
    if product_code:
        where += f" AND Source_Product_Code__c = '{soql_escape(product_code)}'"

    soql = (
        "SELECT Id, Name, vlocity_cmt__CalculationMatrixVersionId__c, "
        "vlocity_cmt__CalculationMatrixVersionId__r.vlocity_cmt__CalculationMatrixId__c, "
        "Source_Product_Code__c, vlocity_cmt__InputData__c, vlocity_cmt__OutputData__c "
        "FROM vlocity_cmt__CalculationMatrixRow__c "
        f"WHERE {where}"
    )
    rows = query_records(sf, soql)

    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        mid = r.get('vlocity_cmt__CalculationMatrixVersionId__r').get('vlocity_cmt__CalculationMatrixId__c')
        grouped.setdefault(mid, []).append(r)
    # Sort by priority/date if available
    for k in grouped:
        grouped[k].sort(key=lambda x: (x.get('vlocity_cmt__Priority__c') or 0, x.get('vlocity_cmt__StartDate__c') or ''))
    return grouped


def product_matrices(sf, product_id: str) -> Dict[str, Any]:
    """Try to find related Calculation Matrices for a given product.
    Strategy:
    1) Primary: discover matrices by looking up CalculationMatrixRow rows filtered by Source_Product_Code__c = Product2.ProductCode and collect parent Matrix IDs.
    2) Fallback: search matrices whose Name contains the Product2.Name.
    This avoids org-specific custom relationships and reduces false negatives.
    """
    # Fetch product info
    p = query_records(sf, f"SELECT Id, Name, ProductCode FROM Product2 WHERE Id = '{soql_escape(product_id)}'")
    if not p:
        return {}
    pname = p[0].get('Name') or ''
    pcode = p[0].get('ProductCode') or ''

    matrices_map: Dict[str, Any] = {}

    # 1) Discover by rows referencing Source_Product_Code__c (most reliable per org description)
    if pcode:
        try:
            row_soql = (
                "SELECT Id, vlocity_cmt__CalculationMatrixVersionId__c, vlocity_cmt__CalculationMatrixVersionId__r.vlocity_cmt__CalculationMatrixId__c "
                "FROM vlocity_cmt__CalculationMatrixRow__c "
                f"WHERE Source_Product_Code__c = '{soql_escape(pcode)}'"
            )
            rows = query_records(sf, row_soql)
            mid_set = {r.get('vlocity_cmt__CalculationMatrixVersionId__r').get('vlocity_cmt__CalculationMatrixId__c') for r in rows if r.get('vlocity_cmt__CalculationMatrixVersionId__r') and r.get('vlocity_cmt__CalculationMatrixVersionId__r').get('vlocity_cmt__CalculationMatrixId__c')}
            if mid_set:
                # Fetch matrices for these IDs
                ids_in = ", ".join([f"'{soql_escape(i)}'" for i in mid_set])
                mat_soql = (
                    "SELECT Id, Name FROM vlocity_cmt__CalculationMatrix__c "
                    f"WHERE Id IN ({ids_in})"
                )
                mats = query_records(sf, mat_soql)
                for m in mats:
                    matrices_map[m['Id']] = m
        except Exception:
            # ignore and fallback
            pass

    # 2) Fallback by name LIKE if nothing found
    if not matrices_map and pname:
        like = soql_escape(pname[:100])
        soql = (
            "SELECT Id, Name FROM vlocity_cmt__CalculationMatrix__c "
            f"WHERE Name LIKE '%{like}%'"
        )
        mats = query_records(sf, soql)
        for m in mats:
            matrices_map[m['Id']] = m

    return matrices_map


# ---------- Markdown rendering ----------

def md_table(headers: List[str], rows: List[List[str]]) -> List[str]:
    if not rows:
        return ["(no data)"]
    line1 = "| " + " | ".join(headers) + " |"
    line2 = "| " + " | ".join(["---"] * len(headers)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in rows]
    return [line1, line2] + body


def render_product_card(
    product: Dict[str, Any],
    field_desc: Dict[str, Dict[str, Any]],
    required_fields: List[str],
    attributes: List[Dict[str, Any]],
    pricing_sections: List[Tuple[str, List[Dict[str, Any]]]],
) -> str:
    lines: List[str] = []
    name = product.get('Name') or '(Unnamed Product)'
    desc = product.get('Description') or ''
    lines.append(f"# {name}")
    lines.append("")
    if desc:
        lines.append(desc)
        lines.append("")

    # Required fields section
    lines.append("## Required fields")
    req_meta_rows: List[List[str]] = []
    for api in sorted(set(required_fields)):
        fd = field_desc.get(api, {})
        label = fd.get('label') or ''
        pick_values: List[str] = []
        if fd.get('type') == 'picklist' and isinstance(fd.get('picklistValues'), list):
            pick_values = [str(v.get('label') or v.get('value')) for v in fd.get('picklistValues')]
        default_val = ''
        if fd.get('defaultValue') not in (None, ''):
            default_val = str(fd.get('defaultValue'))
        elif fd.get('defaultValueFormula'):
            default_val = f"formula: {fd.get('defaultValueFormula')}"
        description = fd.get('inlineHelpText') or ''
        req_meta_rows.append([
            api,
            label,
            ", ".join(pick_values),
            default_val,
            description,
        ])
    lines += md_table(["API name", "Label", "Picklist values", "Default", "Description"], req_meta_rows)
    lines.append("")

    # Attributes section
    lines.append("## Attributes")
    attr_rows: List[List[str]] = []
    for a in attributes:
        attr_rows.append([
            a.get('name') or '',
            a.get('code') or '',
            a.get('type') or '',
            ", ".join(a.get('values') or []),
            'Yes' if a.get('required') else 'No',
            'Yes' if a.get('read_only') else 'No',
            str(a.get('default') or ''),
        ])
    lines += md_table(["Attribute name", "Code", "Type", "Values", "Required", "Read only", "Default"], attr_rows)
    lines.append("")

    # Pricing sections
    lines.append("## Pricing details")
    if not pricing_sections:
        lines.append("(no pricing data detected)")
    else:
        for section_name, rows in pricing_sections:
            lines.append(f"### {section_name}")

            # Build dynamic columns based on InputData Characteristic Name/Value pairs
            attr_order: List[str] = []
            seen_attrs: set = set()
            parsed_rows: List[Dict[str, str]] = []

            for r in rows:
                inp_raw = r.get('vlocity_cmt__InputData__c')
                out_raw = r.get('vlocity_cmt__OutputData__c')
                attrs_map: Dict[str, str] = {}

                # Parse InputData JSON safely
                try:
                    if isinstance(inp_raw, str) and inp_raw.strip():
                        inp = json.loads(inp_raw)
                        if isinstance(inp, str):
                            # handle double-encoded JSON
                            try:
                                inp2 = json.loads(inp)
                                inp = inp2
                            except Exception:
                                pass
                    else:
                        inp = {}
                except Exception:
                    inp = {}
                names = []
                values = []
                if isinstance(inp, dict):
                    n = inp.get('Characteristic Name')
                    v = inp.get('Characteristic Value')
                    if isinstance(n, str):
                        names = [x.strip() for x in n.split(';') if x.strip()]
                    if isinstance(v, str):
                        values = [x.strip() for x in v.split(';') if x.strip()]
                # Align names and values
                for i, aname in enumerate(names):
                    aval = values[i] if i < len(values) else ''
                    attrs_map[aname] = aval
                    if aname not in seen_attrs:
                        seen_attrs.add(aname)
                        attr_order.append(aname)

                # Parse OutputData for MRC/NRC (and potentially other keys)
                mrc = ''
                nrc = ''
                try:
                    if isinstance(out_raw, str) and out_raw.strip():
                        out = json.loads(out_raw)
                        if isinstance(out, str):
                            try:
                                out2 = json.loads(out)
                                out = out2
                            except Exception:
                                pass
                    else:
                        out = {}
                except Exception:
                    out = {}
                if isinstance(out, dict):
                    mrc = str(out.get('MRC') or '')
                    nrc = str(out.get('NRC') or '')

                # Keep also dates if useful
                attrs_map['MRC'] = mrc
                attrs_map['NRC'] = nrc
                parsed_rows.append(attrs_map)

            # Determine headers: dynamic attributes + MRC + NRC, followed by Start/End for context
            headers = attr_order + ['MRC', 'NRC']
            pr_rows: List[List[str]] = []
            for rowmap in parsed_rows:
                pr_rows.append([
                    rowmap.get(h, '') if h not in ('Start', 'End') else rowmap.get('_' + h, '')
                    for h in headers
                ])

            if pr_rows:
                lines += md_table(headers, pr_rows)
            lines.append("")

    # Fulfilment diagrams placeholder
    lines.append("## Fulfilment diagrams")
    lines.append("(add diagrams here)")
    lines.append("")

    return "\n".join(lines) + "\n"


# ---------- Main workflow ----------

def main():
    parser = argparse.ArgumentParser(description='Generate Product Card Markdown files from Salesforce.')
    parser.add_argument('--org', dest='org_alias', required=True, help='Salesforce CLI alias (org name), e.g., org-qa')
    parser.add_argument('--domain', dest='domain', default='test', help='Salesforce domain (login domain), default: test')
    parser.add_argument('--output-dir', dest='output_dir', default='products', help='Directory to store product card MD files, default: products')
    parser.add_argument('--product-names', dest='product_names', nargs='*', default=[], help='Optional list of Product2.Name to include; if empty, all products will be processed')

    args = parser.parse_args()

    access_token, instance_url = connect_to_sf_environment(args.org_alias, args.domain)
    sf = _sf_client(access_token, instance_url)

    # Prepare Product2 describe and QuoteLineItem/OrderItem/Asset describes for field metadata reuse
    product_fields = sf_describe_map(sf, 'Product2')

    # Choose a base object for required fields: we will compute required fields as intersection of non-empty editable
    # across typical transactional objects. Reuse existing approach: describe for each, then query editable fields by product.
    # Since we do not import getEditableFields functions directly to avoid circular dependencies, we implement a light version here.

    # Build filter for products
    where = " WHERE IsActive = true"
    if args.product_names:
        names_in = ", ".join([f"'{soql_escape(n)}'" for n in args.product_names])
        where += f" AND Name IN ({names_in})"

    prod_soql = (
        "SELECT Id, Name, Description, vlocity_cmt__JSONAttribute__c "
        "FROM Product2" + where
    )
    products = query_records(sf, prod_soql)

    # Ensure output directory
    out_dir = args.output_dir or 'products'
    os.makedirs(out_dir, exist_ok=True)

    # For required fields, we will consider editable fields in QuoteLineItem/OrderItem/Asset where data is non-empty for records of that product.
    # For performance, we will fetch a limited sample per object.
    def non_empty_fields_for_product(object_name: str, product_lookup_field: str, product_id: str, limit: int = 2000) -> List[str]:
        fields = prepare_object_fields_describe(access_token, instance_url, object_name, False)
        if not fields:
            return []
        soql = (
            f"SELECT {', '.join(fields)} FROM {object_name} "
            f"WHERE {product_lookup_field} = '{soql_escape(product_id)}' AND IsDeleted = false LIMIT {limit}"
        )
        rows = query_records(sf, soql)
        non_empty: set = set()
        for r in rows:
            for f in fields:
                v = r.get(f)
                if v not in (None, '', 0, False):
                    non_empty.add(f)
        return sorted(non_empty)

    qli_desc = sf_describe_map(sf, 'QuoteLineItem')
    or_desc = sf_describe_map(sf, 'OrderItem')
    asset_desc = sf_describe_map(sf, 'Asset')

    for p in products:
        pid = p['Id']
        pname = p.get('Name') or pid

        # Compute union of non-empty editable fields across QLI, OrderItem, Asset
        qli_fields = non_empty_fields_for_product('QuoteLineItem', 'Product2Id', pid)
        or_fields = non_empty_fields_for_product('OrderItem', 'Product2Id', pid)
        asset_fields = non_empty_fields_for_product('Asset', 'Product2Id', pid)
        required_fields = sorted(set(qli_fields) | set(or_fields) | set(asset_fields))

        # Attributes parsing
        attrs = parse_product_attributes(p.get('vlocity_cmt__JSONAttribute__c'))

        # Pricing retrieval
        matrices = product_matrices(sf, pid)
        latest_versions = latest_active_matrix_versions(sf)
        matrix_ids = list(matrices.keys())
        # Get product code to filter pricing rows correctly
        prod_code = ''
        try:
            prod_info = query_records(sf, f"SELECT Id, ProductCode FROM Product2 WHERE Id = '{soql_escape(pid)}'")
            if prod_info:
                prod_code = prod_info[0].get('ProductCode') or ''
        except Exception:
            prod_code = ''
        rows_by_matrix = pricing_rows_for_matrices(sf, matrix_ids, prod_code if prod_code else None, latest_versions)
        pricing_sections: List[Tuple[str, List[Dict[str, Any]]]] = []
        for mid, mat in matrices.items():
            ver = latest_versions.get(mid)
            section_name = mat.get('Name') or f"Matrix {mid}"
            if ver:
                section_name += f" - Version {ver.get('vlocity_cmt__VersionNumber__c')} (Active)"
            pricing_sections.append((section_name, rows_by_matrix.get(mid, [])))

        # Choose field describe: for mixed fields, we only have per-object describes. For the product card, the spec asks to display the retrieved fields with their parameters (api, label, picklist values, default, description). We'll source field metadata primarily from QuoteLineItem/OrderItem/Asset describes, falling back to Product2 describe if not found.
        combined_desc: Dict[str, Dict[str, Any]] = {}
        for dmap in (qli_desc, or_desc, asset_desc, product_fields):
            for k, v in dmap.items():
                if k not in combined_desc:
                    combined_desc[k] = v

        md = render_product_card(p, combined_desc, required_fields, attrs, pricing_sections)

        # Write to file per product
        safe_name = "".join(c if c.isalnum() or c in ('-', '_') else '_' for c in pname)[:80]
        ts = datetime.datetime.now().strftime('%Y%m%d')
        out_path = os.path.join(out_dir, f"{safe_name}_{ts}.md")
        with open(out_path, 'w', encoding='utf-8') as f:
            f.write(md)
        print(f"Product card written: {out_path}")


if __name__ == '__main__':
    main()
