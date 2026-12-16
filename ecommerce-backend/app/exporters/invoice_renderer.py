"""Renders a plain-text (TXT) invoice document.

Layout follows the conventions of the lakehouse TXT extractor (``extract_txt_document``):
first line = title, an underline, then a ``Key: value`` header block that ends at the first
blank line (keys use only letters, digits, spaces, ``_``, ``/`` and ``-``). The header becomes
``document_attributes`` in Silver; ``Line Items`` / ``Totals`` are underlined section headings.
"""

from datetime import datetime
from decimal import Decimal

from app.exporters.models import InvoiceDocument

WIDTH = 78
STORE_NAME = "ShopSim Demo Store (synthetic data)"
METHOD_LABELS = {
    "upi": "UPI",
    "credit_card": "Credit Card",
    "debit_card": "Debit Card",
    "net_banking": "Net Banking",
    "wallet": "Wallet",
}


def _amt(value: Decimal) -> str:
    return f"{value:,.2f}"


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def render_invoice(doc: InvoiceDocument) -> str:
    thin = "-" * WIDTH
    tax_pct = f"{(doc.tax_rate * 100).normalize():f}%"
    out: list[str] = [
        "TAX INVOICE",
        "===========",
        f"Invoice Number: {doc.invoice_number}",
        f"Invoice Date: {_iso(doc.issued_at)}",
        f"Seller: {STORE_NAME}",
        f"Order ID: {doc.order_id}",
        f"Order Date: {_iso(doc.order_ts)}",
        f"Order Status: {doc.order_status}",
        f"Customer ID: {doc.customer_id}",
        f"Customer Name: {doc.customer_name}",
        f"Customer City: {doc.city}",
        f"Customer Country: {doc.country}",
        f"Currency: {doc.currency}",
        f"Subtotal: {doc.subtotal:.2f}",
        f"Discount: {doc.discount:.2f}",
        f"Tax Rate: {tax_pct}",
        f"Tax: {doc.tax:.2f}",
        f"Total Amount: {doc.total_amount:.2f}",
        f"Payment Method: {doc.payment_method}",
        f"Payment Status: {doc.payment_status}",
        f"Transaction Reference: {doc.transaction_reference}",
        f"Paid At: {_iso(doc.payment_ts)}",
        "",
        "Line Items",
        "----------",
        f"{'#':>2}  {'SKU':<10} {'Item':<30} {'Qty':>4} {'Unit Price':>11} {'Amount':>12}",
        thin,
    ]
    for line in doc.lines:
        out.append(
            f"{line.line_number:>2}  {line.sku:<10} {line.product_name[:30]:<30} {line.quantity:>4} "
            f"{_amt(line.unit_price):>11} {_amt(line.item_total):>12}"
        )
    out += [
        thin,
        "",
        "Totals",
        "------",
        f"{'Subtotal':>50} : {doc.currency} {_amt(doc.subtotal):>14}",
        f"{'Discount':>50} : {doc.currency} {'-' + _amt(doc.discount):>14}",
        f"{'GST @ ' + tax_pct:>50} : {doc.currency} {_amt(doc.tax):>14}",
        f"{'TOTAL':>50} : {doc.currency} {_amt(doc.total_amount):>14}",
        "",
        f"Paid by {METHOD_LABELS.get(doc.payment_method, doc.payment_method)} "
        f"({doc.payment_status.upper()}), transaction {doc.transaction_reference}.",
        "",
        "This is a computer-generated document containing synthetic test data only.",
        "It is not a valid tax invoice.",
        "",
    ]
    return "\n".join(out)
