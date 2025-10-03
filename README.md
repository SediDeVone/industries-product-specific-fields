# Product-Specific Fields Analyzer for Salesforce

A Python tool that analyzes Salesforce objects to identify which fields are being used for different products. This tool helps in understanding product-specific field usage patterns in Salesforce objects like QuoteLineItem, OrderItem, and Asset.

## Project Overview

This tool connects to a Salesforce organization and:
- Retrieves records for specified objects (QuoteLineItem, OrderItem, Asset)
- Analyzes which fields are populated for each product
- Outputs a list of fields used per product
- Can also analyze fields by product and action (optional functionality)

This information is valuable for:
- Understanding which fields are relevant for specific products
- Identifying field usage patterns
- Supporting data migration or integration projects
- Optimizing page layouts or validation rules

## Setup

### Prerequisites

1. Python 3.x
2. Salesforce org with API access and Salesforce CLI (sf) installed and authenticated

### Installation

1. Clone this repository:
   ```
   git clone <repository-url>
   ```

2. Navigate to the repository folder:
   ```
   cd product-specific-fields
   ```

3. Install required Python dependencies:
   ```
   pip install -r requirements.txt
   ```
   Notes:
   - The requirements file now pins compatible ranges to improve reproducibility.
   - Package names use PyPI canonical names (e.g., simple-salesforce, salesforce-bulk).

4. Authenticate to your Salesforce org using Salesforce CLI and set an alias (example alias: org-qa):
  - Interactive/Web login (recommended):
    ```
    sf org login web --alias org-qa
    ```
  - Or JWT-based login (for CI/automation). Ensure you have server.key and set environment variables.
    Important: For JWT fallback, the script looks for environment variables using the alias as-is first, then a capitalized fallback. For alias `org-qa`, acceptable variables are:
    - org-qa_CLIENT_ID or Org-qa_CLIENT_ID: Connected App client id
    - org-qa_USERNAME or Org-qa_USERNAME: Username of the target org
    Then run:
    ```
    sf org login jwt --client-id "$org-qa_CLIENT_ID" --jwt-key-file server.key --username "$org-qa_USERNAME" --alias org-qa
    ```

Note: You can specify the Salesforce org alias and domain at runtime using command-line parameters. The --org parameter is required; --domain defaults to 'test' if not provided. The alias is case-insensitive for CLI lookup but the JWT env vars are case-sensitive as described above.

## Usage

Run the main script to analyze fields per product:

```
python getEditableFields.py --org <your-org-alias> --domain <login-domain> [--mode product|action] [--out path/to/output.md]
```

Examples:
- Using a sandbox alias and default domain:
```
python getEditableFields.py --org org-qa
```
- Using a production alias and login domain and custom output path:
```
python getEditableFields.py --org org-prod --domain login --mode action --out reports/fields.md
```

This will:
1. Connect to your Salesforce organization via the Salesforce CLI token
2. Retrieve records for QuoteLineItem, OrderItem, and Asset
3. Analyze which fields are populated for each product
4. Output the results to a Markdown (.md) file

You can modify the script to:
- Analyze different objects (change object names and product id field in get_editable_field_per_product calls)
- Change the query conditions (default_retrieve_query)
- Enable the product-and-action analysis (uncomment the "PER PRODUCT AND ACTION" section at the bottom)

## Configuration

No JSON configuration file is required. Authentication is handled via Salesforce CLI. For JWT re-auth fallback, the script looks for the following environment variables based on your alias (example alias 'org-qa'):
- org-qa_CLIENT_ID
- org-qa_USERNAME

Additionally, ensure a private key file named server.key is present if you use JWT login.

## Security Note

- Do not commit any credentials or private keys to version control.
- Prefer using Salesforce CLI auth mechanisms; for JWT, store client id and username in environment variables and server.key securely.

## Dependencies

Python packages (installed via requirements.txt):
- requests: For making HTTP requests to the Salesforce REST API
- unicodecsv: For handling CSV data with Unicode support (required by some environments)
- salesforce_bulk: For interacting with the Salesforce Bulk API
- simple_salesforce: Imported by the connector module (ensure it's available even if not directly used at runtime)

Other tools:
- Salesforce CLI (sf): Used to obtain access tokens and instance URL

## Product Card Generator

A separate tool is provided to generate Product Card Markdown files per Product2.

Command:
```
python generate_product_cards.py --org <your-org-alias> [--domain login|test] [--output-dir products] [--product-names "Prod A" "Prod B"]
```

Parameters:
- --org: Salesforce CLI alias (required)
- --domain: Login domain; defaults to "test" (sandbox). Use "login" for production.
- --output-dir: Output directory for generated MD files; defaults to "products".
- --product-names: Optional list of product names. If omitted, all active products are processed.

What it does:
- Queries Product2 (Id, Name, Description, vlocity_cmt__JSONAttribute__c)
- Parses vlocity_cmt__JSONAttribute__c (JSON string) into a table of attributes
- Reuses object describes to render for required fields: API name, label, picklist values, default, description
- Computes required fields by checking which editable fields have non-empty data for that product in QuoteLineItem, OrderItem, and Asset
- Retrieves pricing details from vlocity_cmt__CalculationMatrixRow__c for latest active matrix versions (grouped by matrix)
- Writes one Markdown file per product into the chosen output directory

Output structure per product:
1. Header with product name
2. Product description
3. Required fields table (API, Label, Picklist values, Default, Description)
4. Attributes table (Attribute name, Code, Type, Values, Required, Read only, Default)
5. Pricing details (one or more sections per matrix)
6. Placeholder section for Fulfilment diagrams

Notes:
- If --product-names is omitted, the tool processes all active products (IsActive = true).
- Pricing matrix associations can vary by org; the tool uses a heuristic to find matrices with names containing the product name and then picks the latest active versions to display rows.
- Fulfilment diagrams rely on a custom field Request_Type__c on the Quote object, which stores which action is being performed. If you want to use this feature, ensure this field exists and is populated in your org; otherwise, adjust the logic to use the standard action/subaction fields from QuoteLineItem.
