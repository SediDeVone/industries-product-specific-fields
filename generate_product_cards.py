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

# ----- Fulfilment diagrams helpers -----
class ProcessMap:
    def __init__(self):
        self.swimlanes: Dict[str, List[str]] = {}
        self.connections: List[Tuple[str, str]] = []

    def add_connection(self, source: str, target: str):
        self.connections.append((source, target))

    def add_swimlane_node(self, swimlane_name: str, node_name: str):
        nodes = self.swimlanes.setdefault(swimlane_name, [])
        if node_name not in nodes:
            nodes.append(node_name)

    def is_empty(self) -> bool:
        return not self.swimlanes and not self.connections

    def to_mermaid(self) -> str:
        # Build a mermaid flowchart with subgraphs per swimlane
        # Sanitize node ids
        def node_id(name: str) -> str:
            safe = ''.join(ch if ch.isalnum() else '_' for ch in name)
            # avoid empty id
            return f"n_{safe[:60]}" if safe else "n_"
        lines: List[str] = ["flowchart LR"]
        # Define subgraphs
        for lane, nodes in self.swimlanes.items():
            lines.append(f"  subgraph {lane}")
            for n in nodes:
                nid = node_id(n)
                # Use square boxes
                lines.append(f"    {nid}[\"{n}\"]")
            lines.append("  end")
        # Define edges
        for src, dst in self.connections:
            lines.append(f"  {node_id(src)} --> {node_id(dst)}")
        return "\n".join(lines)

def get_quote_request_types(sf) -> List[str]:
    """Retrieve active picklist values for Quote.Request_Type__c via describe."""
    try:
        describe = getattr(sf, 'Quote').describe()
        for field in describe.get('fields', []):
            if field.get('name') == 'Request_Type__c':
                values = field.get('picklistValues') or []
                result = []
                for v in values:
                    if v.get('active', True):
                        # prefer label, fallback to value
                        result.append(v.get('label') or v.get('value'))
                # Deduplicate while preserving order
                seen = set()
                ordered = []
                for x in result:
                    if x not in seen and x is not None:
                        seen.add(x)
                        ordered.append(str(x))
                return ordered
    except Exception:
        pass
    return []

def build_request_type_filter(request_type: str) -> str:
    if request_type == 'New Quote':
        return "WHERE vlocity_cmt__Action__c = 'Add' AND vlocity_cmt__SubAction__c = '' "
    elif request_type == 'Termination':
        return "WHERE vlocity_cmt__Action__c = 'Disconnect' AND vlocity_cmt__SubAction__c = '' "
    elif request_type == 'Cession':
        return "WHERE ((vlocity_cmt__Action__c = 'Add' AND vlocity_cmt__SubAction__c = 'Cession') OR (vlocity_cmt__Action__c = 'Disconnect' AND vlocity_cmt__SubAction__c = 'Cession')) "
    else:
        # Modification-type by subaction name
        return (
            "WHERE ((vlocity_cmt__Action__c INCLUDES ('Modify') AND vlocity_cmt__SubAction__c INCLUDES ('"
            + request_type + "')) OR (vlocity_cmt__Action__c INCLUDES ('NoChange') AND vlocity_cmt__SubAction__c INCLUDES ('"
            + request_type + "'))) "
        )

