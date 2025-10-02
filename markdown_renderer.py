"""
Markdown rendering utilities.

This module handles the generation of markdown content for product cards,
including tables and formatted sections.
"""

import json
import itertools
from typing import Any, Dict, List, Tuple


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

                        missing = [list(combo) for combo in all_combos if combo not in existing]

                        lines.append("")
                        if missing:
                            # Present missing combinations in a cleaner, collapsible section with a bullet list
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