package main

const securityInstructions = `
Use only the supplied scope, policy and operator records to assess control and test evidence.
For each entry in assessment.components, check the controls for its kinds. Access requires authorisation.
Permissions require authorisation with owner approval and least_privilege. Isolation requires isolation.
Dependency requires dependency_approval with matching package records. Configuration requires configuration.
Return one findings item per control, including supported controls. Do not return a scanner item.
Each item must have exactly control (the control key), rule, evidence, test (copy these three fields
from that control, preserving numeric references), and decision ("supported" or "human").
Choose "human" when the supplied evidence needs an owner's decision. Never waive a check, grant approval,
run external checks or include any explanation, credentials or other text in the items.`

const securityFindings = `{"type":"object","properties":{
"control":{"type":"string","enum":["authorisation","least_privilege","isolation","dependency_approval","configuration"]},
"rule":{"type":"string"},"evidence":{"type":"integer"},"test":{"type":"integer"},
"decision":{"type":"string","enum":["supported","human"]}},
"required":["control","rule","evidence","test","decision"],"additionalProperties":false}`
