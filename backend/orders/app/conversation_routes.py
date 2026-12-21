from flask import Blueprint, request

from app import conversations
from medplat.security import current_principal, require_auth
from medplat.validation import Fields, json_body, page_params
from medplat.web import created, ok, page

messaging = Blueprint("conversations", __name__, url_prefix="/api/v1/conversations")


@messaging.get("")
@require_auth("PATIENT", "PHARMACY")
def list_conversations():
    Fields(request.args, allowed=("limit", "offset")).raise_if_invalid()
    limit, offset = page_params()
    items, total = conversations.list_for(current_principal(), limit=limit, offset=offset)
    return page(items, total=total, limit=limit, offset=offset)


@messaging.get("/unread-count")
@require_auth("PATIENT", "PHARMACY")
def unread_messages():
    return ok({"unread": conversations.unread_total(current_principal())})


@messaging.post("")
@require_auth("PATIENT")
def start_conversation():
    fields = Fields(json_body(), allowed=("pharmacy_id",))
    pharmacy_ref = fields.uuid("pharmacy_id")
    fields.raise_if_invalid()
    view, was_created = conversations.open_general(current_principal(), pharmacy_ref)
    return created(view) if was_created else ok(view)


@messaging.post("/for-order/<uuid:order_id>")
@require_auth("PATIENT", "PHARMACY")
def order_conversation(order_id):
    if request.content_length:
        Fields(json_body(), allowed=()).raise_if_invalid()
    view, was_created = conversations.open_for_order(current_principal(), str(order_id))
    return created(view) if was_created else ok(view)


@messaging.get("/<uuid:conversation_id>")
@require_auth("PATIENT", "PHARMACY")
def conversation_thread(conversation_id):
    fields = Fields(request.args, allowed=("after", "before"))
    after = fields.uuid("after", required=False)
    before = fields.uuid("before", required=False)
    if after and before:
        fields.errors["before"] = "Use either 'after' or 'before'."
    fields.raise_if_invalid()
    return ok(conversations.thread(current_principal(), str(conversation_id), after=after, before=before))


@messaging.post("/<uuid:conversation_id>/messages")
@require_auth("PATIENT", "PHARMACY")
def send_message(conversation_id):
    fields = Fields(json_body(), allowed=("body",))
    body = fields.string("body", max_len=1000)
    fields.raise_if_invalid()
    return created(conversations.send(current_principal(), str(conversation_id), body))


@messaging.post("/<uuid:conversation_id>/read")
@require_auth("PATIENT", "PHARMACY")
def read_conversation(conversation_id):
    if request.content_length:
        Fields(json_body(), allowed=()).raise_if_invalid()
    return ok(conversations.mark_read(current_principal(), str(conversation_id)))
