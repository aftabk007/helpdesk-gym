#!/bin/sh
# Run a rollout farm across K Docker containers, then merge the shards.
#   ./farm.sh <containers> <episodes> [workers per container]
# Each container: no network, read-only root file system, a small /tmp, memory, CPU and
# process limits, all Linux capabilities dropped, no privilege escalation, non-root user.
# The only writable mount is its own output folder.
set -eu
K=${1:-4}
N=${2:-28000}
W=${3:-2}
OUT="$(pwd)/results/farm/docker"
rm -rf "$OUT" && mkdir -p "$OUT"
docker build -q -t helpdesk-gym . > /dev/null
start=$(date +%s)
i=1
while [ "$i" -le "$K" ]; do
  docker run -d --rm --name "hdgym-shard-$i" \
    --network none --read-only --tmpfs /tmp:size=64m \
    --memory 512m --cpus 2 --pids-limit 64 \
    --cap-drop ALL --security-opt no-new-privileges \
    -v "$OUT:/out" \
    helpdesk-gym python -m hdgym farm --episodes "$N" --workers "$W" --shard "$i/$K" --out /out > /dev/null
  i=$((i + 1))
done
i=1
while [ "$i" -le "$K" ]; do
  docker wait "hdgym-shard-$i" > /dev/null 2>&1 || true
  i=$((i + 1))
done
end=$(date +%s)
echo "wall time: $((end - start)) s for $N episodes in $K containers"
python3 -m hdgym merge "$OUT" > /dev/null
python3 - "$OUT" <<'EOF'
import json, sys
s = json.load(open(sys.argv[1] + "/summary.json"))
print("episodes:", s["episodes"], "shards:", s["shards"])
for m in s["shard_meta"]:
    print(" ", m["shard"], m["episodes"], "episodes in", m["seconds"], "s")
EOF
