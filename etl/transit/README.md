# etl/transit

Probes and protobuf definitions for the MTA LIRR and Metro-North GTFS-realtime feeds, including the MTA railroad extension (field 1005, track and train status).

- `proto/gtfs-realtime.proto`, `proto/mta_railroad.proto`: schemas. `scripts/gen-proto.sh` generates bindings.
- `probe/decode.py`: dependency-free decoder. `python3 probe/decode.py 0 snapshot-1700000000.pb` prints header age, entity counts and per-terminal track fill.
- `probe/penn.py`: lists New York Penn (stop 237) departures and arrivals from one snapshot. `python3 probe/penn.py <dir containing decode.py> <snapshot.pb> <fetched_unix>`.

The full archiver (continuous capture, storage) is a separate app; only the decoding pieces are published here. Feeds are keyless and public.
