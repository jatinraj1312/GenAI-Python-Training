# Simple python program
print("Hello world, I am Jatin M and I am new to Python programming")

#a python program demonstrating functions
L = []

def f1(a):
  return a+100

for var in [10,20,30,40,50]:
  r = f1(var)
  L.append(r)

print(L)

# Demonstrating printing different types of numbers
print(0)
print(1)
print(-1)
print(12312333333333333333)
print(0.0)
print(-1.3)

# To determine the type
# type(value)
print(type(0))
print(type(0.0))
print(type(-1))
print(type(12312333333333333333))
print(type(-1.3))


# Variable - namespace / placeholder - holding a value
# variableName = Value <== initialization
# ------------
# |->variable name starts with a-zA-Z_ (not starts with digits)
# |->variable name not allows space,specialchars
pname = "STM32"
PID = 'S1'
pcost = 5999.45
pstatus = True
#######   ######
print(pname)
print('product name is:',pname) # 1st style
print('product name is:%s'%(pname)) # 2nd style
print('product name is:{}'.format(pname)) # 3rd style
print(f'product name is:{pname}') # 4th style


#Multiline string
pname = 'Laptop'
pID = 456
pCost = 50000.34
pstatus = True
############### initialization
print(f'''Product name is:{pname}
----------------------------------
{pname} ID is:{pID}
---------------------
{pname} Cost is:{pCost}
---------------------------
Dispatch status:{pstatus}
---------------------------------''')

# Keyboard(<STDIN>)-<--input()---- Python --- print() ->-- Monitor(STDOUT)
# variable = input('user defined prompt')
#  |->return type is str
n = input('Enter n value:')
print(n,type(n))
