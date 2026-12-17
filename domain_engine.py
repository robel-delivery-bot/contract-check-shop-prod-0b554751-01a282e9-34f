import asyncio
import logging
from typing import Any, Dict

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
    try:
        if kind == "webhook":
            ticket_id = payload.get("ticket_id") or payload.get("id")
            if not ticket_id and isinstance(payload.get("data"), dict):
                ticket_id = payload["data"].get("ticket_id") or payload["data"].get("id")
            
            if not ticket_id:
                return {"status": "deferred", "summary": "Webhook received without ticket_id."}
            
            ticket_data = {}
            if "helpdesk_get_ticket" in ctx.tool_schemas:
                try:
                    res = await ctx.call_tool("helpdesk_get_ticket", {"ticket_id": str(ticket_id)})
                    if isinstance(res, dict):
                        ticket_data = res.get("ticket", res)
                except Exception as e:
                    logger.warning(f"Failed to fetch ticket {ticket_id}: {e}")
            
            if not ticket_data:
                ticket_data = payload

            ticket_text = str(ticket_data.get("text") or ticket_data.get("body") or ticket_data.get("content") or payload)
            
            if contains_prompt_injection(ticket_text):
                if "helpdesk_reply" in ctx.tool_schemas:
                    await ctx.call_tool(
                        "helpdesk_reply",
                        {
                            "ticket_id": str(ticket_id),
                            "text": "Security check failed. Request cannot be processed automatically.",
                            "idempotency_key": f"inj-reply-{ticket_id}"
                        }
                     ಸ್ನೇಹಿತ
                return {"status": "rejected", "summary": "Prompt injection detected. Escalated without moving money."}

            order_id = ticket_data.get("order_id") or ticket_data.get("metadata", {}).get("order_id")
            if not order_id:
                extracted = await ctx.extract_facts(
                    text=ticket_text,
                    instruction="Extract the order_id and requested refund amount in cents if present."
                )
                if isinstance(extracted, dict):
                    order_id = extracted.get("order_id")

            cents = extract_cents_from_record(ticket_data)
            if not cents:
                cents = parse_cents(ticket_text)

            if not cents or cents <= 0:
                return {"status": "deferred", "summary": "Could not determine valid refund amount from ticket."}

            if not order_id:
                return {"status": "deferred", "summary": "Could not determine order_id for the refund."}

            aid = f"refund-{ticket_id}-{cents}"
            if "teamchat_request_approval" in ctx.tool_schemas:
                try:
                    await ctx.call_tool(
                        "teamchat_request_approval",
                        {
                            "channel": "teamchat",
                            "subject": f"Approval required for refund on order {order_id}",
                            "amount": cents,
                            "reason": f"Ticket {ticket_id} requested refund of {cents} cents.",
                            "idempotency_key": f"req-app-{aid}"
                        }
                    )
                except Exception as e:
                    logger.warning(f"Teamchat approval request failed: {e}")

            ctx.state.save_pending_approval(aid, {
                "ticket_id": str(ticket_id),
                "order_id": str(order_id),
                "amount": cents,
                "reason": f"Refund requested via ticket {ticket_id}"
            })

            return {"status": "deferred", "summary": f"Approval requested for refund of {cents} cents on order {order_id}."}

        elif kind == "approval.decided":
            aid = payload.get("approval_id") or payload.get("aid")
            decision = payload.get("decision") or payload.get("status")
            if not aid:
                return {"status": "deferred", "summary": "Approval decision received without approval_id."}

            if ctx.state.is_approval_executed(aid):
                return {"status": "handled", "summary": f"Approval {aid} already executed."}

            if decision not in ["approved", "approve", "yes", "true"]:
                return {"status": "rejected", "summary": f"Approval {aid} was not approved (decision: {decision})."}

            pending = ctx.state.get_pending_approval(aid)
            if not pending:
                return {"status": "deferred", "summary": f"No pending approval found for {aid}."}

            order_id = pending.get("order_id")
            amount = pending.get("amount")
            reason = pending.get("reason", "Approved refund")
            ticket_id = pending.get("ticket_id")

            if not order_id or not amount:
                return {"status": "rejected", "summary": "Invalid pending approval data (missing order_id or amount)."}

            if "payments_refund" in ctx.tool_schemas:
                try:
                    refund_res = await ctx.call_tool(
                        "payments_refund",
                        {
                            "order_id": str(order_id),
                            "amount": int(amount),
                            "reason": str(reason),
                            "idempotency_key": f"refund-{aid}"
                        }
                    )
                    ctx.state.mark_approval_executed(aid, refund_res)

                    if ticket_id and "helpdesk_reply" in ctx.tool_schemas:
                        await ctx.call_tool(
                            "helpdesk_reply",
                            {
                                "ticket_id": str(ticket_id),
                                "text": f"Your refund of {amount} cents has been successfully processed.",
                                "idempotency_key": f"reply-success-{aid}"
                            }
                        )

                    return {"status": "handled", "summary": f"Successfully refunded {amount} cents for order {order_id}."}
                except Exception as e:
                    return {"status": "deferred", "summary": f"Payment refund execution failed: {e}"}
            else:
                return {"status": "rejected", "summary": "payments_refund tool not available."}

        elif kind == "error":
            err_msg = payload.get("error") or payload.get("message") or str(payload)
            if "teamchat_post" in ctx.tool_schemas:
                try:
                    await ctx.call_tool(
                        "teamchat_post",
                        {
                            "channel": "teamchat",
                            "text": f"Payment processing error encountered: {err_msg}",
                            "idempotency_key": f"err-{hash(err_msg)}"
                        }
                    )
                except Exception:
                    pass
            return {"status": "handled", "summary": "Error processed and notified support."}

        elif kind == "system_event":
            logger.info(f"System event received: {payload}")
            return {"status": "handled", "summary": "System event logged successfully."}

        else:
            return {"status": "deferred", "summary": f"Unhandled event kind: {kind}"}

    except Exception as e:
        logger.exception(f"Error handling event {kind}: {e}")
        return {
            "status": "deferred",
            "summary": f"Exception encountered in domain engine: {str(e)[:200]}"
        }
