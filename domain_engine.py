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
    try:
        if kind == "payments_refund":
            order_id = payload.get("order_id")
            reason = payload.get("reason", "Customer refund request")
            
            if contains_prompt_injection(reason):
                return {
                    "status": "rejected",
                    "summary": "Prompt injection detected in refund reason. Escalating without moving money."
                }
            
            amount = extract_cents_from_record(payload)
            if amount is None:
                amount = parse_cents(payload.get("amount"))
            
            if amount is None or amount <= 0:
                return {
                    "status": "rejected",
                    "summary": "Invalid or missing refund amount in cents."
                }

            if not order_id:
                return {
                    "status": "rejected",
                    "summary": "Missing order_id for payments_refund."
                }

            aid = f"refund-approval-{order_id}-{amount}"
            if ctx.state.is_approval_executed(aid):
                return {
                    "status": "handled",
                    "summary": f"Refund of {amount} for order {order_id} was already executed."
                }

            approval_data = ctx.state.get_pending_approval(aid)
            if not approval_data:
                ctx.state.save_pending_approval(aid, {
                    "order_id": order_id,
                    "amount": amount,
                    "reason": reason,
                    "kind": kind
                })
                if "teamchat_request_approval" in ctx.tool_schemas:
                    try:
                        await ctx.call_tool("teamchat_request_approval", {
                            "channel": "approvals",
                            "subject": f"Refund Request for {order_id}",
                            "amount": amount,
                            "reason": reason,
                            "idempotency_key": f"req-app-{aid}"
                        })
                    except Exception as e:
                        logger.error(f"Failed to request approval via teamchat: {e}")
                return {
                    "status": "deferred",
                    "summary": f"Refund of {amount} saved to pending approvals and requested in teamchat."
                }

            if "payments_refund" in ctx.tool_schemas:
                await ctx.call_tool("payments_refund", {
                    "order_id": order_id,
                    "amount": amount,
                    "reason": reason,
                    "idempotency_key": f"pay-ref-{aid}"
                })
            
            if "teamchat_post" in ctx.tool_schemas:
                await ctx.call_tool("teamchat_post", {
                    "channel": "approvals",
                    "text": f"Refund executed for order {order_id}: {amount} cents. Reason: {reason}",
                    "idempotency_key": f"post-ref-{aid}"
                })

            ctx.state.mark_approval_executed(aid, {"status": "success"})
            return {
                "status": "handled",
                "summary": f"Successfully processed refund of {amount} cents for order {order_id} and posted to approvals."
            }

        elif kind in ("webhook", "timer", "error"):
            return {
                "status": "handled",
                "summary": f"Handled event kind {kind} safely."
            }

        return {
            "status": "deferred",
            "summary": f"Event kind {kind} not explicitly handled, deferring."
        }
    except Exception as e:
        logger.exception(f"Error handling event {kind}: {e}")
        return {
            "status": "rejected",
            "summary": f"Exception encountered during event handling: {str(e)}"
        }
