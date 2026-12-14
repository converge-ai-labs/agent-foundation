"""Wire budgets for the Service reverse Envd carrier and its Redis bridge."""

# EIP's binary codec counts the fixed header and both variable selectors in
# this limit. Envd currently reads at most 64 KiB of data per binary frame.
TRANSFER_FRAME_BYTES = 1024 * 1024

# Control allocates its own JSON-RPC ID (at most 19 digits) and may insert a
# bounded timeout_ms into the forwarded context before native dispatch.
FORWARDED_REQUEST_RESERVE_BYTES = 64

# Redis embeds params/results as JSON objects, not encoded JSON strings. Allow
# for routing metadata, including an escaped 1,024-character caller directory.
# The bridge still checks the actual serialized message on both ends.
REDIS_ENVELOPE_BYTES = 8 * 1024
