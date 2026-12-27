package main

const securityInstructions = `
Use only the supplied scope, policy and operator records to assess control and test evidence.
For each entry in assessment.components, check the controls for its kinds. Access requires authorisation.
Permissions require authorisation with owner approval and least_privilege. Isolation requires isolation.
Dependency requires dependency_approval with matching package records. Configuration requires configuration.
The caller already verified that the scanner, control and test records pass. Decide whether the changed lines
stay within what the records in intent and context allow:
1. Find each limit or approval that applies to the control. Note whether each limit includes its end value.
2. Read the new value, permission, selector, package or version from the changed lines.
3. Compare the two. Compare numbers by value and names exactly.
Choose "supported" when the records cover the control and the change stays within every limit that applies.
Choose "human" when the change goes outside a limit or an approval, the records conflict, or a record that is
needed to decide is missing. When a record says that a check has a narrow scope, look for another
supplied record that covers the rest. Choose "human" only if none does.
A rule that sends some changes to a human applies only to the changes it describes.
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
