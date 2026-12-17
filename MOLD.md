# Product Mold: Contract check shop (prod-0b554751)
- **Version:** `1.0.0`
- **Run ID:** `01a282e9-34f1-779b-9ddd-61bca7002a77`
- **Source Conversation Log:** `C:\Users\Robel\Downloads\Tenx\week2\delivery-harness\conversations\check-order-1.jsonl`

## Goal
Build an app that refunds what each ticket asks for and tells the customer.

## Escalation Rules (Human Handoff)
- **escalation-refund-failure** `[DEFAULT]`: When payment refund execution fails or returns an error (Source: `request_text` — Standard fallback for handling failed financial transactions not explicitly detailed in prompt.)

## Rules
- **rule-refund-requested-amount — Refund requested amount from ticket**: When a ticket requests a refund and specifies an amount -> Issue a refund for the requested amount via payments and reply to the customer via helpdesk
  - Numbers: `{}` | Source: `request_text`
  - Reason: Directly mapped from user discovery text.

## Approval Gates
- Channel `teamchat`, threshold `0` cents (`>`) — Source: `request_text`

## Handled Event Kinds
- `webhook`: Process inbound helpdesk tickets requesting refunds (Source: `request_text`)
- `error`: Catch payment processing failures and notify support (Source: `request_text`)
- `system_event`: Log build completion and status updates (Source: `request_text`)
