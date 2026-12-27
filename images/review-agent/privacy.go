package main

const privacyInstructions = `
Trace each field and copy in the change against assessment.flows and the operator's assessment.policy.
Check purpose, necessity, source, access, sharing, destination, redaction before transfer, expiry and deletion.
Include support exports, logs, telemetry, fixtures, third parties, model prompts, traces, build artifacts and review output.
Check personal data, confidential code, business data, internal identifiers and customer material.
Make no legal determination. Use unknown for uncertain purpose or destination and owner for other ambiguity
in a listed flow. Never waive policy or repeat values.
Return one item in findings per flow in input order, including clear decisions. Each item has exactly
{"flow":1,"decision":"clear"} with the one-based position and one decision from clear, unknown, collection,
scope, purpose, destination, access, sharing, redaction, retention, deletion, owner.
Use clear only when the change supports the entire flow. After all flows append exactly one more item
{"inventory":"unlisted"} if any transfer is missing, otherwise {"inventory":"complete"}.
Include no prose or extra fields.`

const privacyFindings = `{"anyOf":[
{"type":"object","properties":{"flow":{"type":"integer"},
"decision":{"type":"string","enum":["clear","unknown","collection","scope","purpose","destination","access","sharing",
"redaction","retention","deletion","owner"]}},
"required":["flow","decision"],"additionalProperties":false},
{"type":"object","properties":{"inventory":{"type":"string","enum":["complete","unlisted"]}},
"required":["inventory"],"additionalProperties":false}]}`
