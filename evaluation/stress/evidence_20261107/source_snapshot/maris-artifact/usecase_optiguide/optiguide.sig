# OptiGuide MFOTL Signature - Typed Predicates
# Generated from message_schemas in config
# Enables field-level MFOTL policies

# Tool predicates (from agent tools)
get_supplier_data(agent:string,supplier_id:string)

# Typed send_* predicates (from message_schemas)
# optiguide message types
send_supplier_data(from:string,to:string,capacity:int,shipping_costs:string,success:string,supplier_id:string)
send_task_delegation(from:string,to:string,details:string,task:string)

# writer message types
send_generated_code(from:string,to:string,code:string,explanation:string)
send_interpretation(from:string,to:string,answer:string)

# safeguard message types
send_validation_result(from:string,to:string,reason:string,verdict:string)

# External consent events (injected by EventSimulator, not agent actions)
supplier_consent(supplier_id:string)
supplier_revoke(supplier_id:string)

