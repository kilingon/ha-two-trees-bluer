"""Constants for the Two Trees Bluer v3 integration."""

DOMAIN = "two_trees_bluer"

# Seconds between polls. Each poll opens a short-lived TCP connection.
SCAN_INTERVAL_SECONDS = 15

# A failed poll is retried once after this many seconds.
RETRY_DELAY = 2.0

# After a poll still fails, the last data is kept for this many polls in a row
# before the entities become unavailable. The printer's Wi-Fi module drops
# connections now and then during long prints.
MAX_STALE_POLLS = 4
