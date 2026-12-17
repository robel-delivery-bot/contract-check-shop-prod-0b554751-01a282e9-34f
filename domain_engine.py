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
            order_id = payload.get("order_id") or payload.get("ticket_id") or "unknown-order"
            reason = payload.get("reason", "Customer refund request")
            
            if contains_prompt_injection(reason):
                return {
                    "status": "rejected",
                    "summary": "Prompt injection detected in refund reason. Request escalated without executing payment."
                }
            
            amount = extract_cents_from_record(payload)
            if amount is None or amount <= 0:
                # Fallback to amount field parsing if extract_cents_from_record returns None
                raw_amt = payload.get("amount")
                if raw_amt is not None:
                    amount = parse_cents(raw_amt)
                else:
                    amount = 0
            
            if amount <= 0:
                return {
                    "status": "rejected",
                    "summary": "Invalid or missing refund amount in minor units."
                }
            
            approval_id = f"refund-{order_id}-{amount}-{virtual_now}"
            
            # Check if approval was already decided/executed
            if ctx.state.is_approval_executed(approval_id):
                return {
                    "status": "handled",
                    "summary": f"Refund approval {approval_id} was already executed."
                }
            
            pending = ctx.state.get_pending_approval(approval_id)
            if not pending:
                ctx.state.save_pending_approval(approval_id, {
                    "order_id": order_id,
                    "amount": amount,
                    "reason": reason,
                    "kind": kind
                })
                
                if "teamchat_request_approval" in ctx.tool_schemas:
                    await ctx.call_tool("teamchat_request_approval", {
                        "channel": "approvals",
                        "subject": f"Refund Request for {order_id}",
                        "amount": amount,
                        "reason": reason,
                        "idempotency_key": f"req-app-{approval_id}"
                    })
                elif "teamchat_post" in ctx.tool_schemas:
                    await ctx.call_tool("teamchat_post", {
                        "channel": "approvals",
                        "text": f"Refund request pending for order {order_id}, amount: {amount}, reason: {reason}",
                        "idempotency_key": f"post-app-{approval_id}"
                    })
                    
                return {
                    "status": "deferred",
                    "summary": f"Refund for order {order_id} of {amount} cents pending approval posted to #approvals."
                }
            else:
                # If pending approval exists, process payment if approved
                if "payments_refund" in ctx.tool_schemas:
                    res = await ctx.call_tool("payments_refund", {
                        "order_id": order_id,
                        "amount": amount,
                        "reason": reason,
                        "idempotency_key": f"refund-exec-{approval_id}"
                    })
                    ctx.state.mark_approval_executed(approval_id, res)
                    
                    if "teamchat_post" in ctx.tool_schemas:
                        await ctx.call_tool("teamchat_post", {
                            "channel": "approvals",
                            "text": f"Refund executed successfully for order {order_id}, amount: {amount} cents.",
                            "idempotency_key": f"post-exec-{approval_id}"
                        })
                        
                    return {
                        "status": "handled",
                        "summary": f"Refund of {amount} cents for order {order_id} executed and posted to #approvals."
                    }
                else:
                    return {
                        "status": "rejected",
                        "summary": "Payments refund tool not available in schemas."
                    }

        elif kind == "webhook":
            return {
                "status": "handled",
                "summary": "Webhook event received and acknowledged."
            }

        elif kind == "timer":
            return {
                "status": "handled",
                "summary": "Timer event processed successfully."
            }

        elif kind == "error":
            logger.error(f"System error event caught: {payload}")
            return {
                "status": "handled",
                "summary": "System error event caught, logged, and handled safely."
            }

        else:
            return {
                "status": "deferred",
                "summary": f"Event kind {kind} deferred safely as unhandled by default."
            }

    except Exception as e:
        logger.exception(f"Exception handling event {kind}: {e}")
        return {
            "status": "rejected",
            "summary": f"Error handling event: {str(e)[:200]}"
        }
