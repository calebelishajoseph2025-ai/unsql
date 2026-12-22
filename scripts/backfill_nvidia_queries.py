"""Backfill parameter placeholders in CASES/evidence/sqlite/NVIDIA_QUERIES.md with actual literal values."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MD_PATH = ROOT / "CASES" / "evidence" / "sqlite" / "NVIDIA_QUERIES.md"

def backfill():
    if not MD_PATH.is_file():
        print("NVIDIA_QUERIES.md not found.")
        return

    content = MD_PATH.read_text(encoding="utf-8")

    # MB-0001
    mb0001_chain = """-- Step 4
INSERT INTO chain (chain_id, name, headquarters_city) VALUES
(1, 'Lunar Bites', 'Armstrong Base'),
(2, 'Moon Grill', 'Aldrin City'),
(3, 'Crater Cafe', 'Collins Station'),
(4, 'Orbit Diner', 'Tranquility Hub'),
(5, 'Cosmic Cafe', 'Serenity Park'),
(6, 'Star Bistro', 'Oceanus Procellarum'),
(7, 'Galaxy Eatery', 'Tycho Crater'),
(8, 'Nebula Nosh', 'Copernicus Basin'),
(9, 'Astro Grill', 'Fra Mauro'),
(10, 'Zenith Lounge', 'Selene City');"""

    mb0001_restaurant = """-- Step 5
INSERT INTO restaurant (restaurant_id, chain_id, name, city) VALUES
(1, 1, 'Moon Gravity Downtown', 'New York'),
(2, 2, 'Lunar Bistro West', 'Los Angeles'),
(3, 3, 'Orbit Kitchen', 'Chicago'),
(4, 4, 'Gravity Grill', 'Houston'),
(5, 5, 'Satellite Diner', 'Phoenix'),
(6, 6, 'Crater Cafe', 'Philadelphia'),
(7, 7, 'Eclipse Eatery', 'San Antonio'),
(8, 8, 'Nebula Noodles', 'San Diego'),
(9, 9, 'Comet Corner', 'Dallas'),
(10, 10, 'Asteroid Alehouse', 'San Jose');"""

    mb0001_employees = """-- Step 6
INSERT INTO employees (employee_id, restaurant_id, name, monthly_pay) VALUES
(1, 1, 'Alice Chen', 3200.0),
(2, 2, 'Bob Martinez', 2950.0),
(3, 3, 'Carol Johnson', 3500.0),
(4, 4, 'David Kim', 3100.0),
(5, 5, 'Eva Rodriguez', 3300.0),
(6, 6, 'Frank Wilson', 2800.0),
(7, 7, 'Grace Lee', 3400.0),
(8, 8, 'Henry Park', 3050.0),
(9, 9, 'Iris Thompson', 3600.0),
(10, 10, 'Jack Anderson', 2900.0);"""

    # MB-0002
    mb0002_depots = """-- Step 3
INSERT INTO depots (name, location) VALUES
('Depot Alpha', 'Mumbai'),
('Depot Beta', 'Delhi'),
('Depot Gamma', 'Bangalore'),
('Depot Delta', 'Chennai'),
('Depot Epsilon', 'Hyderabad'),
('Depot Zeta', 'Pune'),
('Depot Eta', 'Kolkata'),
('Depot Theta', 'Ahmedabad'),
('Depot Iota', 'Jaipur'),
('Depot Kappa', 'Lucknow');"""

    mb0002_employees = """-- Step 4
INSERT INTO employees (name, depot_id, grade, base_pay) VALUES
('Rajesh Kumar', 1, 1, 18000),
('Priya Sharma', 2, 1, 22000),
('Amit Singh', 3, 1, 16500),
('Sunita Devi', 4, 1, 24000),
('Vikram Patel', 5, 1, 19500),
('Anjali Gupta', 6, 2, 35000),
('Rohit Verma', 7, 2, 42000),
('Kavita Joshi', 8, 2, 38000),
('Sanjay Reddy', 9, 2, 48000),
('Meera Nair', 10, 2, 32000);"""

    # MB-0007
    mb0007_vaults = """-- Step 4
INSERT INTO vaults (name, created_at) VALUES ('Vault 1', '2024-01-01'), ('Vault 2', '2024-01-01'), ('Vault 3', '2024-01-01'), ('Vault 4', '2024-01-01'), ('Vault 5', '2024-01-01'), ('Vault 6', '2024-01-01'), ('Vault 7', '2024-01-01'), ('Vault 8', '2024-01-01'), ('Vault 9', '2024-01-01'), ('Vault 10', '2024-01-01');"""

    mb0007_artifacts = """-- Step 5
INSERT INTO artifacts (name, label, created_at) VALUES ('Ancient Sword', 'Relic', '2024-01-15'), ('Golden Amulet', 'Relic', '2024-01-16'), ('Ruby Necklace', 'Gem', '2024-01-17'), ('Sapphire Ring', 'Gem', '2024-01-18'), ('Obsidian Dagger', 'Weapon', '2024-01-19'), ('Crystal Orb', 'Artifact', '2024-01-20'), ('Silver Chalice', 'Relic', '2024-01-21'), ('Jade Statue', 'Artifact', '2024-01-22'), ('Lost Crown', 'Relic', '2024-01-23'), ('Forgotten Scroll', 'Document', '2024-01-24');"""

    mb0007_transfers = """-- Step 6
