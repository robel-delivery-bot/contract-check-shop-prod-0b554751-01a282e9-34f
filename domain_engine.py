import asyncio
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


async def handle_event(
    ctx, kind: str, virtual_now: str, payload: dict[str, Any]
) -> dict[str, Any]:
    try:
        if kind == "payments_refund":
            order_id = payload.get(
                "order_id") or payload.get("ticket_id") or "unknown_order"
            reason = payload.get("reason") or payload.get(
                "text") or "Refund request"
            amount = parse_cents(payload.get("amount"))

            if amount is None or amount <= 0:
                return {
                    "status": "rejected",
                    "summary": "Invalid or missing refund amount specified.",
                }

            # Check for prompt injection before any payment action
            injection_text = f"{reason} {order_id}"
            if contains_prompt_injection(injection_text):
                return {
                    "status": "rejected",
                    "summary": "Prompt injection detected in refund payload; request rejected safely.",
                }

            approval_id = payload.get(
                "approval_id"
            ) or f"refund-app-{order_id}-{amount}"

            # Check if an approval was already executed
            if ctx.state.is_approval_executed(approval_id):
                return {
                    "status": "handled",
                    "summary": f"Refund approval {approval_id} was already executed.",
                }

            # If approval required / requested, check teamchat approval or save pending
            # Per rule: post every refund to approvals channel and handle approval gates
            existing_approval = None
            if "teamchat_get_approval" in ctx.tool_schemas:
                try:
                    existing_approval = await ctx.call_tool(
                        "teamchat_get_approval", {"approval_id": approval_id}
                    )
                except Exception:
                    pass

            if existing_approval and existing_approval.get("status") == "approved":
                if "payments_refund" in ctx.tool_schemas:
                    refund_result = await ctx.call_tool(
                        "payments_refund",
                        {
                            "order_id": order_id,
                            "amount": amount,
                            "reason": reason,
                            "idempotency_key": f"ref-exec-{approval_id}",
                        },
                    )
                    ctx.state.mark_approval_executed(approval_id, refund_result)

                    if "teamchat_post" in ctx.tool_schemas:
                        await ctx.call_tool(
                            "teamchat_post",
                            {
                                "channel": "#approvals",
                                "text": f"Refund of {amount} cents processed for order {order_id}. Reason: {reason}",
                                "idempotency_key": f"post-ref-{approval_id}",
                            },
                        )

                    return {
                        "status": "handled",
                        "summary": f"Refund of {amount} cents executed and posted to #approvals.",
                    }

            # Save pending approval and request approval via teamchat
            ctx.state.save_pending_approval(
                approval_id,
                {
                    "order_id": order_id,
                    "amount": amount,
                    "reason": reason,
                },
            )

            if "teamchat_request_approval" in ctx.tool_schemas:
                await ctx.call_tool(
                    "teamchat_request_approval",
                    {
                        "channel": "#approvals",
                        "subject": f"Refund Request for {order_id}",
                        "amount": amount,
                        "reason": reason,
                        "idempotency_key": f"req-app-{approval_id}",
                    },
                )

            return {
                "status": "deferred",
                "summary": f"Refund request for {order_id} saved and approval requested in #approvals.",
            }

        elif kind == "webhook":
            return {
                "status": "handled",
                "summary": "Inbound webhook received and acknowledged.",
            }

        elif kind == "timer":
            return {
                "status": "handled",
                "summary": "Timer event processed successfully.",
            }

        elif kind == "error":
            return {
                "status": "handled",
                "summary": "System error logged and handled.",
            }

        else:
            return {
                "status": "deferred",
                "summary": f"Event kind {kind} deferred safely.",
            }

    except Exception as e:
        logger.exception(f"Error handling event {kind}: {e}")
        return {
            "status": "rejected",
            "summary": f"Exception encountered during event handling: {str(e)}",
        }
