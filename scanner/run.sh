#!/command/with-contenv bash
OUT="/media/$(python3 -c 'import json;print(json.load(open("/data/options.json")).get("output_folder","scans"))')"
mkdir -p /run/dbus "$OUT"
rm -f /run/dbus/pid
dbus-daemon --system --fork
export TZ="$(python3 -c 'import json;print(json.load(open("/data/options.json")).get("timezone","Europe/London"))')"
exec python3 -u /server.py