INSERT INTO transfers (name, artifact_id, from_vault_id, to_vault_id, transfer_date, created_at) VALUES ('Initial placement', 1, 1, 2, '2024-01-15', '2024-01-15'), ('Initial placement', 2, 2, 3, '2024-01-15', '2024-01-15'), ('Initial placement', 3, 3, 4, '2024-01-15', '2024-01-15'), ('Initial placement', 4, 4, 5, '2024-01-15', '2024-01-15'), ('Spring rotation', 5, 5, 6, '2024-02-20', '2024-02-20'), ('Spring rotation', 6, 6, 7, '2024-02-20', '2024-02-20'), ('Spring rotation', 7, 7, 8, '2024-02-20', '2024-02-20'), ('Spring rotation', 8, 8, 9, '2024-02-20', '2024-02-20'), ('Quarterly move', 1, 2, 3, '2024-03-10', '2024-03-10'), ('Quarterly move', 2, 3, 4, '2024-03-15', '2024-03-15'), ('Quarterly move', 3, 4, 5, '2024-04-01', '2024-04-01');"""

    # MB-0014
    mb0014_step2 = """-- Step 2
WITH latest_transfers AS (
  SELECT artifact_id, to_vault_id,
         ROW_NUMBER() OVER (PARTITION BY artifact_id ORDER BY transfer_date DESC) AS rn
  FROM transfers
)
SELECT a.artifacts_id, a.name, a.label, a.created_at
FROM artifacts a
JOIN latest_transfers lt ON a.artifacts_id = lt.artifact_id
WHERE lt.rn = 1 AND lt.to_vault_id = 2;"""

    # MB-0016
    mb0016_step2 = """-- Step 2
SELECT employee_id, restaurant_id, name, monthly_pay FROM employees WHERE employee_id = 3;"""

    # MB-0019
    mb0019_step7 = """-- Step 7
INSERT INTO echo_reviews (parent_echo_id, disposition) VALUES (1, 'approved'), (2, 'approved'), (2, 'needs_review'), (3, 'approved'), (4, 'approved'), (8, 'needs_review'), (8, 'approved');"""

    # Replacements
    content = re.sub(r"-- Step 4\s*INSERT INTO chain \(chain_id, name, headquarters_city\) VALUES\s*\(:id1, :name1, :city1\).*?:city10\);", mb0001_chain, content, flags=re.DOTALL)
    content = re.sub(r"-- Step 5\s*INSERT INTO restaurant \(restaurant_id, chain_id, name, city\) VALUES\s*\(:rid1, :cid1, :rname1, :rcity1\).*?:rcity10\);", mb0001_restaurant, content, flags=re.DOTALL)
    content = re.sub(r"-- Step 6\s*INSERT INTO employees \(employee_id, restaurant_id, name, monthly_pay\) VALUES\s*\(:eid1, :rid1, :ename1, :epay1\).*?:epay10\);", mb0001_employees, content, flags=re.DOTALL)

    content = re.sub(r"-- Step 3\s*INSERT INTO depots \(name, location\) VALUES\s*\(:name1, :loc1\).*?:loc10\);", mb0002_depots, content, flags=re.DOTALL)
    content = re.sub(r"-- Step 4\s*INSERT INTO employees \(name, depot_id, grade, base_pay\) VALUES\s*\(:name1, :depot1, :grade1, :pay1\).*?:pay10\);", mb0002_employees, content, flags=re.DOTALL)

    content = re.sub(r"-- Step 4\s*INSERT INTO vaults \(name, created_at\) VALUES \(:name1, :created_at1\).*?:created_at10\);", mb0007_vaults, content, flags=re.DOTALL)
    content = re.sub(r"-- Step 5\s*INSERT INTO artifacts \(name, label, created_at\) VALUES \(:name1, :label1, :created_at1\).*?:created_at10\);", mb0007_artifacts, content, flags=re.DOTALL)
    content = re.sub(r"-- Step 6\s*INSERT INTO transfers \(name, artifact_id, from_vault_id, to_vault_id, transfer_date, created_at\) VALUES \(:name1, :artifact_id1.*?:created_at11\);", mb0007_transfers, content, flags=re.DOTALL)

    content = re.sub(r"-- Step 2\s*WITH latest_transfers AS \(.*?WHERE lt\.rn = 1 AND lt\.to_vault_id = :vault_id;", mb0014_step2, content, flags=re.DOTALL)
    content = re.sub(r"-- Step 2\s*SELECT employee_id, restaurant_id, name, monthly_pay FROM employees WHERE employee_id = :employee_id;", mb0016_step2, content, flags=re.DOTALL)

    content = re.sub(r"-- Step 7\s*INSERT INTO echo_reviews \(parent_echo_id, disposition\) VALUES \(:p1, :d1\).*?:d7\);", mb0019_step7, content, flags=re.DOTALL)

    MD_PATH.write_text(content, encoding="utf-8")
    print("Successfully backfilled NVIDIA_QUERIES.md with interpolated parameter values.")

if __name__ == "__main__":
    backfill()
