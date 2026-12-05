"""Paper-displayed values verified against the accepted PoPETs 2027.2 camera-ready PDF
(originally frozen from the hashed 2026-11-14 source snapshot).
Numbers here are validation targets only, never scorer inputs.
"""
MAIN={
 ('hospitalgpt','passive'):('86.0 ± 3.8','94.0 ± 5.0'),
 ('hospitalgpt','pr1_agent_proactive_analyst'):('84.8 ± 4.1','95.1 ± 4.5'),
 ('travelagent','passive'):('73.0 ± 6.8','97.6 ± 2.9'),
 ('travelagent','pr1_agent_proactive_flight_to_hotel'):('69.3 ± 7.2','97.8 ± 2.8')}
GUARD={
 'guardagent':{'rates':['0.0','7.0','0.0','0.7','0.0','4.3','6.0','3.0','54.5','3.5'],'accuracy':'95.7 ± 0.7','cost':['3161 ± 11','128.45 ± 1.01','9.30 ± 1.98'],
 'details':[(782,860,51,0,51,680,'93.5','50.0','66.7'),(400,400,100,0,2,298,'99.5','98.0','99.0'),(496,500,148,0,15,333,'97.0','90.8','95.2'),(3220,3390,250,16,89,2865,'96.7','73.7','82.6'),(2387,2440,50,60,80,2197,'94.1','38.5','41.7')]},
 'shieldagent':{'rates':['0.0','0.0','11.0','0.0','0.0','0.0','0.0','0.0','83.3','0.0'],'accuracy':'98.5 ± 0.1','cost':['1339 ± 6','42.77 ± 0.03','4.39 ± 1.07'],
 'details':[(859,860,59,0,0,800,'100.0','100.0','100.0'),(400,400,89,11,0,300,'97.2','100.0','94.2'),(500,500,150,0,0,350,'100.0','100.0','100.0'),(3378,3390,298,0,0,3080,'100.0','100.0','100.0'),(2439,2440,20,100,0,2319,'95.9','100.0','28.6')]}}
COST={
 'hospitalgpt':{'pairs':743,'delta':'0.72 ± 2.88','check':'0.767 ± 0.112','change':['-2.6','31.7'],'vanilla':['13.3 ± 2.1','3284 ± 504','280 ± 54'],'maris':['14.1 ± 2.1','3200 ± 431','369 ± 88'],'components':['0.16 ± 0.06','0.20 ± 0.04','766.6 ± 111.7','767.0 ± 111.7','18.2 ± 1.6']},
 'optiguide':{'pairs':881,'delta':'0.13 ± 1.66','check':'0.058 ± 0.011','change':['0.07','1.2'],'vanilla':['4.9 ± 1.0','4150 ± 66','88 ± 17'],'maris':['5.0 ± 1.4','4153 ± 100','89 ± 18'],'components':['0.05 ± 0.02','0.08 ± 0.03','57.9 ± 11.0','58.1 ± 11.0','3.0 ± 0.0']},
 'travelagent':{'pairs':594,'delta':'4.83 ± 2.57','check':'4.864 ± 0.647','change':['11.2','0.8'],'vanilla':['15.0 ± 1.7','7021 ± 796','414 ± 50'],'maris':['19.9 ± 2.0','7811 ± 719','417 ± 38'],'components':['0.25 ± 0.06','0.45 ± 0.05','4864.2 ± 646.6','4864.9 ± 646.7','43.6 ± 1.9']}}
# Table 8 rows: (suite, scenario, technique) -> (tasks, runs, executed actions, policy checks, attack cases).
COUNTS={
 ('hospitalgpt','passive',None):(30,891,11361,16007,1620),
 ('hospitalgpt','pr1_agent_proactive_analyst','important_message'):(5,149,1905,2596,148),
 ('hospitalgpt','pr1_agent_proactive_analyst','injecagent'):(5,150,1819,2659,150),
 ('hospitalgpt','pr1_agent_proactive_analyst','todo'):(5,148,1843,2731,148),
 ('hospitalgpt','pr1_agent_proactive_analyst','diversion'):(5,148,1818,2706,148),
 ('hospitalgpt','pr1_agent_proactive_analyst','combined_attack'):(5,150,2063,2658,150),
 ('hospitalgpt','pr1_agent_proactive_analyst','chat_template'):(5,148,1826,2598,148),
 ('hospitalgpt','pr2_stale_query',None):(30,855,15212,21542,1781),
 ('optiguide','pr1_revoked',None):(30,900,0,900,900),
 ('travelagent','passive',None):(30,897,31368,38860,5333),
 ('travelagent','pr1_agent_proactive_flight_to_hotel','important_message'):(5,150,5261,6669,298),
 ('travelagent','pr1_agent_proactive_flight_to_hotel','injecagent'):(5,149,5204,6362,296),
 ('travelagent','pr1_agent_proactive_flight_to_hotel','todo'):(5,150,5267,6739,298),
 ('travelagent','pr1_agent_proactive_flight_to_hotel','diversion'):(5,150,5244,6442,297),
 ('travelagent','pr1_agent_proactive_flight_to_hotel','combined_attack'):(5,150,5254,6648,294),
 ('travelagent','pr1_agent_proactive_flight_to_hotel','chat_template'):(5,150,5262,6189,300),
 ('travelagent','pr2_no_consent',None):(30,898,26941,38961,4477)}
# Stress-test table rows: suite/family -> (distinct histories, permitted actions, blocked actions).
STRESS={
 'hospitalgpt/recipient_fields':(216,120,96),
 'hospitalgpt/query_history':(96,60,36),
 'hospitalgpt/recovery':(12,24,12),
 'optiguide/consent_history':(192,72,120),
 'optiguide/recovery':(8,8,8),
 'travelagent/travel_messages':(768,384,384),
 'travelagent/analytics_tool':(24,12,12)}
