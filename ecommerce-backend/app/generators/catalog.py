"""Initial synthetic product catalogue (prices in INR)."""

from decimal import Decimal

# Relative popularity used when the simulator picks products for an order.
CATEGORY_POPULARITY: dict[str, float] = {
    "Electronics": 1.0,
    "Fashion": 1.6,
    "Home & Kitchen": 1.3,
    "Books": 1.2,
    "Beauty & Personal Care": 1.4,
    "Sports & Fitness": 0.9,
    "Groceries": 1.8,
    "Toys & Games": 0.8,
}


def _p(sku: str, name: str, category: str, description: str, price: str, stock: int) -> dict:
    return {
        "sku": sku,
        "name": name,
        "category": category,
        "description": description,
        "price": Decimal(price),
        "stock_quantity": stock,
    }


SEED_PRODUCTS: list[dict] = [
    # Electronics
    _p("ELE-0001", "Wireless Bluetooth Earbuds", "Electronics", "True wireless earbuds with 24h battery case.", "2499.00", 400),
    _p("ELE-0002", "65W USB-C Fast Charger", "Electronics", "GaN charger with dual USB-C ports.", "1899.00", 500),
    _p("ELE-0003", "Smartphone 5G 128GB", "Electronics", "6.6-inch display, 50MP camera, 5000mAh battery.", "18999.00", 150),
    _p("ELE-0004", "Smart Fitness Band", "Electronics", "Heart-rate, SpO2 and sleep tracking.", "2999.00", 300),
    _p("ELE-0005", "Laptop 14-inch i5 16GB", "Electronics", "Thin and light laptop with 512GB SSD.", "58999.00", 60),
    _p("ELE-0006", "Portable Power Bank 20000mAh", "Electronics", "Dual output power bank with PD support.", "1599.00", 450),
    # Fashion
    _p("FAS-0001", "Men's Cotton Kurta", "Fashion", "Breathable cotton kurta, regular fit.", "899.00", 600),
    _p("FAS-0002", "Women's Printed Saree", "Fashion", "Georgette saree with blouse piece.", "1499.00", 350),
    _p("FAS-0003", "Running Shoes", "Fashion", "Lightweight mesh running shoes.", "2799.00", 300),
    _p("FAS-0004", "Denim Jeans Slim Fit", "Fashion", "Stretch denim, mid-rise.", "1299.00", 500),
    _p("FAS-0005", "Leather Wallet", "Fashion", "Genuine leather bi-fold wallet.", "649.00", 700),
    # Home & Kitchen
    _p("HOM-0001", "Non-stick Cookware Set (3 pcs)", "Home & Kitchen", "Induction-compatible kadai, tawa and pan.", "1999.00", 250),
    _p("HOM-0002", "Mixer Grinder 750W", "Home & Kitchen", "Three jars with stainless steel blades.", "3499.00", 180),
    _p("HOM-0003", "Cotton Bedsheet Double", "Home & Kitchen", "Double bedsheet with two pillow covers.", "799.00", 600),
    _p("HOM-0004", "Stainless Steel Water Bottle 1L", "Home & Kitchen", "Insulated, keeps drinks cold for 24h.", "549.00", 900),
    # Books
    _p("BOK-0001", "Data Engineering Fundamentals", "Books", "Paperback guide to modern data platforms.", "699.00", 400),
    _p("BOK-0002", "Indian History Compendium", "Books", "Illustrated history from ancient to modern India.", "499.00", 350),
    _p("BOK-0003", "Children's Story Collection", "Books", "Bedtime stories for ages 4-8.", "299.00", 500),
    _p("BOK-0004", "Personal Finance Made Simple", "Books", "Budgeting, saving and investing basics.", "399.00", 450),
    # Beauty & Personal Care
    _p("BEA-0001", "Herbal Face Wash 150ml", "Beauty & Personal Care", "Neem and turmeric face wash.", "199.00", 1200),
    _p("BEA-0002", "Sunscreen SPF 50 (50g)", "Beauty & Personal Care", "Broad spectrum, matte finish.", "449.00", 800),
    _p("BEA-0003", "Hair Dryer 1200W", "Beauty & Personal Care", "Foldable dryer with two heat settings.", "1199.00", 220),
    _p("BEA-0004", "Ayurvedic Hair Oil 200ml", "Beauty & Personal Care", "Bhringraj and amla hair oil.", "249.00", 1000),
    # Sports & Fitness
    _p("SPO-0001", "Yoga Mat 6mm", "Sports & Fitness", "Anti-slip TPE yoga mat.", "799.00", 400),
    _p("SPO-0002", "Cricket Bat English Willow", "Sports & Fitness", "Grade 3 English willow bat.", "4999.00", 90),
    _p("SPO-0003", "Adjustable Dumbbell Set 20kg", "Sports & Fitness", "Pair of adjustable dumbbells.", "3299.00", 120),
    _p("SPO-0004", "Badminton Racket Pair", "Sports & Fitness", "Aluminium rackets with cover.", "1099.00", 260),
    # Groceries
    _p("GRO-0001", "Basmati Rice 5kg", "Groceries", "Aged long-grain basmati rice.", "649.00", 1500),
    _p("GRO-0002", "Cold Pressed Groundnut Oil 1L", "Groceries", "Wood-pressed groundnut oil.", "299.00", 1500),
    _p("GRO-0003", "Assam Tea 500g", "Groceries", "Strong CTC tea leaves.", "275.00", 1800),
    _p("GRO-0004", "Dry Fruits Mix 500g", "Groceries", "Almonds, cashews and raisins.", "699.00", 900),
    _p("GRO-0005", "Organic Toor Dal 1kg", "Groceries", "Unpolished organic toor dal.", "189.00", 2000),
    # Toys & Games
    _p("TOY-0001", "Building Blocks Set (500 pcs)", "Toys & Games", "Creative construction blocks.", "1299.00", 300),
    _p("TOY-0002", "Remote Control Car", "Toys & Games", "Rechargeable 1:18 scale RC car.", "1799.00", 200),
    _p("TOY-0003", "Classic Board Game Pack", "Toys & Games", "Ludo, snakes & ladders and chess.", "499.00", 450),
]
