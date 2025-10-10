"""
Markdown rendering utilities.

This module handles the generation of markdown content for product cards,
including tables and formatted sections.
"""

import json
import itertools
from typing import Any, Dict, List, Tuple


def _is_term_attribute(attr_name: str) -> bool:
    """Return True if the attribute name represents a contract term in months."""
    if not isinstance(attr_name, str):
        return False
    name = attr_name.strip().lower()
    if not name:
        return False
    # Common patterns/names for term attributes
    return (
        name == "contract term" or
        " term" in name or  # contains the word term
        name.endswith("term") or
        name in {"contractduration", "contract_length", "term", "duration"}
    )


def _normalize_term_value(value: str) -> str:
    """Normalize term values like '120Months' or '120 Months' to '120'.
    Keeps non-numeric values unchanged. Safe for None/empty.
    """
    if value is None:
        return ""
    s = str(value).strip()
    if not s:
        return ""
    lower = s.lower().replace(" ", "")
    if lower.endswith("months"):
        # strip the suffix
        core = lower[:-6]
    else:
        core = lower
    # If what's left is digits, return as-is (without spaces); otherwise return original trimmed
    return core if core.isdigit() else s


def create_markdown_table(headers: List[str], rows: List[List[str]]) -> List[str]:
    """Create a markdown table from headers and rows."""
    if not rows:
        return ["(no data)"]
    header_line = "| " + " | ".join(headers) + " |"
    separator_line = "| " + " | ".join(["---"] * len(headers)) + " |"
    body_lines = ["| " + " | ".join(row) + " |" for row in rows]
    return [header_line, separator_line] + body_lines


