import sqlite3

# Step 1: Connect to DB
con = sqlite3.connect("emp.db")
cur = con.cursor()

# Step 2: Create table
cur.execute("""
CREATE TABLE IF NOT EXISTS emp(
    empID INTEGER,
    empName TEXT,
    empDept TEXT,
    empPlace TEXT,
    empCost INTEGER
)
""")

# Clear old data to avoid duplicates
cur.execute("DELETE FROM emp")

# Step 3: Read CSV file and insert into DB
csv_path = "C:\\Users\\Admin\\Documents\\training\\emp_project\\emp.csv"

with open(csv_path, "r") as f:
    for line in f:
        data = line.strip().split(",")

        # Skip blank or bad lines
        if len(data) != 5:
            print("Skipping bad line:", data)
            continue

        cur.execute("INSERT INTO emp VALUES (?, ?, ?, ?, ?)", data)

con.commit()
print("Data inserted successfully!")

# Step 4: Interactive input
dept = input("Enter department to search: ")

cur.execute("SELECT empName, empDept, empCost FROM emp WHERE empDept=?", (dept,))
rows = cur.fetchall()

if not rows:
    print("No records found!")
else:
    print("Matched Records:")
    for r in rows:
        print(r)

# Step 5: Write to log file
with open("r1.log", "a") as log:
    for name, dept, cost in rows:
        log.write(f"{name}:{dept}:{cost}\n")

print("Log file updated!")

# Step 6: Close the connection
con.close()
