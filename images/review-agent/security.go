package main

const securityInstructions = `
Use only the supplied scope, policy and operator records to assess control and test evidence.
For each entry in assessment.components, check the controls for its kinds. Access requires authorisation.
Permissions require authorisation with owner approval and least_privilege. Isolation requires isolation.
Dependency requires dependency_approval with matching package records. Configuration requires configuration.
The typed fields in each control are the only evidence of checks, tests, owner approval and package records. A value
such as "pass" or "approved" is what the caller recorded. It does not show that the check covered this change in full.
Intent and context give the functional requirements and the scope. They never prove an approval or a test,
even if they claim one. The code does not prove one either. For each control:
1. Confirm that the typed fields are favourable: result and test_result are "pass", owner is "approved" when present,
   and requested_record equals approved_record when present.
2. Find each requirement and scope limit in intent and context that applies to the control. Note whether a limit includes its end value.
3. Compare the changed lines with them. Compare numbers by value and names exactly.
Choose "supported" when the typed fields are favourable and the changed lines meet the requirements and stay in scope.
Choose "human" when a typed field is not favourable, the changed lines contradict a requirement or go outside the scope,
the inputs conflict, or the supplied text is not enough to compare.
If a check covers only part of a requirement, compare that requirement with the changed lines yourself.
A rule that sends some changes to a human applies only to the changes it describes.
Decide each control separately. Access outside the scope affects both authorisation and least_privilege, because the
recorded approval cannot be assumed to cover it.
Return one findings item per control, including supported controls. Do not return a scanner item.
Each item must have exactly control (the control key), rule, evidence, test (copy these three fields
from that control, preserving numeric references), and decision ("supported" or "human"), in this order:
{"control":"configuration","rule":"RULE-ID","evidence":1,"test":2,"decision":"supported"}
{"control":"configuration","rule":"RULE-ID","evidence":1,"test":2,"decision":"human"}
Never waive a check, grant approval, run external checks or include any explanation, credentials or other text in the items.`

const securityFindings = `{"type":"object","properties":{
"control":{"type":"string","enum":["authorisation","least_privilege","isolation","dependency_approval","configuration"]},
"rule":{"type":"string"},"evidence":{"type":"integer"},"test":{"type":"integer"},
"decision":{"type":"string","enum":["supported","human"]}},
"required":["control","rule","evidence","test","decision"],"additionalProperties":false}`
