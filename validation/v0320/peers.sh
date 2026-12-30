#!/bin/sh
# Run as root in the test guest with execution.json installed.
set -eu
test "$(id -u)" = 0
test -f /etc/skifflet-v0320/execution.json
test -S /run/skifflet-v0320/api.sock
test -S /run/skifflet-v0320-jobs/native.sock
setpriv --reuid=65522 --regid=65522 --clear-groups --no-new-privs python3 -IB - <<'PY'
import socket,os
for path in ["/run/skifflet-v0320-jobs/native.sock","/run/skifflet-v0320/api.sock"]:
 with socket.socket(socket.AF_UNIX) as s:
  try: s.connect(path)
  except PermissionError: pass
  else: raise AssertionError("client reached native socket")
assert not os.access('/etc/skifflet-v0320/execution.json',os.R_OK)
assert not os.access('/etc/skifflet-v0320-client',os.W_OK)
print("Native endpoints and policy inaccessible, context read-only")
PY
setpriv --reuid=65523 --regid=65522 --groups=65523 --no-new-privs python3 -IB - <<'PY'
import socket
with socket.socket(socket.AF_UNIX) as s:
 s.settimeout(3)
 s.connect("/run/skifflet-v0320-standalone/api.sock")
 try:
  s.sendall(b"GET /_ping HTTP/1.1\r\nHost: localhost\r\n\r\n")
  assert not s.recv(512)
 except (BrokenPipeError,ConnectionResetError): pass
print("Socket owner rejected as Docker API client")
PY