def build_fulfilment_map_for_product(sf, product_id: str, product_name: str, request_type: str) -> ProcessMap:
    pm = ProcessMap()
    # Get fulfilment class id from product
    root = query_records(sf, f"SELECT Id, vlocity_cmt__ParentClassId__c FROM Product2 WHERE Id = '{soql_escape(product_id)}'")
    if not root:
        return pm
    fulfilment_class_id = root[0].get('vlocity_cmt__ParentClassId__c')
    if not fulfilment_class_id:
        return pm
    # Gather technical product ids
    fulfilment = query_records(sf, (
        "SELECT Id, Name, (SELECT Id, vlocity_cmt__DestinationProductId__c FROM vlocity_cmt__DestinationDecompositionRelationships__r) "
        f"FROM Product2 WHERE Id = '{soql_escape(fulfilment_class_id)}'"
    ))
    if not fulfilment:
        return pm
    tech_ids = set([fulfilment[0]['Id']])
    rel = fulfilment[0].get('vlocity_cmt__DestinationDecompositionRelationships__r') or {}
    for r in (rel.get('records') or []):
        val = r.get('vlocity_cmt__DestinationProductId__c')
        if val:
            tech_ids.add(val)
    if not tech_ids:
        return pm
    tech_in = ", ".join([f"'{soql_escape(t)}'" for t in tech_ids])
    # Find orchestration scenarios by request type
    where = build_request_type_filter(request_type)
    scenarios = query_records(sf, (
        "SELECT Id, Name, vlocity_cmt__OrchestrationPlanDefinitionId__c "
        "FROM vlocity_cmt__OrchestrationScenario__c "
        + where +
        f"AND vlocity_cmt__Product2Id__c IN ({tech_in})"
    ))
    plan_ids = {s.get('vlocity_cmt__OrchestrationPlanDefinitionId__c') for s in scenarios if s.get('vlocity_cmt__OrchestrationPlanDefinitionId__c')}
    if not plan_ids:
        return pm
    plans_in = ", ".join([f"'{soql_escape(p)}'" for p in plan_ids])
    # Item definitions to ensure nodes exist
    item_defs = query_records(sf, (
        "SELECT Id, Name, vlocity_cmt__GlobalKey__c, vlocity_cmt__OrchestrationPlanDefinitionId__r.Name "
        "FROM vlocity_cmt__OrchestrationItemDefinition__c "
        f"WHERE vlocity_cmt__OrchestrationPlanDefinitionId__c IN ({plans_in})"
    ))
    for item in item_defs:
        plan_name = (item.get('vlocity_cmt__OrchestrationPlanDefinitionId__r') or {}).get('Name') or ''
        item_name = (item.get('Name') + ':' + item.get('vlocity_cmt__GlobalKey__c')) or ''
        if plan_name and item_name:
            pm.add_swimlane_node(plan_name, item_name)
    # Dependencies to create edges and ensure nodes in respective lanes
    deps = query_records(sf, (
        "SELECT Id, "
        "vlocity_cmt__OrchestrationItemDefinitionId__r.Name, vlocity_cmt__OrchestrationItemDefinitionId__r.vlocity_cmt__GlobalKey__c, "
        "vlocity_cmt__DependencyItemDefinitionId__r.Name, vlocity_cmt__DependencyItemDefinitionId__r.vlocity_cmt__GlobalKey__c, "
        "vlocity_cmt__OrchestrationItemDefinitionId__r.vlocity_cmt__OrchestrationPlanDefinitionId__r.Name, "
        "vlocity_cmt__DependencyItemDefinitionId__r.vlocity_cmt__OrchestrationPlanDefinitionId__r.Name "
        "FROM vlocity_cmt__OrchestrationDependencyDefinition__c "
        f"WHERE (vlocity_cmt__OrchestrationItemDefinitionId__r.vlocity_cmt__OrchestrationPlanDefinitionId__c IN ({plans_in}) "
        f"AND vlocity_cmt__DependencyItemDefinitionId__r.vlocity_cmt__OrchestrationPlanDefinitionId__c IN ({plans_in}))"
    ))
    for d in deps:
        o_name = d['vlocity_cmt__OrchestrationItemDefinitionId__r']['Name'] + ':' + d['vlocity_cmt__OrchestrationItemDefinitionId__r']['vlocity_cmt__GlobalKey__c']
        o_plan = ((d.get('vlocity_cmt__OrchestrationItemDefinitionId__r') or {}).get('vlocity_cmt__OrchestrationPlanDefinitionId__r') or {}).get('Name') or ''
        dep_name = d['vlocity_cmt__DependencyItemDefinitionId__r']['Name'] + ':' + d['vlocity_cmt__DependencyItemDefinitionId__r']['vlocity_cmt__GlobalKey__c']
        dep_plan = ((d.get('vlocity_cmt__DependencyItemDefinitionId__r') or {}).get('vlocity_cmt__OrchestrationPlanDefinitionId__r') or {}).get('Name') or ''
        if dep_name and o_name:
            pm.add_connection(dep_name, o_name)
        if o_plan and o_name:
            pm.add_swimlane_node(o_plan, o_name)
        if dep_plan and dep_name:
            pm.add_swimlane_node(dep_plan, dep_name)
    return pm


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

        # Build fulfilment diagrams per request type
        request_types = get_quote_request_types(sf)
        fulfilment_sections: List[Tuple[str, str, bool]] = []
        for rt in request_types:
            try:
                pm = build_fulfilment_map_for_product(sf, product_id, product_name, rt)
                supported = not pm.is_empty()
                mermaid = pm.to_mermaid() if supported else ''
                fulfilment_sections.append((rt, mermaid, supported))
            except Exception:
                # On failure, mark as unsupported
                fulfilment_sections.append((rt, '', False))

        markdown_content = render_product_card(
            product, combined_field_descriptions, required_fields, attributes, pricing_sections, fulfilment_sections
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