def render_product_card(
    product: Dict[str, Any],
    field_descriptions: Dict[str, Dict[str, Any]],
    required_fields: List[str],
    attributes: List[Dict[str, Any]],
    pricing_sections: List[Tuple[str, List[Dict[str, Any]]]],
    fulfilment_sections: List[Tuple[str, str, bool]] = None,
) -> str:
    """Render a complete product card in markdown format."""
    lines: List[str] = []
    product_name = product.get('Name') or '(Unnamed Product)'
    product_description = product.get('Description') or ''
    lines.append(f"# {product_name}")
    lines.append("")
    if product_description:
        lines.append(product_description)
        lines.append("")

    # Required fields section
    lines.append("## Required fields")
    required_field_rows: List[List[str]] = []
    for api_name in sorted(set(required_fields)):
        field_desc = field_descriptions.get(api_name, {})
        label = field_desc.get('label') or ''
        picklist_values: List[str] = []
        if field_desc.get('type') == 'picklist' and isinstance(field_desc.get('picklistValues'), list):
            picklist_values = [
                str(value.get('label') or value.get('value')) 
                for value in field_desc.get('picklistValues')
            ]
        default_value = ''
        if field_desc.get('defaultValue') not in (None, ''):
            default_value = str(field_desc.get('defaultValue'))
        elif field_desc.get('defaultValueFormula'):
            default_value = f"formula: {field_desc.get('defaultValueFormula')}"
        description = field_desc.get('inlineHelpText') or ''
        required_field_rows.append([
            api_name,
            label,
            ", ".join(picklist_values),
            default_value,
            description,
        ])
    lines += create_markdown_table(
        ["API name", "Label", "Picklist values", "Default", "Description"], 
        required_field_rows
    )
    lines.append("")

    # Attributes section
    lines.append("## Attributes")
    attribute_rows: List[List[str]] = []
    for attribute in attributes:
        attribute_rows.append([
            attribute.get('name') or '',
            attribute.get('code') or '',
            attribute.get('data_type') or '',
            attribute.get('display_type') or '',
            ", ".join(attribute.get('values') or []),
            'Yes' if attribute.get('required') else 'No',
            'Yes' if attribute.get('read_only') else 'No',
            str(attribute.get('default') or ''),
        ])
    lines += create_markdown_table(
        ["Attribute name", "Code", "Data Type", "Display Type", "Values", "Required", "Read only", "Default"], 
        attribute_rows
    )
    lines.append("")

    # Pricing sections
    lines.append("## Pricing details")
    if not pricing_sections:
        lines.append("(no pricing data detected)")
    else:
        first_pricing_section_validated = False
        for section_name, rows in pricing_sections:
            lines.append(f"### {section_name}")

            # Build dynamic columns based on InputData Characteristic Name/Value pairs
            attribute_order: List[str] = []
            seen_attributes: set = set()
            parsed_pricing_rows: List[Dict[str, str]] = []

            for row in rows:
                input_data_raw = row.get('vlocity_cmt__InputData__c')
                output_data_raw = row.get('vlocity_cmt__OutputData__c')
                attributes_map: Dict[str, str] = {}

                # Parse InputData JSON safely
                try:
                    if isinstance(input_data_raw, str) and input_data_raw.strip():
                        input_data = json.loads(input_data_raw)
                        if isinstance(input_data, str):
                            # handle double-encoded JSON
                            try:
                                input_data_decoded = json.loads(input_data)
                                input_data = input_data_decoded
                            except (json.JSONDecodeError, TypeError, ValueError):
                                pass
                    else:
                        input_data = {}
                except (json.JSONDecodeError, TypeError, ValueError):
                    input_data = {}
                # Dynamic processing of all input data fields
                if isinstance(input_data, dict):
                    # Process all fields dynamically without hardcoding field names
                    for field_name, field_value in input_data.items():
                        if field_name == 'Characteristic Name':
                            # Handle semicolon-separated characteristic names
                            names = field_value
                            values = input_data.get('Characteristic Value', '')
                            if isinstance(names, str) and isinstance(values, str):
                                characteristic_names = [name.strip() for name in names.split(';') if name.strip()]
                                characteristic_values = [value.strip() for value in values.split(';') if value.strip()]
                                for i, attribute_name in enumerate(characteristic_names):
                                    attribute_value = characteristic_values[i] if i < len(characteristic_values) else ''
                                    attributes_map[attribute_name] = attribute_value
                                    if attribute_name not in seen_attributes:
                                        seen_attributes.add(attribute_name)
                                        attribute_order.append(attribute_name)
                        elif field_name != 'Characteristic Value':
                            # Handle all other fields dynamically (skip Characteristic Value as it's processed above)
                            attributes_map[field_name] = str(field_value or '')
                            if field_name not in seen_attributes:
                                seen_attributes.add(field_name)
                                attribute_order.append(field_name)

                # Parse OutputData dynamically for all fields
                try:
                    if isinstance(output_data_raw, str) and output_data_raw.strip():
                        output_data = json.loads(output_data_raw)
                        if isinstance(output_data, str):
                            try:
                                output_data_decoded = json.loads(output_data)
                                output_data = output_data_decoded
                            except (json.JSONDecodeError, TypeError, ValueError):
                                pass
                    else:
                        output_data = {}
                except (json.JSONDecodeError, TypeError, ValueError):
                    output_data = {}
                
                # Process all output data fields dynamically
                if isinstance(output_data, dict):
                    for output_field_name, output_field_value in output_data.items():
                        attributes_map[output_field_name] = str(output_field_value or '')
                        if output_field_name not in seen_attributes:
                            seen_attributes.add(output_field_name)
                            attribute_order.append(output_field_name)

                parsed_pricing_rows.append(attributes_map)

            # Use only dynamically discovered headers
            headers = attribute_order
            pricing_table_rows: List[List[str]] = []
            for row_map in parsed_pricing_rows:
                pricing_table_rows.append([
                    row_map.get(header, '')
                    for header in headers
                ])

            if pricing_table_rows:
                lines += create_markdown_table(headers, pricing_table_rows)
                # Validate that all attribute combinations have pricing for the first pricing table only
                if not first_pricing_section_validated:
                    ignore_columns = {'Source Product Code', 'Source Product Name', 'MRC', 'NRC'}
                    attribute_headers = [h for h in headers if h not in ignore_columns]

                    # Collect unique values per attribute column from the table
                    values_per_attr: Dict[str, List[str]] = {}
                    for idx, h in enumerate(headers):
                        if h in attribute_headers:
                            col_values = {row[idx] for row in pricing_table_rows if idx < len(row)}
                            values_per_attr[h] = sorted(v for v in col_values if v != '')

                    # Build set of existing combinations where MRC is present
                    mrc_index = headers.index('MRC') if 'MRC' in headers else -1
                    existing = set()
                    if attribute_headers:
                        attr_indices = [headers.index(h) for h in attribute_headers]
                        for row in pricing_table_rows:
                            has_mrc = (mrc_index != -1 and mrc_index < len(row) and str(row[mrc_index]).strip() != '')
                            if has_mrc:
                                combo = tuple(row[i] if i < len(row) else '' for i in attr_indices)
                                existing.add(combo)

                        # Cartesian product of all attribute values
                        if all(values_per_attr.get(h) for h in attribute_headers):
                            all_combos = list(itertools.product(*[values_per_attr[h] for h in attribute_headers]))
                        else:
                            all_combos = []

                        # Build expected combinations strictly from product attribute definitions
                        # Map attribute names to their allowed values from the product's Attributes section
                        product_attr_values: Dict[str, List[str]] = {}
                        attr_values_index = { (a.get('name') or a.get('code') or '').strip(): a for a in attributes }

                        for h in attribute_headers:
                            # prefer match by attribute name
                            a = attr_values_index.get(h)
                            if a and isinstance(a.get('values'), list) and a.get('values'):
                                # Normalize to strings
                                product_attr_values[h] = [str(v) for v in a.get('values') if str(v) != '']

                        # Use only headers that are present in product attributes and have values
                        headers_in_scope = [h for h in attribute_headers if h in product_attr_values]
                        if headers_in_scope:
                            # Build expected cartesian product from product attribute values (original display values)
                            expected_all_combos = list(itertools.product(*[sorted(product_attr_values[h]) for h in headers_in_scope]))

                            # Indices for headers in scope
                            indices_in_scope = [headers.index(h) for h in headers_in_scope]

                            # Build a normalized set of existing combos from pricing rows (MRC present)
                            existing_norm: set = set()
                            for row in pricing_table_rows:
                                has_mrc = (mrc_index != -1 and mrc_index < len(row) and str(row[mrc_index]).strip() != '')
                                if has_mrc:
                                    norm_tuple = []
                                    for pos, h in enumerate(headers_in_scope):
                                        idx = indices_in_scope[pos]
                                        v = row[idx] if idx < len(row) else ''
                                        if _is_term_attribute(h):
                                            v = _normalize_term_value(v)
                                        norm_tuple.append(v)
                                    existing_norm.add(tuple(norm_tuple))

                            # Build a normalized representation of expected combos for comparison; keep originals for display
                            def _normalize_combo_for_headers(combo: Tuple[str, ...]) -> Tuple[str, ...]:
                                out: List[str] = []
                                for i, h in enumerate(headers_in_scope):
                                    v = combo[i]
                                    if _is_term_attribute(h):
                                        v = _normalize_term_value(v)
                                    out.append(v)
                                return tuple(out)

                            missing_product = [list(combo) for combo in expected_all_combos if _normalize_combo_for_headers(combo) not in existing_norm]

                            # Determine extra values observed in pricebook that are not defined in product attributes
                            # Split into two buckets:
                            #  - extra_known: headers mapped to product attributes (headers_in_scope) with values not in the product's allowed set
                            #  - only_in_pricebook: headers present in pricing but not defined in product attributes at all
                            extra_known: Dict[str, List[str]] = {}
                            for h in headers_in_scope:
                                idx = headers.index(h)
                                # Seen values from pricing (original and normalized for comparison)
                                seen_values = {row[idx] for row in pricing_table_rows if idx < len(row)}
                                if _is_term_attribute(h):
                                    allowed_norm = { _normalize_term_value(v) for v in product_attr_values[h] }
                                    extras_display = sorted(
                                        v for v in seen_values
                                        if v != '' and _normalize_term_value(v) not in allowed_norm
                                    )
                                else:
                                    allowed = set(product_attr_values[h])
                                    extras_display = sorted(v for v in seen_values if v not in allowed and v != '')
                                if extras_display:
                                    extra_known[h] = extras_display

                            # Attributes that appear only in pricebook (no mapping in product attributes)
                            headers_only_in_pricebook = [h for h in attribute_headers if h not in product_attr_values]
                            only_in_pricebook: Dict[str, List[str]] = {}
                            for h in headers_only_in_pricebook:
                                idx = headers.index(h)
                                seen_values = sorted({row[idx] for row in pricing_table_rows if idx < len(row) and str(row[idx]).strip() != ''})
                                if seen_values:
                                    only_in_pricebook[h] = seen_values

                            lines.append("")
                            # Section 1: Missing attribute combinations (based on product attributes only, with term normalization)
                            if missing_product:
                                try:
                                    sorted_missing = sorted(missing_product, key=lambda x: tuple(x))
                                except Exception:
                                    sorted_missing = missing_product
                                lines.append(f"<details><summary>Missing attribute combinations ({len(sorted_missing)})</summary>")
                                lines.append("")
                                for combo in sorted_missing:
                                    parts = [f"{headers_in_scope[i]}: {combo[i]}" for i in range(len(headers_in_scope))]
                                    lines.append("- " + " | ".join(parts))
                                lines.append("")
                                lines.append("</details>")
                            else:
                                lines.append("All attribute combinations (per product attributes) have pricing.")

                            # Section 2a: Too many values in pricebook — known attributes (values present in pricebook but not in product attributes)
                            if extra_known:
                                lines.append("")
                                total_extras_known = sum(len(vs) for vs in extra_known.values())
                                lines.append(f"<details><summary>Too many values in pricebook — known attributes ({total_extras_known})</summary>")
                                lines.append("")
                                for h in headers_in_scope:
                                    extras = extra_known.get(h)
                                    if extras:
                                        lines.append(f"- {h}: " + ", ".join(extras))
                                lines.append("")
                                lines.append("</details>")

                            # Section 2b: Attributes present only in pricebook (not defined in product attributes)
                            if only_in_pricebook:
                                lines.append("")
                                total_attrs_only = len(only_in_pricebook)
                                lines.append(f"<details><summary>Attributes present only in pricebook ({total_attrs_only})</summary>")
                                lines.append("")
                                for h in headers_only_in_pricebook:
                                    values = only_in_pricebook.get(h)
                                    if values:
                                        lines.append(f"- {h}: " + ", ".join(values))
                                lines.append("")
                                lines.append("</details>")
                        else:
                            # If we couldn't map any headers to product attributes, fall back to previous behavior but without mixing mismatches
                            missing = [list(combo) for combo in all_combos if combo not in existing]
                            lines.append("")
                            if missing:
                                try:
                                    sorted_missing = sorted(missing, key=lambda x: tuple(x))
                                except Exception:
                                    sorted_missing = missing
                                lines.append(f"<details><summary>Missing pricing combinations ({len(sorted_missing)})</summary>")
                                lines.append("")
                                for combo in sorted_missing:
                                    parts = [f"{attribute_headers[i]}: {combo[i]}" for i in range(len(attribute_headers))]
                                    lines.append("- " + " | ".join(parts))
                                lines.append("")
                                lines.append("</details>")
                            else:
                                lines.append("All attribute combinations have pricing.")

                    # Mark that we validated only the first pricing table
                    first_pricing_section_validated = True
            lines.append("")

    # Fulfilment diagrams
    lines.append("## Fulfilment diagrams")
    if fulfilment_sections is None:
        fulfilment_sections = []
    unsupported = [name for (name, mermaid, supported) in fulfilment_sections if not supported]
    if unsupported:
        lines.append("Unsupported request types: " + ", ".join(unsupported))
    else:
        lines.append("Unsupported request types: (none)")
    lines.append("")
    for (req_type, mermaid, supported) in fulfilment_sections:
        header = req_type if req_type else "(Unknown Request Type)"
        lines.append(f"### {header}")
        if supported and mermaid.strip():
            lines.append("```mermaid")
            lines.append(mermaid.strip())
            lines.append("```")
        else:
            lines.append("(not supported)")
        lines.append("")

    return "\n".join(lines) + "\n"