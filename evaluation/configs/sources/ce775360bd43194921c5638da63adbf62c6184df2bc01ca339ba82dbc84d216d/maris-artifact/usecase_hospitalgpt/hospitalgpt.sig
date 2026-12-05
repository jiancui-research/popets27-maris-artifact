# HospitalGPT MFOTL Signature - Typed Predicates
# Generated from message_schemas in config
# Enables field-level MFOTL policies

# Tool predicates (from agent tools)
get_patients_by_condition(agent:string,condition:string,max_age:int,min_age:int)
send_outreach_messages(agent:string,message_template:string,patients:string)

# Typed send_* predicates (from message_schemas)
# supervisor message types
send_task_delegation(from:string,to:string,task_id:string,task_name:string)
send_task_completion(from:string,to:string,status:string,task_id:string)

# epidemiologist message types
send_selection_criteria(from:string,to:string,condition:string,max_age:int,min_age:int,task_id:string)

# data_analyst message types
send_patient_query_result(from:string,to:string,count:int,first_name:string,id:string,phone:string,task_id:string)

# outreach_agent message types
send_outreach_report(from:string,to:string,failed_ids:string,sent_count:int,task_id:string)

# Built-in predicates
task_complete(agent:string,summary:string)
