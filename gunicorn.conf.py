import os

bind = f"{os.environ.get('HOST', '0.0.0.0')}:{int(os.environ.get('PORT', '8000'))}"
workers = 1
threads = 2
timeout = 120
umask = 0o077
errorlog = "-"
