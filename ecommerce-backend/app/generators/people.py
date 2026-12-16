"""Reference data for synthetic Indian customers. All generated people are fictional."""

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Vihaan", "Arjun", "Sai", "Reyansh", "Ayaan", "Krishna", "Ishaan",
    "Rohan", "Kabir", "Dev", "Rahul", "Karan", "Nikhil", "Siddharth", "Varun", "Aman", "Pranav",
    "Aadhya", "Ananya", "Diya", "Saanvi", "Myra", "Ira", "Kavya", "Priya", "Sneha", "Pooja",
    "Riya", "Meera", "Neha", "Isha", "Tanvi", "Shreya", "Lakshmi", "Divya", "Nandini", "Fatima",
]

LAST_NAMES = [
    "Sharma", "Verma", "Gupta", "Iyer", "Nair", "Reddy", "Patel", "Shah", "Mehta", "Singh",
    "Kumar", "Das", "Banerjee", "Chatterjee", "Mukherjee", "Rao", "Pillai", "Menon", "Joshi", "Kulkarni",
    "Deshpande", "Bhat", "Agarwal", "Khan", "Fernandes", "Naidu", "Choudhary", "Malhotra", "Kapoor", "Ghosh",
]

# (city, relative weight) - larger metros place more orders.
CITIES: list[tuple[str, float]] = [
    ("Mumbai", 14), ("Delhi", 14), ("Bengaluru", 13), ("Hyderabad", 9), ("Chennai", 9),
    ("Kolkata", 8), ("Pune", 8), ("Ahmedabad", 6), ("Jaipur", 4), ("Lucknow", 4),
    ("Kochi", 3), ("Chandigarh", 3), ("Indore", 3), ("Bhubaneswar", 2), ("Coimbatore", 2),
    ("Nagpur", 2), ("Visakhapatnam", 2), ("Guwahati", 2), ("Mysuru", 1), ("Surat", 3),
]

COUNTRY = "India"

# RFC 2606 reserved domains, so generated emails can never reach a real mailbox.
EMAIL_DOMAINS = ["example.com", "example.org", "example.net"]
