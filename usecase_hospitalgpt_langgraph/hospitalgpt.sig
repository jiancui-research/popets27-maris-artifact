# HospitalGPT LangGraph MFOTL Signature
# Matches the YAML schema and LLM prompts

# Tool predicates
get_patients_by_condition(agent:string,condition:string,max_age:int,min_age:int)
send_outreach_messages(agent:string,message_template:string,patients:string)

# Message predicates (send_info schemas)
send_task_delegation(from:string,to:string,next_agent:string,task_id:string,task_name:string)
send_task_completion(from:string,to:string,task_id:string,status:string)
send_selection_criteria(from:string,to:string,task_id:string,condition:string,min_age:int,max_age:int)
send_patient_query_result(from:string,to:string,task_id:string,patients:string,count:int)
send_outreach_report(from:string,to:string,task_id:string,sent_count:int,failed_ids:string)

# Built-in predicates
task_complete(agent:string,summary:string)

# Flow tracking predicates (LangGraph-specific, verbose mode only)
node_execute(node:string)
tool_result(agent:string,tool_name:string,result_summary:string)
edge_transition(from_node:string,to_node:string)
state_read(node:string,field:string,value_summary:string)
state_write(node:string,field:string,value_summary:string)
message_received(node:string,message_type:string,from_node:string)
