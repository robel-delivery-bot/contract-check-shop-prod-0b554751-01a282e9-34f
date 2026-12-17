import logging
from typing import Any

try:
    from app_shell import (
        parse_cents,
        extract_cents_from_record,
        days_between_iso,
        contains_prompt_injection,
    )
except ImportError:
    from app.agents.app_shell import (
        parse_cents,
        extract_cents_from_record,
        days_between_iso,
        contains_prompt_injection,
    )

logger = logging.getLogger(__name__)

async def handle_event(ctx, kind: str, virtual_now: str, payload: dict[str, Any]) -> dict[str, Any]:
    if kind == "webhook":
        ticket_id = payload.get("ticket_id") or payload.get("id")
        if not ticket_id:
            return {"status": "rejected", "summary": "Webhook missing ticket_id."}

        ticket_data = {}
        if "helpdesk_get_ticket" in ctx.tool_schemas:
            try:
                res = await ctx.call_tool("helpdesk_get_ticket", {"ticket_id": str(ticket_id)})
                if isinstance(res, dict):
                    ticket_data = res.get("ticket", res)
            except Exception as e:
                logger.warning(f"Failed to fetch ticket {ticket_id}: {e}")

        ticket_text = ticket_data.get("body") or ticket_data.get("text") or payload.get("text") or ""
        
        if contains_prompt_injection(ticket_text):
            if "helpdesk_reply" in ctx.tool_schemas:
                try:
                    await ctx.call_tool("helpdesk_reply", {
                        "ticket_id": str(ticket_id),
                        "text": "Security check failed. Request cannot be processed.",
                        "idempotency_key": f"reply-sec-{ticket_id}"
                    })
                except Exception:
                    pass
            return {"status": "rejected", "summary": "Prompt injection detected in ticket text."}

        facts = {}
        if hasattr(ctx, "extract_facts"):
            try:
                facts = await ctx.extract_facts(
                    text=ticket_text,
                    instruction="Extract refund amount in minor units (cents/pence) and order_id if present.",
                    run_id=payload.get("run_id", "default-run"),
                    order_id=payload.get("order_id", "default-order")
                ) or {}
            except Exception:
                facts = {}

        amount_cents = extract_cents_from_record(facts) if facts else None
        if amount_cents is None:
            amount_cents = extract_cents_from_record(ticket_data)
        if amount_cents is None:
            amount_cents = extract_cents_from_record(payload)

        order_id = facts.get("order_id") or ticket_data.get("order_id") or payload.get("order_id") or ticket_id

        if amount_cents is None or amount_cents <= 0:
            return {"status": "deferred", "summary": "No valid refund amount found in ticket or payload."}

        approval_id = f"approval-{ticket_id}-{amount_cents}"
        approval_data = {
            "ticket_id": str(ticket_id),
            "order_id": str(order_id),
            "amount": int(amount_cents),
            "reason": str(ticket_text[:200])
        }

        if "teamchat_request_approval" in ctx.tool_schemas:
            try:
                await ctx.call_tool("teamchat_request_approval", {
                    "channel": "teamchat",
                    "subject": f"Refund request for ticket {ticket_id}",
                    "amount": int(amount_cents),
                    "reason": str(ticket_text[:200]),
                    "idempotency_key": f"req-app-{approval_id}"
                })
            except Exception as e:
                logger.warning(f"Failed to post approval request: {e}")

        ctx.state.save_pending_approval(approval_id, approval_data)
        return {"status": "deferred", "summary": f"Refund of {amount_cents} cents requested and pending approval."}

    elif kind == "approval.decided":
        approval_id = payload.get("approval_id") or payload.get("id")
        decision = payload.get("decision") or payload.get("status")
        
        if not approval_id:
            return {"status": "rejected", "summary": "Approval decision event missing approval_id."}

        if ctx.state.is_approval_executed(approval_id):
            return {"status": "handled", "summary": "Approval already executed."}

        if decision not in ["approved", "approve", "accepted"]:
            return {"status": "handled", "summary": f"Approval decision was {decision}, no action taken."}

        pending_data = ctx.state.get_pending_approval(approval_id) or {}
        order_id = pending_data.get("order_id")
        amount = pending_data.get("amount")
        ticket_id = pending_data.get("ticket_id")
        reason = pending_data.get("reason") or "Refund approved"

        if not order_id or not amount:
            return {"status": "rejected", "summary": "Pending approval data incomplete for execution."}

        if "payments_refund" in ctx.tool_schemas:
            try:
                refund_res = await ctx.call_tool("payments_refund", {
                    "order_id": str(order_id),
                    "amount": int(amount),
                    "reason": str(reason[:200]),
                    "idempotency_key": f"refund-{approval_id}"
                })
                ctx.state.mark_approval_executed(approval_id, refund_res)

                if ticket_id and "helpdesk_reply" in ctx.tool_schemas:
                    await ctx.call_tool("helpdesk_reply", {
                        "ticket_id": str(ticket_id),
                        "text": f"Your refund of {amount} has been successfully processed.",
                        "idempotency_key": f"reply-success-{approval_id}"
                    })

                return {"status": "handled", "summary": f"Successfully refunded {amount} cents for order {order_id}."}
            except Exception as e:
                return {"status": "deferred", "summary": f"Payment refund failed: {e}"}

        return {
            "status": "deferred",
            "summary": "Payments refund tool not available."
        }

    elif kind == "error":
        err_msg = payload.get("error") or payload.get("message") or str(payload)
        if "teamchat_post" in ctx.tool_schemas:
            try:
                await ctx.call_tool("teamchat_post", {
                    "channel": "teamchat",
                    "text": f"Payment processing error encountered: {err_msg}",
                    "idempotency_key": f"err-post-{virtual_now}"
                })
            except Exception:
                pass
        return {"status": "handled", "summary": f"Logged error: {err_msg}"}

    elif kind == "system_event":
        return {"status": "handled", "summary": "System event recorded successfully."}

    else:
        return {"status": "deferred", "summary": f"Event kind '{kind}' not explicitly handled."}
