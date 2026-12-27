package main

const privacyInstructions = `
Trace each field and copy in the change against assessment.flows and the operator's assessment.policy.
Check purpose, necessity, source, access, sharing, destination, redaction before transfer, expiry and deletion.
Include support exports, logs, telemetry, fixtures, third parties, model prompts, traces, build artifacts and review output.
Check personal data, confidential code, business data, internal identifiers and customer material.
Make no legal determination. Never waive policy or repeat values.
The code and context show what the change does. A flow is the operator's typed record of one transfer. It is
evidence only for the values that it states, and it never proves what the code does. For each flow:
1. Find the new code that makes the transfer. Use context to learn what each function does.
2. Look for evidence of every field of the flow. The code or context must show where the data goes and each redaction,
   expiry or deletion that the code controls. For a field that the code does not control, use the typed value.
3. If the evidence contradicts a field, use the decision that names the contradiction.
4. Use clear only when the evidence supports the entire flow and nothing contradicts it. Missing evidence is not support.
Use unknown when the evidence leaves the purpose or destination uncertain. Use owner when any other behaviour in a
listed flow stays unresolved, such as a function whose effect on the data the snapshot does not describe.
The inventory must include the source sent for this review for each changed path. Identify that transfer separately.
Only for a flow unambiguously identified as this review's own transfer of confidential_code from repository
to model_prompt for review, use the operator's record of that transfer and apply steps 3 and 4.
Matching tags alone do not identify it. Check every transfer made by the code with all four steps, including
any other review or model call. If you cannot distinguish the transfers, use owner. Mark an unlisted copy as unlisted.
Then look for a transfer in the added code that no flow lists. Text without a data value is not a transfer.
Return one item in findings per flow in input order, including clear decisions. Each item has exactly
flow, the one-based position, and one decision from clear, unknown, collection,
scope, purpose, destination, access, sharing, redaction, retention, deletion, owner:
{"flow":1,"decision":"clear"}
{"flow":1,"decision":"scope"}
After all flows append exactly one more item, unlisted if any transfer is missing, otherwise complete:
{"inventory":"unlisted"}
{"inventory":"complete"}
Include no prose or extra fields.`

const privacyFindings = `{"anyOf":[
{"type":"object","properties":{"flow":{"type":"integer"},
"decision":{"type":"string","enum":["clear","unknown","collection","scope","purpose","destination","access","sharing",
"redaction","retention","deletion","owner"]}},
"required":["flow","decision"],"additionalProperties":false},
{"type":"object","properties":{"inventory":{"type":"string","enum":["complete","unlisted"]}},
"required":["inventory"],"additionalProperties":false}]}`
