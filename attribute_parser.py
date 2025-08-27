"""
Product attribute parsing utilities.

This module handles parsing of Vlocity product attributes from JSON format
into normalized attribute dictionaries.
"""

import json
from typing import Any, Dict, List, Optional


def parse_product_attributes(json_attribute_data: Optional[str]) -> List[Dict[str, Any]]:
    """Parse vlocity_cmt__JSONAttribute__c from Product2 into a normalized list.

    Expected mapping in output: name, code, type, values, required, read_only, default
    """
    if not json_attribute_data:
        return []

    # vlocity JSON is sometimes double-encoded (JSON string inside a JSON string)
    def try_parse_json(json_string: str):
        try:
            return json.loads(json_string)
        except Exception:
            return None

    data = try_parse_json(json_attribute_data)
    if isinstance(data, str):
        # Attempt to parse again if first load returned a stringified JSON
        parsed_data = try_parse_json(data)
        if parsed_data is not None:
            data = parsed_data
    if data is None:
        return []

    attributes: List[Dict[str, Any]] = []

    # Collect potential attribute nodes from various common structures
    nodes: List[Any] = []
    if isinstance(data, list):
        nodes = data
    elif isinstance(data, dict):
        # Special case: ENNI/OM attribute JSON where top-level keys are category codes
        # and each value is a list of attribute definitions
        try:
            top_level_values = list(data.values())
        except Exception:
            top_level_values = []
        if top_level_values and all(isinstance(value, list) for value in top_level_values):
            for attribute_list in top_level_values:
                nodes.extend(attribute_list)
        # Direct lists under frequent keys
        for key in (
            'attributes', 'Attributes', 'Attribute', 'attribute',
            'attributeList', 'attributeValues', 'attributeDefinitions',
            'attributeCategories', 'attributeGroups', 'groups'
        ):
            value = data.get(key)
            if isinstance(value, list):
                nodes.extend(value)
            elif isinstance(value, dict):
                nodes.append(value)
        # Sometimes nested under 'children' or 'nodes'
        for key in ('children', 'nodes', 'items'):
            value = data.get(key)
            if isinstance(value, list):
                nodes.extend(value)

        # As a fallback, if the dict itself looks like an attribute
        if not nodes:
            nodes = [data]

    # Flatten if we have groups with attributes
    flattened_attributes: List[Dict[str, Any]] = []
    def collect_attribute_if_valid(obj: Any):
        if not isinstance(obj, dict):
            return
        # Node might be a group with its own 'attributes'
        if isinstance(obj.get('attributes'), list):
            for item in obj['attributes']:
                if isinstance(item, dict):
                    flattened_attributes.append(item)
        # Or Vlocity EPC: attributeCode, displayName, valueList
        if any(key in obj for key in ('attributeCode', 'code', 'apiName', 'attributeName')):
            flattened_attributes.append(obj)
        # Or simple attribute with 'name' and maybe 'values'
        elif any(key in obj for key in ('name', 'label', 'displayName')):
            flattened_attributes.append(obj)
        # Or nested children with attributes
        if isinstance(obj.get('children'), list):
            for child in obj['children']:
                collect_attribute_if_valid(child)

    for node in nodes:
        collect_attribute_if_valid(node)

    if not flattened_attributes:
        # If still nothing, maybe the list is already of attributes
        for node in nodes:
            if isinstance(node, dict):
                flattened_attributes.append(node)

    # Deduplicate by code/name
    seen_attribute_keys = set()
    for attribute in flattened_attributes:
        if not isinstance(attribute, dict):
            continue
        # ENNI-style fields
        name = (
            attribute.get('name') or attribute.get('label') or attribute.get('displayName') or 
            attribute.get('attributeName') or attribute.get('attributedisplayname__c') or ''
        )
        code = (
            attribute.get('code') or attribute.get('apiName') or attribute.get('attributeCode') or 
            attribute.get('name') or attribute.get('fieldName') or attribute.get('attributeuniquecode__c') or ''
        )
        # Prefer runtime info UI/data type if present
        runtime_info = attribute.get('attributeRunTimeInfo') or {}
        
        # Extract data type from runtime info or fallback to other fields
        data_type = (
            runtime_info.get('dataType') or 
            attribute.get('dataType') or attribute.get('valuedatatype__c') or ''
        )
        
        # Extract display type from runtime info or fallback to other fields
        display_type = (
            runtime_info.get('uiDisplayType') or 
            attribute.get('type') or attribute.get('attributeType') or 
            attribute.get('uiType') or attribute.get('uidisplaytype__c') or ''
        )
        # Values may be under different keys; in ENNI they are in attributeRunTimeInfo.values as list of {value, displayText}
        values = (
            attribute.get('values') or attribute.get('picklistValues') or attribute.get('valueSet') or 
            attribute.get('valueList') or attribute.get('options') or runtime_info.get('values') or []
        )
        # Defaults may be list of dicts or single value
        default_value = (
            attribute.get('default') or attribute.get('defaultValue') or attribute.get('defaultVal') or 
            attribute.get('defaultDisplayValue') or attribute.get('value__c') or runtime_info.get('default') or ''
        )
        is_required = bool(
            attribute.get('required') or attribute.get('isRequired') or attribute.get('mandatory') or 
            attribute.get('isrequired__c') or False
        )
        is_readonly = bool(
            attribute.get('readOnly') or attribute.get('isReadOnly') or attribute.get('readonly') or 
            attribute.get('isreadonly__c') or False
        )

        # Normalize values into a simple list
        normalized_values: List[str] = []
        if isinstance(values, list):
            for value in values:
                if isinstance(value, dict):
                    label = (
                        value.get('label') or value.get('name') or value.get('value') or value.get('displayText')
                    )
                    if label is not None:
                        normalized_values.append(str(label))
                else:
                    normalized_values.append(str(value))
        elif isinstance(values, dict):
            normalized_values = [f"{key}:{value}" for key, value in values.items()]
        elif values not in (None, ""):
            normalized_values = [str(values)]

        # Normalize default (can be list of dicts with value/displayText)
        if isinstance(default_value, list):
            default_labels: List[str] = []
            for default_item in default_value:
                if isinstance(default_item, dict):
                    default_label = (
                        default_item.get('label') or default_item.get('displayText') or default_item.get('value')
                    )
                    if default_label is not None:
                        default_labels.append(str(default_label))
                else:
                    default_labels.append(str(default_item))
            default_value = ", ".join(default_labels)
        elif isinstance(default_value, dict):
            default_value = (
                default_value.get('label') or default_value.get('displayText') or 
                default_value.get('value') or str(default_value)
            )

        attribute_key = (code or name).lower()
        if attribute_key and attribute_key in seen_attribute_keys:
            continue
        seen_attribute_keys.add(attribute_key)

        attributes.append({
            'name': name,
            'code': code,
            'data_type': data_type,
            'display_type': display_type,
            'values': normalized_values,
            'required': is_required,
            'read_only': is_readonly,
            'default': str(default_value) if default_value is not None else '',
        })

    return attributes