#!/bin/sh
# Regenerate internal/gtfsrt/pb from proto/. Run by a human, never by a gate:
# the generated code is committed and locked.
set -eu
cd "$(dirname "$0")/.."
mkdir -p internal/gtfsrt/pb
NIX_PATH=nixpkgs=/nix/var/nix/profiles/per-user/root/channels/nixos \
nix-shell -p protobuf protoc-gen-go --run '
  protoc -I proto \
    --go_out=internal/gtfsrt/pb --go_opt=paths=source_relative \
    --go_opt=Mgtfs-realtime.proto=lirr-archiver/internal/gtfsrt/pb \
    --go_opt=Mmta_railroad.proto=lirr-archiver/internal/gtfsrt/pb \
    gtfs-realtime.proto mta_railroad.proto'
