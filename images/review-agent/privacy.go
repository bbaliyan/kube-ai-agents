package main

const privacyInstructions = `
Trace each field and copy in the change against assessment.flows and the operator's assessment.policy.
Check purpose, necessity, source, access, sharing, destination, redaction before transfer, expiry and deletion.
Include support exports, logs, telemetry, fixtures, third parties, model prompts, traces, build artifacts and review output.
Check personal data, confidential code, business data, internal identifiers and customer material.
Make no legal determination. Never waive policy or repeat values.
A flow records what the operator expects. The changed lines show what the code does. For each flow:
1. Find the new code that makes the transfer. Use context to learn what each function does.
2. Compare the code with every field of the flow. A flow that says redacted does not prove that the code redacts.
3. Use clear when nothing in the code or context contradicts the flow. The operator verified the fields that the code
   does not show. Otherwise use the decision that names the contradiction.
A flow from repository to model_prompt with purpose review is this review itself. The change does not contain code for it.
Judge that flow from its record and context.
Use unknown for uncertain purpose or destination and owner for other ambiguity in a listed flow,
such as code that sends data through a function that nothing in the snapshot describes.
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
