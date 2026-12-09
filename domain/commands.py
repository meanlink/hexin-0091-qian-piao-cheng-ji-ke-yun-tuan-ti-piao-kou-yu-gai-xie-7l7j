"""HTTP and CLI operations for fare wording, schedules and allotments."""
from domain import catalogue, editions, journeys, phrases, tickets

ALL = ("viewer","operator","admin")
TEAM = ("operator","admin")
ADMIN = ("admin",)

OPERATIONS = {
    "browse-catalogue":(catalogue.inspect_catalogue, ALL),
    "register-terminal":(catalogue.create_terminal, ADMIN),
    "revise-bundle":(catalogue.revise_fare, ADMIN),
    "retire-bundle":(catalogue.retire_bundle, ADMIN),
    "change-timetable":(catalogue.change_segment, TEAM),
    "open-dictionary":(editions.open_edition, TEAM),
    "review-dictionary":(editions.inspect_edition, TEAM),
    "dictionary-history":(editions.edition_history, ALL),
    "compare-dictionaries":(editions.edition_diff, TEAM),
    "publish-dictionary":(editions.publish_edition, ADMIN),
    "propose-phrase":(phrases.put_phrase, TEAM),
    "inspect-phrase":(phrases.inspect_phrase, TEAM),
    "drop-phrase":(phrases.remove_phrase, TEAM),
    "approve-phrase":(phrases.approve_phrase, ADMIN),
    "propose-traditional-variant":(phrases.put_variant, TEAM),
    "approve-traditional-variant":(phrases.approve_variant, ADMIN),
    "rewrite-batch":(journeys.rewrite_batch, ALL),
    "price-batch":(tickets.price_batch, TEAM),
    "rewrite-journey":(journeys.rewrite, ALL),
    "price-journey":(tickets.make_quote, ALL),
    "get-quote":(tickets.quote_status, TEAM),
    "hold-group-seats":(tickets.place_hold, TEAM),
    "release-group-seats":(tickets.release_hold, TEAM),
}

# Commands that never mutate state and so may run on a read-only snapshot and
# must never be cached behind an idempotency key.
READ_ONLY = frozenset({
    "browse-catalogue","review-dictionary","dictionary-history","inspect-phrase","compare-dictionaries",
    "rewrite-journey","get-quote","rewrite-batch",
})

# Commands whose effect must not be replayed from a stored reply.  Writes such as
# price-journey still need a write transaction; they only opt out of reply caching.
NO_REPLAY = frozenset({
    "browse-catalogue","review-dictionary","dictionary-history","inspect-phrase","compare-dictionaries",
    "rewrite-journey","price-journey","get-quote","rewrite-batch",
})

worker_once = tickets.expire_quotes
