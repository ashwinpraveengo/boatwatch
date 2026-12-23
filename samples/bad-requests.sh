#!/usr/bin/env bash
# Bad input to the public API, and the answers it gets. Run against a live stack:
#   bash samples/bad-requests.sh [http://127.0.0.1:8080]
set -u
B=${1:-http://127.0.0.1:8080}
show() { printf '\n$ %s\n' "$1"; eval "$1"; echo; }
token() { curl -s "$B/auth/login" -H 'Content-Type: application/json' \
  -d "{\"username\":\"$1\",\"password\":\"$1-demo\"}" | python3 -c 'import sys,json;print(json.load(sys.stdin)["access_token"])'; }

VIEWER=$(token viewer)
OPERATOR=$(token operator)

show "curl -s -w ' [HTTP %{http_code}]' $B/sensors"
show "curl -s -w ' [HTTP %{http_code}]' $B/auth/login -H 'Content-Type: application/json' -d '{\"username\":\"operator\",\"password\":\"nope\"}'"
show "curl -s -w ' [HTTP %{http_code}]' -X POST $B/alerts/1/acknowledge -H 'Authorization: Bearer $VIEWER'"
show "curl -s -w ' [HTTP %{http_code}]' -X POST $B/alerts/999999/acknowledge -H 'Authorization: Bearer $OPERATOR'"
show "curl -s -w ' [HTTP %{http_code}]' $B/simulator/faults -H 'Authorization: Bearer $VIEWER' -H 'Content-Type: application/json' -d '{\"action\":\"start\",\"fault\":\"silent\",\"sensor\":\"gps\"}'"
show "curl -s -w ' [HTTP %{http_code}]' $B/simulator/faults -H 'Authorization: Bearer $OPERATOR' -H 'Content-Type: application/json' -d '{\"action\":\"start\",\"fault\":\"silent\"}'"
show "curl -s -w ' [HTTP %{http_code}]' $B/simulator/faults -H 'Authorization: Bearer $OPERATOR' -H 'Content-Type: application/json' -d '{\"action\":\"start\",\"fault\":\"explode\",\"sensor\":\"gps\"}'"
show "curl -s -w ' [HTTP %{http_code}]' $B/simulator/faults -H 'Authorization: Bearer $OPERATOR' -H 'Content-Type: application/json' -d 'not json'"
show "curl -s -w ' [HTTP %{http_code}]' $B/sensors/radar/history -H 'Authorization: Bearer $VIEWER'"
