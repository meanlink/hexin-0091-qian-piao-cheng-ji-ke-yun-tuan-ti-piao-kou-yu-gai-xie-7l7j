"""Capture and review each call-centre phrase before publication."""
from domain.catalogue import read_bundle, terminal
from domain.fields import bad, choice, identifier, number, required, tokens
from domain.variants import convert_traditional, is_traditional

TARGETS = ("bundle","terminal","exclude","via")
# Direction words are structural markers rather than reviewable dictionary phrases,
# so both simplified and traditional shapes are recognized directly.
DIRECTION_MARKERS = {
    "from": "origin", "to": "destination",
    "从": "origin", "從": "origin",
    "到": "destination",
}


def normalize_phrase(display, locale):
    pieces = tokens(display)
    if not 1 <= len(pieces) <= 12:
        bad("A fare phrase must normalize to between one and twelve tokens")
    chinese = any(any("\u3400" <= part <= "\u9fff" for part in token) for token in pieces)
    if pieces[0] in DIRECTION_MARKERS:
        bad("A fare phrase cannot begin with a direction marker","reserved_direction")
    if chinese and locale != "zh":
        bad("Chinese fare phrases require the zh dictionary","locale_mismatch")
    return " ".join(pieces)


def row_key(body):
    edition = identifier(body,"edition")
    locale = choice(body,"locale",("zh","en"))
    display = required(body,"phrase",maximum=90)
    scope_value = body.get("scope")
    scope = "*" if scope_value == "*" else identifier(body,"scope")
    kind = choice(body,"target_scope",TARGETS)
    target = identifier(body,"target_code")
    return edition,locale,normalize_phrase(display,locale),scope,kind,target


def draft(conn, edition, expected):
    row = conn.execute("SELECT * FROM fare_editions WHERE edition=?", (edition,)).fetchone()
    if not row:
        bad("Unknown fare dictionary","edition_missing",404)
    if row["status"] != "draft":
        bad("Published dictionaries are immutable","edition_frozen",409)
    if expected != row["edit_revision"]:
        bad("Dictionary changed while editing","dictionary_edit_race",409)
    return row


def touched(conn, edition):
    conn.execute("UPDATE fare_editions SET edit_revision=edit_revision+1 WHERE edition=?", (edition,))
    return conn.execute("SELECT edit_revision FROM fare_editions WHERE edition=?", (edition,)).fetchone()[0]


def phrase_row(conn, key):
    row = conn.execute(
        "SELECT * FROM fare_phrases WHERE edition=? AND locale=? AND normalization=? AND terminal_scope=? "
        "AND target_scope=? AND target_code=?", key,
    ).fetchone()
    if row is None:
        bad("Fare phrase does not exist in this draft","phrase_missing",404)
    return dict(row)


def check_target(conn, scope, kind, target, revision):
    if scope != "*":
        terminal(conn,scope)
    if kind == "bundle":
        fare = read_bundle(conn,target,revision)
        if fare["sale_state"] != "selling" or fare["head_revision"] != revision:
            bad("A phrase cannot approve a retired or stale fare revision","phrase_target_stale",409)
        if scope not in ("*",fare["source_terminal"]):
            bad("Phrase scope is outside the fare's origin terminal","phrase_scope",409)
    elif revision is not None:
        bad("Only a bundle target can have a revision")
    elif kind == "terminal":
        terminal(conn,target)
    elif (kind,target) not in (("exclude","EXCLUDE"),("via","VIA")):
        bad("Markers must use canonical EXCLUDE and VIA codes")


def put_phrase(conn, body, role=None):
    key = row_key(body)
    edition, _, _, scope, kind, target = key
    draft(conn,edition,number(body,"expected_edit",0,1000000))
    revision = number(body,"target_revision",1,1000000) if kind == "bundle" else body.get("target_revision")
    check_target(conn,scope,kind,target,revision)
    display = required(body,"phrase",maximum=90)
    evidence = required(body,"evidence",minimum=6)
    conn.execute(
        "INSERT INTO fare_phrases VALUES(?,?,?,?,?,?,?,?,?,0) ON CONFLICT(edition,locale,normalization,"
        "terminal_scope,target_scope,target_code) DO UPDATE SET target_revision=excluded.target_revision, "
        "display_text=excluded.display_text,evidence=excluded.evidence,approved=0",
        (*key[:4],display,*key[4:],revision,evidence),
    )
    return {"edit_revision":touched(conn,edition),"phrase":phrase_row(conn,key)}


def approve_phrase(conn, body, role=None):
    key = row_key(body)
    edition = key[0]
    draft(conn,edition,number(body,"expected_edit",0,1000000))
    row = phrase_row(conn,key)
    if required(body,"evidence",minimum=6) != row["evidence"]:
        bad("Evidence changed after review began","evidence_changed",409)
    check_target(conn,row["terminal_scope"],row["target_scope"],row["target_code"],row["target_revision"])
    conn.execute(
        "UPDATE fare_phrases SET approved=1 WHERE edition=? AND locale=? AND normalization=? "
        "AND terminal_scope=? AND target_scope=? AND target_code=?", key,
    )
    return {"edit_revision":touched(conn,edition),"phrase":phrase_row(conn,key)}


