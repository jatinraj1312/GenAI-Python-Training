'''This is network automation script
to convert from dynamic to static configuration'''

def f1():
  ''' this block will create empty dict'''
  networks = {}
  return networks

def f2(networks):
  '''reading config file and return dict'''
  with open('network.cfg','r') as fobj:
    for var in fobj.readlines():
      var = var.strip()
      K,V = var.split('=')
      networks[K] = V
  return networks

def f3(networks):
  '''Display network details'''
  for var in networks:
    print(f'{var} - {networks[var]}') # display key-value

def f4(networks):
  '''network operation'''
  networks['onboot'] = 'true'
  networks['bootproto'] = 'static'
  networks['IPADDR'] = '10.20.30.40'
  networks['PREFIX'] = 24
  networks['DOMAIN'] = 'example.com'
  networks['DNS1'] = '122.344.55.55'
  networks['DNS2'] = '333.444.23.44'
  return networks

def f5(networks):
  '''create a new config and write updated dict'''
  with open('new_networks.cfg','w') as wobj:
    for var in networks:
      wobj.write(f'{var}={networks[var]}\n') # writing updated dict to configFile

'''
empty_networks = f1()
file_networks = f2(empty_networks)
f3(file_networks)
updated_networks = f4(file_networks)
print('\n Updated dict details:-')
f3(updated_networks) # calling again with different params
f5(updated_networks)
'''
