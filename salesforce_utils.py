"""
Salesforce connection and query utilities.

This module provides common utilities for interacting with Salesforce,
including field descriptions, SOQL escaping, and record querying.
"""

from typing import Any, Dict, List


def get_salesforce_field_descriptions(sf, object_name: str) -> Dict[str, Dict[str, Any]]:
    """Return a map field_api -> field_describe for the given object."""
    try:
        describe_result = getattr(sf, object_name).describe()
        result: Dict[str, Dict[str, Any]] = {}
        for field in describe_result.get('fields', []):
            result[field['name']] = field
        return result
    except AttributeError as e:
        raise ValueError(f"Invalid Salesforce object name '{object_name}': {e}") from e
    except Exception as e:
        raise RuntimeError(f"Failed to describe Salesforce object '{object_name}': {e}") from e


def soql_escape(value: str) -> str:
    """Escape single quotes in SOQL query values."""
    return value.replace("'", "\\'")


def query_records(sf, soql: str) -> List[Dict[str, Any]]:
    """Execute SOQL query and return clean records without Salesforce attributes."""
    result = sf.query_all(soql)
    rows = result.get('records', [])
    for record in rows:
        if isinstance(record, dict) and 'attributes' in record:
            record.pop('attributes', None)
    return rows