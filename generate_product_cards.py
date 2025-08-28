"""
Product Card Generator - Main Script

This script generates Product Card Markdown files from Salesforce data.
It orchestrates the workflow by using specialized modules for different concerns.
"""

import argparse
import os
import datetime
from typing import Any, Dict, List, Tuple

from salesforceConnector import connect_to_sf_environment
from api_sf_rest_calls import _sf_client, prepare_object_fields_describe
from salesforce_utils import get_salesforce_field_descriptions, query_records, soql_escape
from attribute_parser import parse_product_attributes
from pricing_manager import get_latest_active_matrix_versions, get_pricing_rows_for_matrices, find_product_matrices
from markdown_renderer import render_product_card


def get_non_empty_fields_for_product(
    access_token: str,
    instance_url: str,
    sf,
    object_name: str, 
    product_lookup_field: str, 
    product_id: str, 
    limit: int = 2000
) -> List[str]:
    """Get list of non-empty editable fields for a specific product in the given object."""
    fields = prepare_object_fields_describe(access_token, instance_url, object_name, False)
    if not fields:
        return []
    soql = (
        f"SELECT {', '.join(fields)} FROM {object_name} "
        f"WHERE {product_lookup_field} = '{soql_escape(product_id)}' AND IsDeleted = false LIMIT {limit}"
    )
    rows = query_records(sf, soql)
    non_empty_fields: set = set()
    for record in rows:
        for field in fields:
            value = record.get(field)
            if value not in (None, '', 0, False):
                non_empty_fields.add(field)
    return sorted(non_empty_fields)


def main():
    """Main workflow for generating product cards."""
    parser = argparse.ArgumentParser(description='Generate Product Card Markdown files from Salesforce.')
    parser.add_argument('--org', dest='org_alias', required=True, help='Salesforce CLI alias (org name), e.g., org-qa')
    parser.add_argument('--domain', dest='domain', default='test', help='Salesforce domain (login domain), default: test')
    parser.add_argument('--output-dir', dest='output_dir', default='products', help='Directory to store product card MD files, default: products')
    parser.add_argument('--product-names', dest='product_names', nargs='*', default=[], help='Optional list of Product2.Name to include; if empty, all products will be processed')

    args = parser.parse_args()

    access_token, instance_url = connect_to_sf_environment(args.org_alias, args.domain)
    sf = _sf_client(access_token, instance_url)

    # Prepare Product2 describe and QuoteLineItem/OrderItem/Asset describes for field metadata reuse
    product_field_descriptions = get_salesforce_field_descriptions(sf, 'Product2')

    # Build filter for products
    where_clause = " WHERE IsActive = true AND vlocity_cmt__SpecificationType__c = 'Offer'"
    if args.product_names:
        product_names_in = ", ".join([f"'{soql_escape(name)}'" for name in args.product_names])
        where_clause += f" AND Name IN ({product_names_in})"

    product_soql = (
        "SELECT Id, Name, Description, vlocity_cmt__JSONAttribute__c "
        "FROM Product2" + where_clause
    )
    products = query_records(sf, product_soql)

    # Ensure output directory
    output_directory = args.output_dir or 'products'
    os.makedirs(output_directory, exist_ok=True)

    quote_line_item_descriptions = get_salesforce_field_descriptions(sf, 'QuoteLineItem')
    order_item_descriptions = get_salesforce_field_descriptions(sf, 'OrderItem')
    asset_descriptions = get_salesforce_field_descriptions(sf, 'Asset')

    for product in products:
        product_id = product['Id']
        product_name = product.get('Name') or product_id

        # Compute union of non-empty editable fields across QLI, OrderItem, Asset
        qli_fields = get_non_empty_fields_for_product(
            access_token, instance_url, sf, 'QuoteLineItem', 'Product2Id', product_id
        )
        order_fields = get_non_empty_fields_for_product(
            access_token, instance_url, sf, 'OrderItem', 'Product2Id', product_id
        )
        asset_fields = get_non_empty_fields_for_product(
            access_token, instance_url, sf, 'Asset', 'Product2Id', product_id
        )
        required_fields = sorted(set(qli_fields) | set(order_fields) | set(asset_fields))

        # Attributes parsing
        attributes = parse_product_attributes(product.get('vlocity_cmt__JSONAttribute__c'))

        # Pricing retrieval
        matrices = find_product_matrices(sf, product_id)
        latest_versions = get_latest_active_matrix_versions(sf)
        matrix_ids = list(matrices.keys())
        # Get product code to filter pricing rows correctly
        product_code = ''
        try:
            product_info = query_records(sf, f"SELECT Id, ProductCode FROM Product2 WHERE Id = '{soql_escape(product_id)}'")
            if product_info:
                product_code = product_info[0].get('ProductCode') or ''
        except Exception:
            product_code = ''
        rows_by_matrix = get_pricing_rows_for_matrices(
            sf, matrix_ids, product_code if product_code else None, latest_versions
        )
        pricing_sections: List[Tuple[str, List[Dict[str, Any]]]] = []
        for matrix_id, matrix in matrices.items():
            version = latest_versions.get(matrix_id)
            section_name = matrix.get('Name') or f"Matrix {matrix_id}"
            if version:
                section_name += f" - Version {version.get('vlocity_cmt__VersionNumber__c')} (Active)"
            pricing_sections.append((section_name, rows_by_matrix.get(matrix_id, [])))

        # Choose field describe: for mixed fields, we only have per-object describes. For the product card, the spec asks to display the retrieved fields with their parameters (api, label, picklist values, default, description). We'll source field metadata primarily from QuoteLineItem/OrderItem/Asset describes, falling back to Product2 describe if not found.
        combined_field_descriptions: Dict[str, Dict[str, Any]] = {}
        for description_map in (quote_line_item_descriptions, order_item_descriptions, asset_descriptions, product_field_descriptions):
            for key, value in description_map.items():
                if key not in combined_field_descriptions:
                    combined_field_descriptions[key] = value

        markdown_content = render_product_card(
            product, combined_field_descriptions, required_fields, attributes, pricing_sections
        )

        # Write to file per product
        safe_product_name = "".join(
            char if char.isalnum() or char in ('-', '_') else '_' 
            for char in product_name
        )[:80]
        timestamp = datetime.datetime.now().strftime('%Y%m%d')
        output_path = os.path.join(output_directory, f"{safe_product_name}_{timestamp}.md")
        with open(output_path, 'w', encoding='utf-8') as file:
            file.write(markdown_content)
        print(f"Product card written: {output_path}")


if __name__ == '__main__':
    main()