# Task
# -------
# Create a new table - emp
#                         |->empID,empName,empDept,empPlace,empCost
# open an existing emp.csv file - read a file content line by line
#  -> split each line into multiple values
#  -> insert splitted output data into DB(Database)
#  -> commit DB
#
# create an interactive user input - read an emp dept from <STDIN>
# search input emp dept details ->fetch the matched records from <DB>
#
# -> Create a new r1.log file - append mode
# -> write empName,empDept,empCost to r1.log file - each field sep by :
# -> close the DB and file.

import sqlite3
conn = sqlite3.connect('emp.db')
if not (conn):
  print('DB connection is failed')
  exit()
sth = conn.cursor()
sth.execute("create table emp(eid INT,ename TEXT,edept TEXT,eplace TEXT,ecost INT)")

with open('emp.csv') as fobj:
  for var in fobj:
    eid,ename,edept,eplace,ecost = var.split(',')
    sth.execute('insert into emp(eid,ename,edept,eplace,ecost) values(?,?,?,?,?)',(eid,ename,edept,eplace,ecost))

dept = input('Enter a search dept:')
sth.execute("select *from emp where edept = ?",(dept,))
for var in sth:
  print(var)
  eID,eNAME,eDEPT,ePLACE,eCost = var
  with open('r1.log','a') as wobj:
    wobj.write(f'{eNAME}:{eDEPT}:{ePLACE}\n')

conn.commit()
conn.close()
