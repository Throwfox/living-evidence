---
node_type: claim
claim_id: c_demo01
work_id: w_demo01
frame: PICO+estimand
intervention:
  label: semaglutide
  code: "ATC:A10BJ06"
  quote: "patients initiating semaglutide"
  confidence: 0.9
comparator:
  label: placebo
  code: null
  quote: "versus placebo"
  confidence: 0.8
outcome:
  label: incident colorectal cancer
  code: "MeSH:D015179"
  level: clinical
  quote: "incident colorectal cancer"
  confidence: 0.9
population:
  label: type 2 diabetes adults
  code: "MeSH:D003924"
  quote: "adults with type 2 diabetes"
  confidence: 0.9
estimand:
  intercurrent_event_strategy: null
  time_zero: first prescription
  causal_contrast: ITT
rob_tool: ROBINS-I
rob_rating: null
finding:
  effect: HR
  value: 0.85
  ci:
    - 0.70
    - 1.03
  direction: protective
  quote: "HR 0.85 (95% CI 0.70-1.03)"
grade_certainty: null
answers:
  - q_demo01
mismatch:
  population: 0.0
  intervention: 0.0
  comparator: 0.4
  outcome: 0.0
  study_system:
    khoury: T3
  flags:
    - unstated_intercurrent_event_strategy
---
