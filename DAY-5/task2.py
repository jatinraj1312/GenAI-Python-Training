import sqlite3
import json
myconn = sqlite3.connect('emp.db')
sth = myconn.cursor()
sth.execute("select *from emp")
records = list(sth) # generator

##
json_obj = json.dumps(records,indent=4) # python ->json


emp_records = json.loads(json_obj) # json ->python
myconn.close()