def remove_phrase(conn, body, role=None):
    key = row_key(body)
    draft(conn,key[0],number(body,"expected_edit",0,1000000))
    removed = phrase_row(conn,key)
    conn.execute(
        "DELETE FROM fare_phrases WHERE edition=? AND locale=? AND normalization=? "
        "AND terminal_scope=? AND target_scope=? AND target_code=?",key,
    )
    return {"edit_revision":touched(conn,key[0]),"removed":removed}


def phrase_list(conn, edition):
    return [dict(row) for row in conn.execute(
        "SELECT * FROM fare_phrases WHERE edition=? "
        "ORDER BY locale,normalization,terminal_scope,target_scope,target_code",(edition,),
    )]


def inspect_phrase(conn, body, role=None):
    return phrase_row(conn,row_key(body))


def variant_source(conn, body):
    """Locate the approved simplified phrase a traditional variant is derived from."""
    edition = identifier(body,"edition")
    scope_value = body.get("scope")
    scope = "*" if scope_value == "*" else identifier(body,"scope")
    source_display = required(body,"phrase",maximum=90)
    if is_traditional(source_display):
        bad("Variant registration starts from the simplified source phrase","variant_source_script",409)
    source_norm = normalize_phrase(source_display,"zh")
    row = conn.execute(
        "SELECT * FROM fare_phrases WHERE edition=? AND locale='zh' AND normalization=? AND terminal_scope=? "
        "ORDER BY target_scope='bundle' DESC LIMIT 1",
        (edition,source_norm,scope),
    ).fetchone()
    if row is None:
        bad("No simplified phrase in this draft matches that scope and wording","variant_source_missing",404)
    return row


def variant_evidence(body, source):
    supplied = body.get("evidence")
    if supplied is None:
        if not source["evidence"]:
            bad("The source phrase carries no reusable call evidence","variant_evidence_missing")
        return source["evidence"]
    return required(body,"evidence",minimum=6)


def put_variant(conn, body, role=None):
    """Propose a traditional-Chinese twin of an approved simplified phrase.

    The twin copies the source phrase's scope, target and fare revision, so both
    wordings can only resolve to the same fare, terminal or marker.  Its evidence
    reuses the reviewed call evidence and records the derived wording.
    """
    edition = identifier(body,"edition")
    expected = number(body,"expected_edit",0,1000000)
    draft(conn,edition,expected)
    source = variant_source(conn,body)
    if not source["approved"]:
        bad("The simplified source phrase must be reviewed first","variant_source_unreviewed",409)
    try:
        traditional_display = convert_traditional(source["display_text"])
    except ValueError as error:
        bad(str(error),"variant_unavailable",409)
    evidence = variant_evidence(body,source)
    key = (edition,"zh",normalize_phrase(traditional_display,"zh"),source["terminal_scope"],
           source["target_scope"],source["target_code"])
    revision = source["target_revision"]
    check_target(conn,source["terminal_scope"],source["target_scope"],source["target_code"],revision)
    conn.execute(
        "INSERT INTO fare_phrases VALUES(?,?,?,?,?,?,?,?,?,0) ON CONFLICT(edition,locale,normalization,"
        "terminal_scope,target_scope,target_code) DO UPDATE SET target_revision=excluded.target_revision, "
        "display_text=excluded.display_text,evidence=excluded.evidence,approved=0",
        (*key[:4],traditional_display,*key[4:],revision,evidence),
    )
    return {
        "edit_revision":touched(conn,edition),
        "phrase":phrase_row(conn,key),
        "source_normalization":source["normalization"],
        "derivation":"curated_simplified_to_traditional",
    }


def approve_variant(conn, body, role=None):
    """Review a proposed traditional variant against its simplified source."""
    edition = identifier(body,"edition")
    expected = number(body,"expected_edit",0,1000000)
    draft(conn,edition,expected)
    source = variant_source(conn,body)
    try:
        traditional_display = convert_traditional(source["display_text"])
    except ValueError as error:
        bad(str(error),"variant_unavailable",409)
    key = (edition,"zh",normalize_phrase(traditional_display,"zh"),source["terminal_scope"],
           source["target_scope"],source["target_code"])
    row = phrase_row(conn,key)
    supplied = body.get("evidence")
    if supplied is not None and required(body,"evidence",minimum=6) != row["evidence"]:
        bad("Evidence changed after review began","evidence_changed",409)
    if not source["approved"]:
        bad("The simplified source phrase is no longer reviewed","variant_source_unreviewed",409)
    check_target(conn,row["terminal_scope"],row["target_scope"],row["target_code"],row["target_revision"])
    conn.execute(
        "UPDATE fare_phrases SET approved=1 WHERE edition=? AND locale=? AND normalization=? "
        "AND terminal_scope=? AND target_scope=? AND target_code=?", key,
    )
    return {
        "edit_revision":touched(conn,edition),
        "phrase":phrase_row(conn,key),
        "source_normalization":source["normalization"],
        "derivation":"curated_simplified_to_traditional",
    }
