"""
Pricing and matrix handling utilities.

This module handles Vlocity calculation matrices and pricing data retrieval,
including version management and product-specific filtering.
"""

from typing import Any, Dict, List, Optional
from salesforce_utils import query_records, soql_escape


def get_latest_active_matrix_versions(sf) -> Dict[str, Dict[str, Any]]:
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
    latest_versions: Dict[str, Dict[str, Any]] = {}
    for version in versions:
        matrix_id = version.get('vlocity_cmt__CalculationMatrixId__c')
        if matrix_id and matrix_id not in latest_versions:
            latest_versions[matrix_id] = version
    return latest_versions


def get_pricing_rows_for_matrices(
    sf, 
    matrix_ids: List[str], 
    product_code: Optional[str] = None, 
    latest_versions: Optional[Dict[str, Dict[str, Any]]] = None
) -> Dict[str, List[Dict[str, Any]]]:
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
        for matrix_id in matrix_ids:
            version = latest_versions.get(matrix_id)
            if version and version.get('Id'):
                version_ids.append(version['Id'])

    # Fallback for matrices without active version: pick most recent version by CreatedDate
    missing_matrix_ids = [
        matrix_id for matrix_id in matrix_ids 
        if not (latest_versions and latest_versions.get(matrix_id))
    ]
    if missing_matrix_ids:
        matrix_ids_in = ", ".join([f"'{soql_escape(matrix_id)}'" for matrix_id in missing_matrix_ids])
        soql_fallback = (
            "SELECT Id, vlocity_cmt__CalculationMatrixId__c "
            "FROM vlocity_cmt__CalculationMatrixVersion__c "
            f"WHERE vlocity_cmt__CalculationMatrixId__c IN ({matrix_ids_in}) "
            "ORDER BY vlocity_cmt__CalculationMatrixId__c, CreatedDate DESC"
        )
        versions = query_records(sf, soql_fallback)
        seen_matrix_ids = set()
        for version in versions:
            matrix_id = version.get('vlocity_cmt__CalculationMatrixId__c')
            if matrix_id and matrix_id not in seen_matrix_ids:
                seen_matrix_ids.add(matrix_id)
                if version.get('Id'):
                    version_ids.append(version['Id'])
                # Stop when we covered all missing matrix ids
                if len(seen_matrix_ids) == len(missing_matrix_ids):
                    break

    if not version_ids:
        return {}

    version_ids_in = ", ".join([f"'{soql_escape(version_id)}'" for version_id in version_ids])
    where_clause = f"vlocity_cmt__CalculationMatrixVersionId__c IN ({version_ids_in})"
    if product_code:
        where_clause += f" AND Source_Product_Code__c = '{soql_escape(product_code)}'"

    soql = (
        "SELECT Id, Name, vlocity_cmt__CalculationMatrixVersionId__c, "
        "vlocity_cmt__CalculationMatrixVersionId__r.vlocity_cmt__CalculationMatrixId__c, "
        "Source_Product_Code__c, vlocity_cmt__InputData__c, vlocity_cmt__OutputData__c "
        "FROM vlocity_cmt__CalculationMatrixRow__c "
        f"WHERE {where_clause}"
    )
    rows = query_records(sf, soql)

    grouped_rows: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        matrix_id = row.get('vlocity_cmt__CalculationMatrixVersionId__r').get('vlocity_cmt__CalculationMatrixId__c')
        grouped_rows.setdefault(matrix_id, []).append(row)
    # Sort by priority/date if available
    for matrix_id in grouped_rows:
        grouped_rows[matrix_id].sort(
            key=lambda x: (x.get('vlocity_cmt__Priority__c') or 0, x.get('vlocity_cmt__StartDate__c') or '')
        )
    return grouped_rows


def find_product_matrices(sf, product_id: str) -> Dict[str, Any]:
    """Try to find related Calculation Matrices for a given product.
    Strategy:
    1) Primary: discover matrices by looking up CalculationMatrixRow rows filtered by Source_Product_Code__c = Product2.ProductCode and collect parent Matrix IDs.
    2) Fallback: search matrices whose Name contains the Product2.Name.
    This avoids org-specific custom relationships and reduces false negatives.
    """
    # Fetch product info
    product_query = f"SELECT Id, Name, ProductCode FROM Product2 WHERE Id = '{soql_escape(product_id)}'"
    products = query_records(sf, product_query)
    if not products:
        return {}
    product_name = products[0].get('Name') or ''
    product_code = products[0].get('ProductCode') or ''

    matrices_map: Dict[str, Any] = {}

    # 1) Discover by rows referencing Source_Product_Code__c (most reliable per org description)
    if product_code:
        try:
            row_soql = (
                "SELECT Id, vlocity_cmt__CalculationMatrixVersionId__c, "
                "vlocity_cmt__CalculationMatrixVersionId__r.vlocity_cmt__CalculationMatrixId__c "
                "FROM vlocity_cmt__CalculationMatrixRow__c "
                f"WHERE Source_Product_Code__c = '{soql_escape(product_code)}'"
            )
            rows = query_records(sf, row_soql)
            matrix_id_set = {
                row.get('vlocity_cmt__CalculationMatrixVersionId__r').get('vlocity_cmt__CalculationMatrixId__c') 
                for row in rows 
                if (row.get('vlocity_cmt__CalculationMatrixVersionId__r') and 
                    row.get('vlocity_cmt__CalculationMatrixVersionId__r').get('vlocity_cmt__CalculationMatrixId__c'))
            }
            if matrix_id_set:
                # Fetch matrices for these IDs
                matrix_ids_in = ", ".join([f"'{soql_escape(matrix_id)}'" for matrix_id in matrix_id_set])
                matrix_soql = (
                    "SELECT Id, Name FROM vlocity_cmt__CalculationMatrix__c "
                    f"WHERE Id IN ({matrix_ids_in})"
                )
                matrices = query_records(sf, matrix_soql)
                for matrix in matrices:
                    matrices_map[matrix['Id']] = matrix
        except Exception:
            # ignore and fallback
            pass

    # 2) Fallback by name LIKE if nothing found
    if not matrices_map and product_name:
        like_pattern = soql_escape(product_name[:100])
        soql = (
            "SELECT Id, Name FROM vlocity_cmt__CalculationMatrix__c "
            f"WHERE Name LIKE '%{like_pattern}%'"
        )
        matrices = query_records(sf, soql)
        for matrix in matrices:
            matrices_map[matrix['Id']] = matrix

    return matrices_map